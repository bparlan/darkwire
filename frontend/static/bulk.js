// frontend/static/bulk.js
//
// One change to several ideas (M38S2), always with its undo: the buttons above
// the Library list and on a campaign's page, and the "Change" dialog.

import { sendJSON } from './api.js';
import { frequencyField } from './frequency_field.js';
import { refreshIdeaSurface } from './ideas_state.js';
import { refreshRail } from './rail.js';
import { PLATFORM_LABELS, PLATFORM_ORDER } from './shared.js';
import { noticeAction } from './ui.js';
import { showUndo } from './undo.js';

const byId = (id) => document.getElementById(id);

async function refresh() {
    await refreshIdeaSurface();
    refreshRail();
}

// Drafts keep their text, so a new #ad rule leaves the stored ones behind.
function sayOutdated(rows) {
    if (!rows.length) return Promise.resolve();
    return noticeAction({
        title: 'Some drafts still follow the old #ad rule',
        message: `${rows.map((row) => `${row.topic || row.idea_id}: ${row.platforms.map((name) => PLATFORM_LABELS[name] || name).join(', ')}`).join('\n')}\n\nGenerate their drafts again so the label is right.`,
    });
}

// Change the ideas and offer the undo; `note` says what was done.
export async function changeIdeas(ids, change, note) {
    const answer = await sendJSON('POST', '/api/ideas/bulk', { idea_ids: ids, ...change });
    showUndo(note, async () => {
        await sendJSON('POST', '/api/ideas/bulk/undo', { undo: answer.undo });
        await refresh();
    });
    await refresh();
    await sayOutdated(answer.outdated);
}

// The same from a button: disabled meanwhile, and a failure is said.
export async function changeFrom(button, ids, change, note) {
    button.disabled = true;
    try {
        await changeIdeas(ids, change, note);
        return true;
    } catch (err) {
        await noticeAction({ title: 'Nothing was changed', message: err.message });
        return false;
    } finally {
        button.disabled = false;
    }
}

let field = null;
let target = null; // { ids, name }

function platformRow(platform) {
    const row = document.createElement('div');
    row.className = 'bulk-platform';
    const label = document.createElement('label');
    label.htmlFor = `bulk-platform-${platform}`;
    label.textContent = PLATFORM_LABELS[platform] || platform;
    const select = document.createElement('select');
    select.id = label.htmlFor;
    select.dataset.platform = platform;
    select.append(new Option('Leave as is', ''), new Option('Add', 'add'), new Option('Remove', 'remove'));
    row.append(label, select);
    return row;
}

function platformChoices() {
    return [...byId('bulk-platforms').querySelectorAll('select')];
}

export async function openBulkDialog(ids, name) {
    target = { ids, name };
    byId('bulk-title').textContent = `Change ${name}`;
    byId('bulk-status').textContent = '';
    byId('bulk-save').disabled = false;
    byId('bulk-platforms').replaceChildren(...PLATFORM_ORDER.map(platformRow));
    if (!field) {
        field = frequencyField(byId('bulk-frequency'), 'bulk', { platforms: () => [], keep: true });
    }
    try {
        await field.load(null);
    } catch (err) {
        byId('bulk-status').textContent = `Could not load categories: ${err.message}`;
        byId('bulk-save').disabled = true;
    }
    byId('bulk-dialog').showModal();
}

async function save(event) {
    event.preventDefault();
    const change = field.read();
    if (change.error) {
        byId('bulk-status').textContent = change.error;
        return;
    }
    for (const [value, key] of [['add', 'add_platforms'], ['remove', 'remove_platforms']]) {
        const chosen = platformChoices().filter((select) => select.value === value);
        if (chosen.length) change[key] = chosen.map((select) => select.dataset.platform);
    }
    if (!Object.keys(change).length) {
        byId('bulk-status').textContent = 'Nothing to change yet.';
        return;
    }
    const button = byId('bulk-save');
    button.disabled = true;
    byId('bulk-status').textContent = 'Saving…';
    const { ids, name } = target;
    try {
        const done = changeIdeas(ids, change, `${name} changed`);
        byId('bulk-dialog').close();
        await done;
    } catch (err) {
        await noticeAction({ title: 'Nothing was changed', message: err.message });
    }
}

export function bindBulk() {
    byId('bulk-form').addEventListener('submit', save);
    byId('bulk-cancel').addEventListener('click', () => byId('bulk-dialog').close());
}
