// frontend/static/idea_actions.js
// What the buttons on an idea do: target a platform, approve, pause, change
// the kind, generate drafts, archive. Each refreshes the Ideas surface.

import { sendJSON } from './api.js';
import { noticeAction } from './ui.js';
import { showUndo } from './undo.js';
import { PLATFORM_LABELS } from './shared.js';
import { approvalNotes, closeIdeaDetails, expandedIdeas, refreshIdeaSurface } from './ideas_state.js';

export async function setPlatformTarget(idea, platform, button, targeted) {
    const name = PLATFORM_LABELS[platform] || platform;
    button.disabled = true;
    try {
        await sendJSON(
            'PUT',
            `/api/ideas/${encodeURIComponent(idea.id)}/platforms/${encodeURIComponent(platform)}`,
            { targeted: !targeted },
        );
        approvalNotes.set(idea.id, targeted
            ? `${name} removed. Its stored drafts stay, but any approval was cleared.`
            : `${name} targeted. Generate drafts to fill the gap.`);
        await refreshIdeaSurface();
    } catch (err) {
        button.disabled = false;
        await noticeAction({
            title: 'Target change failed',
            message: `Could not change the ${name} target: ${err.message}`,
        });
    }
}

// Open the Review page on this idea (app.js switches the view).
export function reviewIdea(idea) {
    document.dispatchEvent(new CustomEvent('autonomedia:review-idea', { detail: idea.id }));
}

// Do `action` on the idea and offer its opposite as the undo.
async function reversible(idea, action, opposite, done) {
    const run = async (what) => {
        await sendJSON('POST', `/api/ideas/${encodeURIComponent(idea.id)}/${what}`);
        await refreshIdeaSurface();
    };
    await run(action);
    showUndo(`${idea.topic || idea.id} ${done}`, () => run(opposite));
}

export async function toggleIdeaPause(idea, button) {
    const action = idea.paused_at ? 'resume' : 'pause';
    button.disabled = true;
    try {
        if (action === 'pause') await reversible(idea, 'pause', 'resume', 'paused');
        else await reversible(idea, 'resume', 'pause', 'resumed');
    } catch (err) {
        await noticeAction({ title: `${action} failed`, message: err.message });
        button.disabled = false;
    }
}

export async function generateDrafts(idea, button) {
    button.disabled = true;
    try {
        const result = await sendJSON(
            'POST',
            `/api/ideas/${encodeURIComponent(idea.id)}/preview`,
            {},
        );
        const results = result.results && typeof result.results === 'object' ? result.results : {};
        const failed = Object.values(results).filter((entry) => entry.status === 'failed').length;
        approvalNotes.set(
            idea.id,
            `${Object.keys(results).length - failed} draft(s) ready, ${failed} failed. Nothing posted.`,
        );
        closeIdeaDetails();
        expandedIdeas.add(idea.id);
        await refreshIdeaSurface();
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: 'Draft generation failed', message: err.message });
    }
}

// Nothing deletes an idea (plan D9): archiving hides it and keeps it whole.
export async function archiveIdea(idea, button) {
    const action = idea.archived_at ? 'unarchive' : 'archive';
    button.disabled = true;
    try {
        expandedIdeas.delete(idea.id);
        approvalNotes.delete(idea.id);
        if (action === 'archive') await reversible(idea, 'archive', 'unarchive', 'archived; its drafts and posts are kept');
        else await reversible(idea, 'unarchive', 'archive', 'is back');
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: `${action} failed`, message: err.message });
    }
}
