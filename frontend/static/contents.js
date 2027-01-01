// frontend/static/contents.js
// All drafts: one row per idea, its texts inside; edits, approval, publish now and
// real links.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { refreshRail } from './rail.js';
import { confirmAction, noticeAction, promptAction } from './ui.js';
import { showUndo } from './undo.js';
import { loadConnections } from './platforms.js';
import { platformIcon } from './icons.js';
import { PLATFORM_LABELS, PLATFORM_ORDER, PUBLISHABLE_STATES, STATUS_LABELS, draftStateAction, formatWhen, formatWhenParts, statusChip } from './shared.js';
import { runComposerCheck } from './composer_check.js';

// The most texts the server gives in one answer.
const TEXTS_LIMIT = 500;

export function contentsQuery() {
    const params = new URLSearchParams();
    params.set('limit', String(TEXTS_LIMIT));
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

// The idea whose texts are shown, and the one text in front. They stay through a
// reload, so that the next platform is one press away after an approval.
let openIdeaId = null;
let shown = null;

export function resetContentFilters() {
    document.getElementById('contents-search').value = '';
    document.getElementById('contents-platform').value = '';
    document.getElementById('contents-status').value = '';
    document.getElementById('contents-latest-only').checked = false;
    loadContents();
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

const COLUMNS = 5;
// What to look at first, when an idea is opened.
const ATTENTION = ['needs_review', 'failed', 'draft'];
const TONES = {
    draft: 'warn', needs_review: 'warn', failed: 'error',
    approved: 'ok', eligible: 'ok', published: 'ok',
};

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

const nameOf = (draft) => PLATFORM_LABELS[draft.platform] || draft.platform;
const stateOf = (draft) => STATUS_LABELS[draft.state] || draft.state;
const warningsOf = (draft) => (Array.isArray(draft.warnings) ? draft.warnings : []);
const warningText = (warning) => `${warning.key || warning.token || 'brand handle'}: ${warning.reason || 'unresolved brand'}`;
const counted = (number, word) => `${number} ${word}${number === 1 ? '' : 's'}`;

// The texts by idea, in the order of the answer; platforms in the usual order.
function byIdea(drafts) {
    const groups = new Map();
    for (const draft of drafts) {
        if (!groups.has(draft.idea_id)) {
            groups.set(draft.idea_id, { id: draft.idea_id, topic: draft.idea_topic || draft.idea_id, drafts: [] });
        }
        groups.get(draft.idea_id).drafts.push(draft);
    }
    const place = (draft) => PLATFORM_ORDER.indexOf(draft.platform);
    for (const group of groups.values()) group.drafts.sort((a, b) => place(a) - place(b));
    return [...groups.values()];
}

// The text that was in front, the newer version of it, or the first that waits.
function textInFront(group) {
    const { drafts } = group;
    return drafts.find((draft) => draft.id === shown?.id)
        || drafts.find((draft) => draft.platform === shown?.platform && draft.text_id === shown?.text_id && draft.is_latest)
        || ATTENTION.map((state) => drafts.find((draft) => draft.state === state)).find(Boolean)
        || drafts[0];
}

function textPanel(draft) {
    const grid = el('div', 'detail-grid');
    const bodySection = el('div', 'content-detail-body');
    const limit = draft.limit == null ? 'no limit' : draft.limit;
    const head = el('p', 'draft-head');
    head.append(
        el('strong', '', nameOf(draft)),
        statusChip(draft.state),
        el('span', 'muted', `${draft.chars}/${limit} chars · ${draft.spec_id} · ${formatWhen(draft.created_at)}`),
    );
    head.lastChild.title = `Written by ${draft.provider}/${draft.model}`;
    if (!draft.is_latest) head.append(el('span', 'muted', 'superseded'));
    bodySection.append(head, el('pre', 'detail-body', draft.body));
    const warnings = warningsOf(draft);
    if (warnings.length) {
        const list = el('ul', 'warning-list');
        list.append(...warnings.map((warning) => el('li', '', warningText(warning))));
        bodySection.append(el('h5', '', counted(warnings.length, 'warning')), list);
    }

    const actionSection = el('div');
    const versionsHost = el('div');
    const attemptHost = el('div', 'last-attempt');
    actionSection.append(
        contentActionRow(draft, versionsHost),
        el('p', 'attempt-note', draft.is_latest
            ? 'An edit makes a new version, which needs your approval again.'
            : 'An earlier version stays readable and is never posted.'),
        attemptHost,
        versionsHost,
    );
    grid.append(bodySection, actionSection);
    // Asked when the text is shown: one question, not one for every text.
    renderLastAttempt(draft, attemptHost);
    return grid;
}

// Inside an open idea: a button per text, and the text in front.
function renderTexts(group, cell) {
    const front = textInFront(group);
    shown = { id: front.id, platform: front.platform, text_id: front.text_id };
    const tabs = el('div', 'draft-tabs');
    tabs.setAttribute('role', 'group');
    tabs.setAttribute('aria-label', `Texts of ${group.topic}`);
    const onPlatform = (draft) => group.drafts.filter((other) => other.platform === draft.platform).length;
    for (const draft of group.drafts) {
        const tab = helped(el('button', 'draft-tab'), 'drafts.text');
        tab.type = 'button';
        tab.dataset.tone = TONES[draft.state] || 'muted';
        tab.setAttribute('aria-pressed', String(draft === front));
        // Two texts on one platform are told apart by their version.
        const name = onPlatform(draft) > 1 ? `${nameOf(draft)} ${draft.spec_id}` : nameOf(draft);
        tab.append(platformIcon(draft.platform), el('span', '', name), el('span', 'draft-tab-state', stateOf(draft)));
        tab.addEventListener('click', () => {
            shown = draft;
            renderTexts(group, cell);
            cell.querySelector('.draft-tab[aria-pressed="true"]').focus();
        });
        tabs.append(tab);
    }
    cell.replaceChildren(tabs, textPanel(front));
}

function ideaRows(group) {
    const row = el('tr', 'content-row');
    const detail = el('tr', 'detail-row content-detail-row');
    detail.id = `content-detail-${group.id}`;
    const cell = el('td');
    cell.colSpan = COLUMNS;
    detail.append(cell);

    const toggle = helped(el('button', 'row-toggle', group.topic), 'drafts.open');
    toggle.type = 'button';
    toggle.dataset.contentToggle = group.id;
    toggle.setAttribute('aria-controls', detail.id);
    const topicCell = el('td');
    topicCell.append(toggle);

    const show = (open) => {
        detail.hidden = !open;
        toggle.setAttribute('aria-expanded', String(open));
        if (open) renderTexts(group, cell);
        else cell.replaceChildren();
    };
    group.close = () => show(false);
    const press = (draft) => {
        const open = openIdeaId !== group.id || Boolean(draft);
        for (const other of ideas) if (other.id === openIdeaId && other !== group) other.close();
        openIdeaId = open ? group.id : null;
        shown = draft || null;
        show(open);
    };
    toggle.addEventListener('click', () => press());

    const marks = el('td');
    const markList = el('div', 'draft-marks');
    const live = group.drafts.filter((draft) => draft.is_latest);
    for (const draft of live.length ? live : group.drafts) {
        const mark = el('span', 'draft-mark');
        mark.dataset.tone = TONES[draft.state] || 'muted';
        mark.dataset.draft = draft.id;
        mark.title = `${nameOf(draft)}: ${stateOf(draft)}`;
        mark.append(platformIcon(draft.platform), el('span', 'sr-only', `${mark.title}. `));
        markList.append(mark);
    }
    marks.append(markList);

    const states = el('td', 'draft-states');
    const numbers = new Map();
    for (const draft of group.drafts) numbers.set(draft.state, (numbers.get(draft.state) || 0) + 1);
    for (const [state, number] of numbers) {
        states.append(statusChip(state, `${number} ${STATUS_LABELS[state] || state}`), ' ');
    }

    const warnings = group.drafts.flatMap((draft) => warningsOf(draft).map((warning) => `${nameOf(draft)}: ${warningText(warning)}`));
    const warningsCell = el('td', warnings.length ? 'warning-cell' : '', warnings.length ? counted(warnings.length, 'warning') : '—');
    warningsCell.title = warnings.join('\n') || 'No warning';
    if (warnings.length) warningsCell.append(el('span', 'sr-only', `: ${warnings.join('; ')}`));

    const newest = group.drafts.map((draft) => draft.created_at).sort().at(-1);
    const parts = formatWhenParts(newest);
    const updated = el('td', 'updated-cell', parts ? undefined : '—');
    if (parts) {
        updated.title = formatWhen(newest);
        updated.append(el('span', 'updated-date', parts.date), el('span', 'updated-time', parts.time));
    }

    row.append(topicCell, marks, states, warningsCell, updated);
    row.addEventListener('click', (event) => {
        if (event.target.closest('button, a')) return;
        if (String(window.getSelection() || '').trim()) return;
        const mark = event.target.closest('.draft-mark');
        press(mark ? group.drafts.find((draft) => draft.id === mark.dataset.draft) : null);
    });
    show(group.id === openIdeaId);
    return [row, detail];
}

function messageRow(...nodes) {
    const row = el('tr');
    const cell = el('td', 'empty-state');
    cell.colSpan = COLUMNS;
    cell.append(...nodes);
    row.append(cell);
    return row;
}

// Filters and page changes can overlap reads; only the newest answer renders,
// or the rows of both would stand together.
let contentsTicket = 0;
let ideas = [];

export async function loadContents() {
    const ticket = ++contentsTicket;
    const tbody = document.getElementById('contents-tbody');
    const note = document.getElementById('contents-note');
    try {
        const drafts = await getJSON(`/api/contents?${contentsQuery()}`);
        if (ticket !== contentsTicket) return;
        const hadFocus = tbody.contains(document.activeElement);
        note.hidden = drafts.length < TEXTS_LIMIT;
        ideas = byIdea(drafts);
        if (!ideas.some((group) => group.id === openIdeaId)) openIdeaId = null;
        if (!ideas.length) {
            const reset = helped(el('button', '', 'Show all drafts'), 'any.reset');
            reset.type = 'button';
            reset.addEventListener('click', resetContentFilters);
            tbody.replaceChildren(messageRow(el('p', '', 'No drafts match these filters.'), reset));
            return;
        }
        tbody.replaceChildren(...ideas.flatMap(ideaRows));
        if (hadFocus) tbody.querySelector('.draft-tab[aria-pressed="true"]')?.focus({ preventScroll: true });
    } catch (err) {
        if (ticket !== contentsTicket) return;
        tbody.replaceChildren(messageRow(el('p', '', `Error: ${err.message}`)));
    }
}
