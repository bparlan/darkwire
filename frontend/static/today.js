// frontend/static/today.js
//
// The Today page (M37S1): what needs the operator, what posts next, what went
// out. The cards come with the left panel's poll (/api/rail), so both always
// say the same; the posts are read from /api/today when the page opens and
// again after REFRESH_MS while it stays open.

import { getJSON, sendJSON } from './api.js';
import { helped } from './help.js';
import { platformIcon } from './icons.js';
import { MODE_TONES, PLATFORM_LABELS, openView } from './shared.js';
import { setContentState } from './contents.js';
import { loadQuestion } from './questions.js';
import { refreshRail } from './rail.js';
import { markMode, setSchedulerMode } from './scheduler.js';
import { noticeAction } from './ui.js';
import { showUndo } from './undo.js';

const REFRESH_MS = 5 * 60 * 1000;
const MODE_NOTES = {
    live: 'Approved texts post by themselves.',
    dry: 'Nothing is posted. The times below are what would go out.',
    off: 'The scheduler does nothing.',
};

let rail = null;
let readAt = 0;
let loading = false;
let again = false; // a change asked for a fresh read while one was running
let ahead = null; // the next posts, as last read; null while they are not known
let timezone;

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function byId(id) {
    return document.getElementById(id);
}

function timeText(iso, timezone) {
    const options = { hour: '2-digit', minute: '2-digit', hour12: false };
    const day = { weekday: 'short', day: '2-digit', month: 'short' };
    const at = new Date(iso);
    const format = (parts) => {
        try {
            return new Intl.DateTimeFormat('en-GB', { ...parts, timeZone: timezone }).format(at);
        } catch {
            return new Intl.DateTimeFormat('en-GB', parts).format(at); // unknown zone
        }
    };
    const today = new Intl.DateTimeFormat('en-GB', day).format(new Date());
    return format(day) === today ? format(options) : format({ ...day, ...options });
}

async function setTimezone(zone, button) {
    button.disabled = true;
    try {
        await sendJSON('PUT', '/api/settings', { values: { timezone: zone } });
        showUndo(`Timezone set to ${zone}`, async () => {
            await sendJSON('DELETE', '/api/settings/timezone');
            refreshRail();
            await loadToday(true);
        });
        refreshRail();
        await loadToday(true);
    } catch (err) {
        await noticeAction({ title: 'The timezone was not set', message: err.message });
        button.disabled = false;
    }
}

// Asked once: until then every time is UTC. The browser knows the answer.
function timezoneButtons() {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
    const use = helped(el('button', `Use ${zone}`, 'primary'), 'today.timezone');
    use.type = 'button';
    use.addEventListener('click', () => setTimezone(zone, use));
    const other = helped(el('button', 'Another one'), 'today.other-timezone');
    other.type = 'button';
    other.addEventListener('click', () => openView('settings', { item: 'timezone' }));
    return [use, other];
}

export function needCard(card) {
    const item = el('li', null, `need need--${card.level}`);
    const text = el('div', null, 'need-text');
    text.append(el('strong', card.title), el('span', card.detail, 'muted'));
    item.append(text);
    if (card.key === 'timezone') {
        const buttons = el('div', null, 'row-actions');
        buttons.append(...timezoneButtons());
        item.append(buttons);
    } else if (card.view) {
        const button = el('button', card.action);
        button.type = 'button';
        button.setAttribute('aria-label', `${card.action}: ${card.title}`);
        button.addEventListener('click', () => openView(card.view, { card: card.key }));
        item.append(button);
    }
    return item;
}

// The one mode switch of the dashboard; app.js wires the buttons.
function renderMode() {
    const mode = rail.mode?.value || 'off';
    markMode(mode);
    const note = byId('today-mode');
    const blocked = whyNothingPosts();
    const elsewhere = rail.mode?.source === 'other_place' && 'Live was switched on at another machine. Here it is a rehearsal until you go live yourself.';
    note.textContent = rail.moved ? blocked : elsewhere || (mode === 'live' && blocked ? blocked : MODE_NOTES[mode] || '');
    note.dataset.tone = mode === 'live' && blocked ? 'warn' : MODE_TONES[mode] || 'muted';
}

// What keeps live mode from posting anything at all, or ''.
function whyNothingPosts() {
    if (rail?.safe_mode) return 'Safe mode is on: nothing is posted. Set AUTONOMEDIA_SAFE_MODE=0, then restart, or redeploy on a server.';
    if (rail?.moved) return 'This copy has moved to another machine: nothing is posted from here.';
    if (rail && !rail.publish_enabled) return 'Publishing is switched off in Settings: nothing is posted.';
    return '';
}

// What going live would do first, for the question before the switch.
function whatLiveDoes() {
    const blocked = whyNothingPosts();
    if (blocked) return blocked;
    // Not worked out yet is not the same as nothing: a post may be due this minute.
    const next = ahead ?? rail?.next_posts ?? [];
    if (!next.length) {
        return ahead ? 'Nothing is due in the next 7 days.'
            : 'The next posts are still being worked out; one may go out at once.';
    }
    const [first] = next;
    const name = PLATFORM_LABELS[first.platform] || first.platform;
    return `First: ${first.idea_topic} on ${name}, ${timeText(first.at, timezone)}.`;
}

function renderNeeds() {
    if (!rail) return;
    renderMode();
    const list = byId('today-needs');
    if (rail.needs.length) {
        list.replaceChildren(...rail.needs.map(needCard));
        return;
    }
    const until = rail.quiet_until ? ` until ${timeText(rail.quiet_until, rail.timezone)}` : '';
    list.replaceChildren(el('li', `All set${until}.`, 'today-all-set'));
}

function row(platform, at, title, text, url) {
    const item = el('li', null, 'timeline-item');
    const when = el('time', timeText(at, timezone), 'timeline-when');
    when.dateTime = at;
    const mark = el('span', null, 'timeline-platform');
    const name = PLATFORM_LABELS[platform] || platform;
    mark.title = name;
    mark.append(platformIcon(platform), el('span', name, 'sr-only'));
    item.append(when, mark, el('span', title, 'timeline-what'));
    if (url && /^https?:\/\//i.test(url)) {
        const link = el('a', 'open post', 'timeline-link');
        link.href = url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        item.append(link);
    }
    if (text) item.append(el('p', text, 'timeline-excerpt muted'));
    return item;
}

// Hold one post back; it stays approved. The times after it move up.
function pauseButton(pick) {
    const what = `${pick.idea_topic} on ${PLATFORM_LABELS[pick.platform] || pick.platform}`;
    const button = el('button', 'Pause', 'post-pause');
    button.type = 'button';
    button.setAttribute('aria-label', `Pause ${what}`);
    button.addEventListener('click', () => setContentState(
        pick.content_id, 'pause', button, () => loadToday(true), what,
    ));
    return button;
}

function renderPosts(data) {
    const note = byId('today-next-note');
    const picks = data.next || [];
    ahead = data.next_error ? null : picks;
    timezone = data.timezone;
    const live = data.mode === 'live' && data.publish_enabled;
    if (data.next_error) note.textContent = data.next_error;
    else if (!picks.length) note.textContent = 'Nothing approved is due in the next 7 days.';
    else note.textContent = live ? 'These go out by themselves.' : 'These would go out once the mode is live.';
    byId('today-next').replaceChildren(...picks.map(
        (pick) => {
            const item = row(pick.platform, pick.at, pick.idea_topic, pick.excerpt);
            item.querySelector('.timeline-what').after(pauseButton(pick));
            return item;
        },
    ));
    const posted = data.posted.map(
        (post) => row(post.platform, post.posted_at, '', post.text, post.url),
    );
    byId('today-posted').replaceChildren(
        ...(posted.length ? posted : [el('li', 'Nothing went out.', 'muted')]),
    );
}

export async function loadToday(fresh = false) {
    renderNeeds();
    loadQuestion();
    if (loading) {
        again ||= fresh;
        return;
    }
    loading = true;
    try {
        renderPosts(await getJSON(`/api/today${fresh ? '?fresh=true' : ''}`));
        readAt = Date.now();
    } catch (err) {
        byId('today-next-note').textContent = `Could not load the posts: ${err.message}`;
    } finally {
        loading = false;
    }
    if (again) {
        again = false;
        await loadToday(true);
    } else if (fresh) {
        refreshRail(); // the panel shows the same next posts
    }
}

export function bindToday() {
    for (const button of document.querySelectorAll('[data-scheduler-mode]')) {
        button.addEventListener('click', async () => {
            await setSchedulerMode(button.dataset.schedulerMode, button, whatLiveDoes());
            loadToday();
        });
    }
    document.addEventListener('autonomedia:rail', (event) => {
        rail = event.detail;
        if (byId('view-today').hidden) return;
        renderNeeds();
        if (Date.now() - readAt > REFRESH_MS) loadToday();
    });
}
