// frontend/static/media.js
//
// Images (M32S2): the Image section of an idea's detail row and the
// alt-text editor shared with the Review cards. Everything goes through the
// M32S1 routes; nothing here approves or posts.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { confirmAction, noticeAction } from './ui.js';
import { PLATFORM_LABELS } from './shared.js';

export const ALT_MAX_CHARS = 1000;
// media/files.py MAX_SOURCE_BYTES: a larger file is refused before it is read.
export const MAX_IMAGE_BYTES = 20 * 1024 * 1024;
const ACCEPTED = 'image/jpeg,image/png,image/webp';

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

export function mediaFileUrl(mediaId) {
    return `/api/media/${encodeURIComponent(mediaId)}/file`;
}

// The file's bytes as base64, without the data-URL prefix.
function readBase64(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(',', 2)[1] || '');
        reader.onerror = () => reject(reader.error || new Error('could not read the file'));
        reader.readAsDataURL(file);
    });
}

export function imagePreview(mediaId, altText, className = 'media-preview') {
    const img = el('img', null, className);
    img.src = mediaFileUrl(mediaId);
    img.alt = altText || '';
    img.loading = 'lazy';
    return img;
}

// A labelled alt-text box with Save and, when the vision model is set,
// "Draft alt text with AI". `onSaved(media)` runs after a save.
export function altEditor(media, subject, onSaved) {
    const box = el('div', null, 'alt-editor');
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', `Alt-text editor for the image of ${subject}`);
    const label = el('label', 'Alt text');
    const area = helped(document.createElement('textarea'), 'review.alt');
    area.rows = 3;
    area.maxLength = ALT_MAX_CHARS;
    area.value = media.alt_text || '';
    area.setAttribute('aria-label', `Alt text for the image of ${subject}`);
    area.placeholder = 'Describe what matters in the image for someone who cannot see it.';
    label.append(area);
    const count = el('span', null, 'muted alt-count');
    let drafted = null; // the AI proposal, while it is unchanged
    const updateCount = () => {
        count.textContent = `${area.value.trim().length}/${ALT_MAX_CHARS}`
            + (area.value.trim() ? '' : ' · drafts with this image need alt text before approval');
    };
    area.addEventListener('input', updateCount);
    updateCount();

    const actions = el('div', null, 'row-actions');
    const save = helped(el('button', 'Save alt text', 'primary'), 'image.save');
    save.type = 'button';
    save.setAttribute('aria-label', `Save alt text for the image of ${subject}`);
    save.addEventListener('click', async () => {
        save.disabled = true;
        try {
            const result = await sendJSON('PUT', `/api/media/${encodeURIComponent(media.id)}/alt`, {
                alt_text: area.value,
                drafted_by_ai: drafted !== null && area.value === drafted,
            });
            if (onSaved) await onSaved(result.media);
        } catch (err) {
            await noticeAction({ title: 'Could not save alt text', message: err.message });
        } finally {
            save.disabled = false;
        }
    });
    actions.append(save);

    // Offered only when AI alt text is on (a vision model is set).
    getJSON(`/api/media/${encodeURIComponent(media.id)}`).then((info) => {
        if (!info.ai_alt) return;
        const draft = helped(el('button', 'Draft alt text with AI'), 'image.draft');
        draft.type = 'button';
        draft.setAttribute('aria-label', `Draft alt text with AI for the image of ${subject}`);
        draft.title = 'The model proposes; nothing is saved until you save it.';
        draft.addEventListener('click', async () => {
            draft.disabled = true;
            try {
                const result = await sendJSON('POST', `/api/media/${encodeURIComponent(media.id)}/alt/draft`);
                area.value = result.alt_text || '';
                drafted = area.value;
                updateCount();
                area.focus();
            } catch (err) {
                await noticeAction({ title: 'Could not draft alt text', message: err.message });
            } finally {
                draft.disabled = false;
            }
        });
        actions.append(draft);
    }).catch(() => {});

    box.append(label, count, actions);
    return box;
}

// After a detach or a swap: approved drafts that still post the old image
// (audit A5). Offers to unapprove them; nothing changes without a yes.
export async function offerUnapprove(result, subject) {
    const still = (result && result.approved_with_old_image) || [];
    if (!still.length || !result.old_media_id) return false;
    const names = still
        .map((draft) => `${PLATFORM_LABELS[draft.platform] || draft.platform} ${draft.spec_id}`)
        .join(', ');
    const yes = await confirmAction({
        title: 'Approved drafts still post the old image',
        message: `${still.length} approved draft(s) of ${subject} still carry the image you `
            + `replaced or removed: ${names}. Unapprove them, so they post nothing until `
            + 'you approve them again?',
        confirmLabel: 'Unapprove them',
        cancelLabel: 'Keep them approved',
        danger: true,
    });
    if (!yes) return false;
    try {
        await sendJSON('POST', `/api/media/${encodeURIComponent(result.old_media_id)}/unapprove`, {
            content_ids: still.map((draft) => draft.id),
        });
        return true;
    } catch (err) {
        await noticeAction({ title: 'Could not unapprove the drafts', message: err.message });
        return false;
    }
}

// Attach one file to an idea. Throws with a plain reason when it cannot.
export async function attachImage(ideaId, file) {
    if (file.size > MAX_IMAGE_BYTES) {
        throw new Error(`${file.name} is ${(file.size / 1048576).toFixed(1)} MB; `
            + `the limit is ${MAX_IMAGE_BYTES / 1048576} MB.`);
    }
    return sendJSON('POST', `/api/ideas/${encodeURIComponent(ideaId)}/media`, {
        filename: file.name,
        data_base64: await readBase64(file),
    });
}

// The Image section of an idea's detail row. `onChange()` re-renders it.
export function imageSection(idea, onChange) {
    const subject = idea.topic || idea.id;
    const section = el('section', null, 'idea-image');
    section.setAttribute('aria-label', `Image of ${subject}`);
    section.append(el('h4', 'Image'));

    if (!idea.media_id) {
        const label = el('label', 'Attach an image (JPEG, PNG or WebP)');
        const input = helped(document.createElement('input'), 'idea.image');
        input.type = 'file';
        input.accept = ACCEPTED;
        input.setAttribute('aria-label', `Attach image to ${subject}`);
        input.addEventListener('change', async () => {
            const file = input.files && input.files[0];
            if (!file) return;
            input.disabled = true;
            try {
                const result = await attachImage(idea.id, file);
                await offerUnapprove(result, subject);
                await onChange();
            } catch (err) {
                input.disabled = false;
                input.value = '';
                await noticeAction({ title: 'Could not attach the image', message: err.message });
            }
        });
        label.append(input);
        section.append(
            label,
            el('p', 'Location and camera data are removed before the image is stored.', 'muted'),
        );
        return section;
    }

    const holder = el('div', null, 'idea-image-body');
    section.append(holder);
    getJSON(`/api/media/${encodeURIComponent(idea.media_id)}`).then(({ media }) => {
        const remove = helped(el('button', 'Remove image'), 'image.remove');
        remove.type = 'button';
        remove.setAttribute('aria-label', `Remove the image from ${subject}`);
        remove.addEventListener('click', async () => {
            remove.disabled = true;
            try {
                const result = await sendJSON('DELETE', `/api/ideas/${encodeURIComponent(idea.id)}/media`);
                await offerUnapprove(result, subject);
                await onChange();
            } catch (err) {
                remove.disabled = false;
                await noticeAction({ title: 'Could not remove the image', message: err.message });
            }
        });
        holder.replaceChildren(
            imagePreview(media.id, media.alt_text),
            el('p', `${media.width}×${media.height} · ${media.mime}`, 'muted'),
            altEditor(media, subject, onChange),
            el('p', 'Drafts written from now on carry this image; redraft existing ones to include it. '
                + 'Removing it asks whether approved drafts that carry it should be unapproved.', 'muted'),
            remove,
        );
    }).catch((err) => {
        holder.replaceChildren(el('p', `Could not load the image: ${err.message}`, 'muted'));
    });
    return section;
}
