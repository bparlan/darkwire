// frontend/static/rail.js
//
// The left panel's live state: one GET /api/rail every 20 s, skipped while the
// tab is hidden and refreshed the moment it becomes visible again. The server
// decides every signal; this module only renders what it is given.

import { getJSON } from './api.js';
import { platformIcon } from './icons.js';
import { MODE_TONES, PLATFORM_LABELS, modeWord, openView } from './shared.js';

const POLL_MS = 20000;
const NEEDS_SHOWN = 3;
// Said only when the scheduler is not simply running.
const SCHEDULER_LABELS = {
    stale: 'The scheduler went silent',
    stopped: 'The scheduler is stopped',
    never: 'The scheduler has not started',
};
const TURNED_OFF = 'turned off'; // the server's reason, in rail.py
const SIGNAL_WORDS = { green: 'ready', amber: 'check', red: 'blocked', grey: 'not posting' };

let timezone;
let timer = null;
let inFlight = null;
let followUp = null;

function byId(id) {
    return document.getElementById(id);
}

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function formatter(options) {
    try {
        return new Intl.DateTimeFormat('en-GB', { ...options, timeZone: timezone || undefined });
    } catch {
        return new Intl.DateTimeFormat('en-GB', options); // unknown zone: browser's own
    }
}

function clock(iso) {
    if (!iso) return '—';
    return formatter({ hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(iso));
}

function when(iso, now) {
    if (!iso) return '—';
    const at = new Date(iso);
    const sameDay = formatter({ dateStyle: 'short' }).format(at)
        === formatter({ dateStyle: 'short' }).format(now);
    if (sameDay) return clock(iso);
    return `${formatter({ day: '2-digit', month: 'short' }).format(at)} ${clock(iso)}`;
}

// One line of the panel that opens a page.
function lineButton(className, title, open) {
    const button = el('button', className);
    button.type = 'button';
    button.title = title;
    button.addEventListener('click', open);
    return button;
}

function renderMode(data) {
    const node = byId('live-mode');
    node.replaceChildren();
    const mode = data.mode?.value || 'off';
    const value = lineButton('live-mode-button status-value', 'Change the mode on Today', () => openView('today'));
    const locked = mode === 'live' && data.publish_enabled === false;
    value.textContent = modeWord(mode, data.publish_enabled);
    value.dataset.tone = locked ? 'warn' : MODE_TONES[mode] || 'muted';
    node.append(value);
    if (data.safe_mode) {
        const badge = el('span', 'live-badge', 'SAFE MODE');
        badge.title = 'AUTONOMEDIA_SAFE_MODE is on: nothing is posted. Set it to 0, then restart, or redeploy on a server';
        node.append(' ', badge);
    }
    // Two copies look the same: say which machine this one runs on.
    if (data.moved || data.place) node.append(' ', el('span', 'live-badge', data.moved ? 'MOVED' : data.place.toUpperCase()));
    node.title = `${mode === 'dry' || locked ? 'nothing is posted; ' : ''}`
        + `mode from ${data.mode?.source || 'default'}; v${data.version}`
        + (data.launched_by === 'launchd' ? '; started at login' : '; started by hand');
}

// Posting windows (P5.1): open until when, or when the next one opens.
function renderWindow(data, now) {
    const node = byId('live-window');
    const window_ = data.window;
    if (!window_ || window_.always) {
        node.textContent = '';
        return;
    }
    node.textContent = window_.open
        ? `Posting time until ${clock(window_.closes_at)}`
        : `Next posting time ${when(window_.opens_at, now)}`;
    node.title = `posting windows ${window_.windows} (${window_.timezone})`;
}

function renderScheduler(data) {
    const scheduler = data.scheduler || {};
    const node = byId('live-scheduler');
    const problem = SCHEDULER_LABELS[scheduler.state];
    node.hidden = !problem;
    node.textContent = problem || '';

    const lines = [];
    if (scheduler.halted) lines.push(`Halted: ${scheduler.halted}`);
    for (const [platform, why] of Object.entries(scheduler.platform_halts || {})) {
        lines.push(`${platform} halted: ${why}`);
    }
    const halt = byId('live-halt');
    halt.hidden = lines.length === 0;
    halt.replaceChildren(...lines.map((line) => el('span', 'live-halt-line', line)));
}

function renderNeeds(data) {
    const cards = data.needs || [];
    const list = byId('live-needs');
    const metric = byId('status-today');
    metric.textContent = String(cards.length);
    metric.dataset.tone = cards.length ? 'warn' : 'ok';
    if (!cards.length) {
        list.replaceChildren(el('li', 'live-note', data.quiet_until
            ? `All set until ${when(data.quiet_until, new Date(data.now))}` : 'All set'));
        return;
    }
    list.replaceChildren(...cards.slice(0, NEEDS_SHOWN).map((card) => {
        const row = el('li', `live-event live-event--${card.level}`);
        const button = lineButton('live-alert', card.detail, () => openView(card.view || 'today', { card: card.key }));
        button.textContent = card.title;
        button.dataset.card = card.key;
        row.append(button);
        return row;
    }));
    if (cards.length > NEEDS_SHOWN) {
        const row = el('li', 'live-event');
        const more = lineButton('live-alert live-more', 'Open Today', () => openView('today'));
        more.textContent = `+${cards.length - NEEDS_SHOWN} more`;
        row.append(more);
        list.append(row);
    }
}

function renderNext(data, now) {
    const posts = data.next_posts || [];
    if (!posts.length) {
        byId('live-next').replaceChildren(el('li', 'live-note', 'Nothing is due'));
        return;
    }
    byId('live-next').replaceChildren(...posts.map((post) => {
        const row = el('li', 'live-post');
        const name = PLATFORM_LABELS[post.platform] || post.platform;
        const topic = post.idea_topic || post.idea_id;
        const mark = el('span', 'live-mark');
        mark.append(platformIcon(post.platform), el('span', 'sr-only', name));
        row.title = `${name}: ${topic}`;
        row.append(el('time', 'live-time', when(post.at, now)), mark, el('span', 'live-topic', topic));
        return row;
    }));
}

function renderReplies(data) {
    const replies = data.replies || [];
    byId('live-replies-block').hidden = !replies.length;
    byId('live-replies').replaceChildren(...replies.map((reply) => {
        const row = el('li', 'live-event');
        const name = PLATFORM_LABELS[reply.platform] || reply.platform;
        const button = lineButton('live-alert live-reply', reply.text, () => openView('inbox', { item: reply.id }));
        button.append(el('strong', null, reply.author), ` on ${name} “${reply.text}”`);
        row.append(button);
        return row;
    }));
}

function renderPlatforms(data) {
    const list = byId('live-platforms');
    list.replaceChildren();
    // Locked, every tile is grey whatever its connection: say so in words.
    const locked = byId('live-locked');
    const on = (data.platforms || []).filter((item) => item.reason !== TURNED_OFF);
    const connected = on
        .filter((item) => !['uninitialized', 'expired'].includes(item.session)).length;
    locked.hidden = data.publish_enabled !== false;
    locked.textContent = locked.hidden
        ? '' : `${connected} of ${on.length} turned on are connected. Grey because publishing is locked.`;
    // One tile per platform: the icon carries the signal colour, the line
    // under it today's posts against the cap; the reason is in the tooltip.
    for (const item of data.platforms || []) {
        const row = el('li', 'live-platform');
        row.dataset.signal = item.signal;
        row.dataset.platform = item.platform;
        const button = lineButton(
            'live-platform-button',
            `${item.label}: ${SIGNAL_WORDS[item.signal] || item.signal} (${item.reason})`
                + ` · ${item.today}/${item.cap ?? '—'} today`,
            () => openView('platforms', { platform: item.platform }),
        );
        const name = el('span', 'sr-only', `${item.label}, ${SIGNAL_WORDS[item.signal] || item.signal}, ${item.reason},`);
        const off = item.reason === TURNED_OFF;
        const usage = el('span', 'live-usage', off ? 'off' : `${item.today}/${item.cap ?? '—'}`);
        if (!off) usage.setAttribute('aria-label', `${item.today} of ${item.cap ?? 'no'} posts today`);
        button.append(platformIcon(item.platform), name, usage);
        row.append(button);
        list.append(row);
    }
}

// The nav's Review count follows the same poll, so it is right before the
// Review page is opened (the page refreshes it again when it loads).
function renderNavCounts(data) {
    const metric = byId('status-reviewq');
    const count = data.counts?.review_ideas; // ideas, one step each
    if (!metric || count == null) return;
    metric.textContent = String(count);
    metric.dataset.tone = count ? 'warn' : 'ok';
    const inbox = byId('status-inbox');
    const unread = data.counts?.inbox_unread;
    if (inbox && unread != null) {
        inbox.textContent = String(unread);
        inbox.dataset.tone = unread ? 'warn' : 'muted';
    }
    const suggestions = byId('status-suggestions');
    const open = data.counts?.suggestions_open;
    if (suggestions && open != null) {
        suggestions.textContent = String(open);
        suggestions.dataset.tone = open ? 'warn' : 'muted';
    }
}

function render(data) {
    timezone = data.timezone;
    renderNavCounts(data);
    const now = new Date(data.now);
    renderMode(data);
    renderWindow(data, now);
    renderScheduler(data);
    renderNeeds(data);
    renderNext(data, now);
    renderPlatforms(data);
    renderReplies(data);
    byId('live-updated').textContent = `Updated ${clock(data.now)}`;
    byId('live-updated').dataset.tone = 'muted';
    // The page-wide halt banners follow the same poll (app.js listens).
    document.dispatchEvent(new CustomEvent('autonomedia:rail', { detail: data }));
}

export async function refreshRail() {
    if (!byId('rail-live')) return;
    if (inFlight) {
        // The request on the wire may have been read before the change that
        // asked for this refresh (a halt, a publish), so one more runs after
        // it; every caller meanwhile shares that follow-up.
        followUp ??= inFlight.then(() => {
            followUp = null;
            return refreshRail();
        });
        return followUp;
    }
    inFlight = (async () => {
        try {
            const data = await getJSON('/api/rail');
            window.ownwireTheme.set(data.theme);
            render(data);
        } catch (err) {
            const updated = byId('live-updated');
            updated.textContent = `Update failed: ${err.message}`;
            updated.dataset.tone = 'error';
        } finally {
            inFlight = null;
        }
    })();
    return inFlight;
}

// The wordmark fills the panel exactly (10 px from each edge): measured,
// because a CSS guess depends on the font the system picks.
export function fitWordmark() {
    const brand = document.querySelector('.rail-brand');
    const box = brand?.parentElement;
    if (!brand || !box || !box.clientWidth) return;
    brand.style.fontSize = '100px';
    const width = brand.getBoundingClientRect().width;
    if (width) brand.style.fontSize = `${(100 * box.clientWidth) / width}px`;
}

export function startRail() {
    fitWordmark();
    document.fonts?.ready.then(fitWordmark);
    window.addEventListener('resize', fitWordmark);
    refreshRail();
    if (timer === null) {
        timer = setInterval(() => {
            if (!document.hidden) refreshRail();
        }, POLL_MS);
    }
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden) refreshRail();
    });
    // For tests and the console: refresh without waiting for the next poll.
    window.autonomediaRail = { refresh: refreshRail };
}
