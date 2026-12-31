// frontend/static/notes.js
//
// Notes (M41S1): thoughts kept as typed until they become an idea. No model and
// no agent reads them. "Make an idea" hands the note to the New idea dialog
// (event `autonomedia:use-note`); the server works out which notes are used.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { makeArticle } from './articles.js';
import { openIdeaPage } from './ideas_state.js';
import { formatAge, formatWhen, openView } from './shared.js';
import { confirmAction } from './ui.js';
import { showUndo } from './undo.js';

const FILTERS = { open: 'Open', used: 'Used', dropped: 'Dropped' };
const EMPTY = {
    open: 'No open notes. Write one above; it can become an idea or an article later.',
    used: 'No note has become an idea or an article yet.',
    dropped: 'Nothing dropped.',
};

let show = 'open'; // the filter in use
let query = ''; // the words searched for
let tag = ''; // the tag in use as a filter
let tagging = null; // { id, text } of the note whose tags are being changed
const SEARCH_WAIT_MS = 200;
const PICKS_SHOWN = 12;
let known = []; // every tag in use, the most used first
let editing = null; // { id, text } of the note being changed; kept over a reload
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

function say(text, tone = 'muted') {
    byId('notes-summary').textContent = text;
    byId('notes-summary').dataset.tone = tone;
}

function button(text, run, name) {
    const node = el('button', text);
    node.type = 'button';
    if (name) node.setAttribute('aria-label', name);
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

function noteUrl(note, act = '') {
    return `/api/notes/${encodeURIComponent(note.id)}${act}`;
}

// The first words, to tell one note's buttons from another's.
export function firstWords(note) {
    const words = (note.text || note.theirs || '').trim().replace(/\s+/g, ' ');
    return words.length > 40 ? `${words.slice(0, 40)}…` : words;
}

export async function dropNote(note) {
    await sendJSON('POST', noteUrl(note, '/drop'));
    changed();
}

// Tell the page, wherever the change was made.
export function changed() {
    document.dispatchEvent(new CustomEvent('autonomedia:notes'));
}

async function drop(note) {
    await dropNote(note);
    showUndo('Note dropped', async () => {
        await sendJSON('POST', noteUrl(note, '/restore'));
        changed();
    });
}

async function deleteForGood(note) {
    const sure = await confirmAction({
        title: 'Delete this note for good?',
        message: 'This cannot be undone. Database backups keep the note until they expire.',
        confirmLabel: 'Delete for good',
        danger: true,
    });
    if (!sure) return;
    await sendJSON('DELETE', noteUrl(note));
    changed();
}

function editor(note) {
    const box = el('div', null, 'note-edit');
    const input = helped(el('textarea'), 'notes.write');
    input.rows = 4;
    input.value = editing.text;
    input.setAttribute('aria-label', 'Note text');
    input.addEventListener('input', () => {
        editing.text = input.value;
    });
    const stop = () => {
        editing = null;
        return loadNotes();
    };
    const save = button('Save', async () => {
        await sendJSON('PATCH', noteUrl(note), { text: editing.text });
        await stop();
    });
    helped(save, 'notes.save').className = 'primary';
    const actions = el('div', null, 'row-actions');
    actions.append(save, helped(button('Cancel', stop), 'any.cancel'));
    box.append(input, actions);
    return box;
}

// Whose words a note holds: only the operator's own can become an idea.
function whoseButton(note, whose, text) {
    return helped(button(text, async () => {
        await sendJSON('POST', noteUrl(note, '/whose'), { whose });
        changed();
    }, `${text}: ${firstWords(note)}`), `notes.${whose}`);
}

// The address an own thought about someone else's words is about.
function linkOf(note) {
    return note.theirs?.match(/https?:\/\/[^\s<>")]+/)?.[0].replace(/[.,;:!?]+$/, '') || note.theirs_link;
}

function forIdea(note) {
    const link = linkOf(note);
    const text = link && !note.text.includes(link) ? `${note.text}\n\n${link}` : note.text;
    return { ...note, text };
}

function editButton(note, text) {
    return helped(button(text, async () => {
        editing = { id: note.id, text: note.text };
        await loadNotes();
        byId('notes-list').querySelector('textarea')?.focus();
    }, `${text}: ${firstWords(note)}`), 'notes.edit');
}

// A tag shows its notes; pressed again it shows all.
function tagButton(name, count) {
    const node = button(count ? `#${name} · ${count}` : `#${name}`, async () => {
        tag = tag === name ? '' : name;
        await showNotes();
        const group = byId('notes-tags');
        (group.querySelector('[aria-pressed="true"]') || group.querySelector('button'))?.focus();
    }, `Notes tagged ${name}`);
    helped(node, 'notes.tag').classList.add('note-tag');
    node.setAttribute('aria-pressed', String(tag === name));
    return node;
}

function plain(name) {
    return name.replace(/#/g, '').trim().toLocaleLowerCase();
}

// Offer the tags in use under a tag field: those that fit the word being typed
// after the last comma, without the ones already there. The offer stays when the
// field is left: closing it would move the button the operator is about to press.
function offerTags(input) {
    const picks = el('div', null, 'tag-picks');
    picks.setAttribute('role', 'group');
    picks.setAttribute('aria-label', 'Tags in use');
    const draw = () => {
        const parts = input.value.split(',');
        const typed = plain(parts.at(-1));
        const there = new Set(parts.slice(0, -1).map(plain));
        // A word that is a tag already is finished: offer the others.
        const done = known.some((name) => plain(name) === typed);
        if (done) there.add(typed);
        const fits = known.filter((name) => !there.has(plain(name)) && (done || plain(name).includes(typed)));
        picks.replaceChildren(...fits.slice(0, PICKS_SHOWN).map((name) => {
            const pick = button(`+ ${name}`, () => {
                const kept = (done ? parts : parts.slice(0, -1)).map((part) => part.trim()).filter(Boolean);
                input.value = `${[...kept, name].join(', ')}, `;
                input.dispatchEvent(new Event('input'));
                input.focus();
            }, `Add the tag ${name}`);
            helped(pick, 'notes.pick').classList.add('note-tag');
            // The field keeps the focus, or the offer would close before the click.
            pick.addEventListener('pointerdown', (event) => event.preventDefault());
            return pick;
        }));
    };
    input.addEventListener('input', draw);
    input.addEventListener('focus', draw);
    return picks;
}

function tagEditor(note) {
    const form = el('form', null, 'note-tag-form');
    const input = helped(el('input'), 'notes.tags');
    input.type = 'text';
    input.value = tagging.text;
    input.placeholder = 'film, clients, Turkish';
    input.setAttribute('aria-label', 'Tags, separated by commas');
    input.addEventListener('input', () => {
        tagging.text = input.value;
    });
    const stop = async () => {
        tagging = null;
        await loadNotes();
        byId('notes-list').querySelector(`[data-id="${CSS.escape(note.id)}"]`)?.focus();
    };
    input.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        stop();
    });
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        try {
            await sendJSON('PUT', noteUrl(note, '/tags'), { tags: tagging.text.split(',') });
            await stop();
        } catch (err) {
            say(err.message, 'error');
        }
    });
    const save = helped(el('button', 'Save tags', 'primary'), 'notes.save-tags');
    save.type = 'submit';
    const field = el('div', null, 'tag-field');
    field.append(input, offerTags(input));
    form.append(field, save, helped(button('Cancel', stop, 'Cancel changing the tags'), 'any.cancel'));
    return form;
}

function tagLine(note) {
    if (tagging?.id === note.id) return tagEditor(note);
    const line = el('div', null, 'note-tags');
    line.append(...note.tags.map((name) => tagButton(name)));
    return line;
}

function tagsButton(note) {
    return helped(button(note.tags.length ? 'Change tags' : 'Add tags', async () => {
        tagging = { id: note.id, text: note.tags.join(', ') };
        await loadNotes();
        byId('notes-list').querySelector('.note-tag-form input')?.focus();
    }, `${note.tags.length ? 'Change tags' : 'Add tags'}: ${firstWords(note)}`), 'notes.change-tags');
}

function renderTags(tags) {
    const key = el('span', tags.length ? 'Tags:' : 'No tags yet. Press Add tags on a note, or type them with a new one.', 'notes-tags-key');
    byId('notes-tags').hidden = false;
    byId('notes-tags').replaceChildren(key, ...tags.map((item) => tagButton(item.tag, item.notes)));
    known = [...tags].sort((a, b) => b.notes - a.notes).map((item) => item.tag);
}

function noteActions(note) {
    const about = firstWords(note);
    if (note.state === 'used' && !note.idea_id) {
        return [helped(button(`Open article: ${note.article_title}`, () => openView('articles', { item: note.article_id })), 'article.open')];
    }
    if (note.state === 'used') {
        return [helped(button(`Open idea: ${note.idea_topic}`, () => openIdeaPage(note.idea_id)), 'ideas.open')];
    }
    if (note.state === 'dropped') {
        return [
            helped(button('Restore', async () => {
                await sendJSON('POST', noteUrl(note, '/restore'));
                changed();
            }, `Restore: ${about}`), 'notes.restore'),
            helped(button('Delete for good', () => deleteForGood(note), `Delete for good: ${about}`), 'any.delete'),
        ];
    }
    if (note.whose_open) {
        return [
            el('span', 'Whose words are these?', 'note-whose'),
            whoseButton(note, 'mine', 'Mine'),
            whoseButton(note, 'theirs', 'Someone else’s'),
            helped(button('Drop', () => drop(note), `Drop: ${about}`), 'notes.drop'),
        ];
    }
    if (!note.text.trim()) {
        const add = editButton(note, 'Add your thoughts');
        add.className = 'primary';
        return [
            add,
            whoseButton(note, 'mine', 'These are my words'),
            helped(button('Drop', () => drop(note), `Drop: ${about}`), 'notes.drop'),
        ];
    }
    const make = button('Make an idea', () => {
        document.dispatchEvent(new CustomEvent('autonomedia:use-note', { detail: forIdea(note) }));
    }, `Make an idea: ${about}`);
    helped(make, 'notes.idea').className = 'primary';
    return [
        make,
        helped(button('Make an article', () => makeArticle(note), `Make an article: ${about}`), 'notes.article'),
        editButton(note, 'Edit'),
        helped(button('Drop', () => drop(note), `Drop: ${about}`), 'notes.drop'),
    ];
}

function noteItem(note) {
    const item = el('li', null, 'note-item');
    item.dataset.id = note.id;
    item.tabIndex = -1;
    const from = note.source === 'telegram' ? ' · from Telegram' : '';
    const when = el('p', `${formatAge(note.created_at)}${from}${note.edited_at ? ' · edited' : ''}`, 'muted note-when');
    when.title = formatWhen(note.created_at);
    if (editing?.id === note.id && note.state === 'open') {
        item.append(when);
        if (note.theirs) item.append(theirsBlock(note));
        item.append(editor(note));
        return item;
    }
    const actions = el('div', null, 'row-actions');
    actions.append(...noteActions(note));
    if (tagging?.id !== note.id) actions.append(tagsButton(note));
    item.append(when);
    if (note.question) item.append(el('p', `Answer to: ${note.question}`, 'muted note-question'));
    if (note.theirs) item.append(theirsBlock(note));
    if (note.text) item.append(el('div', note.text, 'note-text'));
    if (note.tags.length || tagging?.id === note.id) item.append(tagLine(note));
    item.append(actions);
    return item;
}

function theirsBlock(note) {
    const box = el('blockquote', note.theirs, 'note-theirs');
    const by = note.theirs_by ? ` (${note.theirs_by})` : '';
    box.setAttribute('aria-label', note.whose_open ? 'A long text' : `Someone else’s words${by}`);
    if (by) box.prepend(el('p', note.theirs_by, 'note-when'));
    return box;
}

// --- Telegram: connect the account whose messages become notes --------------
const CONNECT_POLL_MS = 2000;
let waiting = null; // { url, until } while a link is open
let watching = false;

async function connectTelegram() {
    const { url, minutes } = await sendJSON('POST', '/api/telegram/connect', {});
    waiting = { url, until: Date.now() + minutes * 60_000 };
    await loadTelegram();
}

async function disconnectTelegram() {
    const sure = await confirmAction({
        title: 'Disconnect Telegram?',
        message: 'What you send to the bot is no longer kept. Your notes stay.',
        confirmLabel: 'Disconnect',
    });
    if (!sure) return;
    await sendJSON('POST', '/api/telegram/disconnect', {});
    await loadTelegram();
}

function watchTelegram() {
    if (watching) return;
    watching = true;
    setTimeout(() => {
        watching = false;
        if (!byId('view-notes').hidden) loadTelegram();
    }, CONNECT_POLL_MS);
}

async function loadTelegram() {
    const line = byId('telegram-line');
    let state;
    try {
        state = await getJSON('/api/telegram');
    } catch {
        return; // the notes themselves matter more
    }
    if (waiting && (state.connected || Date.now() > waiting.until)) waiting = null;
    line.hidden = !state.ready;
    if (!state.ready) return;
    if (waiting) {
        watchTelegram();
        if (line.querySelector('a')?.getAttribute('href') === waiting.url) return;
        const link = helped(el('a', 'Open Telegram'), 'notes.telegram-open');
        link.href = waiting.url;
        link.target = '_blank';
        link.rel = 'noreferrer';
        line.replaceChildren(
            link,
            el('p', 'Press Start there. The link works once, for 10 minutes; share it with nobody.', 'muted'),
        );
        return;
    }
    if (!state.connected) {
        line.replaceChildren(
            helped(button('Connect Telegram', connectTelegram), 'notes.telegram'),
            el('p', 'Then what you send to your bot becomes a note here.', 'muted'),
        );
        return;
    }
    const said = state.trouble
        ? `Telegram is connected (${state.connected}), but messages do not arrive: ${state.trouble}`
        : `Telegram is connected (${state.connected}): what you send to your bot becomes a note.`;
    line.replaceChildren(el('p', said, 'muted'), helped(button('Disconnect', disconnectTelegram, 'Disconnect Telegram'), 'notes.telegram-off'));
}

function renderFilters(counts) {
    byId('notes-filters').replaceChildren(...Object.entries(FILTERS).map(([name, text]) => {
        const node = button(`${text} · ${counts[name]}`, async () => {
            show = name;
            await loadNotes();
            byId('notes-filters').querySelector('[aria-pressed="true"]').focus();
        });
        node.setAttribute('aria-pressed', String(name === show));
        return node;
    }));
}

// What a search found, and where else there is something.
function foundText(count, counts) {
    const others = Object.keys(FILTERS).filter((name) => name !== show && counts[name]);
    const here = count ? `${count} found.` : `Nothing found under ${FILTERS[show]}.`;
    return others.length ? `${here} Also: ${others.map((name) => `${FILTERS[name]} ${counts[name]}`).join(', ')}.` : here;
}

// Read the page; `id` (#notes/<id>) opens the filter that note is under.
export async function loadNotes(id = '') {
    loadTelegram();
    await showNotes(id);
}

// The list alone: a search or a tag has nothing to ask Telegram.
async function showNotes(id = '') {
    const mine = ++ticket;
    try {
        if (id) {
            const note = await getJSON(`/api/notes/${encodeURIComponent(id)}`);
            if (mine !== ticket) return;
            show = note.state;
            query = tag = byId('notes-search').value = '';
        }
        const asked = new URLSearchParams({ show, q: query, tag });
        const { notes, counts, tags } = await getJSON(`/api/notes?${asked}`);
        if (mine !== ticket) return;
        if (tag && !tags.some((item) => item.tag === tag)) {
            tag = ''; // its last note lost it
            await showNotes();
            return;
        }
        renderTags(tags);
        renderFilters(counts);
        byId('notes-list').replaceChildren(...notes.map(noteItem));
        const hidden = counts[show] - notes.length;
        if (hidden > 0) say(`The newest ${notes.length}; ${hidden} older ones are not shown.`);
        else if (query.trim() || tag) say(foundText(notes.length, counts));
        else say(notes.length ? 'Private: no model or agent reads these.' : EMPTY[show]);
        if (id) {
            const item = [...byId('notes-list').children].find((node) => node.dataset.id === id);
            item?.scrollIntoView({ block: 'nearest' });
            item?.focus();
        }
    } catch (err) {
        if (mine === ticket) say(`Could not read the notes: ${err.message}`, 'error');
    }
}

// Keep a text exactly as typed; Undo drops it.
export async function keepNote(text, tags = []) {
    const note = await sendJSON('POST', '/api/notes', { text, tags });
    changed();
    showUndo('Kept as a note', () => dropNote(note));
}

async function keepFromPage() {
    const input = byId('note-input');
    const text = input.value;
    if (!text.trim()) {
        say('Write a few words first.');
        input.focus();
        return;
    }
    show = 'open';
    query = tag = byId('notes-search').value = ''; // so the new note shows
    const tags = byId('note-tags').value;
    await keepNote(text, tags.split(','));
    if (byId('note-tags').value === tags) {
        byId('note-tags').value = '';
        byId('note-tags').nextElementSibling.replaceChildren(); // its offer
    }
    // Typed on while it was being saved: keep what is there now.
    if (input.value === text) input.value = '';
    input.focus();
}

export function bindNotes() {
    const keep = byId('note-keep');
    const press = async () => {
        if (keep.disabled) return;
        keep.disabled = true;
        try {
            await keepFromPage();
        } catch (err) {
            say(err.message, 'error');
        }
        keep.disabled = false;
    };
    keep.addEventListener('click', press);
    byId('note-tags').after(offerTags(byId('note-tags')));
    let typed = null;
    byId('notes-search').addEventListener('input', (event) => {
        clearTimeout(typed);
        typed = setTimeout(() => {
            query = event.target.value;
            showNotes();
        }, SEARCH_WAIT_MS);
    });
    byId('note-input').addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' || event.isComposing || !(event.metaKey || event.ctrlKey)) return;
        event.preventDefault();
        press();
    });
    document.addEventListener('autonomedia:notes', () => {
        if (!byId('view-notes').hidden) loadNotes();
    });
}
