// frontend/static/frequency_field.js
// Category and frequency of one idea (M35), shared by New idea and Edit idea.
// The idea follows its category's rhythm or has its own; a line below says
// when a platform is asked for more posts a week than its daily limit allows.

import { helped } from './help.js';
import { getJSON } from './api.js';
import { PLATFORM_LABELS } from './shared.js';

export const DEFAULT_CATEGORY = 'idea';
const HOURS_PER_DAY = 24;
const FIT_DELAY_MS = 250;
const PRESETS = [7, 14, 28, 56];

export function everyText(days) {
    if (days === 1) return 'every day';
    if (days === 7) return 'every week';
    if (days % 7 === 0) return `every ${days / 7} weeks`;
    return `every ${Number(days.toFixed(1))} days`;
}

export function rhythmText(row) {
    if (row.kind !== 'recurring') return row.right_away ? 'once, right away' : 'once';
    const days = (row.cooldown_hours ?? 168) / HOURS_PER_DAY;
    const stop = row.lifetime_days ? `, for ${row.lifetime_days} days` : '';
    return `${everyText(days)}${stop}`;
}

export async function fetchCategories() {
    return (await getJSON('/api/categories')).categories;
}

function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
        if (key === 'text') node.textContent = value;
        else if (key === 'className') node.className = value;
        else node.setAttribute(key, value);
    }
    node.append(...children);
    return node;
}

function group(id, text, control) {
    return el('div', { className: 'form-group' }, el('label', { for: id, text }), control);
}

// `platforms()` returns the ticked platforms; `onCategory(category)` runs when
// the operator picks another category (not when the form is filled). `keep`
// (several ideas at once) adds "Leave as is" to both, and starts there.
export function frequencyField(container, prefix, { platforms, onCategory, keep = false }) {
    const category = helped(el('select', { id: `${prefix}-category` }), 'idea.category');
    const repeats = helped(el('select', { id: `${prefix}-repeats` }), 'idea.repeats');
    const days = helped(el('input', { type: 'number', id: `${prefix}-days`, min: '1', max: '365', step: '1' }), 'category.days');
    const stop = helped(el('input', { type: 'number', id: `${prefix}-stop`, min: '1', max: '3650', step: '1', placeholder: 'never' }), 'category.stop');
    const fit = el('p', { className: 'frequency-fit', role: 'status' });
    const daysGroup = group(days.id, 'Every how many days', days);
    const stopGroup = group(stop.id, 'Stop after (days)', stop);
    container.replaceChildren(
        el('div', { className: 'form-row' }, group(category.id, 'Category', category), group(repeats.id, 'Repeats', repeats)),
        el('div', { className: 'form-row' }, daysGroup, stopGroup),
        fit,
    );
    let categories = [];
    let ideaId = null;
    let timer = null;
    let asked = 0;

    let loaded = '';

    const state = () => [repeats.value, days.value, stop.value].join('|');
    const chosen = () => categories.find((row) => row.key === category.value);

    function fillRepeats(value) {
        const row = chosen();
        const follow = row ? `As ${row.label}: ${rhythmText(row)}` : 'As the category';
        repeats.replaceChildren(
            new Option(follow, 'follow'),
            new Option('Once, over a week', 'once'),
            new Option('Once, right away', 'now'),
            ...PRESETS.map((n) => new Option(everyText(n).replace(/^e/, 'E'), String(n))),
            new Option('Other…', 'custom'),
        );
        if (keep) repeats.prepend(new Option('Leave as is', 'keep'));
        repeats.value = value;
    }

    function everyDays() {
        if (['keep', 'once', 'now'].includes(repeats.value)) return null;
        if (repeats.value === 'custom') return Number(days.value) || null;
        if (repeats.value !== 'follow') return Number(repeats.value);
        const row = chosen();
        return row && row.kind === 'recurring' ? row.cooldown_hours / HOURS_PER_DAY : null;
    }

    async function checkFit() {
        const request = ++asked;
        const every = everyDays();
        const targets = platforms();
        if (!every || !targets.length) {
            fit.textContent = '';
            return;
        }
        const query = new URLSearchParams({ days: String(every) });
        for (const name of targets) query.append('platforms', name);
        if (ideaId) query.set('exclude', ideaId);
        try {
            const { fit: rows } = await getJSON(`/api/categories/fit?${query}`);
            if (request !== asked) return; // a newer choice is on its way
            const over = rows.filter((row) => row.over && targets.includes(row.platform));
            fit.textContent = over
                .map((row) => `${PLATFORM_LABELS[row.platform] || row.platform}: ${row.asked} regular posts a week asked, ${row.allowed} possible.`)
                .join(' ');
        } catch {
            fit.textContent = ''; // advice only: saving does not depend on it
        }
    }

    function sync() {
        daysGroup.hidden = repeats.value !== 'custom';
        stopGroup.hidden = ['keep', 'follow', 'once', 'now'].includes(repeats.value);
        clearTimeout(timer);
        timer = setTimeout(checkFit, FIT_DELAY_MS);
    }

    category.addEventListener('change', () => {
        fillRepeats(repeats.value);
        if (chosen()) onCategory?.(chosen());
        sync();
    });
    repeats.addEventListener('change', () => {
        sync();
        if (repeats.value === 'custom') days.focus();
    });
    days.addEventListener('input', sync);

    return {
        // Fill from an idea, or with a new idea's defaults.
        async load(idea) {
            categories = await fetchCategories();
            ideaId = idea?.id || null;
            category.replaceChildren(...categories.map((row) => new Option(row.label, row.key)));
            if (keep) category.prepend(new Option('Leave as is', ''));
            const key = idea?.category || (keep ? '' : DEFAULT_CATEGORY);
            if (key && !categories.some((row) => row.key === key)) category.append(new Option(key, key));
            category.value = key;
            const every = (idea?.cooldown_hours ?? 168) / HOURS_PER_DAY;
            let value = keep ? 'keep' : 'follow';
            if (idea && !idea.follows_category) {
                if (idea.kind !== 'recurring') value = idea.right_away ? 'now' : 'once';
                else value = PRESETS.includes(every) ? String(every) : 'custom';
            }
            fillRepeats(value);
            days.value = value === 'custom' ? String(every) : '';
            stop.value = value !== 'follow' && idea?.lifetime_days ? String(idea.lifetime_days) : '';
            loaded = state();
            sync();
        },
        refresh: sync,
        // Pick a category from code, as if the operator had: it is followed.
        choose(key) {
            if (!categories.some((row) => row.key === key)) return;
            category.value = key;
            fillRepeats('follow');
            onCategory?.(chosen());
            sync();
        },
        // "Referral links · every 4 weeks"
        describe() {
            const row = chosen();
            const rhythm = repeats.value === 'follow' && row ? rhythmText(row) : repeats.selectedOptions[0]?.textContent.toLowerCase();
            return [row?.label, rhythm].filter(Boolean).join(' · ');
        },
        // What the API takes, or an error text. An idea's untouched frequency
        // is left out, so saving another field never rewrites it.
        read() {
            if (ideaId && state() === loaded) return { category: category.value };
            if (repeats.value === 'custom' && !(Number(days.value) > 0)) {
                days.focus();
                return { error: 'Enter how many days between posts.' };
            }
            const chosenCategory = category.value ? { category: category.value } : {};
            if (repeats.value === 'keep') return chosenCategory;
            if (repeats.value === 'follow') return { ...chosenCategory, frequency: { follow: true } };
            if (repeats.value === 'once') return { ...chosenCategory, frequency: { kind: 'one_shot' } };
            if (repeats.value === 'now') return { ...chosenCategory, frequency: { kind: 'one_shot', right_away: true } };
            const frequency = { kind: 'recurring', every_days: everyDays() };
            if (stop.value.trim()) frequency.lifetime_days = Number(stop.value);
            return { ...chosenCategory, frequency };
        },
    };
}

export function parseHashtags(text) {
    return text.split(/[\s,]+/).filter(Boolean);
}
