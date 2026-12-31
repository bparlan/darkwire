// frontend/static/categories.js
// Setup → Categories (M35): each category's rhythm,
// platforms, hashtags and #ad rule, and what the platforms can take in a week.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { platformIcon } from './icons.js';
import { everyText, parseHashtags, rhythmText } from './frequency_field.js';
import { PLATFORM_LABELS, PLATFORM_ORDER } from './shared.js';
import { confirmAction } from './ui.js';
import { reloadIdeas } from './ideas_state.js';

function byId(id) {
    return document.getElementById(id);
}

function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
        if (value === false || value == null) continue;
        if (key === 'text') node.textContent = value;
        else if (key === 'className') node.className = value;
        else node.setAttribute(key, value === true ? '' : value);
    }
    node.append(...children);
    return node;
}

function say(text, tone = 'muted') {
    const status = byId('categories-status');
    status.textContent = text;
    status.dataset.tone = tone;
}

async function act(work, done) {
    try {
        const result = await work();
        await loadCategories();
        reloadIdeas();
        say(typeof done === 'function' ? done(result) : done, 'ok');
    } catch (err) {
        say(err.message, 'error');
    }
}

function field(id, label, control) {
    return el('div', { className: 'form-group' }, el('label', { for: id, text: label }), control);
}

function ideasText(count) {
    return count === 1 ? '1 idea' : `${count} ideas`;
}

function categoryForm(row) {
    const id = (name) => `category-${row.key}-${name}`;
    const label = helped(el('input', { type: 'text', id: id('label'), value: row.label, maxlength: '40' }), 'category.name');
    const kind = helped(el('select', { id: id('kind') }), 'category.kind');
    kind.append(new Option('Repeats', 'recurring'), new Option('Posts once', 'one_shot'));
    kind.value = row.kind;
    const days = helped(el('input', { type: 'number', id: id('days'), min: '1', max: '365', step: '1', value: String(row.cooldown_hours / 24) }), 'category.days');
    const stop = helped(el('input', { type: 'number', id: id('stop'), min: '1', max: '3650', step: '1', value: row.lifetime_days, placeholder: 'never' }), 'category.stop');
    const tags = helped(el('input', { type: 'text', id: id('tags'), value: row.hashtags.join(' '), placeholder: 'none' }), 'category.tags');
    const disclose = helped(el('input', { type: 'checkbox', id: id('ad') }), 'category.ad');
    disclose.checked = row.disclose;
    const boxes = PLATFORM_ORDER.map((name) => {
        const box = helped(el('input', { type: 'checkbox', value: name }), 'category.platforms');
        box.checked = row.platforms.includes(name);
        return el('label', { className: 'platform-choice' }, box, platformIcon(name), PLATFORM_LABELS[name] || name);
    });
    const sync = () => {
        days.disabled = kind.value !== 'recurring';
        stop.disabled = days.disabled;
    };
    kind.addEventListener('change', sync);
    sync();

    const form = el('form', { novalidate: true },
        el('div', { className: 'form-row' }, field(label.id, 'Name', label), field(kind.id, 'Frequency', kind)),
        el('div', { className: 'form-row' }, field(days.id, 'Every how many days', days), field(stop.id, 'Stop after (days)', stop)),
        field(tags.id, 'Hashtags for new ideas', tags),
        el('fieldset', { className: 'form-group' },
            el('legend', { text: 'Platforms for new ideas' }),
            el('div', { className: 'platform-picker' }, ...boxes)),
        el('label', { className: 'inline-check' }, disclose, ' Posts carry #ad (links that pay you)'),
        ...(row.key === 'RefLink' ? [el('p', { className: 'muted', text: 'Without it, the text says in plain words that the link is your referral link.' })] : []),
    );
    const buttons = el('div', { className: 'dialog-actions' }, helped(el('button', { type: 'submit', className: 'primary', text: `Save ${row.label}` }), 'category.save'));
    if (!row.built_in) {
        const remove = helped(el('button', { type: 'button', text: 'Delete' }), 'category.delete');
        remove.setAttribute('aria-label', `Delete category ${row.label}`);
        remove.addEventListener('click', async () => {
            const yes = await confirmAction({ title: `Delete ${row.label}?`, message: 'Only a category no idea uses can be deleted.', confirmLabel: 'Delete', danger: true });
            if (yes) await act(() => sendJSON('DELETE', `/api/categories/${encodeURIComponent(row.key)}`), `Deleted ${row.label}.`);
        });
        buttons.prepend(remove);
    }
    form.append(buttons);
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        const recurring = kind.value === 'recurring';
        if (recurring && !(Number(days.value) > 0)) {
            say('Enter how many days between posts.', 'error');
            days.focus();
            return;
        }
        const body = {
            label: label.value.trim(),
            kind: kind.value,
            lifetime_days: recurring && stop.value.trim() ? Number(stop.value) : null,
            hashtags: parseHashtags(tags.value),
            platforms: boxes.map((box) => box.querySelector('input')).filter((box) => box.checked).map((box) => box.value),
            disclose: disclose.checked,
        };
        if (recurring) body.every_days = Number(days.value);
        act(
            () => sendJSON('PUT', `/api/categories/${encodeURIComponent(row.key)}`, body),
            (saved) => `Saved ${body.label}. ${ideasText(row.following)} following it.${saved.cleaned ? ` Took #ad out of ${saved.cleaned} ${saved.cleaned === 1 ? 'draft' : 'drafts'}.` : ''}`,
        );
    });
    const own = row.ideas - row.following;
    return el('details', { className: 'category' },
        helped(el('summary', {},
            el('strong', { text: row.label }),
            ` ${rhythmText(row)} · ${ideasText(row.ideas)}${own ? `, ${own} with ${own === 1 ? 'its' : 'their'} own frequency` : ''}${row.disclose ? ' · #ad' : ''}`), 'category.open'),
        form);
}

function fitRow(row) {
    const free = Math.max(0, row.allowed - row.asked);
    return el('tr', { className: row.over ? 'fit-over' : '' },
        el('th', { scope: 'row' }, el('span', { className: 'platform-inline' }, platformIcon(row.platform), PLATFORM_LABELS[row.platform] || row.platform)),
        el('td', { text: String(row.asked) }),
        el('td', { text: String(row.allowed) }),
        el('td', { text: row.over ? 'too much' : `${Math.floor(free)} left for one-shots` }));
}

function renderProposal(proposal, categories) {
    const box = byId('categories-proposal');
    box.replaceChildren();
    if (!proposal.length) return;
    const names = new Map(categories.map((row) => [row.key, row.label]));
    const text = proposal.map((step) => `${names.get(step.key)} ${everyText(step.to_days)} instead of ${everyText(step.from_days)}`).join(', ');
    const use = helped(el('button', { type: 'button', className: 'primary', text: 'Use this' }), 'category.use');
    use.addEventListener('click', () => act(async () => {
        for (const step of proposal) {
            await sendJSON('PUT', `/api/categories/${encodeURIComponent(step.key)}`, { every_days: step.to_days });
        }
    }, 'Saved the slower frequencies.'));
    box.append(el('p', { text: `To make it fit: ${text}.` }), use);
}

export async function loadCategories() {
    try {
        const data = await getJSON('/api/categories');
        byId('categories-list').replaceChildren(...data.categories.map(categoryForm));
        const rank = (row) => PLATFORM_ORDER.indexOf(row.platform);
        const shown = data.fit.filter((row) => row.on).sort((a, b) => rank(a) - rank(b));
        byId('categories-fit').replaceChildren(...shown.map(fitRow));
        renderProposal(data.proposal, data.categories);
        say('');
    } catch (err) {
        say(`Could not load categories: ${err.message}`, 'error');
    }
}

export function bindCategories() {
    byId('category-add-form')?.addEventListener('submit', (event) => {
        event.preventDefault();
        const input = byId('category-add');
        const label = input.value.trim();
        if (!label) {
            say('Give the category a name.', 'error');
            input.focus();
            return;
        }
        act(async () => {
            await sendJSON('POST', '/api/categories', { label, every_days: 28 });
            input.value = '';
        }, `Added ${label}. Open it to set its frequency.`);
    });
}
