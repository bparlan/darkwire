// frontend/static/questions.js
//
// The day's question on Today (M41S2). The answer is a private note, so "Make an
// idea" hands it to the New idea dialog like any note. The box is redrawn only
// when another question comes, so words being typed survive the page's refreshes.

import { getJSON, sendJSON } from './api.js';
import { changed as notesChanged, firstWords } from './notes.js';
import { openView } from './shared.js';
import { showUndo } from './undo.js';

let shown = null; // the question on the page
let ticket = 0; // only the newest read is shown

function box() {
    return document.getElementById('today-question');
}

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(text, run, say = () => {}) {
    const node = el('button', text);
    node.type = 'button';
    node.addEventListener('click', async () => {
        node.disabled = true;
        try {
            await run();
        } catch (err) {
            say(err.message);
        }
        node.disabled = false;
    });
    return node;
}

function post(question, act, body) {
    return sendJSON('POST', `/api/questions/${encodeURIComponent(question.id)}/${act}`, body);
}

function hide() {
    shown = null;
    box().hidden = true;
    box().replaceChildren();
}

function heading(text) {
    const title = el('h3', text);
    title.tabIndex = -1;
    return title;
}

function undo(question, what, text = '') {
    showUndo(what, async () => {
        await post(question, 'reopen');
        notesChanged();
        ticket += 1;
        ask(question, text);
        box().querySelector('textarea').focus();
    });
}

function answered(question, note) {
    shown = null;
    const title = heading('Kept as a note');
    const make = button('Make an idea', () => {
        document.dispatchEvent(new CustomEvent('autonomedia:use-note', { detail: note }));
        hide();
    });
    make.className = 'primary';
    const actions = el('div', null, 'row-actions');
    actions.append(
        make,
        button('Open note', () => {
            hide();
            openView('notes', { item: note.id });
        }),
        button('Close', hide),
    );
    box().replaceChildren(title, el('p', firstWords(note), 'muted'), actions);
    title.focus();
    undo(question, 'Answer kept as a note', note.text);
}

function ask(question, text = '') {
    shown = question.id;
    const status = el('p', null, 'muted question-status');
    status.setAttribute('role', 'status');
    const say = (message) => {
        status.textContent = message;
        status.dataset.tone = 'error';
    };
    const words = el('p', question.text, 'question-text');
    words.id = 'question-text';
    words.lang = question.language;
    const input = el('textarea');
    input.rows = 3;
    input.maxLength = 10000;
    input.value = text;
    input.setAttribute('aria-label', 'Your answer');
    input.setAttribute('aria-describedby', words.id);

    const keep = button('Keep answer', async () => {
        if (!input.value.trim()) {
            say('Write a few words first.');
            input.focus();
            return;
        }
        const note = await post(question, 'answer', { text: input.value });
        ticket += 1;
        notesChanged();
        answered(question, note);
    }, say);
    keep.className = 'primary';
    input.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' || event.isComposing || !(event.metaKey || event.ctrlKey)) return;
        event.preventDefault();
        keep.click();
    });
    const close = (act, what) => async () => {
        await post(question, act);
        ticket += 1;
        const typed = input.value;
        hide();
        undo(question, what, typed);
    };
    const actions = el('div', null, 'row-actions');
    actions.append(
        keep,
        button('Later', close('later', 'Question put off'), say),
        button('Skip', close('skip', 'Question skipped'), say),
    );
    const parts = [heading('A question for you'), words];
    if (question.note) parts.push(el('div', question.note.text, 'question-note'));
    parts.push(input, actions, el('p', 'Your answer is a private note: no model or agent reads it.', 'muted'), status);
    box().replaceChildren(...parts);
    box().hidden = false;
}

// Read the open question. One being answered stays, also when it ran out meanwhile.
export async function loadQuestion() {
    const mine = ++ticket;
    let question;
    try {
        ({ question } = await getJSON('/api/questions/current'));
    } catch {
        return; // it comes with the next read; nothing waits for it
    }
    if (mine !== ticket) return;
    if (question) {
        if (question.id !== shown && !box().querySelector('textarea')?.value.trim()) ask(question);
    } else if (shown && !box().querySelector('textarea').value.trim()) {
        hide();
    }
}
