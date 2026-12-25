// frontend/static/notes.js
//
// Notes (M41S1): thoughts kept as typed until they become an idea. No model and
// no agent reads them. "Make an idea" hands the note to the New idea dialog
// (event `autonomedia:use-note`); the server works out which notes are used.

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
    const words = note.text.trim().replace(/\s+/g, ' ');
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
    const input = el('textarea');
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
    save.className = 'primary';
    const actions = el('div', null, 'row-actions');
    actions.append(save, button('Cancel', stop));
    box.append(input, actions);
    return box;
}

function noteActions(note) {
    const about = firstWords(note);
    if (note.state === 'used' && !note.idea_id) {
        return [button(`Open article: ${note.article_title}`, () => openView('articles', { item: note.article_id }))];
    }
    if (note.state === 'used') {
        return [button(`Open idea: ${note.idea_topic}`, () => openIdeaPage(note.idea_id))];
    }
    if (note.state === 'dropped') {
        return [
            button('Restore', async () => {
                await sendJSON('POST', noteUrl(note, '/restore'));
                changed();
            }, `Restore: ${about}`),
            button('Delete for good', () => deleteForGood(note), `Delete for good: ${about}`),
        ];
    }
    const make = button('Make an idea', () => {
        document.dispatchEvent(new CustomEvent('autonomedia:use-note', { detail: note }));
    }, `Make an idea: ${about}`);
    make.className = 'primary';
    return [
        make,
        button('Make an article', () => makeArticle(note), `Make an article: ${about}`),
        button('Edit', async () => {
            editing = { id: note.id, text: note.text };
            await loadNotes();
            byId('notes-list').querySelector('textarea')?.focus();
        }, `Edit: ${about}`),
        button('Drop', () => drop(note), `Drop: ${about}`),
    ];
}

function noteItem(note) {
    const item = el('li', null, 'note-item');
    item.dataset.id = note.id;
    item.tabIndex = -1;
    const when = el('p', `${formatAge(note.created_at)}${note.edited_at ? ' · edited' : ''}`, 'muted note-when');
    when.title = formatWhen(note.created_at);
    if (editing?.id === note.id && note.state === 'open') {
        item.append(when, editor(note));
        return item;
    }
    const actions = el('div', null, 'row-actions');
    actions.append(...noteActions(note));
    item.append(when);
    if (note.question) item.append(el('p', `Answer to: ${note.question}`, 'muted note-question'));
    item.append(el('div', note.text, 'note-text'), actions);
    return item;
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

// Read the page; `id` (#notes/<id>) opens the filter that note is under.
export async function loadNotes(id = '') {
    const mine = ++ticket;
    try {
        if (id) {
            const note = await getJSON(`/api/notes/${encodeURIComponent(id)}`);
            if (mine !== ticket) return;
            show = note.state;
        }
        const { notes, counts } = await getJSON(`/api/notes?show=${show}`);
        if (mine !== ticket) return;
        renderFilters(counts);
        byId('notes-list').replaceChildren(...notes.map(noteItem));
        const hidden = counts[show] - notes.length;
        if (hidden > 0) say(`The newest ${notes.length}; ${hidden} older ones are not shown.`);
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
export async function keepNote(text) {
    const note = await sendJSON('POST', '/api/notes', { text });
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
    await keepNote(text);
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
    byId('note-input').addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' || event.isComposing || !(event.metaKey || event.ctrlKey)) return;
        event.preventDefault();
        press();
    });
    document.addEventListener('autonomedia:notes', () => {
        if (!byId('view-notes').hidden) loadNotes();
    });
}
