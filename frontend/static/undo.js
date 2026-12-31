// frontend/static/undo.js
//
// Undo notes (M37S2): a reversible action happens at once, and a note at the
// bottom offers to take it back. Only the last action is kept. Posting, going
// live and halting are not reversible this way and still ask first.

import { tell } from './help.js';
import { noticeAction } from './ui.js';

const SHOWN_MS = 12000;

let current = null; // { text, undo }
let timer = null;

function box() {
    return document.getElementById('undo-note');
}

function hide() {
    clearTimeout(timer);
    current = null;
    box().hidden = true;
}

// Never while the operator is on the note: they may be about to press Undo.
function hideLater() {
    clearTimeout(timer);
    timer = setTimeout(() => {
        const node = box();
        if (node.matches(':hover') || node.contains(document.activeElement)) hideLater();
        else hide();
    }, SHOWN_MS);
}

// Say what was done. `undo` takes it back and refreshes what shows it.
export function showUndo(text, undo) {
    current = { text, undo };
    document.getElementById('undo-text').textContent = text;
    tell(`${text}. Press z to undo.`);
    const button = document.getElementById('undo-button');
    button.hidden = false;
    button.disabled = false;
    box().hidden = false;
    hideLater();
}

// Take the last action back; false when there is none (the key stays free).
export function undoLast() {
    if (!current) return false;
    const { text, undo } = current;
    current = null;
    const button = document.getElementById('undo-button');
    button.disabled = true;
    (async () => {
        try {
            await undo();
            document.getElementById('undo-text').textContent = `Undone: ${text}`;
            tell(`Undone: ${text}.`);
            button.hidden = true;
            hideLater();
        } catch (err) {
            hide();
            await noticeAction({ title: 'Undo failed', message: err.message });
        }
    })();
    return true;
}

export function bindUndo() {
    document.getElementById('undo-button').addEventListener('click', undoLast);
    document.getElementById('undo-close').addEventListener('click', hide);
}
