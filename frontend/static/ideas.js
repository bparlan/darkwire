// frontend/static/ideas.js
// Ideas view: create, platform picker, idea rows and their details.

import { platformIcon } from './icons.js';
import { openIdeaEditor, useBrandTokens } from './idea_edit.js';
import { confirmAction, noticeAction } from './ui.js';
import { updateHealth } from './status.js';
import { APPROVED_STATES, PLATFORM_LABELS, PLATFORM_ORDER, STATUS_LABELS, formatWhen, formatWhenParts, isEditing, statusChip } from './shared.js';
import { loadScheduler, schedulerRows } from './scheduler.js';
import { loadContents, openDraftDialog, setContentState } from './contents.js';

export async function createIdea() {
    const topicInput = document.getElementById('topic-input');
    const contentInput = document.getElementById('content-input');
    const createBtn = document.getElementById('create-btn');

    const topic = topicInput.value.trim();
    const content = contentInput.value.trim();
    const status = document.getElementById('create-status');
    status.textContent = '';
    if (!topic || !content) {
        status.textContent = 'Please enter topic and content.';
        (topic ? contentInput : topicInput).focus();
        return;
    }

    const platforms = selectedPlatforms('create-platforms');
    if (!platforms.length) {
        status.textContent = 'Choose at least one target platform.';
        document.querySelector('#create-platforms input')?.focus();
        return;
    }

    const payload = { topic, content, platforms };
    const sourceTopic = document.getElementById('source-topic-input').value;
    if (sourceTopic) payload.source_topic_id = Number(sourceTopic);
    const cooldownRaw = document.getElementById('cooldown-input').value.trim();
    const lifetimeRaw = document.getElementById('lifetime-input').value.trim();
    if (cooldownRaw !== '') payload.cooldown_hours = Number(cooldownRaw);
    if (lifetimeRaw !== '') payload.lifetime_days = Number(lifetimeRaw);
    payload.kind = document.getElementById('kind-input').value;
    const maxGapRaw = document.getElementById('max-gap-input').value.trim();
    if (payload.kind === 'recurring' && maxGapRaw !== '') {
        payload.max_gap_days = Number(maxGapRaw);
    }

    createBtn.disabled = true;
    status.textContent = `Creating "${topic}"…`;

    try {
        const response = await fetch('/api/ideas', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        document.getElementById('policy-idea-id').value = result.idea_id;
        createdIdeaToReveal = result.idea_id;
        document.getElementById('ideas-search').value = '';
        document.getElementById('ideas-status').value = '';
        document.getElementById('ideas-platform').value = '';
        document.getElementById('ideas-batch').value = '';
        updateHealth();
        await Promise.all([loadIdeas(), loadContents()]);
        closeIdeaDialog();
    } catch (err) {
        status.textContent = err.message;
    } finally {
        createBtn.disabled = false;
    }
}

export async function applyPolicy() {
    const ideaIdInput = document.getElementById('policy-idea-id');
    const cooldownInput = document.getElementById('policy-cooldown');
    const ideaId = ideaIdInput.value.trim();
    const outputPre = document.getElementById('policy-output-pre');
    const button = document.getElementById('policy-btn');
    const status = document.getElementById('policy-status');
    status.textContent = '';
    if (!ideaId) {
        status.textContent = 'Enter the idea id whose policy you want to change.';
        ideaIdInput.focus();
        return;
    }
    const cooldownRaw = cooldownInput.value.trim();
    if (cooldownRaw === '') {
        status.textContent = 'Enter the minimum hours between repeats.';
        cooldownInput.focus();
        return;
    }
    const payload = { cooldown_hours: Number(cooldownRaw) };
    const lifetimeRaw = document.getElementById('policy-lifetime').value.trim();
    if (lifetimeRaw !== '') payload.lifetime_days = Number(lifetimeRaw);

    button.disabled = true;
    outputPre.textContent = `Applying policy to ${ideaId}...`;

    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(ideaId)}/policy`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            }
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        outputPre.textContent = JSON.stringify(result, null, 2);
        loadIdeas();
    } catch (err) {
        outputPre.textContent = `Error: ${err.message}`;
    } finally {
        button.disabled = false;
    }
}

export function buildPlatformPicker(containerId) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.replaceChildren(...PLATFORM_ORDER.map((platform) => {
        const choice = document.createElement('label');
        choice.className = 'platform-choice';
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.name = containerId;
        input.value = platform;
        const name = PLATFORM_LABELS[platform] || platform;
        choice.append(input, platformIcon(platform), document.createTextNode(name));
        return choice;
    }));
    container.addEventListener('change', () => updatePlatformCount(containerId));
    updatePlatformCount(containerId);
}

export function selectedPlatforms(containerId) {
    return [...document.querySelectorAll(`#${containerId} input:checked`)]
        .map((input) => input.value);
}

export function updatePlatformCount(containerId) {
    const count = document.querySelector(`[data-picker-count="${containerId}"]`);
    if (!count) return;
    const selected = selectedPlatforms(containerId).length;
    count.textContent = selected ? `${selected} selected` : (count.dataset.emptyLabel || '0 selected');
}

export function setPlatformPicker(containerId, checked) {
    for (const input of document.querySelectorAll(`#${containerId} input[type="checkbox"]`)) {
        input.checked = checked;
    }
    updatePlatformCount(containerId);
}

// Coverage marks are pure target toggles: no draft generation, no approval.
// When the server sends per-platform states, use them instead of scanning drafts.
export function platformMark(idea, platform, targeted, platformState) {
    const drafts = Array.isArray(idea.contents) ? idea.contents : [];
    const draft = platformState
        ? (platformState.state ? { state: platformState.state } : null)
        : drafts.find((item) => item.platform === platform);
    const name = PLATFORM_LABELS[platform] || platform;
    const state = !draft ? 'no draft yet' : (STATUS_LABELS[draft.state] || draft.state);
    const wrap = document.createElement('button');
    wrap.type = 'button';
    wrap.className = 'platform-mark';
    wrap.classList.add(targeted ? 'targeted' : 'untargeted');
    if (draft) wrap.classList.add('has-draft');
    else if (targeted) wrap.classList.add('needs-draft');
    if (draft && APPROVED_STATES.has(draft.state)) {
        wrap.classList.add('draft-ready');
    }
    wrap.disabled = Boolean(idea.publishing);
    wrap.setAttribute('aria-pressed', String(targeted));
    wrap.setAttribute('aria-label', `${name}: ${targeted ? 'targeted' : 'not targeted'}, ${state}`);
    wrap.title = `${name}: ${targeted ? 'targeted' : 'not targeted'}, ${state}. `
        + (targeted ? 'Press to remove the target.' : 'Press to target this platform.');
    wrap.addEventListener('click', () => setPlatformTarget(idea, platform, wrap, targeted));
    wrap.appendChild(platformIcon(platform));
    return wrap;
}

export function platformPills(idea) {
    const wrap = document.createElement('div');
    wrap.className = 'platform-list';
    const states = Array.isArray(idea.platform_states) ? idea.platform_states : null;
    if (states) {
        for (const state of states) {
            wrap.appendChild(platformMark(idea, state.platform, state.targeted, state));
        }
        return wrap;
    }
    const platforms = Array.isArray(idea.platforms) ? idea.platforms : [];
    for (const platform of PLATFORM_ORDER) {
        wrap.appendChild(platformMark(idea, platform, platforms.includes(platform)));
    }
    return wrap;
}

export async function setPlatformTarget(idea, platform, button, targeted) {
    const name = PLATFORM_LABELS[platform] || platform;
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/platforms/${encodeURIComponent(platform)}`,
            {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ targeted: !targeted }),
            },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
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

export function metaEntry(list, label, value) {
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    if (value instanceof Node) {
        dd.appendChild(value);
    } else {
        dd.textContent = value;
    }
    list.append(dt, dd);
}

// The action follows the row's own facts (an idea-level pause is resumed on
// the idea, not here); the chip shows the one state (plan D1).
export function draftStateAction(draft) {
    if (draft.paused_at) return 'resume';
    if (!draft.approved_at) return 'approve';
    return 'pause';
}

export function draftStateLabel(action) {
    return action === 'approve' ? 'Approve' : action === 'pause' ? 'Pause' : 'Resume';
}

export function scheduledRow(contentId) {
    return schedulerRows.find((row) => row.content_id === contentId);
}

export async function refreshIdeaSurface() {
    await Promise.all([loadScheduler(), loadIdeas()]);
}

export const approvalNotes = new Map();

export function contentCard(idea, draft) {
    const schedule = scheduledRow(draft.id);
    const action = draftStateAction(draft);
    const card = document.createElement('article');
    card.className = `content-card${draft.state === 'paused' ? ' paused' : ''}`;

    const header = document.createElement('header');
    const title = document.createElement('h5');
    title.textContent = `${PLATFORM_LABELS[draft.platform] || draft.platform} · ${draft.spec_id}`;
    header.append(title, statusChip(draft.state));
    card.appendChild(header);

    const body = document.createElement('div');
    body.className = 'draft-body';
    body.textContent = draft.body || '(empty draft)';
    card.appendChild(body);

    const facts = document.createElement('dl');
    facts.className = 'facts';
    metaEntry(facts, 'Source', `${draft.provider}/${draft.model}`);
    const limit = draft.limit == null ? 'no limit' : draft.limit;
    metaEntry(facts, 'Length', `${draft.chars ?? 0}/${limit}`);
    const warnings = Array.isArray(draft.warnings) ? draft.warnings : [];
    metaEntry(
        facts,
        'Warnings',
        warnings.length
            ? `${warnings.length} · ${warnings.map((warning) => warning.key || warning.token).join(', ')}`
            : 'clean',
    );
    metaEntry(
        facts,
        'Next due',
        schedule
            ? (schedule.eligible ? 'eligible now' : formatWhen(schedule.next_due))
            : 'not approved, so not scheduled',
    );
    let last = 'never';
    const latest = (idea.latest_posts || {})[draft.platform] || {};
    const lastUrl = (schedule && schedule.last_published_url)
        || latest.last_published_url;
    if (lastUrl) {
        const link = document.createElement('a');
        link.href = lastUrl;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = 'open last post';
        last = link;
    }
    metaEntry(facts, 'Last published', last);
    metaEntry(
        facts,
        'Blocked because',
        schedule
            ? (schedule.blocked_reason || 'nothing; eligible now')
            : (draft.approved_at ? 'not in the approved schedule' : 'draft not approved'),
    );
    card.appendChild(facts);

    const actions = document.createElement('div');
    actions.className = 'row-actions';
    const editButton = document.createElement('button');
    editButton.type = 'button';
    editButton.textContent = 'Edit';
    editButton.setAttribute('aria-label', `Edit ${draft.platform} draft for ${idea.id}`);
    editButton.title = 'Append a new spec and revoke this draft’s approval.';
    editButton.addEventListener('click', () => openDraftDialog(draft, refreshIdeaSurface));
    actions.appendChild(editButton);
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = draftStateLabel(action);
    button.setAttribute(
        'aria-label',
        `${draftStateLabel(action)} ${draft.spec_id} for ${idea.id} on ${draft.platform}`,
    );
    button.addEventListener('click', () => setContentState(
        draft.id,
        action,
        button,
        refreshIdeaSurface,
    ));
    actions.appendChild(button);
    card.appendChild(actions);
    return card;
}

export function buildIdeaContentCards(idea) {
    const section = document.createElement('div');
    const heading = document.createElement('div');
    heading.className = 'section-heading';
    const title = document.createElement('h4');
    const contents = Array.isArray(idea.contents) ? idea.contents : [];
    title.textContent = `Drafts (${contents.length})`;
    heading.appendChild(title);

    const coverage = idea.coverage || {};
    const pendingApproval = Number(coverage.drafted || 0) > Number(coverage.approved || 0);
    if (contents.length && pendingApproval) {
        const approve = document.createElement('button');
        approve.type = 'button';
        approve.textContent = 'Approve latest drafts';
        approve.setAttribute(
            'aria-label',
            `Approve the latest draft on every platform for idea ${idea.id}`,
        );
        approve.addEventListener('click', () => approveLatestDrafts(idea, approve));
        heading.appendChild(approve);
    }
    section.appendChild(heading);

    const note = approvalNotes.get(idea.id);
    if (note) {
        const message = document.createElement('p');
        message.className = 'approval-note muted';
        message.textContent = note;
        section.appendChild(message);
    }

    if (!contents.length) {
        const empty = document.createElement('p');
        empty.className = 'muted';
        empty.textContent = 'No drafts yet. Use Generate drafts in this idea\'s row to create one per targeted platform.';
        section.appendChild(empty);
        return section;
    }

    const grid = document.createElement('div');
    grid.className = 'content-cards';
    for (const draft of contents) {
        grid.appendChild(contentCard(idea, draft));
    }
    section.appendChild(grid);
    return section;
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
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/approve-drafts`,
            { method: 'POST' },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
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
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/${action}`,
            { method: 'POST' },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await refreshIdeaSurface();
    } catch (err) {
        await noticeAction({ title: `${action} failed`, message: err.message });
        button.disabled = false;
    }
}

// Plan D2: a recurring idea must reach every platform it targets at least
// once per its longest gap; a one-shot idea promises nothing.
export function ideaKindText(idea) {
    if (idea.kind !== 'recurring') return 'one-shot';
    const gap = idea.max_gap_days_effective;
    const own = idea.max_gap_days == null ? '' : ' (its own gap)';
    return `recurring: at least every ${gap} d on each platform${own}`;
}

export async function setIdeaKind(idea, kind, button) {
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/kind`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ kind }),
            },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await refreshIdeaSurface();
    } catch (err) {
        await noticeAction({ title: 'Kind change failed', message: err.message });
        button.disabled = false;
    }
}

export async function generateDrafts(idea, button) {
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/preview`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({}),
            },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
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
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/${action}`,
            { method: 'POST' },
        );
        if (response.ok) {
            expandedIdeas.delete(idea.id);
            approvalNotes.delete(idea.id);
            await refreshIdeaSurface();
            return;
        }
        const result = await response.json().catch(() => ({}));
        throw new Error(result.detail || `HTTP ${response.status}`);
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: `${action} failed`, message: err.message });
    }
}

export function buildIdeaDetailRow(idea, expanded) {
    const detail = document.createElement('tr');
    detail.className = 'detail-row';
    detail.id = `idea-detail-${idea.id}`;
    detail.hidden = !expanded;
    const cell = document.createElement('td');
    cell.colSpan = 7;
    const grid = document.createElement('div');
    grid.className = 'detail-grid';

    const left = document.createElement('div');
    const bodyTitle = document.createElement('h4');
    bodyTitle.textContent = 'Base content';
    const body = document.createElement('div');
    body.className = 'draft-body';
    body.textContent = idea.base_content || '(no base content)';
    const meta = document.createElement('dl');
    meta.className = 'meta-list';
    metaEntry(meta, 'ID', idea.id);
    metaEntry(meta, 'Type', idea.type || 'idea');
    metaEntry(meta, 'Topic', idea.topic || '(untitled)');
    if (idea.batch_id) metaEntry(meta, 'Batch', idea.batch_id);
    const cadenceHours = idea.cooldown_hours == null ? 168 : Number(idea.cooldown_hours);
    const cadenceWindow =
        idea.lifetime_days == null ? 'evergreen' : `${idea.lifetime_days} d`;
    metaEntry(meta, 'Cadence', `every ${cadenceHours} h, ${cadenceWindow}`);
    metaEntry(meta, 'Kind', ideaKindText(idea));
    if (idea.link_url) {
        if (/^https?:\/\//i.test(idea.link_url)) {
            const link = document.createElement('a');
            link.href = idea.link_url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            link.textContent = idea.link_url;
            metaEntry(meta, 'Link', link);
        } else {
            metaEntry(meta, 'Link', idea.link_url);
        }
    }
    const hashtags = Array.isArray(idea.hashtags) ? idea.hashtags : [];
    if (hashtags.length) metaEntry(meta, 'Hashtags', hashtags.join(' '));
    let mentionText = '';
    if (Array.isArray(idea.mentions)) {
        mentionText = idea.mentions.join(', ');
    } else if (idea.mentions && typeof idea.mentions === 'object') {
        mentionText = Object.entries(idea.mentions)
            .map(([platform, handle]) => `${platform}: ${handle}`)
            .join(', ');
    }
    if (mentionText) metaEntry(meta, 'Mentions', mentionText);
    metaEntry(meta, 'Created', formatWhen(idea.created_at));
    left.append(bodyTitle, body);
    // Handles typed by hand go out verbatim on every platform; a token posts
    // each platform's own handle (or the brand hashtag where it has none).
    const typed = Array.isArray(idea.typed_brands) ? idea.typed_brands : [];
    if (typed.length) {
        const note = document.createElement('div');
        note.className = 'typed-brands';
        note.setAttribute('role', 'group');
        note.setAttribute('aria-label', `Typed handles in ${idea.topic || idea.id}`);
        const text = document.createElement('span');
        text.textContent = `Typed by hand: ${typed.map((hit) => hit.mention).join(', ')}. `
            + 'A brand token posts each platform\'s own handle.';
        const convert = document.createElement('button');
        convert.type = 'button';
        convert.textContent = 'Use brand tokens';
        convert.setAttribute('aria-label', `Use brand tokens in ${idea.topic || idea.id}`);
        convert.addEventListener('click', async () => {
            convert.disabled = true;
            try {
                await useBrandTokens(idea.id);
                closeIdeaDetails();
                expandedIdeas.add(idea.id);
                await refreshIdeaSurface();
            } catch (err) {
                convert.disabled = false;
                await noticeAction({ title: 'Could not use brand tokens', message: err.message });
            }
        });
        note.append(text, convert);
        left.append(note);
    }
    left.append(meta);

    const right = document.createElement('div');
    const controlsTitle = document.createElement('h4');
    controlsTitle.textContent = 'Idea controls';
    const controlsNote = document.createElement('p');
    controlsNote.className = 'muted';
    controlsNote.textContent = idea.paused_at
        ? 'This idea is paused. Every approved draft stays approved but cannot post.'
        : 'Pausing stops every approved draft on this idea at once.';
    const pauseButton = document.createElement('button');
    pauseButton.type = 'button';
    pauseButton.textContent = idea.paused_at ? 'Resume idea' : 'Pause idea';
    pauseButton.setAttribute(
        'aria-label',
        `${idea.paused_at ? 'Resume' : 'Pause'} idea ${idea.id} on every platform`,
    );
    pauseButton.addEventListener('click', () => toggleIdeaPause(idea, pauseButton));

    const targeted = Array.isArray(idea.platforms) ? idea.platforms : [];
    const generateButton = document.createElement('button');
    generateButton.type = 'button';
    generateButton.textContent = 'Generate drafts';
    generateButton.disabled = Boolean(idea.publishing) || !targeted.length;
    generateButton.setAttribute('aria-label', `Generate drafts for idea ${idea.topic || idea.id}`);
    generateButton.addEventListener('click', () => generateDrafts(idea, generateButton));

    const archiveButton = document.createElement('button');
    archiveButton.type = 'button';
    archiveButton.textContent = idea.archived_at ? 'Unarchive idea' : 'Archive idea';
    archiveButton.setAttribute(
        'aria-label',
        `${archiveButton.textContent} ${idea.topic || idea.id}`,
    );
    archiveButton.addEventListener('click', () => archiveIdea(idea, archiveButton));

    const kindButton = document.createElement('button');
    kindButton.type = 'button';
    const toRecurring = idea.kind !== 'recurring';
    kindButton.textContent = toRecurring ? 'Make recurring' : 'Make one-shot';
    kindButton.setAttribute(
        'aria-label',
        `${kindButton.textContent} idea ${idea.topic || idea.id}`,
    );
    kindButton.addEventListener('click', () => setIdeaKind(
        idea, toRecurring ? 'recurring' : 'one_shot', kindButton,
    ));

    const editButton = document.createElement('button');
    editButton.type = 'button';
    editButton.textContent = 'Edit idea';
    editButton.setAttribute('aria-label', `Edit idea ${idea.topic || idea.id}`);
    editButton.addEventListener('click', () => openIdeaEditor(idea, async (ideaId) => {
        closeIdeaDetails();
        expandedIdeas.add(ideaId);
        await refreshIdeaSurface();
    }));

    const detailActions = document.createElement('div');
    detailActions.className = 'row-actions';
    detailActions.append(editButton, pauseButton, kindButton, generateButton, archiveButton);
    right.append(controlsTitle, controlsNote, detailActions);

    grid.append(left, right);
    cell.append(grid, buildIdeaContentCards(idea));
    detail.appendChild(cell);
    return detail;
}

export function ideaQuery() {
    const params = new URLSearchParams();
    params.set('limit', '500');
    const q = document.getElementById('ideas-search').value.trim();
    const status = document.getElementById('ideas-status').value;
    const platform = document.getElementById('ideas-platform').value;
    const batch = document.getElementById('ideas-batch').value.trim();
    if (q) params.set('q', q);
    // "Archived" is not an idea status: it lists the archived ideas instead.
    if (status === 'archived') params.set('archived', 'true');
    else if (status) params.set('status', status);
    if (platform) params.set('platform', platform);
    if (batch) params.set('batch_id', batch);
    return params;
}

export const expandedIdeas = new Set();
export let createdIdeaToReveal = null;

export let ideasPoll = null;

// The idea a successful create asked to open once its dialog closes; read once.
export function takeCreatedIdeaToReveal() {
    const ideaId = createdIdeaToReveal;
    if (!ideaId) return ideaId;
    createdIdeaToReveal = null;
    return ideaId;
}

export function scheduleIdeasPoll(ideas) {
    clearTimeout(ideasPoll);
    if (document.hidden || isEditing()) return;
    if (ideas.some((idea) => idea.status === 'publishing')) {
        ideasPoll = setTimeout(loadIdeas, 2000);
    }
}

export async function updateIdeasSummary() {
    const targets = [
        document.getElementById('ideas-summary'),
        document.getElementById('contents-summary'),
    ].filter(Boolean);
    if (!targets.length) return;
    try {
        const response = await fetch('/api/ideas/summary');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const counts = await response.json();
        const text = `${counts.needs_review} need review · ${counts.drafts} drafts · ${counts.approved} approved`;
        for (const target of targets) target.textContent = text;
    } catch (err) {
        for (const target of targets) target.textContent = 'Counts unavailable';
    }
}

export function closeIdeaDetails() {
    expandedIdeas.clear();
    for (const detail of document.querySelectorAll('.detail-row')) detail.hidden = true;
    for (const button of document.querySelectorAll('[data-idea-toggle][data-idea-role="disclosure"]')) {
        button.setAttribute('aria-expanded', 'false');
        button.textContent = '▸';
    }
}

export function toggleIdeaDetail(idea, button) {
    const detail = document.getElementById(`idea-detail-${idea.id}`);
    if (!detail) return;
    const open = detail.hidden;
    closeIdeaDetails();
    if (!open) return;
    expandedIdeas.add(idea.id);
    detail.hidden = false;
    for (const control of document.querySelectorAll(`[data-idea-toggle="${idea.id}"][data-idea-role="disclosure"]`)) {
        control.setAttribute('aria-expanded', 'true');
        control.textContent = '▾';
    }
    button.focus();
}

export function resetIdeaFilters() {
    document.getElementById('ideas-search').value = '';
    document.getElementById('ideas-status').value = '';
    document.getElementById('ideas-platform').value = '';
    document.getElementById('ideas-batch').value = '';
    loadIdeas();
}

export function ideaDisclosureCell(idea) {
    const cell = document.createElement('td');
    cell.className = 'disclosure-cell';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'disclosure-button';
    button.dataset.ideaToggle = idea.id;
    button.dataset.ideaRole = 'disclosure';
    button.setAttribute('aria-expanded', String(expandedIdeas.has(idea.id)));
    button.setAttribute('aria-controls', `idea-detail-${idea.id}`);
    button.setAttribute('aria-label', `Toggle details for ${idea.topic || idea.id}`);
    button.textContent = expandedIdeas.has(idea.id) ? '▾' : '▸';
    button.addEventListener('click', () => toggleIdeaDetail(idea, button));
    cell.appendChild(button);
    return cell;
}

export function ideaCoverageCell(idea) {
    const cell = document.createElement('td');
    cell.className = 'coverage-cell';
    cell.appendChild(platformPills(idea));
    return cell;
}

export function ideaDraftsCell(idea) {
    const cell = document.createElement('td');
    cell.className = 'num-cell';
    const coverage = idea.coverage || {};
    const approved = Number(coverage.approved || 0);
    const targets = Number(coverage.targets || 0);
    const drafted = Number(coverage.drafted || 0);
    const warnings = Number(coverage.warnings || 0);
    const value = document.createElement('span');
    value.textContent = `${drafted}/${targets}`;
    if (!drafted) value.className = 'muted';
    cell.appendChild(value);
    if (warnings) {
        const badge = document.createElement('span');
        badge.className = 'draft-warning';
        badge.textContent = `⚠ ${warnings}`;
        badge.title = `${warnings} warning(s) on the latest targeted drafts.`;
        badge.setAttribute('aria-label', `${warnings} warnings on the latest targeted drafts`);
        cell.append(' ', badge);
    }
    cell.title = `${drafted} of ${targets} targeted platform(s) have a draft; `
        + `${approved} approved; ${warnings} warning(s).`;
    return cell;
}

export function ideaActionsCell(idea) {
    const cell = document.createElement('td');
    const actions = document.createElement('div');
    actions.className = 'row-actions idea-row-actions';
    const coverage = idea.coverage || {};
    const targets = Number(coverage.targets || 0);
    const drafted = Number(coverage.drafted || 0);
    const approved = Number(coverage.approved || 0);
    const topic = idea.topic || idea.id;

    if (drafted > approved) {
        const approve = document.createElement('button');
        approve.type = 'button';
        approve.className = 'primary';
        approve.dataset.ideaRole = 'approve-drafts';
        approve.textContent = 'Approve latest drafts';
        approve.disabled = Boolean(idea.publishing);
        approve.setAttribute('aria-label', `Approve latest drafts for idea ${topic}`);
        approve.addEventListener('click', () => approveLatestDrafts(idea, approve));
        actions.appendChild(approve);
    } else if (drafted) {
        const done = document.createElement('span');
        done.className = 'muted';
        done.textContent = 'Approved';
        done.title = `All ${drafted} targeted draft(s) are approved.`;
        actions.appendChild(done);
    } else {
        const generate = document.createElement('button');
        generate.type = 'button';
        generate.className = 'primary';
        generate.dataset.ideaRole = 'generate';
        generate.textContent = 'Generate drafts';
        generate.disabled = Boolean(idea.publishing) || !targets;
        generate.setAttribute('aria-label', `Generate drafts for idea ${topic}`);
        generate.addEventListener('click', () => generateDrafts(idea, generate));
        actions.appendChild(generate);
    }
    cell.appendChild(actions);
    return cell;
}

export function ideaFocusKey() {
    const tbody = document.getElementById('ideas-tbody');
    const active = document.activeElement;
    if (!tbody || !active || !tbody.contains(active)) return null;
    return active.getAttribute('aria-label');
}

export function restoreIdeaFocus(key) {
    if (!key) return;
    const tbody = document.getElementById('ideas-tbody');
    const match = Array.from(tbody.querySelectorAll('[aria-label]'))
        .find((node) => node.getAttribute('aria-label') === key);
    if (match) {
        match.focus();
        return;
    }
    const expanded = expandedIdeas.values().next().value;
    if (expanded) {
        tbody.querySelector(`[data-idea-toggle="${CSS.escape(expanded)}"]`)?.focus();
    }
}

// Several actions refresh the list at once; only the newest answer renders,
// so an older response can never paint over a newer one.
export let ideasTicket = 0;

export async function loadIdeas() {
    const ticket = ++ideasTicket;
    const tbody = document.getElementById('ideas-tbody');
    const focusKey = ideaFocusKey();
    const fragment = document.createDocumentFragment();
    updateIdeasSummary();
    try {
        const params = ideaQuery();
        const suffix = params.toString() ? `?${params}` : '';
        const response = await fetch(`/api/ideas${suffix}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const ideas = await response.json();
        if (ticket !== ideasTicket) return;
        // Ideas that share a topic (imported twins) get a line of their text.
        const topicCount = new Map();
        for (const idea of ideas) topicCount.set(idea.topic, (topicCount.get(idea.topic) || 0) + 1);
        if (!ideas.length) {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            cell.colSpan = 7;
            cell.className = 'empty-state';
            const filtered = ['q', 'status', 'platform', 'batch_id'].some((key) => params.has(key));
            if (filtered) {
                const message = document.createElement('p');
                message.textContent = params.get('status') === 'needs_review'
                    ? 'Nothing needs review. The queue is clear.'
                    : 'No ideas match these filters.';
                const reset = document.createElement('button');
                reset.type = 'button';
                reset.textContent = 'Show all ideas';
                reset.addEventListener('click', resetIdeaFilters);
                cell.append(message, reset);
            } else {
                const message = document.createElement('p');
                message.textContent = 'No ideas yet.';
                const add = document.createElement('button');
                add.type = 'button';
                add.textContent = 'Add the first idea';
                add.addEventListener('click', () => openIdeaDialog());
                cell.append(message, add);
            }
            row.appendChild(cell);
            fragment.appendChild(row);
            tbody.replaceChildren(fragment);
            restoreIdeaFocus(focusKey);
            return;
        }
        for (const idea of ideas) {
            const row = document.createElement('tr');
            row.className = 'idea-row';
            const ideaCell = document.createElement('td');
            const topic = document.createElement('div');
            topic.className = 'idea-topic';
            topic.textContent = idea.topic || '(untitled)';
            topic.title = idea.topic || '(untitled)';
            const shortId = document.createElement('span');
            shortId.className = 'muted-id';
            shortId.textContent = idea.id;
            shortId.title = idea.id;
            ideaCell.append(topic, shortId);
            if (topicCount.get(idea.topic) > 1) {
                const excerpt = document.createElement('div');
                excerpt.className = 'idea-excerpt';
                const text = (idea.base_content || '').replace(/\s+/g, ' ').trim();
                excerpt.textContent = text.length > 70 ? `${text.slice(0, 70)}…` : text;
                excerpt.title = `${topicCount.get(idea.topic)} ideas share this topic; this one starts: ${text.slice(0, 200)}`;
                ideaCell.append(excerpt);
            }

            const statusCell = document.createElement('td');
            statusCell.appendChild(statusChip(idea.status));

            const updatedCell = document.createElement('td');
            updatedCell.className = 'updated-cell';
            const updatedValue = idea.latest_draft_at || idea.created_at;
            const updatedParts = formatWhenParts(updatedValue);
            if (!updatedParts) {
                updatedCell.textContent = '—';
            } else {
                const dateLine = document.createElement('span');
                dateLine.className = 'updated-date';
                dateLine.textContent = updatedParts.date;
                const timeLine = document.createElement('span');
                timeLine.className = 'updated-time';
                timeLine.textContent = updatedParts.time;
                updatedCell.title = formatWhen(updatedValue);
                updatedCell.append(dateLine, timeLine);
            }
            row.append(
                ideaDisclosureCell(idea),
                ideaCell,
                ideaCoverageCell(idea),
                ideaDraftsCell(idea),
                statusCell,
                updatedCell,
                ideaActionsCell(idea),
            );
            fragment.appendChild(row);
            fragment.appendChild(buildIdeaDetailRow(idea, expandedIdeas.has(idea.id)));
        }
        tbody.replaceChildren(fragment);
        restoreIdeaFocus(focusKey);
        scheduleIdeasPoll(ideas);
    } catch (err) {
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = 7;
        cell.textContent = `Error: ${err.message}`;
        row.appendChild(cell);
        fragment.appendChild(row);
        tbody.replaceChildren(fragment);
    }
}
// The longest gap only means something for a recurring idea.
export function syncKindInputs() {
    const gap = document.getElementById('max-gap-input');
    if (!gap) return;
    gap.disabled = document.getElementById('kind-input').value !== 'recurring';
}

export function openIdeaDialog() {
    const dialog = document.getElementById('idea-dialog');
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    const topic = document.getElementById('topic-input');
    if (!topic.value) topic.focus();
}

export function closeIdeaDialog() {
    document.getElementById('idea-dialog')?.close();
}

// Phase 7 lineage: an idea started from a hot topic remembers it.
export function setSourceTopic(topic) {
    document.getElementById('source-topic-input').value = topic ? String(topic.id) : '';
    document.getElementById('idea-from-topic-title').textContent = topic ? topic.title : '';
    document.getElementById('idea-from-topic').hidden = !topic;
}

export function topicDraft(topic) {
    const lead = topic.items?.[0];
    const lines = ['Your take: ', ''];
    if (topic.context) lines.push(topic.context);
    if (lead?.url) lines.push(`Source: ${lead.url}`);
    return lines.join('\n').trim();
}
