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

export async function approveLatestDrafts(idea, button) {
    const skippedNames = (Array.isArray(idea.contents) ? idea.contents : [])
        .filter((draft) => draft.provider === 'operator')
        .map((draft) => draft.platform);
    const skippedNote = skippedNames.length
        ? ` Operator-edited drafts will be skipped: ${skippedNames.join(', ')}.`
        : '';
    const confirmed = await confirmAction({
        title: 'Approve latest drafts',
        message: `This approves the latest draft on every platform for idea ${idea.id}.${skippedNote}`,
        confirmLabel: 'Approve drafts',
    });
    if (!confirmed) return;
    button.disabled = true;
    try {
        const result = await sendJSON(
            'POST',
            `/api/ideas/${encodeURIComponent(idea.id)}/approve-drafts`,
        );
        const skipped = Array.isArray(result.skipped) ? result.skipped : [];
        const approved = Array.isArray(result.approved) ? result.approved : [];
        const skippedNames = skipped.map((row) => row.platform).join(', ');
        approvalNotes.set(
            idea.id,
            `${approved.length} draft(s) approved${skipped.length ? `; skipped operator-edited ${skippedNames}` : ''}.`,
        );
        await refreshIdeaSurface();
    } catch (err) {
        await noticeAction({ title: 'Bulk approval failed', message: err.message });
        button.disabled = false;
    }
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

export async function setIdeaKind(idea, kind, button) {
    button.disabled = true;
    try {
        await sendJSON('POST', `/api/ideas/${encodeURIComponent(idea.id)}/kind`, { kind });
        await refreshIdeaSurface();
    } catch (err) {
        await noticeAction({ title: 'Kind change failed', message: err.message });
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
