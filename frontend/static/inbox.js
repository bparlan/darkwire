// frontend/static/inbox.js
//
// The Inbox (M40S2): one line per reply, mention or quote; opening one marks it
// read and shows the whole text. "New" is the server's word (engagement/store.py):
// unread, not older than two weeks, sender not hidden. Items open on their
// platform: ownwire never replies for you.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { platformIcon } from './icons.js';
import { refreshRail } from './rail.js';
import { PLATFORM_LABELS, formatAge, parseWhen } from './shared.js';
import { showUndo } from './undo.js';

const KIND_LABELS = { reply: 'replied', mention: 'mentioned you', quote: 'quoted you' };
const FILTERS = { all: 'Everything', replies: 'Replies to my posts', mentions: 'Mentions' };
const RECHECK_MS = 4000;
const DAY_MS = 86400000;

let show = 'all'; // the filter in use
let newDays = 14;
let ticket = 0; // only the newest answer is shown

function byId(id) {
    return document.getElementById(id);
}

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function button(text, run) {
    const node = el('button', text);
    node.type = 'button';
    node.addEventListener('click', async () => {
        node.disabled = true;
        try {
            await run();
        } catch (err) {
            say(err.message, 'error');
        }
        node.disabled = false;
    });
    return node;
}

function label(platform) {
    return PLATFORM_LABELS[platform] || platform;
}

function safeLink(url, text) {
    if (!/^https?:\/\//i.test(url || '')) return null;
    const link = el('a', text);
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
}

function say(text, tone = 'muted') {
    byId('inbox-summary').textContent = text;
    byId('inbox-summary').dataset.tone = tone;
}

function renderSources(sources) {
    const failed = sources.filter((source) => source.errors?.length).length;
    byId('inbox-sources-title').textContent = failed
        ? `Last read: ${failed} of ${sources.length} platforms incomplete` : 'Last read';
    if (!sources.length) {
        byId('inbox-sources').replaceChildren(el('li', 'No platform has API credentials yet.', 'muted'));
        return;
    }
    byId('inbox-sources').replaceChildren(...sources.map((source) => {
        const item = el('li');
        item.append(el('strong', label(source.platform)), ' ');
        item.append(el('span', source.at ? formatAge(source.at) : 'not read yet', 'muted'));
        for (const error of source.errors || []) item.append(el('span', error, 'engagement-error'));
        return item;
    }));
}

function setNavCount(unread) {
    const metric = byId('status-inbox');
    metric.textContent = String(unread);
    metric.dataset.tone = unread ? 'warn' : 'muted';
}

function renderFilters(counts) {
    byId('inbox-filters').replaceChildren(...Object.entries(FILTERS).map(([name, text]) => {
        const node = button(counts[name] ? `${text} · ${counts[name]} new` : text, async () => {
            show = name;
            await loadInbox();
            byId('inbox-filters').querySelector('[aria-pressed="true"]').focus();
        });
        node.setAttribute('aria-pressed', String(name === show));
        return node;
    }));
}

function renderCounts(counts) {
    renderFilters(counts);
    const waiting = counts[show];
    say(waiting ? `${waiting} new. Opening one marks it read.` : 'Nothing new.', waiting ? 'warn' : 'muted');
}

// Mark items read or new again; the panel and the counts follow.
async function mark(body) {
    const result = await sendJSON('POST', '/api/inbox/read', body);
    setNavCount(result.unread);
    refreshRail();
    return result;
}

async function hide(item, hidden) {
    const { platform, author } = item;
    await sendJSON('POST', '/api/inbox/senders', { platform, author, hidden });
    refreshRail();
    await loadInbox();
}

async function notInterested(item) {
    await hide(item, true);
    showUndo(`${item.author} hidden on ${label(item.platform)}`, () => hide(item, false));
}

// Opening marks it read. The line stays where it is until the next reading.
async function opened(item, row) {
    if (item.read_at) return;
    item.read_at = new Date().toISOString();
    row.classList.remove('reply-item--new');
    try {
        await mark({ ids: [item.id] });
        renderCounts((await getJSON(`/api/inbox?${query()}&limit=1`)).counts);
    } catch (err) {
        item.read_at = null;
        say(err.message, 'error');
    }
}

function inboxItem(item) {
    const row = el('li', null, `reply-item${item.is_new ? ' reply-item--new' : ''}`);
    row.dataset.id = item.id;
    const fold = el('details');
    fold.name = 'inbox-item'; // one open at a time
    const line = helped(el('summary', null, 'inbox-line'), 'inbox.open');
    const mark_ = el('span', null, 'timeline-platform');
    mark_.title = label(item.platform);
    mark_.append(platformIcon(item.platform), el('span', label(item.platform), 'sr-only'));
    if (item.is_new) mark_.append(el('span', 'new', 'sr-only'));
    const written = item.published_at || item.fetched_at;
    line.append(
        mark_,
        el('strong', item.author_name || item.author, 'inbox-who'),
        el('span', KIND_LABELS[item.kind] || item.kind, 'inbox-kind'),
        el('span', item.text || '(no text)', 'inbox-excerpt'),
        el('time', formatAge(written), 'inbox-when'),
    );
    const actions = el('div', null, 'reply-actions');
    const links = [
        [safeLink(item.url, `Answer on ${label(item.platform)}`), 'inbox.answer'],
        [safeLink(item.post_url, 'Your post'), 'any.post'],
    ].filter(([link]) => link);
    actions.append(...links.map(([link, help]) => helped(link, help)));
    if (Date.now() - parseWhen(written).getTime() < newDays * DAY_MS) {
        actions.append(helped(button('Mark as new', async () => {
            await mark({ ids: [item.id], unread: true });
            await loadInbox();
        }), 'inbox.new'));
    }
    if (item.can_hide) actions.append(helped(button('Not interested', () => notInterested(item)), 'inbox.hide'));
    fold.append(line);
    if (item.author_name) fold.append(el('p', item.author, 'muted inbox-from'));
    fold.append(el('p', item.text || '(no text)', 'reply-text'), actions);
    fold.addEventListener('toggle', () => {
        if (fold.open) opened(item, row);
    });
    row.append(fold);
    return row;
}

function renderHidden(senders) {
    byId('inbox-hidden').hidden = !senders.length;
    byId('inbox-hidden-title').textContent = `Hidden senders (${senders.length})`;
    byId('inbox-hidden-list').replaceChildren(...senders.map((sender) => {
        const row = el('li');
        const show_ = helped(button('Show again', () => hide(sender, false)), 'inbox.show');
        show_.setAttribute('aria-label', `Show ${sender.author} again`);
        row.append(el('strong', sender.author), el('span', `${label(sender.platform)} · ${sender.items} hidden`, 'muted'), show_);
        return row;
    }));
}

function renderPlatforms(sources, chosen) {
    const all = el('option', 'All');
    all.value = '';
    byId('inbox-platform').replaceChildren(all, ...sources.map((source) => {
        const option = el('option', label(source.platform));
        option.value = source.platform;
        return option;
    }));
    byId('inbox-platform').value = chosen;
}

function query() {
    const params = new URLSearchParams({ show });
    if (byId('inbox-platform').value) params.set('platform', byId('inbox-platform').value);
    if (byId('inbox-unread').checked) params.set('unread', 'true');
    return params;
}

// Read the list; with `id` (from the left panel) show everything and open it.
export async function loadInbox(id = '') {
    const mine = ++ticket;
    if (id) {
        show = 'all';
        byId('inbox-platform').value = '';
        byId('inbox-unread').checked = false;
    }
    let data;
    try {
        data = await getJSON(`/api/inbox?${query()}`);
    } catch (err) {
        if (mine === ticket) say(`Inbox failed to load: ${err.message}`, 'error');
        return;
    }
    if (mine !== ticket) return;
    newDays = data.new_days;
    renderSources(data.sources);
    renderPlatforms(data.sources, byId('inbox-platform').value);
    renderCounts(data.counts);
    renderHidden(data.hidden);
    setNavCount(data.unread);
    if (!data.items.length && !byId('inbox-unread').checked) say('Nothing here yet.');
    byId('inbox-list').replaceChildren(...data.items.map(inboxItem));
    const row = id && byId('inbox-list').querySelector(`[data-id="${CSS.escape(id)}"]`);
    if (row) {
        row.querySelector('details').open = true;
        row.scrollIntoView({ block: 'center' });
    }
}

export async function checkNow(button, reload) {
    button.disabled = true;
    try {
        const result = await sendJSON('POST', '/api/engagement/refresh', {});
        if (!result.queued.length) {
            return 'No platform has API credentials in .env yet.';
        }
        // The worker reads in the background; look again shortly.
        setTimeout(() => { reload(); button.disabled = false; }, RECHECK_MS);
        return result.worker
            ? `Reading ${result.queued.map(label).join(', ')}…`
            : 'Queued; the worker runs only under `just start`.';
    } catch (err) {
        button.disabled = false;
        return err.message;
    }
}

export function bindInbox() {
    byId('inbox-platform').addEventListener('change', () => loadInbox());
    byId('inbox-unread').addEventListener('change', () => loadInbox());
    byId('inbox-mark-all').addEventListener('click', async () => {
        try {
            const { ids } = await mark({ show, platform: byId('inbox-platform').value || null });
            await loadInbox();
            if (!ids.length) return;
            showUndo(`${ids.length} marked read`, async () => {
                await mark({ ids, unread: true });
                await loadInbox();
            });
        } catch (err) {
            say(err.message, 'error');
        }
    });
    const refresh = byId('inbox-refresh');
    refresh.addEventListener('click', async () => say(await checkNow(refresh, loadInbox)));
}
