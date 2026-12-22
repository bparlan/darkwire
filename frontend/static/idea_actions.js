// frontend/static/idea_actions.js
// What the buttons on an idea do: target a platform, approve, pause, change
// the kind, generate drafts, archive. Each refreshes the Ideas surface.

import { sendJSON } from './api.js';
import { confirmAction, noticeAction } from './ui.js';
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

export async function toggleIdeaPause(idea, button) {
    const action = idea.paused_at ? 'resume' : 'pause';
    button.disabled = true;
    try {
        await sendJSON('POST', `/api/ideas/${encodeURIComponent(idea.id)}/${action}`);
        await refreshIdeaSurface();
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
    if (action === 'archive') {
        const confirmed = await confirmAction({
            title: 'Archive idea',
            message: `Archive ${idea.topic || idea.id}? It leaves the Ideas list and the queue; `
                + 'its drafts and posting history are kept, and Archived in the filter brings it back.',
            confirmLabel: 'Archive idea',
        });
        if (!confirmed) return;
    }
    button.disabled = true;
    try {
        await sendJSON('POST', `/api/ideas/${encodeURIComponent(idea.id)}/${action}`);
        expandedIdeas.delete(idea.id);
        approvalNotes.delete(idea.id);
        await refreshIdeaSurface();
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: `${action} failed`, message: err.message });
    }
}
