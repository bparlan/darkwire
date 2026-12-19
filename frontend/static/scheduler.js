// frontend/static/scheduler.js
// Scheduler view: queue rows, gates, mode and halt controls.

import { platformIcon } from './icons.js';
import { refreshRail } from './rail.js';
import { confirmAction, noticeAction } from './ui.js';
import { updateScheduleStatus } from './status.js';
import { refreshIdeaSurface } from './ideas.js';
import { PLATFORM_LABELS, formatWhen, formatWhenParts, statusChip } from './shared.js';
import { setContentState } from './contents.js';

export let schedulerRows = [];
export let schedulerShowPaused = false;

export function setSchedulerShowPaused(value) {
    schedulerShowPaused = value;
}

export function renderHalt(data) {
    const banner = document.getElementById('halt-banner');
    const reason = document.getElementById('halt-reason');
    banner.hidden = !data.halted;
    reason.textContent = data.halted
        ? String(data.halted)
        : 'an interrupted publish attempt needs review';

    // Per-platform halts (P2.2): one line and one Clear button each.
    const halts = Object.entries(data.platform_halts || {});
    document.getElementById('platform-halts').hidden = halts.length === 0;
    const list = document.getElementById('platform-halt-list');
    // Rebuild only on change: the 20 s poll must not swap a button mid-click.
    const signature = JSON.stringify(halts);
    if (list.dataset.signature !== signature) {
        list.dataset.signature = signature;
        list.replaceChildren(
            ...halts.map(([platform, why]) => {
                const item = document.createElement('li');
                const text = document.createElement('span');
                text.textContent = `${platform}: ${why}`;
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = 'Clear';
                button.setAttribute('aria-label', `Clear ${platform} halt`);
                button.addEventListener('click', () => clearSchedulerHalt(button, platform));
                item.append(text, ' ', button);
                return item;
            }),
        );
    }
    const summary = [];
    if (data.halted) summary.push(`everything: ${data.halted}`);
    for (const [platform] of halts) summary.push(platform);
    document.getElementById('sched-halted').textContent = summary.length ? summary.join(', ') : 'no';
}

export function renderSchedulerControls(data) {
    const mode = data.mode || 'off';
    for (const button of document.querySelectorAll('[data-scheduler-mode]')) {
        const active = button.dataset.schedulerMode === mode;
        button.setAttribute('aria-pressed', String(active));
        button.classList.toggle('active', active);
    }
    const haltButton = document.getElementById('sched-halt-btn');
    if (haltButton) haltButton.disabled = Boolean(data.halted);
    const clearButton = document.getElementById('sched-clear-halt-btn');
    if (clearButton) clearButton.disabled = !data.halted;

    const note = document.getElementById('sched-control-note');
    if (!note) return;
    const source = {
        operator: `saved setting (without it: ${data.configured_mode})`,
        env: 'SCHEDULER_MODE in .env',
        default: 'the default',
    }[data.mode_source] || data.mode_source;
    const publishNote = data.publish_enabled === false
        ? ' Publishing is disabled in Settings; every live publish is blocked.'
        : '';
    const platformNote = mode === 'live' && Array.isArray(data.publishable_platforms)
        ? ` Live publishing is enabled for: ${data.publishable_platforms.join(', ') || 'no platforms'}.`
        : '';
    note.textContent = `Mode source: ${source}. Changes apply to a running loop on its next tick.${publishNote}${platformNote}`;
}

export function scheduleActionCell(row) {
    const cell = document.createElement('td');
    const actions = document.createElement('div');
    actions.className = 'row-actions';
    if (row.last_published_url) {
        const link = document.createElement('a');
        link.href = row.last_published_url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = 'Last post';
        link.className = 'action-link';
        actions.appendChild(link);
    }
    if (row.idea_paused) {
        const note = document.createElement('span');
        note.className = 'muted';
        note.textContent = 'resume the idea';
        actions.appendChild(note);
    } else {
        const action = row.content_paused ? 'resume' : 'pause';
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = action === 'pause' ? 'Pause' : 'Resume';
        button.setAttribute(
            'aria-label',
            `${button.textContent} ${row.spec_id} for ${row.idea_id} on ${row.platform}`,
        );
        button.addEventListener('click', () => setContentState(
            row.content_id,
            action,
            button,
            refreshIdeaSurface,
        ));
        actions.appendChild(button);
    }
    cell.appendChild(actions);
    return cell;
}

export const SCHEDULER_TIMING_REASONS = [
    'platform minimum gap',
    'global minimum gap',
    'daily cap reached',
    'repeat not due',
    'link used within the window',
];

export function schedulerGateState(entry) {
    if (entry.state) {
        if (entry.state === 'ready') return { status: 'eligible', label: 'ready' };
        return { status: entry.state, label: entry.state };
    }
    if (entry.eligible) return { status: 'eligible', label: 'eligible' };
    const reasons = schedulerReasons(entry);
    const timingOnly = reasons.length > 0 && reasons.every((reason) =>
        SCHEDULER_TIMING_REASONS.some((prefix) => reason.includes(prefix)),
    );
    return timingOnly
        ? { status: 'waiting', label: 'waiting' }
        : { status: 'blocked', label: 'blocked' };
}

export function schedulerGateCell(entry) {
    const cell = document.createElement('td');
    const gate = schedulerGateState(entry);
    cell.appendChild(statusChip(gate.status, gate.label));
    // P5.2: the order eligible rows go in, and why one jumps the queue.
    if (entry.rank) {
        const rank = statusChip('eligible', entry.rank === 1 ? 'next' : `#${entry.rank}`);
        rank.title = `turn order ${entry.rank}; seed ${entry.turn_seed}`;
        cell.appendChild(rank);
    }
    if (entry.overdue_days != null) {
        const owed = entry.overdue_days === 'never shown'
            ? 'owes first post'
            : `overdue ${Math.ceil(entry.overdue_days)} d`;
        cell.appendChild(statusChip('needs_review', owed));
    }
    // The gate says whether it may post now; the content state says what it
    // has been through (plan D1). Shown when it adds something.
    if (['published', 'used', 'needs_review', 'failed'].includes(entry.content_state)) {
        cell.appendChild(statusChip(entry.content_state));
    }
    if (entry.retired) cell.appendChild(statusChip('retired'));
    if (entry.content_paused) cell.appendChild(statusChip('paused'));
    if (entry.idea_paused) cell.appendChild(statusChip('idea_paused', 'idea paused'));
    if (entry.platform_paused) cell.appendChild(statusChip('platform_paused', 'platform paused'));
    const reasons = Array.isArray(entry.blocks) && entry.blocks.length
        ? entry.blocks
        : entry.blocked_reason
            ? [entry.blocked_reason]
            : [];
    if (reasons.length) {
        const reason = document.createElement('span');
        reason.className = 'gate-reason';
        const extra = reasons.length - 1;
        reason.textContent = `${reasons[0]}${extra > 0 ? ` +${extra}` : ''}`;
        if (extra > 0) {
            const fullReasons = document.createElement('span');
            fullReasons.className = 'sr-only';
            fullReasons.textContent = `: ${reasons.join('; ')}`;
            reason.appendChild(fullReasons);
        }
        cell.appendChild(reason);
    } else if (entry.state_reason) {
        const reason = document.createElement('span');
        reason.className = 'gate-reason';
        reason.textContent = entry.state_reason;
        cell.appendChild(reason);
    }
    if (!entry.eligible && entry.next_action) {
        const next = document.createElement('span');
        next.className = 'gate-next muted';
        next.textContent = `Next: ${entry.next_action}`;
        cell.appendChild(next);
    }
    return cell;
}

export function schedulerReasons(entry) {
    if (Array.isArray(entry.blocks) && entry.blocks.length) return entry.blocks;
    return entry.blocked_reason ? [entry.blocked_reason] : [];
}

export function closeSchedulerDetails() {
    for (const detail of document.querySelectorAll('.scheduler-detail-row')) detail.hidden = true;
    for (const button of document.querySelectorAll('[data-scheduler-toggle]')) {
        button.setAttribute('aria-expanded', 'false');
    }
}

export function toggleSchedulerDetail(index, button) {
    const detail = document.getElementById(`scheduler-detail-${index}`);
    if (!detail) return;
    const wasOpen = !detail.hidden;
    closeSchedulerDetails();
    if (wasOpen) {
        button.focus();
        return;
    }
    detail.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    button.focus();
}

export function schedulerDetailRow(entry, index) {
    const row = document.createElement('tr');
    row.className = 'detail-row scheduler-detail-row';
    row.id = `scheduler-detail-${index}`;
    row.hidden = true;
    const cell = document.createElement('td');
    cell.colSpan = 6;
    const grid = document.createElement('div');
    grid.className = 'detail-grid';

    const blockers = document.createElement('div');
    const blockersHeading = document.createElement('h4');
    blockersHeading.textContent = 'Blockers';
    blockers.appendChild(blockersHeading);
    const reasons = schedulerReasons(entry);
    if (reasons.length) {
        const list = document.createElement('ul');
        list.className = 'blocker-list';
        for (const reason of reasons) {
            const item = document.createElement('li');
            item.textContent = reason;
            list.appendChild(item);
        }
        blockers.appendChild(list);
    } else {
        const clear = document.createElement('p');
        clear.className = 'muted';
        clear.textContent = 'No blockers; eligible now.';
        blockers.appendChild(clear);
    }

    const draftSection = document.createElement('div');
    const draftHeading = document.createElement('h4');
    draftHeading.textContent = 'Approved draft';
    const draft = document.createElement('pre');
    draft.className = 'detail-body';
    draft.textContent = entry.body || '(empty draft)';
    draftSection.append(draftHeading, draft);

    grid.append(blockers, draftSection);
    if (entry.next_action) {
        const next = document.createElement('p');
        next.className = 'muted';
        next.textContent = `Next: ${entry.next_action}`;
        blockers.appendChild(next);
    }
    cell.appendChild(grid);
    row.appendChild(cell);
    return row;
}

export async function loadScheduler() {
    const tbody = document.getElementById('sched-tbody');
    try {
        const response = await fetch('/api/schedule');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        schedulerRows = Array.isArray(data.rows) ? data.rows : [];
        updateScheduleStatus(data);
        renderHalt(data);
        renderSchedulerControls(data);
        document.getElementById('sched-mode').textContent = data.mode || 'off';
        const publish = document.getElementById('sched-publish');
        if (publish) {
            const enabled = data.publish_enabled !== false;
            publish.textContent = enabled
                ? `enabled${Array.isArray(data.publishable_platforms) ? ` for ${data.publishable_platforms.join(', ') || 'no platforms'}` : ''}`
                : 'disabled (PUBLISH_ENABLED=false)';
            publish.dataset.tone = enabled ? 'ok' : 'warn';
        }
        const visibleRows = schedulerShowPaused
            ? schedulerRows
            : schedulerRows.filter((row) => !row.paused);
        const hiddenPaused = schedulerRows.length - visibleRows.length;
        document.getElementById('sched-queue-count').textContent = String(visibleRows.length);
        document.getElementById('sched-queue-total').textContent = String(schedulerRows.length);
        const counts = data.counts || {};
        const actionableCount = visibleRows.filter((row) => row.state === 'ready').length;
        const waitingCount = visibleRows.filter((row) => row.state === 'waiting').length
            + visibleRows.filter((row) => row.state === 'blocked').length;
        document.getElementById('sched-eligible-count').textContent =
            String(counts.actionable ?? actionableCount);
        document.getElementById('sched-blocked-count').textContent = String(waitingCount);
        const eligible = visibleRows.find((row) => row.state === 'ready');
        document.getElementById('sched-next').textContent = eligible
            ? `${eligible.idea_topic || eligible.idea_id} on ${eligible.platform} now`
            : 'nothing actionable';
        const publishable = Array.isArray(data.publishable_platforms)
            ? data.publishable_platforms
            : [];
        const scopeNote = document.getElementById('sched-scope-note');
        const mastodonOnly = data.mode === 'live'
            && publishable.length === 1
            && publishable[0] === 'mastodon';
        scopeNote.hidden = !mastodonOnly;
        scopeNote.textContent = mastodonOnly
            ? 'Publishing is Mastodon-only on this build. Other platforms stay in compose-only mode until they gain a publish path.'
            : '';
        const mode = data.mode || 'off';
        document.getElementById('sched-mode-note').textContent = mode === 'off'
            ? 'Scheduler is off. No loop acts; approved drafts wait for an explicit publish.'
            : mode === 'dry'
                ? 'Dry mode logs the chosen content every tick and publishes nothing.'
                : 'Live mode publishes at most one eligible content per tick.';

        if (!visibleRows.length) {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            cell.colSpan = 6;
            cell.className = 'muted';
            cell.textContent = schedulerRows.length
                ? `${hiddenPaused} paused content(s) hidden. Tick Show paused to review them.`
                : 'No approved drafts. Approve a draft in Ideas or Contents first.';
            row.appendChild(cell);
            tbody.replaceChildren(row);
            return;
        }

        const fragment = document.createDocumentFragment();
        visibleRows.forEach((entry, index) => {
            const row = document.createElement('tr');
            row.className = 'scheduler-row';
            const topicCell = document.createElement('td');
            const topic = document.createElement('button');
            topic.type = 'button';
            topic.className = 'row-toggle scheduler-toggle';
            topic.dataset.schedulerToggle = String(index);
            topic.setAttribute('aria-expanded', 'false');
            topic.setAttribute('aria-controls', `scheduler-detail-${index}`);
            topic.setAttribute('aria-label', `Show blockers and full draft for ${entry.idea_topic || entry.idea_id} on ${entry.platform}`);
            topic.textContent = entry.idea_topic || entry.idea_id;
            topic.addEventListener('click', () => toggleSchedulerDetail(index, topic));
            const ideaId = document.createElement('span');
            ideaId.className = 'muted-id';
            ideaId.textContent = entry.idea_id;
            ideaId.title = entry.idea_id;
            topicCell.append(topic, ideaId);
            const platformCell = document.createElement('td');
            const platformWrap = document.createElement('span');
            platformWrap.className = 'platform-inline';
            platformWrap.append(
                platformIcon(entry.platform),
                document.createTextNode(PLATFORM_LABELS[entry.platform] || entry.platform),
            );
            platformCell.appendChild(platformWrap);
            const dueCell = document.createElement('td');
            const dueParts = entry.state === 'ready' ? null : formatWhenParts(entry.next_due);
            if (dueParts) {
                const dateLine = document.createElement('span');
                dateLine.className = 'updated-date';
                dateLine.textContent = dueParts.date;
                const timeLine = document.createElement('span');
                timeLine.className = 'updated-time';
                timeLine.textContent = dueParts.time;
                dueCell.append(dateLine, timeLine);
                dueCell.title = formatWhen(entry.next_due);
            } else {
                dueCell.textContent = entry.state === 'ready' ? 'now' : '—';
            }
            if (entry.last_published_at) {
                dueCell.title = `${dueCell.title ? `${dueCell.title}\n` : ''}last published ${formatWhen(entry.last_published_at)}`;
            }
            const draftCell = document.createElement('td');
            const draftBody = document.createElement('div');
            draftBody.className = 'draft-body schedule-draft';
            draftBody.textContent = entry.body || '(empty draft)';
            draftBody.title = entry.body || '(empty draft)';
            draftCell.appendChild(draftBody);
            row.append(
                topicCell,
                platformCell,
                schedulerGateCell(entry),
                dueCell,
                draftCell,
                scheduleActionCell(entry),
            );
            fragment.append(row, schedulerDetailRow(entry, index));
        });
        tbody.replaceChildren(fragment);
    } catch (err) {
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = 6;
        cell.textContent = `Error: ${err.message}`;
        row.appendChild(cell);
        tbody.replaceChildren(row);
    }
}
export async function clearSchedulerHalt(button, platform = null) {
    button.disabled = true;
    try {
        const response = await fetch('/api/schedule/clear-halt', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ platform }),
        });
        if (!response.ok) {
            const detail = await response.json().catch(() => ({}));
            throw new Error(detail.detail || `HTTP ${response.status}`);
        }
        await loadScheduler();
        refreshRail();
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: 'Clear halt failed', message: err.message });
    }
}

export async function setSchedulerMode(mode, button) {
    if (mode === 'live' && !(await confirmAction({
        title: 'Switch to live?',
        message: 'Live mode publishes approved drafts when PUBLISH_ENABLED=true. Continue?',
        confirmLabel: 'Switch to live',
        danger: true,
    }))) {
        return;
    }
    button.disabled = true;
    try {
        const response = await fetch('/api/schedule/mode', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode }),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await loadScheduler();
        refreshRail();
    } catch (err) {
        await noticeAction({ title: 'Scheduler mode change failed', message: err.message });
    } finally {
        button.disabled = false;
    }
}

export async function haltScheduler(button) {
    if (!(await confirmAction({
        title: 'Halt the scheduler?',
        message: 'Every publish is blocked immediately. Approved drafts stay queued until you clear the halt.',
        confirmLabel: 'Halt scheduler',
        danger: true,
    }))) {
        return;
    }
    button.disabled = true;
    try {
        const response = await fetch('/api/schedule/halt', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason: 'operator halted from the rail' }),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await loadScheduler();
        refreshRail();
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: 'Halt failed', message: err.message });
    }
}
