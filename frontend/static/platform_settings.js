// frontend/static/platform_settings.js
//
// A platform's own settings, on its card (M40S3): posts a day, the way it posts
// and notes for the model. A change is saved at once and can be undone; only
// this platform's part is sent.

import { helped } from './help.js';
import { sendJSON } from './api.js';
import { refreshRail } from './rail.js';
import { showUndo } from './undo.js';

const NOTES_MAX = 300;
const LIMIT_MAX = 100;
const WORDS = { daily_limit: 'posts a day', through: 'the way it posts', notes: 'notes for the model' };

function el(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
}

function field(control, text, name) {
    control.setAttribute('aria-label', `${name}: ${text}`); // nine cards have it
    return el('div', { className: 'form-group' }, el('label', { htmlFor: control.id, textContent: text }), control);
}

// What is being typed survives the regular redraw: a field that differs from
// what was saved keeps its words.
export function unsavedValues(grid) {
    const kept = {};
    for (const input of grid.querySelectorAll('[data-saved]')) {
        if (input.value !== input.dataset.saved) kept[input.id] = input.value;
    }
    return kept;
}

export function platformSettings(row, kept, reload) {
    const name = row.label || row.platform;
    const { daily_limit: limit, through, api_name: apiName, notes } = row.settings;
    const status = el('p', { className: 'field-error', hidden: true });
    status.setAttribute('role', 'alert');

    const setUp = (control, part, saved) => {
        helped(control, `platform.${part.replace('_', '-')}`).id = `platform-${row.platform}-${part}`;
        control.dataset.saved = String(saved);
        control.value = kept[control.id] ?? String(saved);
        control.addEventListener('change', () => save(control, part));
        return control;
    };

    const send = async (control, part, value) => {
        const sent = part === 'daily_limit' ? Number(value) : value;
        const answer = await sendJSON('PUT', `/api/connections/${row.platform}/settings`, { [part]: sent });
        control.dataset.saved = String(answer.settings[part]);
        control.value = control.dataset.saved;
        refreshRail();
        // Another way to post means another sign-in: the whole card changes.
        if (part === 'through') await reload();
    };

    const save = async (control, part) => {
        const before = control.dataset.saved;
        const value = control.value.trim();
        if (value === before) return;
        status.hidden = true;
        if (part === 'daily_limit' && !/^\d+$/.test(value)) {
            status.textContent = 'Write a whole number; 0 means no posts.';
            status.hidden = false;
            return;
        }
        try {
            await send(control, part, value);
            showUndo(`${name}: ${WORDS[part]} changed`, async () => {
                // The card may have been redrawn since; its field has the same id.
                await send(document.getElementById(control.id) || control, part, before);
            });
        } catch (err) {
            status.textContent = err.message;
            status.hidden = false;
        }
    };

    const number = setUp(el('input', { type: 'number', min: '0', max: String(LIMIT_MAX), step: '1' }), 'daily_limit', limit);
    const box = el('div', { className: 'platform-settings' }, field(number, 'Posts a day', name));
    if (apiName) {
        const browser = row.platform === 'x' ? 'Browser (X forbids this)' : 'Browser';
        const select = el('select', {}, new Option(apiName[0].toUpperCase() + apiName.slice(1), 'api'), new Option(browser, 'browser'));
        box.append(field(setUp(select, 'through', through), 'Posts through', name));
    }
    const text = el('textarea', { rows: 2, maxLength: NOTES_MAX, placeholder: 'e.g. About 150 characters, no hashtags.' });
    const notesField = field(setUp(text, 'notes', notes), 'Notes for the model', name);
    notesField.classList.add('platform-notes');
    box.append(notesField, status);
    return box;
}
