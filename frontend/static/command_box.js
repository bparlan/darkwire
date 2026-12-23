// frontend/static/command_box.js
//
// The command box (M39S2): one field that finds a page, a campaign, a setting
// or a command, and runs it on Enter. What it can find is commands.js.

import { bindCommands, entries, find, readEntries } from './commands.js';
import { noticeAction } from './ui.js';

const ON_MAC = /mac/i.test(navigator.platform);
export const BOX_KEY = ON_MAC ? '⌘K' : 'Ctrl K';

let results = [];
let chosen = 0;
let reading = null; // the read that is under way

const byId = (id) => document.getElementById(id);

function option(entry, index) {
    const item = document.createElement('li');
    item.id = `command-${index}`;
    item.className = 'command-option';
    item.setAttribute('role', 'option');
    item.setAttribute('aria-selected', String(index === chosen));
    for (const [name, text] of [['title', entry.title], ['detail', entry.detail || ''], ['kind', entry.kind]]) {
        const part = document.createElement('span');
        part.className = `command-${name}`;
        part.textContent = text;
        item.append(part);
    }
    item.addEventListener('click', () => run(entry));
    return item;
}

function render() {
    const list = byId('command-list');
    const input = byId('command-input');
    list.replaceChildren(...results.map(option));
    // Ask Chat is always offered, so it is no result while the rest is read.
    const found = results.some((entry) => entry.kind !== 'Chat');
    byId('command-empty').textContent = reading ? 'Reading…' : 'Nothing found.';
    byId('command-empty').hidden = found || (!reading && results.length > 0);
    input.setAttribute('aria-expanded', String(results.length > 0));
    if (results.length) input.setAttribute('aria-activedescendant', `command-${chosen}`);
    else input.removeAttribute('aria-activedescendant');
    list.children[chosen]?.scrollIntoView({ block: 'nearest' });
}

// `keep` holds on to the entry the arrows chose, if it is still there.
function search(keep = '') {
    results = find(entries(), byId('command-input').value);
    chosen = Math.max(0, results.findIndex((entry) => entry.title === keep));
    render();
}

async function run(entry) {
    byId('command-dialog').close();
    try {
        await entry.run();
    } catch (err) {
        await noticeAction({ title: `${entry.title}: not done`, message: err.message });
    }
}

// Enter waits for a read under way, so it never acts on what was true before.
async function runChosen() {
    if (reading) {
        const typed = byId('command-input').value;
        const picked = chosen ? results[chosen]?.title : '';
        await reading;
        if (!byId('command-dialog').open || byId('command-input').value !== typed) return;
        if (picked && results[chosen]?.title !== picked) return; // it is gone: look again
    }
    if (results[chosen]) await run(results[chosen]);
}

export function openCommandBox() {
    const dialog = byId('command-dialog');
    if (document.querySelector('dialog[open]')) return;
    byId('command-input').value = '';
    const again = () => {
        if (dialog.open) search(chosen ? results[chosen]?.title : '');
    };
    const mine = readEntries(again).then(() => {
        if (reading !== mine) return;
        reading = null;
        again();
    });
    reading = mine;
    search();
    dialog.showModal();
    byId('command-input').focus();
}

function move(step) {
    if (!results.length) return;
    chosen = (chosen + step + results.length) % results.length;
    render();
}

export function bindCommandBox() {
    bindCommands();
    byId('open-command-key').textContent = BOX_KEY;
    byId('open-command').addEventListener('click', openCommandBox);
    byId('command-input').addEventListener('input', () => search());
    byId('command-dialog').addEventListener('click', (event) => {
        if (event.target === event.currentTarget) event.currentTarget.close(); // beside the box
    });
    byId('command-input').addEventListener('keydown', (event) => {
        if (event.isComposing) return;
        const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
        if (step) move(step);
        else if (event.key === 'Enter') {
            if (!event.repeat) runChosen();
        } else return;
        event.preventDefault();
    });
    document.addEventListener('keydown', (event) => {
        // On a Mac, Ctrl K belongs to the text field (it cuts to the line's end).
        const held = ON_MAC ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
        if (!held || event.altKey || event.shiftKey || event.key.toLowerCase() !== 'k') return;
        event.preventDefault();
        if (byId('command-dialog').open) byId('command-dialog').close();
        else openCommandBox();
    });
}
