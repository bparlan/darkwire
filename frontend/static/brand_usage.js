// frontend/static/brand_usage.js
//
// The Brand Ledger's "Brand use" panel, from GET /api/brands/usage: ideas
// that type a brand handle by hand (convert them to tokens) and mentions no
// brand matches (add them as brands; until then they are never tagged).

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { useBrandTokens } from './idea_edit.js';
import { confirmAction, noticeAction } from './ui.js';

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function button(label, aria, onClick) {
    const node = el('button', '', label);
    node.type = 'button';
    node.setAttribute('aria-label', aria);
    node.addEventListener('click', onClick);
    return node;
}

export async function loadBrandUsage() {
    try {
        return await getJSON('/api/brands/usage');
    } catch {
        return null;
    }
}

// One brand's usage row, matched case-insensitively by key.
export function brandUsageFor(usage, key) {
    return (usage?.brands || []).find((row) => row.key.toLowerCase() === key.toLowerCase()) || null;
}

function typedIdeas(usage) {
    const ideas = new Map();
    for (const brand of usage.brands) {
        for (const row of brand.typed_ideas) {
            const entry = ideas.get(row.idea_id) || { ...row, mentions: [] };
            entry.mentions.push(...row.mentions);
            ideas.set(row.idea_id, entry);
        }
    }
    return [...ideas.values()];
}

async function convertAll(ideas, onChanged) {
    const yes = await confirmAction({
        title: `Use brand tokens in ${ideas.length} ideas?`,
        message: 'Each typed handle that matches a brand becomes its {{brand:key}} token. '
            + 'Drafts keep their current text; redraft an idea from its row when you want '
            + 'the new wording. Nothing is posted.',
        confirmLabel: `Convert ${ideas.length}`,
    });
    if (!yes) return;
    const failed = [];
    for (const idea of ideas) {
        try {
            await sendJSON('POST', `/api/ideas/${encodeURIComponent(idea.idea_id)}/brand-tokens`);
        } catch {
            failed.push(idea.topic || idea.idea_id);
        }
    }
    if (failed.length) {
        await noticeAction({ title: 'Some ideas were not converted', message: failed.join(', ') });
    }
    await onChanged();
}

function typedSection(usage, onChanged) {
    const ideas = typedIdeas(usage);
    const section = el('section', 'brand-use-block');
    section.setAttribute('aria-label', 'Typed handles');
    const head = el('div', 'brand-use-head');
    head.append(el('h3', '', 'Typed by hand'));
    if (!ideas.length) {
        section.append(head, el('p', 'muted', 'Every idea names its brands with tokens.'));
        return section;
    }
    head.append(helped(button(
        `Use tokens in all ${ideas.length}`,
        `Use brand tokens in all ${ideas.length} ideas`,
        () => convertAll(ideas, onChanged),
    ), 'brands.tokens'));
    const note = el('p', 'muted', `${ideas.length} ideas type a brand handle; a token says which brand you mean and posts each platform's own account.`);
    const list = el('ul', 'brand-use-list');
    for (const idea of ideas) {
        const item = el('li');
        item.append(
            el('span', 'brand-use-topic', idea.topic || idea.idea_id),
            el('span', 'muted-id', idea.idea_id),
            el('code', 'muted', [...new Set(idea.mentions)].join(' ')),
            helped(button('Use tokens', `Use brand tokens in ${idea.topic || idea.idea_id}`, async (event) => {
                event.currentTarget.disabled = true;
                try {
                    await useBrandTokens(idea.idea_id);
                } catch (err) {
                    await noticeAction({ title: 'Could not use brand tokens', message: err.message });
                }
                await onChanged();
            }), 'brands.tokens'),
        );
        list.append(item);
    }
    section.append(head, note, list);
    return section;
}

function untrackedSection(usage, onAddBrand) {
    if (!usage.untracked.length) return null;
    const section = el('section', 'brand-use-block');
    section.setAttribute('aria-label', 'Mentions with no brand');
    section.append(el('h3', '', 'Mentions with no brand'));
    section.append(el('p', 'muted', 'Never tagged in a draft until they are in the ledger.'));
    const list = el('ul', 'brand-use-list');
    for (const row of usage.untracked) {
        const item = el('li');
        const key = row.mention.replace(/^@/, '').split('@')[0];
        item.append(
            el('code', '', row.mention),
            el('span', 'muted', `in ${row.ideas.length} idea${row.ideas.length === 1 ? '' : 's'}`),
            helped(button('Add as brand', `Add ${row.mention} as a brand`, () => onAddBrand(key)), 'brands.add'),
        );
        list.append(item);
    }
    section.append(list);
    return section;
}

export function renderBrandUsage(usage, { onChanged, onAddBrand }) {
    const host = document.getElementById('brand-usage');
    if (!host) return;
    host.replaceChildren();
    if (!usage) {
        host.append(el('p', 'muted', 'Brand use could not be loaded.'));
        return;
    }
    const parts = [typedSection(usage, onChanged), untrackedSection(usage, onAddBrand)];
    host.append(...parts.filter(Boolean));
}
