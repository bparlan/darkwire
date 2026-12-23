// frontend/static/ideas.js
// Ideas view: the list, its rows and filters.
// The dialog lives in idea_form.js, the detail row in idea_detail.js, the
// row actions in idea_actions.js and the shared state in ideas_state.js.

import { getJSON } from './api.js';
import { platformIcon } from './icons.js';
import { APPROVED_STATES, PLATFORM_LABELS, PLATFORM_ORDER, STATUS_LABELS, formatWhen, formatWhenParts, statusChip } from './shared.js';
import { campaignLine, loadCampaigns, onCampaignChange } from './campaigns.js';
import { loadScheduler } from './scheduler.js';
import { openIdeaDialog } from './idea_form.js';
import { buildIdeaDetailRow } from './idea_detail.js';
import { generateDrafts, reviewIdea, setPlatformTarget } from './idea_actions.js';
import { closeIdeaDetails, expandedIdeas, registerIdeaLoaders } from './ideas_state.js';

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
    wrap.setAttribute('aria-pressed', String(targeted));
    wrap.setAttribute('aria-label', `${name}: ${targeted ? 'targeted' : 'not targeted'}, ${state}`);
    wrap.title = `${name}: ${targeted ? 'targeted' : 'not targeted'}, ${state}. `
        + (targeted ? 'Press to remove the target.' : 'Press to target this platform.');
    wrap.addEventListener('click', () => setPlatformTarget(idea, platform, wrap, targeted));
    wrap.appendChild(platformIcon(platform));
    return wrap;
}

// One real mark per state, so the legend cannot drift from the list.
const LEGEND = [
    ['targeted has-draft draft-ready', 'approved draft'],
    ['targeted has-draft', 'draft to review'],
    ['targeted needs-draft', 'no draft yet'],
    ['untargeted', 'not targeted'],
];

export function renderIdeasLegend() {
    const list = document.getElementById('ideas-legend');
    if (!list) return;
    const items = LEGEND.map(([classes, text]) => {
        const item = document.createElement('li');
        const mark = document.createElement('span');
        mark.className = `platform-mark ${classes}`;
        mark.appendChild(platformIcon('bluesky'));
        item.append(mark, text);
        return item;
    });
    const hint = document.createElement('li');
    hint.className = 'ideas-legend-hint';
    hint.textContent = 'Press a mark to add or remove that platform.';
    list.replaceChildren(...items, hint);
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

export const IDEAS_PAGE_SIZE = 500;

export function ideaQuery() {
    const params = new URLSearchParams();
    params.set('limit', String(IDEAS_PAGE_SIZE));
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

export async function updateIdeasSummary() {
    const targets = [
        document.getElementById('ideas-summary'),
        document.getElementById('contents-summary'),
    ].filter(Boolean);
    if (!targets.length) return;
    try {
        const counts = await getJSON('/api/ideas/summary');
        const text = `${counts.needs_review} need review · ${counts.drafts} drafts · ${counts.approved} approved`;
        for (const target of targets) target.textContent = text;
    } catch (err) {
        for (const target of targets) target.textContent = 'Counts unavailable';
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
        const review = document.createElement('button');
        review.type = 'button';
        review.dataset.ideaRole = 'review';
        review.textContent = 'Review';
        review.setAttribute('aria-label', `Review the drafts for idea ${topic}`);
        review.addEventListener('click', () => reviewIdea(idea));
        actions.appendChild(review);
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
        generate.disabled = !targets;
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
let ideasTicket = 0;

export async function loadIdeas() {
    const ticket = ++ideasTicket;
    const tbody = document.getElementById('ideas-tbody');
    const focusKey = ideaFocusKey();
    const fragment = document.createDocumentFragment();
    updateIdeasSummary();
    try {
        const params = ideaQuery();
        const suffix = params.toString() ? `?${params}` : '';
        const [ideas] = await Promise.all([getJSON(`/api/ideas${suffix}`), loadCampaigns()]);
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
            const campaign = campaignLine(idea);
            if (campaign) ideaCell.append(campaign);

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

registerIdeaLoaders({ loadIdeas, loadScheduler });
onCampaignChange(loadIdeas);
