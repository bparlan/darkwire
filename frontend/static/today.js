// frontend/static/today.js
//
// The Today page (M37S1): what needs the operator, what posts next, what went
// out. The cards come with the left panel's poll (/api/rail), so both always
// say the same; the posts are read from /api/today when the page opens and
// again after REFRESH_MS while it stays open.

import { getJSON } from './api.js';
import { platformIcon } from './icons.js';
import { MODE_TONES, PLATFORM_LABELS, modeWord, openView } from './shared.js';

const REFRESH_MS = 5 * 60 * 1000;
const MODE_NOTES = {
    live: 'Approved texts post by themselves.',
    dry: 'Nothing is posted. The times below are what would go out.',
    off: 'The scheduler does nothing.',
};

let rail = null;
let readAt = 0;
let loading = false;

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

export function needCard(card) {
    const item = el('li', null, `need need--${card.level}`);
    const text = el('div', null, 'need-text');
    text.append(el('strong', card.title), el('span', card.detail, 'muted'));
    item.append(text);
    if (card.view) {
        const button = el('button', card.action);
        button.type = 'button';
        button.setAttribute('aria-label', `${card.action}: ${card.title}`);
        button.addEventListener('click', () => openView(card.view, { card: card.key }));
        item.append(button);
    }
    return item;
}

function renderNeeds() {
    if (!rail) return;
    const mode = rail.mode?.value || 'off';
    const note = byId('today-mode');
    note.textContent = `${modeWord(mode)} · ${MODE_NOTES[mode] || ''}`;
    note.dataset.tone = MODE_TONES[mode] || 'muted';
    const list = byId('today-needs');
    if (rail.needs.length) {
        list.replaceChildren(...rail.needs.map(needCard));
        return;
    }
    const until = rail.quiet_until ? ` until ${timeText(rail.quiet_until, rail.timezone)}` : '';
    list.replaceChildren(el('li', `All set${until}.`, 'today-all-set'));
}

function row(platform, at, timezone, title, text, url) {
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

function renderPosts(data) {
    const note = byId('today-next-note');
    const picks = data.next || [];
    const live = data.mode === 'live' && data.publish_enabled;
    if (data.next_error) note.textContent = data.next_error;
    else if (!picks.length) note.textContent = 'Nothing approved is due in the next 7 days.';
    else note.textContent = live ? 'These go out by themselves.' : 'These would go out once the mode is live.';
    byId('today-next').replaceChildren(...picks.map(
        (pick) => row(pick.platform, pick.at, data.timezone, pick.idea_topic, pick.excerpt),
    ));
    const posted = data.posted.map(
        (post) => row(post.platform, post.posted_at, data.timezone, '', post.text, post.url),
    );
    byId('today-posted').replaceChildren(
        ...(posted.length ? posted : [el('li', 'Nothing went out.', 'muted')]),
    );
}

export async function loadToday() {
    renderNeeds();
    if (loading) return;
    loading = true;
    try {
        renderPosts(await getJSON('/api/today'));
        readAt = Date.now();
    } catch (err) {
        byId('today-next-note').textContent = `Could not load the posts: ${err.message}`;
    } finally {
        loading = false;
    }
}

export function bindToday() {
    document.addEventListener('autonomedia:rail', (event) => {
        rail = event.detail;
        if (byId('view-today').hidden) return;
        renderNeeds();
        if (Date.now() - readAt > REFRESH_MS) loadToday();
    });
}
