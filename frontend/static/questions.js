// frontend/static/questions.js
//
// The day's question on Today (M41S2). The answer is a private note, so "Make an
// idea" hands it to the New idea dialog like any note. The box is redrawn only
// when another question comes, so words being typed survive the page's refreshes.
// After a short answer the server may ask one more question (M41S3); its answer
// joins the same note.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { changed as notesChanged, firstWords } from './notes.js';
import { PLATFORM_LABELS, openView } from './shared.js';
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

// The note is kept. `question` is what Undo opens again, with the words typed.
function answered(note, question, what, typed) {
    shown = null;
    const title = heading('Kept as a note');
    const make = button('Make an idea', () => {
        document.dispatchEvent(new CustomEvent('autonomedia:use-note', { detail: note }));
        hide();
    });
    make.className = 'primary';
    helped(make, 'question.idea');
    const actions = el('div', null, 'row-actions');
    actions.append(
        make,
        helped(button('Open note', () => {
            hide();
            openView('notes', { item: note.id });
        }), 'question.note'),
        helped(button('Close', hide), 'question.close'),
    );
    box().replaceChildren(title, el('p', firstWords(note), 'muted'), actions);
    title.focus();
    undo(question, what, typed);
}

// What the question is about: other people's words are shown as text only.
function quote(title, text) {
    const box = el('div', null, 'question-note');
    if (title) box.append(el('span', title, 'muted'));
    box.append(el('div', text));
    return box;
}

function about(question) {
    const { note, post: from, reply } = question;
    const parts = [];
    if (note) parts.push(quote('', note.text));
    if (from) parts.push(quote(`Your post on ${PLATFORM_LABELS[from.platform] || from.platform}`, from.text));
    if (reply) parts.push(quote(reply.author_name || reply.author, reply.text));
    return parts;
}

function ask(question, text = '') {
    const more = question.trigger === 'follow_up';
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
    helped(input, 'question.answer');
    input.setAttribute('aria-describedby', words.id);

    const keep = button('Keep answer', async () => {
        if (!input.value.trim()) {
            say('Write a few words first.');
            input.focus();
            return;
        }
        const typed = input.value;
        const { note, follow_up: next } = await post(question, 'answer', { text: typed });
        ticket += 1;
        notesChanged();
        if (next) {
            ask(next);
            box().querySelector('h3').focus();
            undo(question, 'Answer kept as a note', typed);
        } else {
            answered(note, question, 'Answer kept as a note', typed);
        }
    }, say);
    keep.className = 'primary';
    helped(keep, 'question.keep');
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
    // The first answer is kept already: go on with that note.
    const enough = async () => {
        const typed = input.value;
        await post(question, 'skip');
        ticket += 1;
        const note = await getJSON(`/api/notes/${encodeURIComponent(question.note.id)}`);
        answered(note, question, 'Question skipped', typed);
    };
    const actions = el('div', null, 'row-actions');
    actions.append(keep);
    if (more) {
        actions.append(helped(button('That is all', enough, say), 'question.enough'));
    } else {
        actions.append(
            helped(button('Later', close('later', 'Question put off'), say), 'question.later'),
            helped(button('Skip', close('skip', 'Question skipped'), say), 'question.skip'),
        );
    }
    const parts = [heading(more ? 'Kept. One more, if you like' : 'A question for you'), words, ...about(question)];
    parts.push(input, actions, el('p', more ? 'This is added to the same private note.' : 'Your answer is a private note: no model or agent reads it.', 'muted'), status);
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
