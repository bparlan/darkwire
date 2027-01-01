// frontend/static/settings.js
//
// The Settings tab, generated from GET /api/settings (M40S3): the everyday ones
// first, the others behind Advanced, one Save bar for all. Saving sends only the
// fields the operator changed, so an untouched .env or default value never
// becomes "saved". What each platform has of its own is on its card.

import { readJSON, request } from './api.js';
import { explained, helped } from './help.js';
import { modeWord, openView } from './shared.js';
import { showUndo } from './undo.js';

const MODE_KEY = 'scheduler_mode';
// Words an operator types that a setting's own label lacks.
export const SETTING_WORDS = {
    sched_platform_caps: 'daily limit maximum posts per day',
    api_platforms: 'buffer browser route',
    publishable_platforms: 'switch platform on off',
    llm_enabled: 'ai language model on off rewrites',
    posting_windows: 'hours quiet times',
    sched_min_gap_minutes: 'pause between posts',
    sched_global_gap_minutes: 'pause between posts',
    sched_spread_minutes: 'random time timing exact minute',
    engagement_interval_minutes: 'engagement likes inbox',
    recurring_max_gap_days: 'repeat overdue',
    site_url: 'blog website address posts',
    questions_enabled: 'daily question ask off',
};
// Why a field cannot be changed, and what would unlock it.
const LOCK_REASONS = {
    safe_mode: 'Locked by safe mode. Set AUTONOMEDIA_SAFE_MODE=0 in .env or in your host\'s variables, then restart, or redeploy on a server.',
    moved: 'Locked: this copy has moved to another machine.',
};
const SOURCE_LABELS = {
    db: 'saved',
    env: 'environment',
    default: 'default',
    safe_mode: 'safe mode',
    moved: 'moved away',
    other_place: 'live elsewhere',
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

function numberInput(row, id) {
    return el('input', {
        type: 'number',
        id,
        value: String(row.value),
        min: row.minimum ?? undefined,
        max: row.maximum ?? undefined,
        step: row.kind === 'float' ? 'any' : '1',
        disabled: row.locked,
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
            select.append(el('option', { value: choice, selected: choice === row.value, text: row.option_labels[choice] || choice }));
        }
        return select;
    }
    case 'int':
    case 'float':
        return numberInput(row, id);
    case 'timezone':
        timezoneList();
        return el('input', {
            type: 'text', id, value: row.value, list: 'settings-timezones',
            autocomplete: 'off', spellcheck: 'false', disabled: row.locked,
        });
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
    case 'lines':
        return el('textarea', { id, rows: '5', text: row.value.join('\n'), disabled: row.locked, placeholder: 'one per line' });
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
    case 'options':
        return [...field.querySelectorAll('input[type="checkbox"]:checked')].map((box) => box.value).sort();
    case 'lines':
    case 'list': {
        const seen = new Set();
        return field.querySelector(`#${id}`).value.split(row.kind === 'lines' ? '\n' : ',')
            .map((word) => word.trim().split(/\s+/).join(' '))
            .filter((word) => word && !seen.has(word.toLowerCase()) && seen.add(word.toLowerCase()));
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
    const publishing = shownRows.find((other) => other.key === 'publish_enabled')?.value;
    const go = helped(el('button', { type: 'button', className: 'link-button', text: 'Change on Today' }), 'settings.mode');
    go.addEventListener('click', () => openView('today'));
    return el('div', { className: 'form-group setting', 'data-setting': row.key },
        el('span', { className: 'setting-label', text: row.label }),
        el('p', {}, el('span', { className: 'setting-mode', text: modeWord(row.value, publishing) }), ' ', go));
}

function renderField(row) {
    if (row.key === MODE_KEY) return modeField(row);
    const id = fieldId(row.key);
    const field = explained(el('div', { className: 'form-group setting', 'data-setting': row.key }), row.help);
    const isGroup = row.kind === 'options';
    const label = isGroup
        ? el('span', { className: 'setting-label', id: `${id}-label`, text: row.label })
        : el('label', { for: id, text: row.label });
    field.append(label, control(row));

    if (row.kind === 'timezone' && !row.locked) {
        const zone = browserTimezone();
        const use = helped(el('button', { type: 'button', className: 'link-button', text: 'Use browser timezone' }), 'settings.timezone');
        use.title = zone;
        use.addEventListener('click', () => {
            field.querySelector(`#${id}`).value = zone;
            showUnsaved();
        });
        field.append(use);
    }

    const help = row.unit ? `${row.help} (${row.unit})` : row.help;
    field.append(el('p', { className: 'muted setting-help', text: help }));

    if (row.locked && LOCK_REASONS[row.source]) {
        field.append(el('p', { className: 'setting-locked', text: LOCK_REASONS[row.source] }));
    }

    const meta = el('p', { className: 'setting-meta' });
    const source = el('span', { className: `chip source-${row.source}`, text: SOURCE_LABELS[row.source] || row.source });
    source.title = row.source === 'env' && row.env ? `from ${row.env}, in .env or your host's variables` : '';
    if (row.source !== 'default') meta.append(source);
    if (row.source === 'db') {
        const reset = el('button', {
            type: 'button', className: 'link-button', text: 'Reset',
            'aria-label': `Reset ${row.label}`,
        });
        helped(reset, 'settings.reset');
        reset.addEventListener('click', () => resetSetting(row));
        meta.append(reset);
    }
    field.append(meta, el('p', { className: 'field-error', hidden: true }));
    return field;
}

let shownRows = []; // the settings on this tab, as last read
let elsewhere = []; // the ones on the platform cards

function fieldOf(key) {
    return document.querySelector(`#settings-form [data-setting="${CSS.escape(key)}"]`);
}

// The settings whose field holds something that is not saved yet.
function changedRows() {
    return shownRows.filter((row) => {
        if (row.locked || row.key === MODE_KEY) return false;
        const field = fieldOf(row.key);
        return field && !same(readValue(row, field), row.value);
    });
}

function showUnsaved() {
    const changed = changedRows();
    const names = changed.map((row) => row.label).join(', ');
    document.getElementById('settings-bar').hidden = !changed.length;
    document.getElementById('settings-unsaved').textContent = `Not saved yet: ${names}`;
    document.getElementById('settings-save').textContent = changed.length === 1 ? 'Save 1 change' : `Save ${changed.length} changes`;
}

function advancedGroup(name, rows) {
    return el('fieldset', { className: 'settings-group', 'data-group': name },
        el('legend', { text: name }), ...rows.map(renderField));
}

function render(payload) {
    shownRows = payload.settings.filter((row) => row.place !== 'platforms');
    elsewhere = payload.settings.filter((row) => row.place === 'platforms');
    document.getElementById('settings-safe-mode').hidden = !payload.safe_mode;
    const everyday = shownRows.filter((row) => row.place === 'everyday');
    const advanced = shownRows.filter((row) => row.place === 'advanced');
    document.getElementById('settings-everyday').replaceChildren(...everyday.map(renderField));
    document.getElementById('settings-advanced-title').textContent = `Advanced (${advanced.length})`;
    document.getElementById('settings-advanced-groups').replaceChildren(...payload.groups
        .map((name) => [name, advanced.filter((row) => row.group === name)])
        .filter(([, rows]) => rows.length)
        .map(([name, rows]) => advancedGroup(name, rows)));
    showUnsaved();
    filterSettings();
}

// --- find a setting ---------------------------------------------------------------
let openedBySearch = false;

function matches(row, terms) {
    const text = `${row.label} ${row.help} ${row.group} ${row.key.replaceAll('_', ' ')} ${SETTING_WORDS[row.key] || ''}`.toLowerCase();
    return terms.every((term) => text.includes(term));
}

function filterSettings() {
    const terms = document.getElementById('settings-search').value.toLowerCase().split(/\s+/).filter(Boolean);
    let found = 0;
    for (const row of shownRows) {
        const fits = matches(row, terms);
        found += fits;
        fieldOf(row.key).hidden = !fits;
    }
    const fold = document.getElementById('settings-advanced');
    let inAdvanced = false;
    for (const group of fold.querySelectorAll('.settings-group')) {
        group.hidden = !group.querySelector('.setting:not([hidden])');
        inAdvanced ||= !group.hidden;
    }
    fold.hidden = !inAdvanced;
    // Only a search opens and closes it; what the operator opened stays open.
    if (terms.length && inAdvanced && !fold.open) {
        fold.open = true;
        openedBySearch = true;
    } else if (!terms.length && openedBySearch) {
        fold.open = false;
        openedBySearch = false;
    }
    const cards = terms.length ? elsewhere.filter((row) => matches(row, terms)) : [];
    const note = document.getElementById('settings-found');
    note.replaceChildren();
    if (cards.length) {
        const go = helped(el('button', { type: 'button', className: 'link-button', text: 'Open Platforms' }), 'tab.platforms');
        go.addEventListener('click', () => openView('platforms'));
        note.append(`On each platform's card: ${cards.map((row) => row.label).join(', ')}. `, go);
    } else if (!found) {
        note.textContent = 'No setting matches.';
    }
}

// --- saving -----------------------------------------------------------------------
// A refused save is answered field by field (422), so this returns the
// status and body instead of throwing.
async function send(method, url, body) {
    const response = await request(url, { method, body: body || undefined });
    const data = await readJSON(response);
    return { ok: response.ok, status: response.status, data };
}

function reveal(field) {
    const fold = field.closest('details');
    if (fold) fold.open = true;
    field.scrollIntoView({ block: 'center' });
    field.querySelector('input, select, textarea, button')?.focus({ preventScroll: true });
}

function showErrors(errors) {
    let first = null;
    for (const [key, reason] of Object.entries(errors)) {
        const field = fieldOf(key);
        if (!field) continue;
        const node = field.querySelector('.field-error');
        node.textContent = reason;
        node.hidden = false;
        field.hidden = false;
        first ||= field;
    }
    if (first) reveal(first);
}

async function saveAll() {
    for (const node of document.querySelectorAll('#settings-form .field-error')) node.hidden = true;
    const changed = changedRows();
    if (!changed.length) return;
    const values = Object.fromEntries(changed.map((row) => [row.key, readValue(row, fieldOf(row.key))]));
    const button = document.getElementById('settings-save');
    button.disabled = true;
    try {
        const { ok, status, data } = await send('PUT', '/api/settings', { values });
        if (ok) {
            render(data);
            if (values.theme) window.ownwireTheme.set(values.theme);
            setStatus(`Saved: ${changed.map((row) => row.label).join(', ')}.`, 'ok');
        } else if (status === 422 && data?.detail?.errors) {
            setStatus('Nothing was saved: fix the marked settings.', 'error');
            showErrors(data.detail.errors);
        } else {
            setStatus(`Save failed (HTTP ${status}).`, 'error');
        }
    } catch (err) {
        setStatus(`Save failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

// Show one setting as the server now has it; the other fields keep their edits.
function replaceOne(key, payload) {
    const row = payload.settings.find((item) => item.key === key);
    shownRows = shownRows.map((item) => (item.key === key ? row : item));
    fieldOf(key).replaceWith(renderField(row));
    showUnsaved();
    filterSettings();
    return row;
}

async function resetSetting(row) {
    const url = `/api/settings/${encodeURIComponent(row.key)}`;
    try {
        const { ok, status, data } = await send('DELETE', url);
        if (!ok) throw new Error(`HTTP ${status}`);
        const now = replaceOne(row.key, data);
        setStatus(`${row.label} reset; using the ${SOURCE_LABELS[now.source]} value.`, 'ok');
        showUndo(`${row.label} reset`, async () => {
            const back = await send('PUT', '/api/settings', { values: { [row.key]: row.value } });
            if (!back.ok) throw new Error(`HTTP ${back.status}`);
            replaceOne(row.key, back.data);
            setStatus('');
        });
    } catch (err) {
        setStatus(`Reset failed: ${err.message}`, 'error');
    }
}

async function readSettings() {
    try {
        const { ok, status, data } = await send('GET', '/api/settings');
        if (!ok) throw new Error(`HTTP ${status}`);
        render(data);
        setStatus('');
    } catch (err) {
        setStatus(`Could not load settings: ${err.message}`, 'error');
    }
}

// Read the settings, unless that would drop an edit that is not saved yet.
export async function loadSettings() {
    if (!changedRows().length) await readSettings();
}

// Bring one setting into view, for an address like #settings/<key>.
export function showSetting(key) {
    const search = document.getElementById('settings-search');
    search.value = '';
    filterSettings();
    const field = fieldOf(key);
    if (field) reveal(field);
}

export function bindSettings() {
    const form = document.getElementById('settings-form');
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        saveAll();
    });
    form.addEventListener('input', showUnsaved);
    form.addEventListener('change', showUnsaved);
    document.getElementById('settings-discard').addEventListener('click', async () => {
        await readSettings();
        document.getElementById('settings-search').focus();
    });
    document.getElementById('settings-search').addEventListener('input', filterSettings);
}
