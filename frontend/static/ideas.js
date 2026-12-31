// frontend/static/ideas.js
// The Library's Ideas tab (M38S2): one row per campaign, filters, ticked rows.
// What a row says is worked out in library_rows.js, a campaign's own page is
// campaign_page.js, the change of several ideas bulk.js, and the state the
// Ideas modules share is ideas_state.js.

import { helped } from './help.js';
import { getJSON } from './api.js';
import { bindBulk, changeFrom, openBulkDialog } from './bulk.js';
import { renderCampaignPage } from './campaign_page.js';
import { loadCampaigns, onCampaignChange } from './campaigns.js';
import { forecastFailed, loadForecast, picksFor } from './forecast.js';
import { platformIcon } from './icons.js';
import { generateDrafts, reviewIdea } from './idea_actions.js';
import { openIdeaDialog } from './idea_form.js';
import { clearIdeaFilters, openIdeaPage, pageTab, registerIdeaLoaders, setPageTab } from './ideas_state.js';
import {
    categoryText, coverage, findGroup, groupIdeas, groupStatus, ideaIds, lastAttempt, matches,
    nextTodo, pausedCount, platformSummary, rhythmOf,
} from './library_rows.js';
import { loadScheduler } from './scheduler.js';
import { PLATFORM_LABELS, openView, parseWhen, statusChip } from './shared.js';
import { isWriting } from './writing.js';

// One platform for the whole campaign: pressing it adds the platform to every
// text, or removes it from every text. It never generates or approves.
function platformMark(group, summary) {
    const { platform, name, targeted, texts, drafted, approved, waiting } = summary;
    const draft = approved ? 'approved' : waiting ? 'draft to review' : drafted ? 'text not in use' : 'no draft yet';
    const some = targeted && targeted < texts ? ` by ${targeted} of ${texts} texts` : '';
    const mark = helped(document.createElement('button'), 'ideas.platform');
    mark.type = 'button';
    mark.className = `platform-mark ${targeted ? 'targeted' : 'untargeted'}`;
    if (drafted) mark.classList.add('has-draft');
    else if (targeted) mark.classList.add('needs-draft');
    if (approved) mark.classList.add('draft-ready');
    else if (drafted && !waiting) mark.classList.add('draft-idle');
    const state = `${name}: ${targeted ? 'targeted' : 'not targeted'}${some}, ${draft}`;
    mark.setAttribute('aria-pressed', String(Boolean(targeted)));
    mark.setAttribute('aria-label', `${state} (${group.name})`);
    mark.title = `${state}. ${targeted ? 'Press to remove the platform; its approvals are withdrawn.' : 'Press to add the platform.'}`;
    mark.addEventListener('click', () => changeFrom(
        mark, ideaIds(group),
        targeted ? { remove_platforms: [platform] } : { add_platforms: [platform] },
        targeted ? `${name} removed from ${group.name}` : `${name} added to ${group.name}`,
    ));
    mark.appendChild(platformIcon(platform));
    return mark;
}

// One real mark per state, so the legend cannot drift from the list.
const LEGEND = [
    ['targeted has-draft draft-ready', 'approved draft'],
    ['targeted has-draft', 'draft to review'],
    ['targeted has-draft draft-idle', 'text not in use (paused, dropped or platform off)'],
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

// The newest ideas the page reads at once (the server's page size).
const IDEAS_PAGE_SIZE = 500;
const NEXT_DAYS = 'the next 7 days';

export async function updateIdeasSummary() {
    const targets = [
        document.getElementById('ideas-summary'),
        document.getElementById('contents-summary'),
    ].filter(Boolean);
    if (!targets.length) return;
    try {
        const counts = await getJSON('/api/ideas/summary');
        const text = `${counts.needs_review} to review · ${counts.drafts} drafts · ${counts.approved} approved`;
        for (const target of targets) target.textContent = text;
    } catch (err) {
        for (const target of targets) target.textContent = 'Counts unavailable';
    }
}

let ideas = []; // as last read, archived ones only while they are asked for
let campaigns = [];
let pageKey = ''; // the campaign whose page is open, or '' for the list
const ticked = new Set(); // keys of the ticked rows

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function textButton(text, label, act, className) {
    const node = el('button', text, className);
    node.type = 'button';
    node.setAttribute('aria-label', label);
    node.addEventListener('click', () => act(node));
    return node;
}

function filters() {
    const value = (id) => document.getElementById(id).value;
    return {
        q: value('ideas-search').trim(),
        status: value('ideas-status'),
        platform: value('ideas-platform'),
        category: value('ideas-category'),
    };
}

function resetIdeaFilters() {
    clearIdeaFilters();
    loadIdeas();
}

// --- one row ---------------------------------------------------------------

function tickCell(group) {
    const cell = el('td', null, 'tick-cell');
    const box = helped(document.createElement('input'), 'ideas.tick');
    box.type = 'checkbox';
    box.checked = ticked.has(group.key);
    box.setAttribute('aria-label', `Select ${group.name}`);
    box.addEventListener('change', () => {
        if (box.checked) ticked.add(group.key);
        else ticked.delete(group.key);
        renderBulkBar();
    });
    cell.append(box);
    return cell;
}

function nameCell(group, twin) {
    const cell = el('td');
    const open = textButton(group.name, `Open ${group.name}`, () => openIdeaPage(group.key), 'topic-link idea-topic');
    helped(open, 'ideas.open');
    open.dataset.ideaRole = 'open';
    open.title = group.name;
    cell.append(open);
    const texts = group.ideas.length > 1 ? `${group.ideas.length} texts · ` : '';
    cell.append(el('div', `${texts}${categoryText(group)} · ${rhythmOf(group)}`, 'idea-facts'));
    if (twin && group.ideas.length === 1) {
        // Ideas that share a topic without being joined: say which one this is.
        const text = (group.ideas[0].base_content || '').replace(/\s+/g, ' ').trim();
        cell.append(el('div', text.length > 70 ? `${text.slice(0, 70)}…` : text, 'idea-excerpt'));
    }
    return cell;
}

function platformsCell(group) {
    const cell = el('td', null, 'coverage-cell');
    const list = el('div', null, 'platform-list');
    list.append(...platformSummary(group).map((summary) => platformMark(group, summary)));
    cell.append(list);
    return cell;
}

// "Next (icon) 24 Dec 18:00": one line of the posts column.
function postLine(node, word, when, platform, note) {
    node.replaceChildren(el('span', word, 'post-word muted'));
    if (platform) {
        node.append(platformIcon(platform));
        node.title = `${word}: ${PLATFORM_LABELS[platform] || platform}, ${when}`;
    }
    node.append(el('span', when, platform ? '' : 'muted'));
    if (note) node.append(note);
}

const SHORT = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
const DAY = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short' });

function fillNext(node, group) {
    const picks = picksFor(ideaIds(group));
    node.title = '';
    if (picks?.length) {
        postLine(node, 'Next', SHORT.format(parseWhen(picks[0].at)), picks[0].platform);
        return;
    }
    const known = Boolean(picks) || forecastFailed();
    postLine(node, 'Next', known ? '—' : '…');
    node.title = !known ? 'Working out the forecast' : picks ? `Nothing in ${NEXT_DAYS}` : 'The forecast failed';
}

function postsCell(group) {
    const cell = el('td', null, 'posts-cell');
    const next = el('div', null, 'post-line');
    next.dataset.nextFor = group.key;
    fillNext(next, group);
    const last = el('div', null, 'post-line');
    const post = lastAttempt(group);
    if (post) {
        const note = post.status === 'published' ? null : statusChip(post.status);
        postLine(last, 'Last', DAY.format(parseWhen(post.created_at)), post.platform, note);
    } else {
        postLine(last, 'Last', 'never');
    }
    cell.append(next, last);
    return cell;
}

function stateCell(group) {
    const cell = el('td', null, 'state-cell');
    const { drafted, targets, approved, warnings } = coverage(group);
    const paused = pausedCount(group);
    cell.append(statusChip(groupStatus(group)));
    const counts = el('span', `${drafted}/${targets} drafts`, 'muted');
    if (warnings) {
        const badge = el('span', `⚠ ${warnings}`, 'draft-warning');
        badge.setAttribute('aria-label', `${warnings} warnings on the latest targeted drafts`);
        counts.append(' ', badge);
    }
    cell.append(counts);
    if (paused && paused < group.ideas.length) cell.append(el('span', `${paused} paused`, 'muted'));
    counts.title = `${drafted} of ${targets} drafts written, ${approved} approved, ${warnings} warning(s).`;
    const todo = todoButton(group);
    if (todo) cell.append(todo);
    return cell;
}

// What the campaign waits for, as a button; null when nothing.
function todoButton(group) {
    const { what, idea } = nextTodo(group);
    const topic = idea.topic || idea.id;
    if (what === 'review') {
        return helped(textButton('Review', `Review the drafts for idea ${topic}`, () => reviewIdea(idea)), 'ideas.review');
    }
    if (what === 'generate' && isWriting(idea.id)) return el('span', 'writing drafts…', 'muted');
    if (what === 'generate') {
        return helped(textButton('Generate drafts', `Generate drafts for idea ${topic}`, (node) => generateDrafts(idea, node), 'primary'), 'ideas.generate');
    }
    return null;
}

// --- several rows ----------------------------------------------------------

function shownGroups() {
    const wanted = filters();
    const found = groupIdeas(ideas, campaigns).filter((group) => matches(group, wanted));
    const paused = (group) => pausedCount(group) === group.ideas.length;
    return [...found.filter((group) => !paused(group)), ...found.filter(paused)];
}

function tickedGroups() {
    return shownGroups().filter((group) => ticked.has(group.key));
}

function renderBulkBar() {
    const groups = tickedGroups();
    const bar = document.getElementById('ideas-bulk');
    const all = document.getElementById('ideas-tick-all');
    const shown = shownGroups().length;
    all.checked = Boolean(shown) && groups.length === shown;
    all.indeterminate = groups.length > 0 && groups.length < shown;
    bar.hidden = !groups.length;
    if (!groups.length) return;
    const name = groups.length === 1 ? groups[0].name : `${groups.length} campaigns`;
    document.getElementById('ideas-bulk-count').textContent = `${name} selected`;
}

function bulkTarget() {
    const groups = tickedGroups();
    const name = groups.length === 1 ? groups[0].name : `${groups.length} campaigns`;
    return { ids: groups.flatMap(ideaIds), name };
}

function untickAll() {
    ticked.clear();
    renderIdeas();
}

function bindBulkBar() {
    const on = (id, act) => document.getElementById(id).addEventListener('click', (event) => act(event.currentTarget));
    on('ideas-bulk-change', () => {
        const { ids, name } = bulkTarget();
        openBulkDialog(ids, name);
    });
    for (const [id, paused] of [['ideas-bulk-pause', true], ['ideas-bulk-resume', false]]) {
        on(id, (node) => {
            const { ids, name } = bulkTarget();
            changeFrom(node, ids, { paused }, `${name} ${paused ? 'paused' : 'resumed'}`);
        });
    }
    on('ideas-bulk-archive', async (node) => {
        const { ids, name } = bulkTarget();
        const back = filters().status === 'archived';
        const note = back ? `${name} brought back` : `${name} archived; drafts and posts are kept`;
        if (await changeFrom(node, ids, { archived: !back }, note)) untickAll();
    });
    on('ideas-bulk-clear', untickAll);
    document.getElementById('ideas-tick-all').addEventListener('change', (event) => {
        ticked.clear();
        if (event.target.checked) for (const group of shownGroups()) ticked.add(group.key);
        renderIdeas();
    });
}

// --- the list and the page ---------------------------------------------------

function messageRow(text, action, act, help) {
    const row = el('tr');
    const cell = el('td', null, 'empty-state');
    cell.colSpan = 5;
    cell.append(el('p', text));
    if (action) cell.append(helped(textButton(action, action, act), help));
    row.append(cell);
    return row;
}

function emptyRow() {
    const { q, status, platform, category } = filters();
    if (!(q || status || platform || category)) {
        return messageRow('No ideas yet.', 'Add the first idea', () => openIdeaDialog(), 'ideas.new');
    }
    const text = status === 'needs_review' ? 'Nothing needs review. The queue is clear.' : 'No ideas match these filters.';
    return messageRow(text, 'Show all ideas', resetIdeaFilters, 'any.reset');
}

function groupRow(group, twin) {
    const row = el('tr', null, 'idea-row');
    row.append(
        tickCell(group), nameCell(group, twin), platformsCell(group),
        postsCell(group), stateCell(group),
    );
    return row;
}

function renderList() {
    const groups = shownGroups();
    const keys = new Set(groups.map((group) => group.key));
    for (const key of ticked) if (!keys.has(key)) ticked.delete(key); // never change what is not shown
    const names = groups.map((group) => group.name);
    const twin = (name) => names.filter((other) => other === name).length > 1;
    const rows = groups.map((group) => groupRow(group, twin(group.name)));
    document.getElementById('ideas-tbody').replaceChildren(...(rows.length ? rows : [emptyRow()]));
    document.getElementById('ideas-bulk-archive').textContent = filters().status === 'archived' ? 'Bring back' : 'Archive';
    renderBulkBar();
}

function renderPage(box) {
    const group = findGroup(groupIdeas(ideas, campaigns), pageKey);
    if (group) {
        renderCampaignPage(box, group, renderIdeas);
        return;
    }
    box.setAttribute('aria-label', 'Campaign');
    box.replaceChildren(
        el('p', 'This idea is not in the list. It may be archived.', 'muted'),
        helped(textButton('← All ideas', 'Back to all ideas', () => openView('ideas')), 'ideas.back'),
        ' ',
        helped(textButton('Look in the archive', 'Look in the archive', () => {
            document.getElementById('ideas-status').value = 'archived';
            loadIdeas();
        }), 'ideas.look-archive'),
    );
}

// A redraw replaces the focused button: find its twin by name.
function keepFocus(draw) {
    const view = document.getElementById('view-ideas');
    const key = view.contains(document.activeElement) ? document.activeElement.getAttribute('aria-label') : null;
    draw();
    if (!key || view.contains(document.activeElement)) return;
    [...view.querySelectorAll('[aria-label]')].find((node) => node.getAttribute('aria-label') === key)?.focus();
}

let read = false; // until the first answer the table says "Loading…"

function renderIdeas() {
    const page = document.getElementById('campaign-page');
    document.getElementById('ideas-list').hidden = Boolean(pageKey);
    page.hidden = !pageKey;
    if (!read) return;
    keepFocus(() => {
        if (pageKey) renderPage(page);
        else {
            page.replaceChildren();
            renderList();
        }
    });
}

async function readForecast(fresh = false) {
    if (!(await loadForecast(fresh))) return;
    if (pageKey) {
        if (pageTab() === 'schedule') renderIdeas();
        return;
    }
    const groups = groupIdeas(ideas, campaigns);
    for (const cell of document.querySelectorAll('[data-next-for]')) {
        const group = findGroup(groups, cell.dataset.nextFor);
        if (group) fillNext(cell, group);
    }
}

// The view opened: the list, or the page of one campaign.
export async function showIdeas(key) {
    if (key !== pageKey && !key) setPageTab('text');
    pageKey = key;
    renderIdeas();
    await readForecast();
}

function fillCategories() {
    const select = document.getElementById('ideas-category');
    const chosen = select.value;
    const found = new Map(ideas.map((idea) => [idea.category, idea.category_label || idea.category]));
    if (chosen && !found.has(chosen)) found.set(chosen, select.selectedOptions[0].textContent);
    select.replaceChildren(new Option('All categories', ''), ...[...found].map(([value, label]) => new Option(label, value)));
    select.value = chosen;
}

// Several actions refresh the list at once; only the newest answer renders,
// so an older response can never paint over a newer one.
let ideasTicket = 0;

export async function loadIdeas() {
    const ticket = ++ideasTicket;
    updateIdeasSummary();
    const params = new URLSearchParams({ limit: String(IDEAS_PAGE_SIZE) });
    // "Archived" is not an idea status: it lists the archived ideas instead.
    if (filters().status === 'archived') params.set('archived', 'true');
    try {
        const [found, state] = await Promise.all([getJSON(`/api/ideas?${params}`), loadCampaigns()]);
        if (ticket !== ideasTicket) return;
        const changed = read;
        ideas = found;
        campaigns = state.campaigns;
        read = true;
        fillCategories();
        renderIdeas();
        if (changed && !document.getElementById('view-ideas').hidden) readForecast(true);
    } catch (err) {
        if (ticket !== ideasTicket) return;
        document.getElementById('ideas-tbody').replaceChildren(messageRow(`Error: ${err.message}`));
    }
}

let archivedShown = false;

export function bindIdeas() {
    bindBulk();
    bindBulkBar();
    document.getElementById('ideas-search').addEventListener('input', renderIdeas);
    for (const id of ['ideas-platform', 'ideas-category']) {
        document.getElementById(id).addEventListener('change', renderIdeas);
    }
    document.getElementById('ideas-status').addEventListener('change', (event) => {
        const archived = event.target.value === 'archived';
        if (archived === archivedShown) renderIdeas();
        else loadIdeas();
        archivedShown = archived;
    });
}

registerIdeaLoaders({ loadIdeas, loadScheduler });
onCampaignChange(loadIdeas);
