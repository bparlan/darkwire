// frontend/static/idea_detail.js
// One idea on its campaign's page: base content, facts, controls and drafts.

import { helped } from './help.js';
import { rhythmText } from './frequency_field.js';
import { openIdeaEditor, useBrandTokens } from './idea_edit.js';
import { getJSON } from './api.js';
import { noticeAction } from './ui.js';
import { PLATFORM_LABELS, draftStateAction, formatWhen, statusChip } from './shared.js';
import { schedulerRows } from './scheduler.js';
import { openDraftDialog, setContentState } from './contents.js';
import { inCampaign, leaveCampaign } from './campaigns.js';
import { archiveIdea, generateDrafts, reviewIdea, toggleIdeaPause } from './idea_actions.js';
import { approvalNotes, refreshIdeaSurface } from './ideas_state.js';
import { waitsForReview } from './library_rows.js';
import { isWriting } from './writing.js';
import { imagePreview, imageSection } from './media.js';

export function metaEntry(list, label, value) {
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    if (value instanceof Node) {
        dd.appendChild(value);
    } else {
        dd.textContent = value;
    }
    list.append(dt, dd);
}

export function draftStateLabel(action) {
    return action === 'approve' ? 'Approve' : action === 'pause' ? 'Pause' : 'Resume';
}

export function scheduledRow(contentId) {
    return schedulerRows.find((row) => row.content_id === contentId);
}

// The draft's own image and its approved alt text (audit A5): a draft keeps
// the image it was written with, which may no longer be the idea's. One
// request per rendered idea object, shared by its cards.
const draftImagesByIdea = new WeakMap();

function draftImages(idea) {
    let pending = draftImagesByIdea.get(idea);
    if (!pending) {
        pending = getJSON(`/api/ideas/${encodeURIComponent(idea.id)}/draft-images`)
            .then((result) => new Map((result.drafts || []).map((row) => [row.content_id, row])));
        draftImagesByIdea.set(idea, pending);
    }
    return pending;
}

function draftImageNote(idea, draft, row) {
    const alt = ((row && row.media_alt) || '').trim();
    const parts = [alt ? `Approved alt text: ${alt}` : 'no approved alt text yet'];
    if (draft.media_id !== idea.media_id) {
        parts.push(idea.media_id
            ? 'not the idea\'s current image'
            : 'the idea no longer has this image');
    }
    return parts.join(' · ');
}

export function draftImageFact(idea, draft) {
    if (!draft.media_id) return 'none';
    const box = document.createElement('div');
    box.className = 'draft-image';
    const preview = imagePreview(draft.media_id, '', 'media-thumb');
    const note = document.createElement('p');
    note.className = 'muted';
    note.textContent = draftImageNote(idea, draft, null);
    box.append(preview, note);
    draftImages(idea).then((rows) => {
        const row = rows.get(draft.id);
        preview.alt = (row && row.media_alt) || '';
        note.textContent = draftImageNote(idea, draft, row);
    }).catch(() => {});
    return box;
}

export function contentCard(idea, draft) {
    const schedule = scheduledRow(draft.id);
    const action = draftStateAction(draft);
    const card = document.createElement('article');
    card.className = `content-card${draft.state === 'paused' ? ' paused' : ''}`;

    const header = document.createElement('header');
    const title = document.createElement('h5');
    title.textContent = `${PLATFORM_LABELS[draft.platform] || draft.platform} · ${draft.spec_id}`;
    header.append(title, statusChip(draft.state));
    card.appendChild(header);

    const body = document.createElement('div');
    body.className = 'draft-body';
    body.textContent = draft.body || '(empty draft)';
    card.appendChild(body);

    const facts = document.createElement('dl');
    facts.className = 'facts';
    metaEntry(facts, 'Source', `${draft.provider}/${draft.model}`);
    metaEntry(facts, 'Image', draftImageFact(idea, draft));
    const limit = draft.limit == null ? 'no limit' : draft.limit;
    metaEntry(facts, 'Length', `${draft.chars ?? 0}/${limit}`);
    const warnings = Array.isArray(draft.warnings) ? draft.warnings : [];
    metaEntry(
        facts,
        'Warnings',
        warnings.length
            ? `${warnings.length} · ${warnings.map((warning) => warning.key || warning.token).join(', ')}`
            : 'clean',
    );
    metaEntry(
        facts,
        'Next due',
        schedule
            ? (schedule.eligible ? 'eligible now' : formatWhen(schedule.next_due))
            : 'not approved, so not scheduled',
    );
    let last = 'never';
    const latest = (idea.latest_posts || {})[draft.platform] || {};
    const lastUrl = (schedule && schedule.last_published_url)
        || latest.last_published_url;
    if (lastUrl) {
        const link = helped(document.createElement('a'), 'any.post');
        link.href = lastUrl;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = 'open last post';
        last = link;
    }
    metaEntry(facts, 'Last published', last);
    metaEntry(
        facts,
        'Blocked because',
        schedule
            ? (schedule.blocked_reason || 'nothing; eligible now')
            : (draft.approved_at ? 'not in the approved schedule' : 'draft not approved'),
    );
    card.appendChild(facts);

    const actions = document.createElement('div');
    actions.className = 'row-actions';
    const editButton = helped(document.createElement('button'), 'drafts.edit');
    editButton.type = 'button';
    editButton.textContent = 'Edit';
    editButton.setAttribute('aria-label', `Edit ${draft.platform} draft for ${idea.id}`);
    editButton.title = 'Append a new spec and revoke this draft’s approval.';
    editButton.addEventListener('click', () => openDraftDialog(draft, refreshIdeaSurface));
    actions.appendChild(editButton);
    const button = helped(document.createElement('button'), `drafts.${action}`);
    button.type = 'button';
    button.textContent = draftStateLabel(action);
    button.setAttribute(
        'aria-label',
        `${draftStateLabel(action)} ${draft.spec_id} for ${idea.id} on ${draft.platform}`,
    );
    button.addEventListener('click', () => setContentState(
        draft.id,
        action,
        button,
        refreshIdeaSurface,
        `${idea.topic || idea.id} on ${PLATFORM_LABELS[draft.platform] || draft.platform}`,
    ));
    actions.appendChild(button);
    card.appendChild(actions);
    return card;
}

export function buildIdeaContentCards(idea) {
    const section = document.createElement('div');
    const heading = document.createElement('div');
    heading.className = 'section-heading';
    const title = document.createElement('h4');
    const contents = Array.isArray(idea.contents) ? idea.contents : [];
    title.textContent = `Drafts (${contents.length})`;
    heading.appendChild(title);

    if (contents.length && waitsForReview(idea)) {
        const approve = helped(document.createElement('button'), 'ideas.review');
        approve.type = 'button';
        approve.textContent = 'Review';
        approve.setAttribute('aria-label', `Review the drafts of idea ${idea.id}`);
        approve.addEventListener('click', () => reviewIdea(idea));
        heading.appendChild(approve);
    }
    section.appendChild(heading);

    const note = approvalNotes.get(idea.id);
    if (note) {
        const message = document.createElement('p');
        message.className = 'approval-note muted';
        message.textContent = note;
        section.appendChild(message);
    }

    if (!contents.length) {
        const empty = document.createElement('p');
        empty.className = 'muted';
        empty.textContent = isWriting(idea.id) ? 'The drafts are being written…' : 'No drafts yet. Generate drafts, on the Text tab, writes one per targeted platform.';
        section.appendChild(empty);
        return section;
    }

    const grid = document.createElement('div');
    grid.className = 'content-cards';
    for (const draft of contents) {
        grid.appendChild(contentCard(idea, draft));
    }
    section.appendChild(grid);
    return section;
}

// The words the idea was made from, as they were typed (M41S1).
function noteSection(noteId) {
    const box = document.createElement('div');
    const title = document.createElement('h4');
    title.textContent = 'From your note';
    const text = document.createElement('div');
    text.className = 'draft-body';
    text.textContent = 'Loading…';
    box.append(title, text);
    getJSON(`/api/notes/${encodeURIComponent(noteId)}`)
        .then((note) => {
            text.textContent = note.text;
            if (note.question) title.textContent = `Your answer to: ${note.question}`;
        })
        .catch((err) => { text.textContent = `Could not read the note: ${err.message}`; });
    return box;
}

export function ideaTextPanel(idea) {
    const grid = document.createElement('div');
    grid.className = 'detail-grid';

    const left = document.createElement('div');
    const bodyTitle = document.createElement('h4');
    bodyTitle.textContent = 'Base content';
    const body = document.createElement('div');
    body.className = 'draft-body';
    body.textContent = idea.base_content || '(no base content)';
    const meta = document.createElement('dl');
    meta.className = 'meta-list';
    metaEntry(meta, 'ID', idea.id);
    metaEntry(meta, 'Category', idea.category_label || idea.type || 'idea');
    metaEntry(meta, 'Topic', idea.topic || '(untitled)');
    if (idea.batch_id) metaEntry(meta, 'Batch', idea.batch_id);
    const own = idea.follows_category ? 'from its category' : 'its own';
    metaEntry(meta, 'Repeats', `${rhythmText(idea)} (${own})`);
    if (idea.link_url) {
        if (/^https?:\/\//i.test(idea.link_url)) {
            const link = helped(document.createElement('a'), 'any.link');
            link.href = idea.link_url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            link.textContent = idea.link_url;
            metaEntry(meta, 'Link', link);
        } else {
            metaEntry(meta, 'Link', idea.link_url);
        }
    }
    const hashtags = Array.isArray(idea.hashtags) ? idea.hashtags : [];
    if (hashtags.length) metaEntry(meta, 'Hashtags', hashtags.join(' '));
    let mentionText = '';
    if (Array.isArray(idea.mentions)) {
        mentionText = idea.mentions.join(', ');
    } else if (idea.mentions && typeof idea.mentions === 'object') {
        mentionText = Object.entries(idea.mentions)
            .map(([platform, handle]) => `${platform}: ${handle}`)
            .join(', ');
    }
    if (mentionText) metaEntry(meta, 'Mentions', mentionText);
    metaEntry(meta, 'Created', formatWhen(idea.created_at));
    left.append(bodyTitle, body);
    if (idea.source_note_id) left.append(noteSection(idea.source_note_id));
    // Handles typed by hand go out verbatim on every platform; a token posts
    // each platform's own handle (or the brand hashtag where it has none).
    const typed = Array.isArray(idea.typed_brands) ? idea.typed_brands : [];
    if (typed.length) {
        const note = document.createElement('div');
        note.className = 'typed-brands';
        note.setAttribute('role', 'group');
        note.setAttribute('aria-label', `Typed handles in ${idea.topic || idea.id}`);
        const text = document.createElement('span');
        text.textContent = `Typed by hand: ${typed.map((hit) => hit.mention).join(', ')}. `
            + 'A brand token posts each platform\'s own handle.';
        const convert = helped(document.createElement('button'), 'brands.tokens');
        convert.type = 'button';
        convert.textContent = 'Use brand tokens';
        convert.setAttribute('aria-label', `Use brand tokens in ${idea.topic || idea.id}`);
        convert.addEventListener('click', async () => {
            convert.disabled = true;
            try {
                await useBrandTokens(idea.id);
                await refreshIdeaSurface();
            } catch (err) {
                convert.disabled = false;
                await noticeAction({ title: 'Could not use brand tokens', message: err.message });
            }
        });
        note.append(text, convert);
        left.append(note);
    }
    left.append(meta);
    // M32S2: one image per idea; drafts written afterwards carry it.
    left.append(imageSection(idea, refreshIdeaSurface));

    const right = document.createElement('div');
    const controlsTitle = document.createElement('h4');
    controlsTitle.textContent = 'Idea controls';
    const controlsNote = document.createElement('p');
    controlsNote.className = 'muted';
    controlsNote.textContent = idea.paused_at
        ? 'This idea is paused. Every approved draft stays approved but cannot post.'
        : 'Pausing stops every approved draft on this idea at once.';
    const pauseButton = helped(document.createElement('button'), idea.paused_at ? 'ideas.resume' : 'ideas.pause');
    pauseButton.type = 'button';
    pauseButton.textContent = idea.paused_at ? 'Resume idea' : 'Pause idea';
    pauseButton.setAttribute(
        'aria-label',
        `${idea.paused_at ? 'Resume' : 'Pause'} idea ${idea.id} on every platform`,
    );
    pauseButton.addEventListener('click', () => toggleIdeaPause(idea, pauseButton));

    const targeted = Array.isArray(idea.platforms) ? idea.platforms : [];
    const generateButton = helped(document.createElement('button'), 'ideas.generate');
    generateButton.type = 'button';
    generateButton.textContent = 'Generate drafts';
    generateButton.disabled = !targeted.length;
    generateButton.setAttribute('aria-label', `Generate drafts for idea ${idea.topic || idea.id}`);
    generateButton.addEventListener('click', () => generateDrafts(idea, generateButton));

    const archiveButton = helped(document.createElement('button'), 'ideas.archive');
    archiveButton.type = 'button';
    archiveButton.textContent = idea.archived_at ? 'Unarchive idea' : 'Archive idea';
    archiveButton.setAttribute(
        'aria-label',
        `${archiveButton.textContent} ${idea.topic || idea.id}`,
    );
    archiveButton.addEventListener('click', () => archiveIdea(idea, archiveButton));

    const editButton = helped(document.createElement('button'), 'idea.edit');
    editButton.type = 'button';
    editButton.textContent = 'Edit idea';
    editButton.setAttribute('aria-label', `Edit idea ${idea.topic || idea.id}`);
    editButton.addEventListener('click', () => openIdeaEditor(idea, refreshIdeaSurface));

    const detailActions = document.createElement('div');
    detailActions.className = 'row-actions';
    detailActions.append(editButton, pauseButton, generateButton, archiveButton);
    if (inCampaign(idea)) {
        const leave = helped(document.createElement('button'), 'idea.leave');
        leave.type = 'button';
        leave.textContent = 'Leave campaign';
        leave.setAttribute('aria-label', `Take ${idea.topic || idea.id} (${idea.id}) out of its campaign`);
        leave.addEventListener('click', () => leaveCampaign(idea, leave));
        detailActions.append(leave);
    }
    right.append(controlsTitle, controlsNote, detailActions);

    grid.append(left, right);
    return grid;
}
