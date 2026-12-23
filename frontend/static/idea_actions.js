// frontend/static/idea_actions.js
// What the buttons on an idea do: review, pause, generate drafts, archive.
// Each refreshes the Ideas surface.

import { sendJSON } from './api.js';
import { noticeAction } from './ui.js';
import { showUndo } from './undo.js';
import { openView } from './shared.js';
import { approvalNotes, openIdeaPage, refreshIdeaSurface } from './ideas_state.js';

// Open the Review page on this idea (app.js switches the view).
export function reviewIdea(idea) {
    document.dispatchEvent(new CustomEvent('autonomedia:review-idea', { detail: idea.id }));
}

// Do `action` on the idea and offer its opposite as the undo.
async function reversible(idea, action, opposite, done) {
    const send = (what) => sendJSON('POST', `/api/ideas/${encodeURIComponent(idea.id)}/${what}`);
    await send(action);
    // Before the refresh: a quick "z" must find it.
    showUndo(`${idea.topic || idea.id} ${done}`, async () => {
        await send(opposite);
        await refreshIdeaSurface();
    });
    await refreshIdeaSurface();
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
        await refreshIdeaSurface();
        openIdeaPage(idea.id, 'drafts');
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
        approvalNotes.delete(idea.id);
        if (action === 'archive') await reversible(idea, 'archive', 'unarchive', 'archived; its drafts and posts are kept');
        else await reversible(idea, 'unarchive', 'archive', 'is back');
        openView('ideas'); // its page is gone from the list on screen
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: `${action} failed`, message: err.message });
    }
}
