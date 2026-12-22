// frontend/static/rail.js
//
// The left panel's live state: one GET /api/rail every 20 s, skipped while the
// tab is hidden and refreshed the moment it becomes visible again. The server
// decides every signal; this module only renders what it is given.

import { getJSON } from './api.js';
import { platformIcon } from './icons.js';

const POLL_MS = 20000;
const ALERTS_SHOWN = 4;
const EVENTS_SHOWN = 3;
const SCHEDULER_LABELS = {
    running: ['running', 'ok'],
    stale: ['stale', 'error'],
    stopped: ['stopped', 'warn'],
    never: ['not started', 'muted'],
};
const SIGNAL_WORDS = { green: 'ready', amber: 'check', red: 'blocked', grey: 'off' };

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

function ago(seconds) {
    if (seconds == null) return '';
    if (seconds < 90) return `${seconds}s ago`;
    if (seconds < 5400) return `${Math.round(seconds / 60)}m ago`;
    return `${Math.round(seconds / 3600)}h ago`;
}

function renderMode(data) {
    const node = byId('live-mode');
    node.replaceChildren();
    const mode = String(data.mode?.value || 'off').toUpperCase();
    const tone = mode === 'LIVE' ? 'warn' : mode === 'DRY' ? 'ok' : 'muted';
    const value = el('span', 'status-value', mode);
    value.dataset.tone = tone;
    node.append(value);
    if (data.safe_mode) {
        const badge = el('span', 'live-badge', 'SAFE MODE');
        badge.title = 'AUTONOMEDIA_SAFE_MODE is set: publishing stays off';
        node.append(' ', badge);
    }
    node.title = `mode from ${data.mode?.source || 'default'}; v${data.version}`
        + (data.launched_by === 'launchd' ? '; started at login' : '; started by hand');
}

// Posting windows (P5.1): open until when, or when the next one opens.
function renderWindow(data, now) {
    const node = byId('live-window');
    const window_ = data.window;
    if (!window_) {
        node.textContent = '—';
        node.dataset.tone = 'muted';
        return;
    }
    if (window_.always) {
        node.textContent = 'any time';
        node.dataset.tone = 'muted';
    } else if (window_.open) {
        node.textContent = `open until ${clock(window_.closes_at)}`;
        node.dataset.tone = 'ok';
    } else {
        node.textContent = `opens ${when(window_.opens_at, now)}`;
        node.dataset.tone = 'muted';
    }
    node.title = `posting windows ${window_.windows} (${window_.timezone})`;
}

function renderScheduler(data) {
    const scheduler = data.scheduler || {};
    const [label, tone] = SCHEDULER_LABELS[scheduler.state] || ['unknown', 'muted'];
    const node = byId('live-scheduler');
    node.textContent = label;
    node.dataset.tone = tone;
    const detail = [];
    if (scheduler.loop && scheduler.state !== 'never') detail.push(`loop ${scheduler.loop}`);
    if (scheduler.age_seconds != null) detail.push(`beat ${ago(scheduler.age_seconds)}`);
    byId('live-scheduler-detail').textContent = detail.join(' · ');

    const lines = [];
    if (scheduler.halted) lines.push(`Halted: ${scheduler.halted}`);
    for (const [platform, why] of Object.entries(scheduler.platform_halts || {})) {
        lines.push(`${platform} halted: ${why}`);
    }
    const halt = byId('live-halt');
    halt.hidden = lines.length === 0;
    halt.replaceChildren(...lines.map((line) => el('span', 'live-halt-line', line)));
}

function renderNext(data, now) {
    const node = byId('live-next');
    node.replaceChildren();
    const next = data.next_up;
    if (!next) {
        node.textContent = 'nothing approved';
        return;
    }
    node.append(el('span', 'live-strong', `${next.platform} · ${when(next.at, now)}`));
    const topic = el('span', 'live-topic', next.idea_topic || next.idea_id);
    topic.title = next.idea_topic || '';
    node.append(topic);
    if (!next.eligible && next.blocked_reason) {
        node.append(el('span', 'live-note', next.blocked_reason));
    }
}

function renderPlatforms(data) {
    const list = byId('live-platforms');
    list.replaceChildren();
    // One tile per platform: the icon carries the signal colour, the line
    // under it today's posts against the cap; the reason is in the tooltip.
    for (const item of data.platforms || []) {
        const row = el('li', 'live-platform');
        row.dataset.signal = item.signal;
        row.dataset.platform = item.platform;
        row.title = `${item.label}: ${SIGNAL_WORDS[item.signal] || item.signal} (${item.reason})`
            + ` · ${item.today}/${item.cap ?? '—'} today`;
        row.addEventListener('click', () => {
            document.querySelector('.nav-item[data-view="platforms"]')?.click();
        });
        const name = el('span', 'sr-only', `${item.label}, ${SIGNAL_WORDS[item.signal] || item.signal}, ${item.reason},`);
        const usage = el('span', 'live-usage', `${item.today}/${item.cap ?? '—'}`);
        usage.setAttribute('aria-label', `${item.today} of ${item.cap ?? 'no'} posts today`);
        row.append(platformIcon(item.platform), name, usage);
        list.append(row);
    }
}

function renderCounts(data) {
    const counts = data.counts || {};
    const node = byId('live-counts');
    node.replaceChildren();
    const cells = [
        ['To review', counts.review_ideas, (n) => (n > 0 ? 'warn' : 'ok')],
        ['Queue', counts.approved_queue, (n) => (n > 0 ? 'neutral' : 'warn')],
        ['Overdue', counts.recurring_overdue, (n) => (n > 0 ? 'error' : 'ok')],
        // Variants the rewrite reserve still has to write (P4.1).
        ['Reserve', counts.reserve_missing, (n) => (n > 0 ? 'warn' : 'ok')],
        ['Runway', counts.runway_days, (n) => (n < 7 ? 'warn' : 'ok')],
    ];
    for (const [label, value, toneOf] of cells) {
        const cell = el('div', 'live-count');
        const number = el('span', 'status-value', value == null ? '—' : String(value));
        number.dataset.tone = value == null ? 'muted' : toneOf(value);
        cell.append(el('span', 'live-key', label), number);
        if (value == null) cell.title = 'arrives in a later phase';
        node.append(cell);
    }
}

function eventRow(event, now) {
    const row = el('li', `live-event live-event--${event.level}`);
    row.append(el('time', 'live-time', when(event.ts, now)));
    const text = [event.summary];
    if (event.platform) text.unshift(event.platform);
    const reason = event.data?.reason || event.data?.error;
    if (reason) text.push(`(${reason})`);
    row.append(el('span', 'live-event-text', text.join(' · ')));
    // The row is clipped to the panel: the tooltip has the whole text.
    row.title = `${text.join(' · ')}\n${event.kind} at ${event.ts}`;
    return row;
}

// One active alert rule (alerts.py): a button that opens the page that fixes it.
function alertRow(alert) {
    const row = el('li', `live-event live-event--${alert.level}`);
    const button = el('button', 'live-alert', alert.title);
    button.type = 'button';
    button.dataset.rule = alert.rule;
    const shown = alert.items.slice(0, 5).map((item) => `${item.idea_id} ${item.topic}`);
    if (alert.items.length > 5) shown.push(`+${alert.items.length - 5} more`);
    button.title = [alert.detail, ...shown].join('\n');
    button.addEventListener('click', () => {
        document.querySelector(`.nav-item[data-view="${alert.view}"]`)?.click();
    });
    row.append(button);
    return row;
}

function renderEvents(data, now) {
    const alerts = data.alerts || [];
    byId('live-alerts-block').hidden = alerts.length === 0;
    byId('live-alerts').replaceChildren(...alerts.slice(0, ALERTS_SHOWN).map(alertRow));
    if (alerts.length > ALERTS_SHOWN) {
        byId('live-alerts').append(el('li', 'live-note', `+${alerts.length - ALERTS_SHOWN} more`));
    }
    const incidents = data.incidents || [];
    byId('live-incidents-block').hidden = incidents.length === 0;
    byId('live-incidents').replaceChildren(...incidents.slice(0, EVENTS_SHOWN).map((e) => eventRow(e, now)));
    if (incidents.length > EVENTS_SHOWN) {
        byId('live-incidents').append(el('li', 'live-note', `+${incidents.length - EVENTS_SHOWN} more in 24 h`));
    }
    const activity = data.activity || [];
    byId('live-activity').replaceChildren(
        ...(activity.length
            ? activity.slice(0, EVENTS_SHOWN).map((e) => eventRow(e, now))
            : [el('li', 'live-note', 'no events yet')]),
    );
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
    renderNext(data, now);
    renderPlatforms(data);
    renderCounts(data);
    renderEvents(data, now);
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
            render(await getJSON('/api/rail'));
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
