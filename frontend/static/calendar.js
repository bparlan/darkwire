// frontend/static/calendar.js
//
// The Calendar's week (M40S1): one column per day, one row per posting window.
// The posts are the forecast's, worked out on the server. Drag a post to
// another window, or open it and write a time; it then goes out at that time,
// before anything else. Only its time changes, never its text or approval.

import { helped, tell } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { platformIcon } from './icons.js';
import { refreshRail } from './rail.js';
import { PLATFORM_LABELS, modeWord, openView } from './shared.js';
import { noticeAction } from './ui.js';
import { showUndo } from './undo.js';

const STEP_MS = 15 * 60 * 1000;
const MINUTE_MS = 60 * 1000;
const LEAD_MS = 5 * MINUTE_MS; // the soonest a post can be set to
const DRAG_TYPE = 'text/plain';

let data = null; // the week on screen
let ticket = 0; // only the newest answer renders
let week = 0;
let dragged = null; // the post on its way to another window
let open = null; // the post the time dialog is about
let late = false; // an answer came while a post was being dragged
const known = new Map(); // week → its last answer, shown at once when turning back

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

const byId = (id) => document.getElementById(id);
const labelOf = (platform) => PLATFORM_LABELS[platform] || platform;
const nameOf = (post) => `${post.idea_topic || 'Post'} on ${labelOf(post.platform)}`;

function format(iso, parts) {
    return new Intl.DateTimeFormat('en-GB', { ...parts, hour12: false, timeZone: data.timezone }).format(new Date(iso));
}

const clock = (iso) => format(iso, { hour: '2-digit', minute: '2-digit' });
const dayAndClock = (iso) => format(iso, { weekday: 'short', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });

// The value a datetime-local field wants, on the operator's clock.
function fieldValue(iso) {
    const parts = { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' };
    return new Intl.DateTimeFormat('sv-SE', { ...parts, timeZone: data.timezone }).format(new Date(iso)).replace(' ', 'T');
}

// The instant of a datetime-local value on the operator's clock.
function instantOf(value) {
    const asUtc = new Date(`${value}Z`).getTime();
    let at = asUtc;
    // Twice: the first guess may fall on the other side of a clock change.
    for (let n = 0; n < 2; n += 1) at = asUtc - (new Date(`${fieldValue(new Date(at).toISOString())}Z`).getTime() - at);
    return new Date(at).toISOString();
}

const isFixed = (post) => post.done || Boolean(post.pinned_at);

// The first quarter of an hour in a window that keeps the pauses to `others`.
function clearTime(cell, post, others) {
    const earliest = Math.max(new Date(cell.opens).getTime(), Date.now() + LEAD_MS);
    const closes = new Date(cell.closes).getTime();
    for (let at = Math.ceil(earliest / STEP_MS) * STEP_MS; at < closes; at += STEP_MS) {
        const clear = others.every((other) => {
            const same = other.platform === post.platform;
            const gap = Math.max(data.gaps.global_minutes, same ? data.gaps.platform_minutes : 0);
            return Math.abs(new Date(other.at).getTime() - at) >= gap * MINUTE_MS;
        });
        if (clear) return new Date(at).toISOString();
    }
    return null;
}

// Where nobody has to move, or else where only posts without a fixed time do.
function freeTime(cell, post) {
    const others = data.posts.filter((other) => other.content_id !== post.content_id);
    return clearTime(cell, post, others) || clearTime(cell, post, others.filter(isFixed));
}

const isOver = (cell) => new Date(cell.closes).getTime() <= Date.now() + LEAD_MS;

// Why a day takes no further post of this platform, or null.
function fullDay(day, post) {
    const cap = data.caps[post.platform];
    const fixed = data.posts.filter((other) => isFixed(other) && other.day === day
        && other.platform === post.platform && other.content_id !== post.content_id);
    if (cap === undefined || fixed.length < cap) return null;
    return `${labelOf(post.platform)} takes ${cap} ${cap === 1 ? 'post' : 'posts'} a day, and that day has ${cap === 1 ? 'one with a fixed time' : 'them'} already.`;
}

// --- moving a post ------------------------------------------------------------
// The page shows a move at once; the server saves it, works the days out again
// and answers with what really happens. Answers that a newer move has overtaken
// are not shown.
let line = Promise.resolve(); // moves go to the server one after the other
let underway = 0;

function inLine(work) {
    underway += 1;
    const done = line.then(work);
    line = done.catch(() => {}).finally(() => { underway -= 1; });
    return done;
}

function placeOf(at) {
    const when = new Date(at).getTime();
    for (const [row, { cells }] of data.rows.entries()) {
        const cell = cells.find(({ opens, closes }) => new Date(opens).getTime() <= when && when < new Date(closes).getTime());
        if (cell) return { row, day: cell.day };
    }
    return { row: null, day: fieldValue(at).slice(0, 10) };
}

// The week as it looks with this post at its new time; the others stay.
function withMove(post, at) {
    const without = (list) => list.filter((entry) => entry.content_id !== post.content_id);
    const posts = at
        ? [...without(data.posts), { ...post, done: false, url: null, at, pinned_at: at, ...placeOf(at) }]
        : data.posts.map((entry) => (entry.content_id === post.content_id ? { ...entry, pinned_at: null } : entry));
    return {
        ...data,
        posts: posts.sort((a, b) => a.at.localeCompare(b.at)),
        waiting: without(data.waiting),
        stuck: without(data.stuck),
    };
}

const shownTimes = () => Object.fromEntries(data.posts.filter((post) => !post.done).map((post) => [post.content_id, post.at]));

function display(next) {
    data = next;
    if (dragged) late = true; // never rebuild under a post in the hand
    else render();
}

function accept(answer) {
    known.clear();
    known.set(answer.week, answer);
    if (underway <= 1 && answer.week === week) display(answer);
    refreshRail();
}

// Say which posts had to go elsewhere, and why.
function tellDisplaced(displaced) {
    if (!displaced.length) return;
    const text = displaced.map((post) => `${post.idea_topic || 'A post'} ${post.at ? `goes to ${dayAndClock(post.at)}` : 'waits below'}`).join(', ');
    const cap = data.caps[displaced[0].platform];
    const why = cap === 1 ? `${labelOf(displaced[0].platform)} takes 1 post a day` : 'there was no room beside it';
    tell(`${text}: ${why}.`);
    for (const post of displaced) {
        document.querySelector(`#calendar-grid [data-content-id="${CSS.escape(post.content_id)}"]`)?.classList.add('calendar-post--moved');
    }
}

// Set, move or clear (`at` null) a post's time; it can be taken back.
function setTime(post, at) {
    const before = data;
    const shown = shownTimes();
    display(withMove(post, at));
    const sent = inLine(async () => {
        const answer = await sendJSON('POST', '/api/calendar/move', { content_id: post.content_id, at, shown, week: before.week });
        accept(answer);
        tellDisplaced(answer.displaced);
        return answer;
    });
    sent.catch(async (err) => {
        known.clear();
        if (underway <= 1) display(before);
        await noticeAction({ title: 'The time was not changed', message: err.message });
        loadCalendar();
    });
    showUndo(
        at ? `${nameOf(post)}: ${dayAndClock(at)}` : `${nameOf(post)}: ownwire chooses the time`,
        async () => {
            if (before.week === week) display(before);
            const { undo } = await sent;
            accept(await inLine(() => sendJSON('POST', '/api/calendar/undo', { times: undo, week: before.week })));
        },
    );
}

async function putInto(cell, post) {
    const full = fullDay(cell.day, post);
    const at = full ? null : freeTime(cell, post);
    if (at) setTime(post, at);
    else {
        await noticeAction({
            title: 'No room there',
            message: full || 'Other posts with a fixed time leave no gap in that window. Choose another one, or open the post and write a time.',
        });
    }
}

// --- one post -----------------------------------------------------------------
function draggable(node, post) {
    node.draggable = true;
    node.addEventListener('dragstart', (event) => {
        dragged = post;
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData(DRAG_TYPE, nameOf(post));
        document.body.classList.add('calendar-dragging');
    });
    node.addEventListener('dragend', () => {
        dragged = null;
        document.body.classList.remove('calendar-dragging');
        if (late) render();
    });
}

function mark(platform) {
    const icon = el('span', null, 'calendar-platform');
    icon.append(platformIcon(platform));
    return icon;
}

function postCard(post) {
    const card = el(post.done ? 'div' : 'button', null, 'calendar-post');
    const head = el('span', null, 'calendar-post-head');
    head.append(mark(post.platform), el('time', clock(post.at)));
    card.append(head);
    if (post.done) {
        card.classList.add('calendar-post--done');
        card.append(el('span', post.body, 'calendar-post-text'));
        card.title = `Posted on ${labelOf(post.platform)}`;
        head.append(el('span', 'posted', 'muted'));
        return card;
    }
    card.append(el('span', post.idea_topic, 'calendar-post-text'));
    card.type = 'button';
    card.title = post.body;
    helped(card, 'week.post').dataset.contentId = post.content_id;
    if (post.pinned_at) {
        card.classList.add('calendar-post--set');
        const set = el('span', 'fixed', 'calendar-set');
        set.title = 'Keeps this time. Open the post to let ownwire choose again.';
        head.append(set);
    }
    card.setAttribute('aria-label', `${nameOf(post)}, ${dayAndClock(post.at)}${post.pinned_at ? ', fixed time' : ''}`);
    card.addEventListener('click', () => openTime(post, post.at));
    draggable(card, post);
    return card;
}

// --- the grid -------------------------------------------------------------------
function dropTarget(node, cell) {
    node.addEventListener('dragover', (event) => {
        if (!dragged) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        node.classList.add('calendar-cell--over');
    });
    node.addEventListener('dragleave', () => node.classList.remove('calendar-cell--over'));
    node.addEventListener('drop', (event) => {
        event.preventDefault();
        node.classList.remove('calendar-cell--over');
        if (dragged) putInto(cell, dragged);
    });
}

function dayCell(cell, label, posts) {
    const node = el('td', null, 'calendar-cell');
    node.append(...posts.map(postCard));
    if (isOver(cell)) {
        node.classList.add('calendar-cell--over-now');
        return node;
    }
    dropTarget(node, cell);
    if (!posts.length && data.waiting.length) {
        const add = helped(el('button', '+', 'calendar-add'), 'week.add');
        add.type = 'button';
        const day = format(cell.opens, { weekday: 'long', day: 'numeric', month: 'long' });
        add.setAttribute('aria-label', `Choose a post for ${day}, ${label}`);
        add.addEventListener('click', () => openPicker(cell, `${day}, ${label}`));
        node.append(add);
    }
    return node;
}

function gridRow(label, cells) {
    const row = el('tr');
    const head = el('th', label);
    head.scope = 'row';
    row.append(head, ...cells);
    return row;
}

function renderGrid() {
    const head = el('tr');
    const corner = el('th');
    corner.append(el('span', 'Posting time', 'sr-only'));
    head.append(corner, ...data.days.map((day) => {
        const cell = el('th', new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' }).format(new Date(`${day}T12:00:00Z`)));
        cell.scope = 'col';
        if (day === data.days[0] && week === 0) cell.setAttribute('aria-current', 'date');
        return cell;
    }));
    byId('calendar-head').replaceChildren(head);
    const rows = data.rows.map((row, index) => gridRow(row.label, row.cells.map(
        (cell) => dayCell(cell, row.label, data.posts.filter((post) => post.row === index && post.day === cell.day)),
    )));
    const outside = data.posts.filter((post) => post.row === null);
    if (outside.length) {
        rows.push(gridRow('Other times', data.days.map((day) => {
            const node = el('td', null, 'calendar-cell');
            node.append(...outside.filter((post) => post.day === day).map(postCard));
            return node;
        })));
    }
    byId('calendar-body').replaceChildren(...rows);
}

// --- what is not in the grid -----------------------------------------------------
function waitingItem(entry) {
    const item = el('li', null, 'calendar-waiting-item');
    const button = helped(el('button', null, 'calendar-post'), 'week.waiting');
    button.type = 'button';
    button.title = entry.body;
    button.dataset.contentId = entry.content_id;
    const head = el('span', null, 'calendar-post-head');
    head.append(mark(entry.platform), el('span', entry.idea_topic));
    button.append(head, el('span', entry.body, 'calendar-post-text muted'));
    if (entry.pin === 'missed') button.append(el('span', `missed its time, ${dayAndClock(entry.pinned_at)}`, 'calendar-note'));
    button.setAttribute('aria-label', `Set a time for ${nameOf(entry)}`);
    button.addEventListener('click', () => openTime(entry, null));
    draggable(button, entry);
    item.append(button);
    return item;
}

function stuckItem(entry) {
    const item = el('li', null, 'calendar-stuck-item');
    // "set for its own time" is no obstacle: then the limits leave no room.
    const why = !entry.why || entry.why.startsWith('set for its own time')
        ? 'the daily limit or a gap leaves no room then' : entry.why;
    const button = helped(el('button', 'Change'), 'week.post');
    button.type = 'button';
    button.setAttribute('aria-label', `Change the time of ${nameOf(entry)}`);
    button.addEventListener('click', () => openTime(entry, entry.pinned_at));
    item.append(mark(entry.platform), el('span', `${nameOf(entry)}, ${dayAndClock(entry.pinned_at)}: ${why}`), button);
    return item;
}

function render() {
    late = false;
    const focused = document.activeElement?.closest?.('#view-week [data-content-id]')?.dataset.contentId;
    const live = data.mode === 'live' && data.publish_enabled;
    byId('calendar-summary').textContent = live
        ? 'Drag a post to another time, or open it.'
        : `The mode is ${modeWord(data.mode).toLowerCase()}: nothing is posted. Drag a post to another time, or open it.`;
    renderArrows();
    renderGrid();
    byId('calendar-stuck').hidden = !data.stuck.length;
    byId('calendar-stuck-list').replaceChildren(...data.stuck.map(stuckItem));
    byId('calendar-waiting').hidden = !data.waiting.length;
    byId('calendar-waiting-list').replaceChildren(...data.waiting.map(waitingItem));
    if (focused) document.querySelector(`#view-week [data-content-id="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

// What is known shows at once; the server's own answer follows when it changed.
export async function loadCalendar(fresh = false) {
    const mine = ++ticket;
    const asked = week;
    const summary = byId('calendar-summary');
    const ask = (how) => getJSON(`/api/calendar?week=${asked}${how}`);
    const current = () => mine === ticket && !underway;
    const show = (answer) => {
        known.set(asked, answer);
        if (current()) display(answer);
    };
    if (known.has(asked)) display(known.get(asked));
    else if (!data) summary.textContent = 'Working out the posts…';
    byId('calendar-grid').setAttribute('aria-busy', 'true');
    try {
        const answer = await ask(fresh ? '&fresh=true' : '&quick=true');
        show(answer);
        if (answer.stale && mine === ticket) show(await ask(''));
    } catch (err) {
        if (mine === ticket) summary.textContent = `Could not load the calendar: ${err.message}`;
    } finally {
        if (mine === ticket) byId('calendar-grid').removeAttribute('aria-busy');
    }
}

// --- the dialogs ------------------------------------------------------------------
function openTime(post, at) {
    open = post;
    byId('post-time-title').textContent = nameOf(post);
    byId('post-time-text').textContent = post.body;
    const field = byId('post-time-at');
    field.min = fieldValue(new Date().toISOString());
    field.max = fieldValue(data.last_day);
    field.value = at && new Date(at) > new Date() ? fieldValue(at) : '';
    byId('post-time-zone').textContent = `Your time, ${data.timezone}. It goes out within a minute or so, even outside the posting windows; daily limits and gaps still count.`;
    byId('post-time-clear').hidden = !post.pinned_at;
    byId('post-time-status').textContent = '';
    byId('post-time-dialog').showModal();
    field.focus();
}

function saveTime(at) {
    byId('post-time-dialog').close();
    setTime(open, at);
}

function openPicker(cell, when) {
    const dialog = byId('slot-dialog');
    byId('slot-title').textContent = when;
    byId('slot-list').replaceChildren(...data.waiting.map((entry) => {
        const item = el('li');
        const button = el('button', null, 'calendar-post');
        button.type = 'button';
        const head = el('span', null, 'calendar-post-head');
        head.append(mark(entry.platform), el('span', entry.idea_topic));
        button.append(head, el('span', entry.body, 'calendar-post-text'));
        button.setAttribute('aria-label', nameOf(entry));
        button.addEventListener('click', () => {
            dialog.close();
            putInto(cell, entry);
        });
        item.append(button);
        return item;
    }));
    dialog.showModal();
}

// At once, not when the answer comes: a second press must not leave the range.
function renderArrows() {
    byId('calendar-earlier').disabled = week === 0;
    byId('calendar-later').disabled = !data || week >= data.weeks - 1;
}

function turn(by) {
    week += by;
    renderArrows();
    loadCalendar();
}

export function bindCalendar() {
    byId('calendar-refresh').addEventListener('click', () => loadCalendar(true));
    byId('calendar-earlier').addEventListener('click', () => turn(-1));
    byId('calendar-later').addEventListener('click', () => turn(1));
    byId('slot-cancel').addEventListener('click', () => byId('slot-dialog').close());
    byId('post-time-cancel').addEventListener('click', () => byId('post-time-dialog').close());
    byId('post-time-idea').addEventListener('click', () => {
        byId('post-time-dialog').close();
        openView('ideas', { item: open.idea_id });
    });
    byId('post-time-clear').addEventListener('click', () => saveTime(null));
    byId('post-time-form').addEventListener('submit', (event) => {
        event.preventDefault();
        const value = byId('post-time-at').value;
        const at = value && instantOf(value);
        const problem = !at ? 'Choose a day and a time.'
            : new Date(at) <= new Date() ? 'That time has passed.'
                : fullDay(placeOf(at).day, open);
        if (problem) byId('post-time-status').textContent = problem;
        else saveTime(at);
    });
}
