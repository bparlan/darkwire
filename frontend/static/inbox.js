// frontend/static/inbox.js
//
// The Inbox view and the Stats page's Engagement card. Both show what the
// `engagement` job read through the official APIs; "Check now" queues a fresh
// read. Items open on their platform: Darkwire never replies for you.

import { getJSON, sendJSON } from './api.js';

const PLATFORM_LABELS = {
    mastodon: 'Mastodon',
    bluesky: 'Bluesky',
    threads: 'Threads',
    x: 'X',
    linkedin: 'LinkedIn',
    facebook_pages: 'Facebook Page',
    farcaster: 'Farcaster',
    nostr: 'Nostr',
    lens: 'Lens',
};
const KIND_LABELS = { reply: 'replied', mention: 'mentioned you', quote: 'quoted you' };
const METRICS = ['likes', 'reposts', 'replies', 'quotes', 'views'];
const RECHECK_MS = 4000;

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function label(platform) {
    return PLATFORM_LABELS[platform] || platform;
}

function when(iso) {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    const minutes = Math.round((Date.now() - date.getTime()) / 60000);
    if (minutes < 1) return 'just now';
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 48) return `${hours} h ago`;
    return date.toLocaleDateString();
}

function safeLink(url, text) {
    if (!/^https?:\/\//i.test(url || '')) return el('span', text);
    const link = el('a', text);
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
}

function postJson(url, payload) {
    return sendJSON('POST', url, payload ?? {});
}

function renderSources(sources) {
    const list = document.getElementById('engagement-sources');
    if (!list) return;
    if (!sources.length) {
        list.replaceChildren(el('li', 'No platform has API credentials in .env yet.', 'muted'));
        return;
    }
    list.replaceChildren(...sources.map((source) => {
        const item = el('li');
        item.append(el('strong', label(source.platform)), ' ');
        if (!source.at) {
            item.append(el('span', 'not read yet', 'muted'));
            return item;
        }
        item.append(el('span', `read ${when(source.at)}`, 'muted'));
        for (const error of source.errors || []) {
            item.append(el('span', error, 'engagement-error'));
        }
        return item;
    }));
}

function setNavCount(unread) {
    const metric = document.getElementById('status-inbox');
    if (!metric || unread == null) return;
    metric.textContent = String(unread);
    metric.dataset.tone = unread ? 'warn' : 'muted';
}

function inboxItem(item) {
    const row = el('li', null, `inbox-item${item.read_at ? '' : ' inbox-item--unread'}`);
    const head = el('div', null, 'inbox-head');
    const who = el('strong', item.author_name || item.author);
    head.append(
        el('span', label(item.platform), 'inbox-platform'),
        who,
        el('span', item.author_name ? item.author : '', 'muted'),
        el('span', KIND_LABELS[item.kind] || item.kind),
        el('span', when(item.published_at || item.fetched_at), 'muted'),
    );
    const text = el('p', item.text || '(no text)', 'inbox-text');
    const actions = el('div', null, 'inbox-actions');
    actions.append(safeLink(item.url, 'Open'));
    if (item.post_url) actions.append(safeLink(item.post_url, 'Your post'));
    const toggle = el('button', item.read_at ? 'Mark unread' : 'Mark read');
    toggle.type = 'button';
    toggle.addEventListener('click', async () => {
        toggle.disabled = true;
        try {
            const result = await postJson('/api/inbox/read', {
                ids: [item.id], unread: Boolean(item.read_at),
            });
            setNavCount(result.unread);
            await loadInbox();
        } catch (err) {
            toggle.disabled = false;
            document.getElementById('inbox-summary').textContent = err.message;
        }
    });
    actions.append(toggle);
    row.append(head, text, actions);
    return row;
}

export async function loadInbox() {
    const summary = document.getElementById('inbox-summary');
    const platform = document.getElementById('inbox-platform');
    const unreadOnly = document.getElementById('inbox-unread').checked;
    const params = new URLSearchParams();
    if (platform.value) params.set('platform', platform.value);
    if (unreadOnly) params.set('unread', 'true');
    try {
        const data = await getJSON(`/api/inbox?${params}`);
        renderSources(data.sources || []);
        const chosen = platform.value;
        platform.replaceChildren(
            el('option', 'All'),
            ...(data.sources || []).map((s) => {
                const option = el('option', label(s.platform));
                option.value = s.platform;
                return option;
            }),
        );
        platform.firstChild.value = '';
        platform.value = chosen;
        setNavCount(data.unread);
        const items = data.items || [];
        summary.textContent = items.length
            ? `${data.unread} unread · ${items.length} shown`
            : (unreadOnly ? 'Nothing unread.' : 'No replies, mentions or quotes yet.');
        summary.dataset.tone = data.unread ? 'warn' : 'muted';
        document.getElementById('inbox-list').replaceChildren(...items.map(inboxItem));
    } catch (err) {
        summary.textContent = `Inbox failed to load: ${err.message}`;
        summary.dataset.tone = 'error';
    }
}

async function checkNow(button, reload) {
    button.disabled = true;
    try {
        const result = await postJson('/api/engagement/refresh');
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
    document.getElementById('inbox-platform')?.addEventListener('change', loadInbox);
    document.getElementById('inbox-unread')?.addEventListener('change', loadInbox);
    document.getElementById('inbox-mark-all')?.addEventListener('click', async () => {
        const result = await postJson('/api/inbox/read', {});
        setNavCount(result.unread);
        await loadInbox();
    });
    const refresh = document.getElementById('inbox-refresh');
    refresh?.addEventListener('click', async () => {
        document.getElementById('inbox-summary').textContent = await checkNow(refresh, loadInbox);
    });
}

// --- Stats: Engagement card ---------------------------------------------------
function numberCell(value) {
    return el('td', value == null ? '·' : value, value ? 'stats-hit' : 'muted');
}

export async function loadEngagement(days) {
    const note = document.getElementById('engagement-note');
    try {
        const data = await getJSON(`/api/engagement?days=${encodeURIComponent(days || 30)}`);
        const totals = Object.entries(data.totals || {});
        document.getElementById('engagement-totals').replaceChildren(
            ...totals.map(([platform, sums]) => {
                const row = el('tr');
                const head = el('th', label(platform));
                head.scope = 'row';
                row.append(head, el('td', sums.posts), ...METRICS.map((m) => numberCell(sums[m])));
                return row;
            }),
        );
        document.getElementById('engagement-posts').replaceChildren(
            ...(data.posts || []).map((post) => {
                const row = el('tr');
                const text = (post.text || '').replace(/\s+/g, ' ').slice(0, 80);
                const cell = el('td');
                cell.append(safeLink(post.url, text || post.url || '(post)'));
                row.append(
                    el('td', when(post.posted_at), 'muted'),
                    el('td', label(post.platform)),
                    cell,
                    ...METRICS.map((m) => numberCell(post[m])),
                );
                return row;
            }),
        );
        const sources = data.sources || [];
        const errors = sources.flatMap((s) => (s.errors || []).map((e) => `${label(s.platform)}: ${e}`));
        if (!sources.length) {
            note.textContent = 'No platform has API credentials in .env yet, so no numbers are read.';
        } else if (errors.length) {
            note.textContent = `Last read incomplete — ${errors.join(' · ')}`;
        }
    } catch (err) {
        note.textContent = `Engagement failed to load: ${err.message}`;
    }
}

export async function refreshEngagement(event) {
    const button = event.currentTarget;
    const days = document.getElementById('stats-days').value || '30';
    document.getElementById('engagement-note').textContent = await checkNow(
        button, () => loadEngagement(days),
    );
}
