// frontend/static/idea_edit.js
//
// Edit everything an idea has (M35): text, link, hashtags, category,
// frequency, platforms and image; and insert {{brand:key}} tokens into
// any idea text box. Saving never touches drafts: when the text, link or
// hashtags changed, the operator is offered a redraft of each platform written from
// the old text (POST /api/contents/{idea}/{platform}/rerender).

import { getJSON, sendJSON } from './api.js';
import { confirmAction, noticeAction } from './ui.js';
import { frequencyField, parseHashtags } from './frequency_field.js';
import { selectedPlatforms, setPlatforms } from './idea_form.js';
import { imageSection } from './media.js';

const TOKEN = /\{\{brand:([^{}]+)\}\}/gi;

let brands = [];
let editing = null;
let onSaved = null;

function byId(id) {
    return document.getElementById(id);
}

async function loadBrandList() {
    try {
        brands = await getJSON('/api/brands');
    } catch {
        brands = [];
    }
    return brands;
}

function fillBrandSelect(select) {
    const first = new Option('Insert brand…', '');
    const options = brands.map((brand) => new Option(
        brand.display_name === brand.key ? brand.key : `${brand.display_name} (${brand.key})`,
        brand.key,
    ));
    select.replaceChildren(first, ...options);
    select.disabled = brands.length === 0;
    select.title = brands.length ? '' : 'No brands yet: add them on the Brands page';
}

// Which brands a text names, and which tokens name no brand.
export function brandSummary(text) {
    const known = new Map(brands.map((brand) => [brand.key.toLowerCase(), brand]));
    const named = [];
    const unknown = [];
    for (const match of (text || '').matchAll(TOKEN)) {
        const key = match[1].trim();
        const brand = known.get(key.toLowerCase());
        const list = brand ? named : unknown;
        const label = brand ? brand.display_name : key;
        if (!list.includes(label)) list.push(label);
    }
    return { named, unknown };
}

function renderSummary(textarea, line) {
    if (!line) return;
    const { named, unknown } = brandSummary(textarea.value);
    const parts = [];
    if (named.length) parts.push(`Brands: ${named.join(', ')}`);
    if (unknown.length) parts.push(`Unknown (drafts will block): ${unknown.join(', ')}`);
    line.textContent = parts.join(' · ') || 'No brand tokens. Insert one to mention a brand by its handle on each platform.';
    line.dataset.tone = unknown.length ? 'error' : 'muted';
}

function insertAtCursor(textarea, text) {
    const start = textarea.selectionStart ?? textarea.value.length;
    const end = textarea.selectionEnd ?? start;
    const before = textarea.value.slice(0, start);
    const pad = before && !/\s$/.test(before) ? ' ' : '';
    textarea.setRangeText(`${pad}${text}`, start, end, 'end');
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    textarea.focus();
}

// Wire a brand <select> to a textarea, with an optional summary line.
export function bindBrandInserter(textareaId, selectId, summaryId) {
    const textarea = byId(textareaId);
    const select = byId(selectId);
    const line = summaryId ? byId(summaryId) : null;
    if (!textarea || !select) return;
    select.addEventListener('focus', async () => {
        if (brands.length) return;
        await loadBrandList();
        fillBrandSelect(select);
    });
    select.addEventListener('change', () => {
        if (!select.value) return;
        insertAtCursor(textarea, `{{brand:${select.value}}}`);
        select.value = '';
    });
    textarea.addEventListener('input', () => renderSummary(textarea, line));
    loadBrandList().then(() => {
        fillBrandSelect(select);
        renderSummary(textarea, line);
    });
}

let frequency = null;

function editFrequency() {
    if (frequency) return frequency;
    frequency = frequencyField(byId('idea-edit-frequency'), 'idea-edit', {
        platforms: () => selectedPlatforms('idea-edit-platforms'),
    });
    byId('idea-edit-platforms').addEventListener('change', () => frequency.refresh());
    return frequency;
}

// The image is saved at once, on its own: it does not wait for Save idea.
function renderImage(idea) {
    byId('idea-edit-image').replaceChildren(imageSection(idea, async () => {
        const fresh = await getJSON(`/api/ideas?q=${encodeURIComponent(idea.id)}`);
        const found = (Array.isArray(fresh) ? fresh : fresh.ideas).find((row) => row.id === idea.id);
        if (editing?.id === idea.id && found) renderImage(found);
        imageChanged = true;
    }));
}

let imageChanged = false;

export async function openIdeaEditor(idea, saved) {
    editing = idea;
    onSaved = saved;
    const dialog = byId('idea-edit-dialog');
    byId('idea-edit-title').textContent = `Edit idea ${idea.topic || idea.id}`;
    byId('idea-edit-topic').value = idea.topic || '';
    byId('idea-edit-content').value = idea.base_content || '';
    byId('idea-edit-status').textContent = '';
    byId('idea-edit-save').disabled = false;
    byId('idea-edit-link').value = idea.link_url || '';
    byId('idea-edit-hashtags').value = (idea.hashtags || []).join(' ');
    setPlatforms('idea-edit-platforms', idea.platforms || []);
    renderImage(idea);
    try {
        await Promise.all([loadBrandList(), editFrequency().load(idea)]);
    } catch (err) {
        byId('idea-edit-status').textContent = `Could not load categories: ${err.message}`;
        byId('idea-edit-save').disabled = true;
    }
    fillBrandSelect(byId('idea-edit-brand'));
    renderSummary(byId('idea-edit-content'), byId('idea-edit-brands'));
    if (!dialog.open) dialog.showModal();
    byId('idea-edit-content').focus();
}

async function redraft(ideaId, platforms) {
    const failed = [];
    for (const platform of platforms) {
        try {
            await sendJSON(
                'POST',
                `/api/contents/${encodeURIComponent(ideaId)}/${encodeURIComponent(platform)}/rerender`,
            );
        } catch (err) {
            failed.push(`${platform}: ${err.status ? err.message : 'network error'}`);
        }
    }
    return failed;
}

// After the base content changed: offer to redraft the platforms whose
// drafts came from the old text. Resolves once the operator has answered.
export async function offerRedraft(ideaId, drafted) {
    if (!drafted?.length) return false;
    const yes = await confirmAction({
        title: 'Redraft from the new text?',
        message: `${drafted.join(', ')} still carry drafts written from the old text. `
            + 'Redrafting writes a new draft for each; an approved one goes back to review. '
            + 'Published posts stay in history. Nothing is posted.',
        confirmLabel: `Redraft ${drafted.length}`,
        cancelLabel: 'Keep old drafts',
    });
    if (!yes) return false;
    const failed = await redraft(ideaId, drafted);
    if (failed.length) {
        await noticeAction({ title: 'Some redrafts failed', message: failed.join('\n') });
    }
    return true;
}

// Replace an idea's typed brand handles with tokens, then offer a redraft.
export async function useBrandTokens(ideaId) {
    const result = await sendJSON('POST', `/api/ideas/${encodeURIComponent(ideaId)}/brand-tokens`);
    await offerRedraft(ideaId, result.drafted);
    return result;
}

async function save(event) {
    event.preventDefault();
    if (!editing) return;
    const button = byId('idea-edit-save');
    const status = byId('idea-edit-status');
    const topic = byId('idea-edit-topic').value.trim();
    const content = byId('idea-edit-content').value;
    // An imported idea may have no text yet; that must not block the rest.
    if (!topic || (!content.trim() && (editing.base_content || '').trim())) {
        status.textContent = 'Topic and base content are both required.';
        return;
    }
    const platforms = selectedPlatforms('idea-edit-platforms');
    if (!platforms.length) {
        status.textContent = 'Choose at least one target platform.';
        return;
    }
    const rhythm = editFrequency().read();
    if (rhythm.error) {
        status.textContent = rhythm.error;
        return;
    }
    button.disabled = true;
    status.textContent = 'Saving…';
    try {
        const result = await sendJSON(
            'PATCH',
            `/api/ideas/${encodeURIComponent(editing.id)}`,
            {
                topic,
                ...(content.trim() ? { base_content: content } : {}),
                link_url: byId('idea-edit-link').value.trim(),
                hashtags: parseHashtags(byId('idea-edit-hashtags').value),
                platforms,
                ...rhythm,
            },
        );
        byId('idea-edit-dialog').close();
        const ideaId = editing.id;
        await offerRedraft(ideaId, result.drafted);
        await onSaved?.(ideaId);
    } catch (err) {
        button.disabled = false;
        status.textContent = `Save failed: ${err.message}`;
    }
}

export function bindIdeaEditor() {
    byId('idea-edit-form')?.addEventListener('submit', save);
    byId('idea-edit-cancel')?.addEventListener('click', () => byId('idea-edit-dialog').close());
    byId('idea-edit-dialog')?.addEventListener('close', () => {
        const ideaId = editing?.id;
        editing = null;
        if (imageChanged && ideaId) onSaved?.(ideaId);
        imageChanged = false;
    });
    const textarea = byId('idea-edit-content');
    const select = byId('idea-edit-brand');
    select?.addEventListener('change', () => {
        if (!select.value) return;
        insertAtCursor(textarea, `{{brand:${select.value}}}`);
        select.value = '';
    });
    textarea?.addEventListener('input', () => renderSummary(textarea, byId('idea-edit-brands')));
}
