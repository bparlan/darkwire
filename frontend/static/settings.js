// frontend/static/settings.js
//
// The Settings view is generated from GET /api/settings: one form per group,
// one field per registry entry. Saving sends only the fields the operator
// changed, so an untouched .env or default value never becomes "saved".

import { readJSON, request } from './api.js';
import { modeWord, openView } from './shared.js';

const MODE_KEY = 'scheduler_mode';
const SOURCE_LABELS = {
    db: 'saved',
    env: '.env',
    default: 'default',
    safe_mode: 'safe mode',
};

function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
        if (value === undefined || value === null || value === false) continue;
        if (key === 'className') node.className = value;
        else if (key === 'text') node.textContent = value;
        else node.setAttribute(key, value === true ? '' : value);
    }
    node.append(...children);
    return node;
}

function fieldId(key, suffix = '') {
    return `setting-${key}${suffix ? `-${suffix}` : ''}`;
}

function setStatus(text, tone = 'muted') {
    const status = document.getElementById('settings-status');
    status.textContent = text;
    status.dataset.tone = tone;
}

function browserTimezone() {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
}

function timezoneList() {
    let list = document.getElementById('settings-timezones');
    if (list) return list;
    list = el('datalist', { id: 'settings-timezones' });
    const zones = typeof Intl.supportedValuesOf === 'function'
        ? Intl.supportedValuesOf('timeZone') : [];
    for (const zone of zones) list.append(el('option', { value: zone }));
    document.body.append(list);
    return list;
}

function numberInput(row, id, value, label) {
    return el('input', {
        type: 'number',
        id,
        value: String(value),
        min: row.minimum ?? undefined,
        max: row.maximum ?? undefined,
        step: row.kind === 'float' ? 'any' : '1',
        disabled: row.locked,
        'aria-label': label,
    });
}

function control(row) {
    const id = fieldId(row.key);
    switch (row.kind) {
    case 'bool':
        return el('input', { type: 'checkbox', id, checked: row.value, disabled: row.locked });
    case 'choice': {
        const select = el('select', { id, disabled: row.locked });
        for (const choice of row.choices) {
            select.append(el('option', { value: choice, selected: choice === row.value, text: choice }));
        }
        return select;
    }
    case 'int':
    case 'float':
        return numberInput(row, id, row.value);
    case 'timezone':
        timezoneList();
        return el('input', {
            type: 'text', id, value: row.value, list: 'settings-timezones',
            autocomplete: 'off', spellcheck: 'false', disabled: row.locked,
        });
    case 'platforms':
    case 'options': {
        const group = el('div', { className: 'settings-options', id, role: 'group', 'aria-labelledby': `${id}-label` });
        for (const name of row.options) {
            const box = el('input', {
                type: 'checkbox', id: fieldId(row.key, name), value: name,
                checked: row.value.includes(name), disabled: row.locked,
            });
            group.append(el('label', { className: 'settings-option' }, box, ` ${row.option_labels[name] || name}`));
        }
        return group;
    }
    case 'platform_ints': {
        const group = el('div', { className: 'settings-grid', id, role: 'group', 'aria-labelledby': `${id}-label` });
        for (const name of row.options) {
            const label = row.option_labels[name] || name;
            const input = numberInput(row, fieldId(row.key, name), row.value[name] ?? 0, `${row.label}: ${label}`);
            input.dataset.platform = name;
            group.append(el('label', { className: 'settings-cell' }, el('span', { text: label }), input));
        }
        return group;
    }
    case 'platform_texts': {
        const group = el('div', { className: 'settings-grid', id, role: 'group', 'aria-labelledby': `${id}-label` });
        for (const name of row.options) {
            const label = row.option_labels[name] || name;
            const input = el('input', {
                type: 'text', id: fieldId(row.key, name), value: row.value[name] || '',
                disabled: row.locked, maxlength: '300', autocomplete: 'off',
                'aria-label': `${row.label}: ${label}`,
            });
            input.dataset.platform = name;
            group.append(el('label', { className: 'settings-cell' }, el('span', { text: label }), input));
        }
        return group;
    }
    case 'list':
        return el('input', {
            type: 'text', id, value: row.value.join(', '), disabled: row.locked,
            placeholder: 'comma-separated', autocomplete: 'off',
        });
    default:
        return el('input', { type: 'text', id, value: row.value, disabled: row.locked });
    }
}

function readValue(row, field) {
    const id = fieldId(row.key);
    switch (row.kind) {
    case 'bool':
        return field.querySelector(`#${id}`).checked;
    case 'int':
    case 'float':
        return field.querySelector(`#${id}`).value.trim() === ''
            ? null : Number(field.querySelector(`#${id}`).value);
    case 'platforms':
    case 'options':
        return [...field.querySelectorAll('input[type="checkbox"]:checked')].map((box) => box.value).sort();
    case 'list': {
        const seen = new Set();
        return field.querySelector(`#${id}`).value.split(',')
            .map((word) => word.trim().split(/\s+/).join(' '))
            .filter((word) => word && !seen.has(word.toLowerCase()) && seen.add(word.toLowerCase()));
    }
    case 'platform_texts': {
        const texts = {};
        for (const input of field.querySelectorAll('input[data-platform]')) {
            const text = input.value.trim().split(/\s+/).join(' ');
            if (text) texts[input.dataset.platform] = text;
        }
        return texts;
    }
    case 'platform_ints': {
        const caps = {};
        for (const input of field.querySelectorAll('input[data-platform]')) {
            caps[input.dataset.platform] = Number(input.value);
        }
        return caps;
    }
    default:
        return field.querySelector(`#${id}`).value.trim();
    }
}

// Key order differs between the stored map and the form; compare canonically.
function canonical(value) {
    if (Array.isArray(value)) return value.map(canonical);
    if (value && typeof value === 'object') {
        return Object.fromEntries(Object.keys(value).sort().map((key) => [key, canonical(value[key])]));
    }
    return value;
}

function same(a, b) {
    return JSON.stringify(canonical(a)) === JSON.stringify(canonical(b));
}

// The mode has one switch, on Today (M37S2); here it is only shown.
function modeField(row) {
    const go = el('button', { type: 'button', className: 'link-button', text: 'Change on Today' });
    go.addEventListener('click', () => openView('today'));
    return el('div', { className: 'form-group setting', 'data-setting': row.key },
        el('span', { className: 'setting-label', text: row.label }),
        el('p', {}, el('span', { text: modeWord(row.value) }), ' ', go));
}

function renderField(row) {
    if (row.key === MODE_KEY) return modeField(row);
    const id = fieldId(row.key);
    const field = el('div', { className: 'form-group setting', 'data-setting': row.key });
    const isGroup = ['platforms', 'options', 'platform_ints', 'platform_texts'].includes(row.kind);
    const label = isGroup
        ? el('span', { className: 'setting-label', id: `${id}-label`, text: row.label })
        : el('label', { for: id, text: row.label });
    field.append(label, control(row));

    if (row.kind === 'timezone' && !row.locked) {
        const zone = browserTimezone();
        const use = el('button', { type: 'button', className: 'link-button', text: 'Use browser timezone' });
        use.title = zone;
        use.addEventListener('click', () => {
            field.querySelector(`#${id}`).value = zone;
            setStatus(`Timezone set to ${zone}; save to keep it.`);
        });
        field.append(use);
    }

    const help = row.unit ? `${row.help} (${row.unit})` : row.help;
    field.append(el('p', { className: 'muted setting-help', text: help }));

    const meta = el('p', { className: 'setting-meta' });
    const source = el('span', { className: `chip source-${row.source}`, text: SOURCE_LABELS[row.source] || row.source });
    source.title = row.source === 'env' && row.env ? `from ${row.env} in .env` : '';
    meta.append(source);
    if (row.source === 'db') {
        const reset = el('button', {
            type: 'button', className: 'link-button', text: 'Reset',
            'aria-label': `Reset ${row.label}`,
        });
        reset.addEventListener('click', () => resetSetting(row));
        meta.append(reset);
    }
    field.append(meta, el('p', { className: 'field-error', hidden: true }));
    return field;
}

let shownRows = []; // the settings on screen, as last read

// Whether a field holds something that is not saved yet.
function unsaved() {
    return shownRows.some((row) => {
        if (row.locked || row.key === MODE_KEY) return false;
        const field = document.querySelector(`#settings-groups [data-setting="${row.key}"]`);
        return field && !same(readValue(row, field), row.value);
    });
}

function render(payload) {
    shownRows = payload.settings;
    document.getElementById('settings-safe-mode').hidden = !payload.safe_mode;
    const root = document.getElementById('settings-groups');
    root.replaceChildren();
    for (const group of payload.groups) {
        const rows = payload.settings.filter((row) => row.group === group);
        if (!rows.length) continue;
        const form = el('form', { className: 'card settings-group', 'data-group': group, novalidate: true });
        const fieldset = el('fieldset', {}, el('legend', { text: group }));
        for (const row of rows) fieldset.append(renderField(row));
        fieldset.append(el('div', { className: 'dialog-actions' },
            el('button', { type: 'submit', className: 'primary', text: `Save ${group}` })));
        form.append(fieldset);
        form.addEventListener('submit', (event) => {
            event.preventDefault();
            saveGroup(form, rows);
        });
        root.append(form);
    }
}

// A refused save is answered field by field (422), so this returns the
// status and body instead of throwing.
async function send(method, url, body) {
    const response = await request(url, { method, body: body || undefined });
    const data = await readJSON(response);
    return { ok: response.ok, status: response.status, data };
}

async function saveGroup(form, rows) {
    for (const node of form.querySelectorAll('.field-error')) {
        node.hidden = true;
        node.textContent = '';
    }
    const values = {};
    for (const row of rows) {
        if (row.locked || row.key === MODE_KEY) continue;
        const value = readValue(row, form.querySelector(`[data-setting="${row.key}"]`));
        if (!same(value, row.value)) values[row.key] = value;
    }
    const names = Object.keys(values);
    if (!names.length) {
        setStatus('Nothing changed.');
        return;
    }
    const button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    try {
        const { ok, status, data } = await send('PUT', '/api/settings', { values });
        if (ok) {
            render(data);
            setStatus(`Saved ${names.length} setting${names.length === 1 ? '' : 's'}. A running scheduler applies them on its next tick.`, 'ok');
            return;
        }
        const errors = data?.detail?.errors;
        if (status === 422 && errors) {
            for (const [key, reason] of Object.entries(errors)) {
                const node = form.querySelector(`[data-setting="${key}"] .field-error`);
                if (node) {
                    node.textContent = reason;
                    node.hidden = false;
                }
            }
            setStatus('Nothing was saved: fix the highlighted fields.', 'error');
            return;
        }
        setStatus(`Save failed (HTTP ${status}).`, 'error');
    } catch (err) {
        setStatus(`Save failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

async function resetSetting(row) {
    const { ok, status, data } = await send('DELETE', `/api/settings/${encodeURIComponent(row.key)}`);
    if (!ok) {
        setStatus(`Reset failed (HTTP ${status}).`, 'error');
        return;
    }
    render(data);
    const fallback = data.settings.find((item) => item.key === row.key);
    setStatus(`${row.label} reset; using ${SOURCE_LABELS[fallback.source]} value.`, 'ok');
}

// A setting changed elsewhere (chat): show it, unless that would drop an edit.
export async function refreshSettings() {
    if (!unsaved()) await loadSettings();
}

// Bring one setting into view, for an address like #settings/<key>.
export function showSetting(key) {
    const field = document.querySelector(`#settings-groups [data-setting="${CSS.escape(key)}"]`);
    if (!field) return;
    field.scrollIntoView({ block: 'center' });
    field.querySelector('input, select, textarea, button')?.focus({ preventScroll: true });
}

export async function loadSettings() {
    setStatus('Loading settings…');
    try {
        const { ok, status, data } = await send('GET', '/api/settings');
        if (!ok) throw new Error(`HTTP ${status}`);
        render(data);
        setStatus('');
    } catch (err) {
        setStatus(`Could not load settings: ${err.message}`, 'error');
    }
}
