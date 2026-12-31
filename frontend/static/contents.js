// frontend/static/contents.js
// Contents view: drafts, edits, approval, publish now and real links.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { refreshRail } from './rail.js';
import { confirmAction, noticeAction, promptAction } from './ui.js';
import { showUndo } from './undo.js';
import { loadConnections } from './platforms.js';
import { PLATFORM_LABELS, PUBLISHABLE_STATES, draftStateAction, formatWhen, formatWhenParts, statusChip } from './shared.js';
import { runComposerCheck } from './composer_check.js';

export function contentsQuery() {
    const params = new URLSearchParams();
    params.set('limit', '500');
    if (document.getElementById('contents-latest-only').checked) {
        params.set('latest_only', 'true');
    }
    const q = document.getElementById('contents-search').value.trim();
    const platform = document.getElementById('contents-platform').value;
    const status = document.getElementById('contents-status').value;
    if (q) params.set('q', q);
    if (platform) params.set('platform', platform);
    if (status) params.set('status', status);
    return params;
}

const STATE_NOTES = { approve: 'approved', pause: 'paused', resume: 'resumed' };

// Take a state change back: the opposite action, or back to review.
async function revertContentState(contentId, action) {
    if (action === 'approve') {
        const result = await sendJSON('POST', '/api/review/undo', { content_ids: [contentId] });
        if (!result.returned.length) throw new Error('This draft is already posting or posted.');
        return;
    }
    const opposite = action === 'pause' ? 'resume' : 'pause';
    await sendJSON('POST', `/api/contents/${encodeURIComponent(contentId)}/${opposite}`);
}

// `what` names the draft in the undo note.
export async function setContentState(contentId, action, button, refresh = loadContents, what = 'Draft') {
    button.disabled = true;
    try {
        await sendJSON('POST', `/api/contents/${encodeURIComponent(contentId)}/${action}`);
        showUndo(`${what} ${STATE_NOTES[action] || action}`, async () => {
            await revertContentState(contentId, action);
            await refresh();
        });
        await refresh();
    } catch (err) {
        await noticeAction({ title: `${action} failed`, message: err.message });
        button.disabled = false;
    }
}

export let openContentId = null;

export function resetContentFilters() {
    document.getElementById('contents-search').value = '';
    document.getElementById('contents-platform').value = '';
    document.getElementById('contents-status').value = '';
    document.getElementById('contents-latest-only').checked = false;
    loadContents();
}

export function closeContentDetails() {
    openContentId = null;
    for (const detail of document.querySelectorAll('.content-detail-row')) detail.hidden = true;
    for (const button of document.querySelectorAll('[data-content-toggle]')) {
        button.setAttribute('aria-expanded', 'false');
    }
}

export function toggleContentDetail(draft, button) {
    const detail = document.getElementById(`content-detail-${draft.id}`);
    if (!detail) return;
    const wasOpen = openContentId === draft.id;
    closeContentDetails();
    if (wasOpen) {
        button.focus();
        return;
    }
    openContentId = draft.id;
    detail.hidden = false;
    // Asked when the row is opened: one question, not one for every row.
    renderLastAttempt(draft, detail.querySelector('.last-attempt'));
    for (const control of document.querySelectorAll(`[data-content-toggle="${draft.id}"]`)) {
        control.setAttribute('aria-expanded', 'true');
    }
    button.focus();
}

export function contentStateAction(draft) {
    return draftStateAction(draft);
}

export let draftDialogContext = null;
export let draftDialogReturnFocus = null;

export function onDraftDialogClosed() {
    if (!draftDialogContext) return;
    draftDialogContext = null;
    if (draftDialogReturnFocus && typeof draftDialogReturnFocus.focus === 'function') {
        draftDialogReturnFocus.focus();
    }
    draftDialogReturnFocus = null;
}

export function openDraftDialog(draft, onSaved) {
    const dialog = document.getElementById('draft-dialog');
    if (!dialog) return;
    const platform = PLATFORM_LABELS[draft.platform] || draft.platform;
    document.getElementById('draft-dialog-title').textContent = `Edit ${platform} draft`;
    document.getElementById('draft-dialog-message').textContent =
        `Idea ${draft.idea_id} · ${draft.spec_id}. Saving appends a new spec and revokes its approval.`;
    document.getElementById('draft-dialog-body').value = draft.body || '';
    document.getElementById('draft-dialog-status').textContent = '';
    document.getElementById('draft-dialog-save').disabled = false;
    draftDialogContext = { draft, onSaved };
    draftDialogReturnFocus = document.activeElement;
    if (!dialog.open) dialog.showModal();
    document.getElementById('draft-dialog-body').focus();
}

export function closeDraftDialog() {
    document.getElementById('draft-dialog')?.close();
    draftDialogContext = null;
    if (draftDialogReturnFocus && typeof draftDialogReturnFocus.focus === 'function') {
        draftDialogReturnFocus.focus();
    }
    draftDialogReturnFocus = null;
}

export async function saveDraftDialog() {
    if (!draftDialogContext) return;
    const { draft, onSaved } = draftDialogContext;
    const bodyInput = document.getElementById('draft-dialog-body');
    const status = document.getElementById('draft-dialog-status');
    const save = document.getElementById('draft-dialog-save');
    const body = bodyInput.value.trim();
    status.textContent = '';
    if (!body) {
        status.textContent = 'Draft body must not be empty.';
        bodyInput.focus();
        return;
    }
    save.disabled = true;
    try {
        await sendJSON(
            'PUT',
            `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}`,
            // Continue this variant's line, not whichever is newest.
            { body, replaces: draft.id || null },
        );
        closeDraftDialog();
        if (onSaved) await onSaved();
    } catch (err) {
        save.disabled = false;
        status.textContent = err.message;
    }
}

// Re-render and version history act on a draft (moved from brands.js: B9).
export async function rerenderDraft(draft, button) {
    button.disabled = true;
    try {
        await sendJSON(
            'POST',
            `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}/rerender`,
        );
        await loadContents();
    } catch (err) {
        await noticeAction({ title: 'Re-render failed', message: err.message });
    } finally {
        button.disabled = false;
    }
}

export async function toggleVariants(draft, cell, button) {
    const open = cell.querySelector('.variant-list');
    if (open) {
        open.remove();
        button.textContent = 'Versions';
        return;
    }
    button.disabled = true;
    try {
        const rows = await getJSON(
            `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}/variants`,
        );
        const list = document.createElement('div');
        list.className = 'variant-list';
        for (const row of rows) {
            const line = document.createElement('div');
            line.className = 'attempt-note';
            const limit = row.limit == null ? 'no limit' : row.limit;
            line.textContent = `${row.spec_id} · ${row.created_at} · ${row.provider}/${row.model} · ${row.chars}/${limit} chars`;
            const body = document.createElement('div');
            body.className = 'draft-body';
            body.textContent = row.body;
            list.append(line, body);
        }
        cell.appendChild(list);
        button.textContent = 'Hide versions';
    } catch (err) {
        await noticeAction({ title: 'Versions failed', message: err.message });
    } finally {
        button.disabled = false;
    }
}

export function contentActionRow(draft, versionsHost) {
    const actions = document.createElement('div');
    actions.className = 'row-actions';
    if (!draft.is_latest) {
        const stale = document.createElement('span');
        stale.className = 'muted';
        stale.textContent = 'superseded by a newer spec';
        actions.appendChild(stale);
        return actions;
    }
    const editBtn = helped(document.createElement('button'), 'drafts.edit');
    editBtn.type = 'button';
    editBtn.textContent = 'Edit';
    editBtn.setAttribute('aria-label', `Edit draft for ${draft.idea_id} on ${draft.platform}`);
    editBtn.addEventListener('click', () => openDraftDialog(draft, loadContents));
    actions.appendChild(editBtn);
    if (draft.transport === 'api') {
        // Official API: nothing to type into; Publish now is the real check.
        const viaApi = document.createElement('span');
        viaApi.className = 'muted';
        viaApi.textContent = 'posts through the API';
        actions.appendChild(viaApi);
    } else {
        const checkBtn = helped(document.createElement('button'), 'drafts.composer');
        checkBtn.type = 'button';
        checkBtn.textContent = 'Composer check';
        checkBtn.setAttribute(
            'aria-label',
            `Type the ${draft.platform} draft for ${draft.idea_id} into its composer without submitting`,
        );
        checkBtn.addEventListener('click', () => runComposerCheck(draft.idea_id, draft.platform, checkBtn));
        actions.appendChild(checkBtn);
    }
    const rerenderBtn = helped(document.createElement('button'), 'drafts.rerender');
    rerenderBtn.type = 'button';
    rerenderBtn.textContent = 'Re-render';
    rerenderBtn.setAttribute(
        'aria-label',
        `Re-resolve brand handles and rerender the ${draft.platform} draft for ${draft.idea_id}`,
    );
    rerenderBtn.addEventListener('click', () => rerenderDraft(draft, rerenderBtn));
    actions.appendChild(rerenderBtn);
    const versionsBtn = helped(document.createElement('button'), 'drafts.versions');
    versionsBtn.type = 'button';
    versionsBtn.textContent = 'Versions';
    versionsBtn.setAttribute(
        'aria-label',
        `List stored versions for the ${draft.platform} draft of ${draft.idea_id}`,
    );
    versionsBtn.addEventListener('click', () => toggleVariants(draft, versionsHost, versionsBtn));
    actions.appendChild(versionsBtn);
    const stateAction = contentStateAction(draft);
    const stateButton = helped(document.createElement('button'), `drafts.${stateAction}`);
    stateButton.type = 'button';
    stateButton.textContent = stateAction === 'approve'
        ? 'Approve'
        : stateAction === 'pause'
            ? 'Pause'
            : 'Resume';
    stateButton.setAttribute(
        'aria-label',
        `${stateButton.textContent} ${draft.spec_id} for ${draft.idea_id} on ${draft.platform}`,
    );
    stateButton.addEventListener('click', () => setContentState(
        draft.id, stateAction, stateButton, loadContents,
        `${draft.idea_topic || draft.idea_id} on ${PLATFORM_LABELS[draft.platform] || draft.platform}`,
    ));
    actions.appendChild(stateButton);
    if (['published', 'used'].includes(draft.state)) {
        // Posted once already: a repeat is a fresh rewrite, so the page offers
        // no second click. The deliberate override lives in the CLI.
        const done = document.createElement('span');
        done.className = 'muted';
        done.textContent = 'Published; a repeat needs a fresh rewrite';
        done.title = `To post this same text again: autonomedia-ideas publish --repost ${draft.id}`;
        actions.appendChild(done);
    } else if (PUBLISHABLE_STATES.has(draft.state)) {
        const publishBtn = helped(document.createElement('button'), 'drafts.publish');
        publishBtn.type = 'button';
        publishBtn.className = 'primary';
        publishBtn.textContent = 'Publish now';
        publishBtn.setAttribute(
            'aria-label',
            `Publish the ${draft.platform} draft for ${draft.idea_id} now`,
        );
        const note = document.createElement('span');
        note.className = 'publish-note';
        note.setAttribute('role', 'status');
        publishBtn.addEventListener('click', () => publishNow(draft, publishBtn, note));
        actions.append(publishBtn, note);
    }
    return actions;
}

// Manual publish (the first post on a platform, or any explicit post). The
// server clicks Publish in the background; the row follows the attempt.
export const PUBLISH_POLL_MS = 3000;
export const PUBLISH_WAIT_MS = 5 * 60 * 1000;
// The background run checks the session (it may open a browser) before it
// records an attempt; a refusal there records none. No new attempt in this
// long means the server turned the publish down.
export const PUBLISH_START_WAIT_MS = 90 * 1000;

// The newest attempt's id before this click, so an older attempt is never
// shown as this one's outcome; null when there is none (or it is unknown).
async function latestAttemptId(draft) {
    try {
        const { attempt } = await getJSON(`/api/contents/${draft.id}/publish`);
        return attempt ? attempt.id : null;
    } catch {
        return null;
    }
}

export async function publishNow(draft, button, note) {
    const ok = await confirmAction({
        title: `Publish to ${draft.platform} now?`,
        message: 'This posts the approved draft publicly from your account. '
            + 'A browser opens the platform, types it, clicks Publish and looks for the post.',
        confirmLabel: 'Publish now',
        danger: true,
    });
    if (!ok) return;
    button.disabled = true;
    note.textContent = 'Publishing…';
    note.dataset.tone = 'muted';
    try {
        const before = await latestAttemptId(draft);
        await sendJSON('POST', `/api/contents/${draft.id}/publish`);
        await followPublish(draft, note, before);
    } catch (err) {
        note.textContent = '';
        await noticeAction({ title: 'Publish refused', message: err.message });
    } finally {
        button.disabled = false;
        refreshRail();
    }
}

// ``before`` is the newest attempt id before the click (null: none); only a
// newer attempt is this click's.
export async function followPublish(draft, note, before = null) {
    const started = Date.now();
    let seenAttempt = false;
    while (Date.now() - started < PUBLISH_WAIT_MS) {
        await new Promise((resolve) => setTimeout(resolve, PUBLISH_POLL_MS));
        let attempt = null;
        try {
            ({ attempt } = await getJSON(`/api/contents/${draft.id}/publish`));
        } catch (err) {
            if (err.status) continue; // refused: ask again; unreachable: give up
            throw err;
        }
        const ours = attempt && (before === null || attempt.id > before);
        if (!ours) {
            if (!seenAttempt && Date.now() - started >= PUBLISH_START_WAIT_MS) {
                note.textContent = 'The publish did not start: the server turned it down '
                    + 'in the background (often an expired session). Check the platform '
                    + 'on the Platforms page and the event log.';
                note.dataset.tone = 'error';
                loadConnections();
                return;
            }
            continue;
        }
        seenAttempt = true;
        if (attempt.status === 'attempting') {
            note.textContent = 'Publishing… (browser at work)';
            continue;
        }
        if (attempt.status === 'published') {
            note.replaceChildren('Published: ');
            const link = helped(document.createElement('a'), 'any.post');
            link.href = attempt.published_url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            link.textContent = 'open post';
            note.append(link);
            note.dataset.tone = 'ok';
        } else {
            note.textContent = `${attempt.status}: ${attempt.error_log || 'see the event log'}`;
            note.dataset.tone = 'error';
        }
        loadConnections();
        return;
    }
    note.textContent = 'Still running; check Last activity in the panel.';
}

// The last publish attempt of a draft. When its post may exist (needs review)
// or its recorded link is wrong, the operator can paste the real address.
export const LINKABLE_ATTEMPTS = new Set(['published', 'needs_review']);

export async function renderLastAttempt(draft, host) {
    let attempt = null;
    try {
        ({ attempt } = await getJSON(`/api/contents/${draft.id}/publish`));
    } catch (err) {
        // A refused answer shows no attempt; an unreachable server leaves the host.
        if (!err.status) return;
    }
    host.replaceChildren();
    if (!attempt) return;
    const line = document.createElement('p');
    line.className = 'attempt-note';
    line.classList.add(attempt.status === 'published' ? 'published' : 'failed');
    line.append(`Last publish attempt: ${attempt.status.replace('_', ' ')}`);
    if (attempt.published_url) {
        const link = helped(document.createElement('a'), 'any.post');
        link.href = attempt.published_url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = 'open post';
        line.append(' · ', link);
    } else if (attempt.error_log) {
        line.append(` · ${attempt.error_log}`);
    }
    host.appendChild(line);
    if (!LINKABLE_ATTEMPTS.has(attempt.status)) return;
    const button = helped(document.createElement('button'), 'drafts.link');
    button.type = 'button';
    button.textContent = attempt.published_url ? 'Correct the link' : 'Record the real link';
    button.setAttribute(
        'aria-label',
        `${button.textContent} of the ${draft.platform} post for ${draft.idea_id}`,
    );
    button.addEventListener('click', () => recordRealLink(draft, attempt, host));
    host.appendChild(button);
}

export async function recordRealLink(draft, attempt, host) {
    const url = await promptAction({
        title: `Record the real ${draft.platform} link`,
        message: 'Open your profile on the platform, find this post, open it and copy '
            + 'its address. Nothing is posted or clicked.',
        label: 'Post address',
        value: attempt.published_url || '',
        confirmLabel: 'Record link',
    });
    if (url == null || !url.trim()) return;
    try {
        const result = await sendJSON(
            'POST',
            `/api/contents/${draft.id}/attempts/${attempt.id}/link`,
            { url: url.trim() },
        );
        if (result.was_status === 'needs_review') {
            await noticeAction({
                title: 'Link recorded',
                message: `The ${draft.platform} post is now published with its link. `
                    + 'If the platform is still halted, clear it in the panel when you are ready.',
            });
        }
    } catch (err) {
        await noticeAction({ title: 'Link not recorded', message: err.message });
    } finally {
        await renderLastAttempt(draft, host);
        loadConnections();
        refreshRail();
    }
}

export function buildContentDetailRow(draft, open) {
    const row = document.createElement('tr');
    row.className = 'detail-row content-detail-row';
    row.id = `content-detail-${draft.id}`;
    row.hidden = !open;
    const cell = document.createElement('td');
    cell.colSpan = 7;
    const grid = document.createElement('div');
    grid.className = 'detail-grid';

    const bodySection = document.createElement('div');
    bodySection.className = 'content-detail-body';
    const bodyHeading = document.createElement('h4');
    bodyHeading.textContent = draft.is_latest ? 'Draft body' : 'Draft body (superseded)';
    const body = document.createElement('pre');
    body.className = 'detail-body';
    body.textContent = draft.body;
    const limit = draft.limit == null ? 'no limit' : draft.limit;
    const meta = document.createElement('p');
    meta.className = 'attempt-note';
    meta.textContent = `${draft.chars}/${limit} chars · ${draft.provider}/${draft.model}`;
    bodySection.append(bodyHeading, body, meta);
    const warnings = Array.isArray(draft.warnings) ? draft.warnings : [];
    if (warnings.length) {
        meta.classList.add('failed');
        const heading = document.createElement('h5');
        heading.textContent = `${warnings.length} unresolved brand token${warnings.length === 1 ? '' : 's'}`;
        const list = document.createElement('ul');
        list.className = 'warning-list';
        for (const warning of warnings) {
            const item = document.createElement('li');
            const token = warning.key || warning.token || 'brand handle';
            item.textContent = `${token}: ${warning.reason || 'unresolved brand'}`;
            list.appendChild(item);
        }
        bodySection.append(heading, list);
    }

    const actionSection = document.createElement('div');
    const actionHeading = document.createElement('h4');
    actionHeading.textContent = 'Actions';
    const actionHost = document.createElement('div');
    const versionsHost = document.createElement('div');
    actionHost.appendChild(contentActionRow(draft, versionsHost));
    const note = document.createElement('p');
    note.className = 'attempt-note';
    note.textContent = draft.is_latest
        ? 'Editing stores a new spec; approval applies to one exact draft only.'
        : 'Old specs stay readable and are never approved for publishing.';
    const attemptHost = document.createElement('div');
    attemptHost.className = 'last-attempt';
    actionSection.append(actionHeading, actionHost, note, attemptHost, versionsHost);
    if (open) renderLastAttempt(draft, attemptHost);
    grid.append(bodySection, actionSection);
    cell.appendChild(grid);
    row.appendChild(cell);
    return row;
}

// Filters and page changes can overlap reads; only the newest answer renders,
// or the rows of both would stand together.
let contentsTicket = 0;

export async function loadContents() {
    const ticket = ++contentsTicket;
    const tbody = document.getElementById('contents-tbody');
    tbody.innerHTML = '';
    closeContentDetails();
    try {
        const params = contentsQuery();
        const suffix = params.toString() ? `?${params}` : '';
        const rows = await getJSON(`/api/contents${suffix}`);
        if (ticket !== contentsTicket) return;
        if (!rows.length) {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            cell.colSpan = 7;
            cell.className = 'empty-state';
            const message = document.createElement('p');
            message.textContent = 'No drafts match these filters.';
            const reset = helped(document.createElement('button'), 'any.reset');
            reset.type = 'button';
            reset.textContent = 'Show all drafts';
            reset.addEventListener('click', resetContentFilters);
            cell.append(message, reset);
            row.appendChild(cell);
            tbody.appendChild(row);
            return;
        }
        for (const draft of rows) {
            const row = document.createElement('tr');
            const topicCell = document.createElement('td');
            const topicButton = helped(document.createElement('button'), 'drafts.open');
            topicButton.type = 'button';
            topicButton.className = 'row-toggle';
            topicButton.dataset.contentToggle = draft.id;
            topicButton.setAttribute('aria-expanded', 'false');
            topicButton.setAttribute('aria-controls', `content-detail-${draft.id}`);
            topicButton.textContent = draft.idea_topic || draft.idea_id;
            topicButton.addEventListener('click', () => toggleContentDetail(draft, topicButton));
            const ideaId = document.createElement('span');
            ideaId.className = 'muted-id';
            ideaId.textContent = draft.idea_id;
            ideaId.title = draft.idea_id;
            topicCell.append(topicButton, ideaId);

            const platformCell = document.createElement('td');
            platformCell.textContent = PLATFORM_LABELS[draft.platform] || draft.platform;
            const specCell = document.createElement('td');
            const spec = document.createElement('div');
            spec.textContent = draft.spec_id;
            const source = document.createElement('span');
            source.className = 'muted-id';
            source.textContent = `${draft.provider}/${draft.model}`;
            source.title = source.textContent;
            specCell.append(spec, source);
            const statusCell = document.createElement('td');
            statusCell.appendChild(statusChip(draft.state));
            if (!draft.is_latest) {
                const stale = document.createElement('span');
                stale.className = 'muted-id';
                stale.textContent = 'superseded';
                statusCell.appendChild(stale);
            }
            const charsCell = document.createElement('td');
            charsCell.className = 'nowrap';
            const limit = draft.limit == null ? 'no limit' : draft.limit;
            charsCell.textContent = `${draft.chars}/${limit}`;
            const warningsCell = document.createElement('td');
            const warningCount = Array.isArray(draft.warnings) ? draft.warnings.length : 0;
            if (warningCount) {
                warningsCell.className = 'warning-cell';
                const count = document.createElement('span');
                count.textContent = `${warningCount} warning${warningCount === 1 ? '' : 's'}`;
                const warningText = draft.warnings
                    .map((warning) => `${warning.key || warning.token}: ${warning.reason || 'unresolved brand'}`)
                    .join('\n');
                const details = document.createElement('span');
                details.className = 'sr-only';
                details.textContent = `: ${warningText.replace(/\n/g, '; ')}`;
                warningsCell.title = warningText;
                warningsCell.append(count, details);
            } else {
                warningsCell.textContent = 'clean';
                warningsCell.title = 'No unresolved brand tokens';
            }
            const updatedCell = document.createElement('td');
            updatedCell.className = 'updated-cell';
            const updatedParts = formatWhenParts(draft.created_at);
            if (!updatedParts) {
                updatedCell.textContent = '—';
            } else {
                const dateLine = document.createElement('span');
                dateLine.className = 'updated-date';
                dateLine.textContent = updatedParts.date;
                const timeLine = document.createElement('span');
                timeLine.className = 'updated-time';
                timeLine.textContent = updatedParts.time;
                updatedCell.title = formatWhen(draft.created_at);
                updatedCell.append(dateLine, timeLine);
            }
            row.className = 'content-row';
            row.addEventListener('click', (event) => {
                if (event.target.closest('button, a, input, select, textarea, label, summary')) return;
                if (String(window.getSelection() || '').trim()) return;
                toggleContentDetail(draft, topicButton);
            });
            row.append(topicCell, platformCell, specCell, statusCell, charsCell, warningsCell, updatedCell);
            tbody.appendChild(row);
            tbody.appendChild(buildContentDetailRow(draft, false));
        }
    } catch (err) {
        if (ticket !== contentsTicket) return;
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = 7;
        cell.textContent = `Error: ${err.message}`;
        row.appendChild(cell);
        tbody.appendChild(row);
    }
}
