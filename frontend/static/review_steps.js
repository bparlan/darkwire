// frontend/static/review_steps.js
//
// Review one idea at a time (UX plan §4.2, M36S1): every platform's newest
// draft side by side. Each passing draft starts as "will be approved"; the
// operator drops what is wrong, and one key takes the step and opens the next
// idea. A draft with a failed check is never part of that key unless the
// operator picks "Approve anyway" on it. Every step can be undone until the
// draft posts. Nothing here publishes.

import { getJSON, sendJSON } from './api.js';
import { platformIcon } from './icons.js';
import { altEditor, imagePreview } from './media.js';
import { refreshRail } from './rail.js';
import { PLATFORM_LABELS, formatWhen } from './shared.js';
import { noticeAction } from './ui.js';

const APPROVE = 'approve';
const DROP = 'drop';
const LATER = 'later';

// What a failed check means, in plain words; the exact detail is the tooltip.
const PROBLEMS = {
    link: () => 'The link is missing',
    brands: () => 'A brand name is not filled in',
    mentions: (detail) => `A mention is not official: ${detail}`,
    limit: (detail) => `Too long: ${detail}`,
    fresh: () => 'Nearly the same as an earlier text',
    image: () => 'The image has no alt text',
};

let ideas = []; // the round: every idea to review, in order
let index = 0;
const settled = new Set(); // idea ids decided in this round
const choices = new Map(); // draft id → APPROVE | DROP | LATER, when changed
const history = []; // steps that can be undone, newest last
const tally = { approved: 0, dropped: 0 };
let editing = null; // the id of the draft whose text box is open
let busy = false;

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function button(text, label, onClick, className) {
    const node = el('button', text, className);
    node.type = 'button';
    if (label) node.setAttribute('aria-label', label);
    node.addEventListener('click', onClick);
    return node;
}

function byId(id) {
    return document.getElementById(id);
}

function platformName(platform) {
    return PLATFORM_LABELS[platform] || platform;
}

function current() {
    return ideas[index] || null;
}

function normalChoice(draft) {
    return draft.ok ? APPROVE : LATER;
}

function choiceOf(draft) {
    return choices.get(draft.id) || normalChoice(draft);
}

function say(text) {
    byId('review-note').textContent = text;
}

function plural(n, word) {
    return `${n} ${word}${n === 1 ? '' : 's'}`;
}

function cards() {
    return Array.from(document.querySelectorAll('#review-list .review-card'));
}

function focusDraft(draftId) {
    const all = cards();
    const card = all.find((node) => node.dataset.id === draftId) || all[0];
    if (card) card.focus({ preventScroll: true });
    else byId('review-list').querySelector('button')?.focus();
}

// Run one change; a second key press waits for nothing and does nothing.
async function working(what, change) {
    if (busy) return;
    busy = true;
    byId('review-list').setAttribute('aria-busy', 'true');
    for (const node of document.querySelectorAll('#review-list button')) node.disabled = true;
    try {
        await change();
    } catch (err) {
        await noticeAction({ title: `${what} failed`, message: err.message });
    } finally {
        busy = false;
        byId('review-list').removeAttribute('aria-busy');
        for (const node of document.querySelectorAll('#review-list button')) node.disabled = false;
        refreshRail();
    }
}

// Read one idea again after its text changed or a step was undone.
async function reloadIdea(ideaId) {
    const data = await getJSON(`/api/review/ideas?idea_id=${encodeURIComponent(ideaId)}`);
    const at = ideas.findIndex((idea) => idea.idea_id === ideaId);
    const fresh = data.ideas[0];
    if (fresh && at >= 0) ideas[at] = fresh;
    else if (fresh) ideas.splice(index, 0, fresh);
    else if (at >= 0) ideas[at] = { ...ideas[at], drafts: [] };
    return fresh;
}

// --- the step ---------------------------------------------------------------

function go(to) {
    index = Math.max(0, Math.min(to, ideas.length));
    editing = null;
    render();
    focusDraft();
    byId('view-review').scrollIntoView({ block: 'start' });
}

function nextOpen(from) {
    let at = from;
    while (at < ideas.length && settled.has(ideas[at].idea_id)) at += 1;
    return at;
}

function picked(idea) {
    const by = (choice) => idea.drafts.filter((draft) => choiceOf(draft) === choice);
    return { approve: by(APPROVE), drop: by(DROP), later: by(LATER) };
}

async function takeStep() {
    const idea = current();
    if (!idea || busy) return;
    if (editing) {
        say('Save or cancel the open text first.');
        return;
    }
    const { approve, drop, later } = picked(idea);
    if (!approve.length && !drop.length) {
        say(`${idea.topic}: nothing decided, left for later.`);
        go(nextOpen(index + 1));
        return;
    }
    await working('The step', async () => {
        const result = await sendJSON('POST', '/api/review/decide', {
            idea_id: idea.idea_id,
            approve: approve.map((draft) => draft.id),
            reject: drop.map((draft) => draft.id),
            anyway: approve.filter((draft) => !draft.ok).map((draft) => draft.id),
        });
        const ids = [...result.approved, ...result.rejected];
        const step = { approved: result.approved.length, dropped: result.rejected.length };
        const parts = [];
        if (step.approved) parts.push(`${step.approved} approved`);
        if (step.dropped) parts.push(`${step.dropped} dropped`);
        for (const row of result.skipped) {
            parts.push(`${row.platform ? platformName(row.platform) : 'one text'} left: ${row.reason}`);
        }
        if (ids.length) {
            history.push({ kind: 'decide', ideaId: idea.idea_id, topic: idea.topic, ids, step });
            tally.approved += step.approved;
            tally.dropped += step.dropped;
            // Texts left for later keep the idea open for this round.
            if (later.length) idea.drafts = later;
            else settled.add(idea.idea_id);
        }
        if (later.length) parts.push(`${later.length} left for later`);
        say(`${idea.topic}: ${parts.join(', ')}.${ids.length ? ' Press z to undo.' : ''}`);
        if (result.skipped.length) {
            // Something changed under the page: show the idea as it is now.
            const left = await reloadIdea(idea.idea_id);
            if (left) {
                settled.delete(idea.idea_id);
                render();
                return;
            }
        }
        go(nextOpen(index + 1));
    });
}

async function undoStep() {
    if (busy) return;
    if (editing) {
        say('Save or cancel the open text first.');
        return;
    }
    const last = history.at(-1);
    if (!last) {
        say('Nothing to undo.');
        return;
    }
    await working('Undo', async () => {
        let note;
        if (last.kind === 'decide') {
            const result = await sendJSON('POST', '/api/review/undo', { content_ids: last.ids });
            tally.approved = Math.max(0, tally.approved - last.step.approved);
            tally.dropped = Math.max(0, tally.dropped - last.step.dropped);
            note = `${last.topic}: ${plural(result.returned.length, 'text')} back in review.`;
            if (result.kept.length) {
                note += ` ${plural(result.kept.length, 'text')} could not be taken back: already posting or posted.`;
            }
        } else {
            await sendJSON('POST', `/api/contents/${encodeURIComponent(last.oldId)}/restore`, {
                replaces: last.newId,
            });
            note = `${last.topic}: the earlier ${platformName(last.platform)} text is back.`;
        }
        history.pop();
        settled.delete(last.ideaId);
        await reloadIdea(last.ideaId);
        const at = ideas.findIndex((idea) => idea.idea_id === last.ideaId);
        go(at >= 0 ? at : index);
        say(note);
    });
}

function choose(draft, choice) {
    if (busy) return;
    if (choice === normalChoice(draft)) choices.delete(draft.id);
    else choices.set(draft.id, choice);
    render();
    // Back to the card: Enter then takes the step, not the button again.
    focusDraft(draft.id);
}

function toggle(draft) {
    choose(draft, choiceOf(draft) === DROP ? normalChoice(draft) : DROP);
}

// --- text changes -----------------------------------------------------------

function openEditor(draft) {
    if (busy || editing) return;
    editing = draft.id;
    render();
    const area = byId('review-list').querySelector('.review-edit textarea');
    area?.focus();
}

function closeEditor(draft) {
    editing = null;
    render();
    focusDraft(draft.id);
}

async function changedText(idea, draft, row) {
    history.push({
        kind: 'text', ideaId: idea.idea_id, topic: idea.topic,
        platform: draft.platform, oldId: draft.id, newId: row.id,
    });
    choices.delete(draft.id);
    await reloadIdea(idea.idea_id);
    editing = null;
    render();
    focusDraft(row.id);
}

async function saveEdit(draft, body) {
    const idea = current();
    if (!body.trim()) {
        say('The text is empty. Drop the draft instead.');
        return;
    }
    if (body.trim() === draft.body.trim()) {
        closeEditor(draft);
        return;
    }
    await working('Saving the text', async () => {
        const row = await sendJSON(
            'PUT',
            `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}`,
            { body, replaces: draft.id },
        );
        await changedText(idea, draft, row);
        say(`${platformName(draft.platform)} text saved. Press z to undo.`);
    });
}

async function newVersion(draft) {
    if (busy) return;
    if (editing) {
        say('Save or cancel the open text first.');
        return;
    }
    const idea = current();
    const name = platformName(draft.platform);
    say(`Writing a new ${name} text…`);
    await working('The new version', async () => {
        let row;
        try {
            row = await sendJSON(
                'POST',
                `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}/rerender`,
                { replaces: draft.id, fresh: true },
            );
        } catch (err) {
            say(`No new ${name} text; the draft is unchanged.`);
            throw err;
        }
        await changedText(idea, draft, row);
        say(row.provider === 'template'
            ? `AI writing is off, so the ${name} text is your own text again. Press z to undo.`
            : `New ${name} text. Press z to undo.`);
    });
}

// --- drawing ----------------------------------------------------------------

function editorFor(draft, name, topic) {
    const box = el('div', null, 'review-edit');
    const area = document.createElement('textarea');
    area.value = draft.body;
    area.rows = Math.min(18, Math.max(6, draft.body.split('\n').length + 3));
    area.setAttribute('aria-label', `Text of the ${name} draft for ${topic}`);
    area.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') {
            event.preventDefault();
            closeEditor(draft);
        } else if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            saveEdit(draft, area.value);
        }
    });
    const row = el('div', null, 'row-actions');
    row.append(
        button('Save', `Save the ${name} text for ${topic}`, () => saveEdit(draft, area.value), 'primary'),
        button('Cancel', `Cancel editing the ${name} text`, () => closeEditor(draft)),
        el('span', 'Ctrl or Cmd + Enter saves · Esc cancels', 'muted'),
    );
    box.append(area, row);
    return box;
}

function problemList(draft) {
    const failed = draft.checks.filter((check) => !check.ok);
    if (!failed.length) return null;
    const list = el('ul', null, 'review-problems');
    list.setAttribute('aria-label', 'Problems');
    for (const check of failed) {
        const describe = PROBLEMS[check.name];
        const item = el('li', describe ? describe(check.detail) : check.detail);
        item.title = `${check.name}: ${check.detail}`;
        list.append(item);
    }
    return list;
}

function moreAbout(draft) {
    const box = el('details', null, 'review-more');
    const bits = ['Details'];
    if (draft.last_published) bits.push('last post');
    if (draft.older.length) bits.push(plural(draft.older.length, 'older version'));
    box.append(el('summary', bits.join(' · ')));
    box.append(el('p', `Version ${draft.spec_id.replace(/^v/, '')}, written by ${draft.provider}`, 'muted'));
    const checks = el('ul', null, 'review-checks');
    for (const check of draft.checks) {
        checks.append(el('li', `${check.ok ? '✓' : '✗'} ${check.name}: ${check.detail}`,
            check.ok ? 'check-ok' : 'check-fail'));
    }
    box.append(checks);
    if (draft.last_published) {
        box.append(el('h5', 'Last post on this platform'), el('div', draft.last_published, 'draft-body'));
    }
    for (const spare of draft.older) {
        box.append(el('h5', `Version ${spare.spec_id.replace(/^v/, '')}`), el('div', spare.body, 'draft-body'));
    }
    return box;
}

const CHOICE_TEXT = {
    [APPROVE]: 'Will be approved',
    [DROP]: 'Will be dropped',
    [LATER]: 'Needs a look',
};

function card(draft, number, topic) {
    const name = platformName(draft.platform);
    const choice = choiceOf(draft);
    const node = el('article', null, `review-card review-card--${choice}`);
    node.tabIndex = 0;
    node.dataset.id = draft.id;
    node.dataset.choice = choice;
    node.setAttribute('aria-label', `${name} draft for ${topic}: ${CHOICE_TEXT[choice].toLowerCase()}`);

    const head = el('header', null, 'review-card-head');
    const title = el('strong', null, 'review-platform');
    title.append(platformIcon(draft.platform), el('span', name));
    head.append(
        el('kbd', number),
        title,
        el('span', `${draft.chars}/${draft.limit}`, 'muted review-length'),
        el('span', CHOICE_TEXT[choice], 'review-choice'),
    );
    node.append(head);

    if (editing === draft.id) {
        node.append(editorFor(draft, name, topic));
        return node;
    }
    node.append(el('div', draft.body, 'draft-body'));
    const problems = problemList(draft);
    if (problems) node.append(problems);
    if (draft.media) {
        const image = el('div', null, 'review-image');
        image.append(
            imagePreview(draft.media.id, draft.media.alt_text, 'media-thumb'),
            altEditor(draft.media, topic, async () => {
                await reloadIdea(draft.idea_id);
                render();
                focusDraft(draft.id);
            }),
        );
        node.append(image);
    }

    const actions = el('div', null, 'row-actions');
    if (choice === DROP) {
        actions.append(button('Keep', `Keep the ${name} draft for ${topic}`, () => toggle(draft)));
    } else {
        if (choice === LATER) {
            actions.append(button('Approve anyway', `Approve the ${name} draft for ${topic} anyway`,
                () => choose(draft, APPROVE)));
        }
        actions.append(button('Drop', `Drop the ${name} draft for ${topic}`, () => toggle(draft)));
    }
    actions.append(
        button('Edit', `Edit the ${name} draft for ${topic}`, () => openEditor(draft)),
        button('New version', `Write a new ${name} text for ${topic}`, () => newVersion(draft)),
    );
    node.append(actions, moreAbout(draft));
    return node;
}

function stepLabel({ approve, drop, later }) {
    const parts = [];
    if (approve.length) parts.push(`Approve ${approve.length}`);
    if (drop.length) parts.push(`${approve.length ? 'drop' : 'Drop'} ${drop.length}`);
    if (!parts.length) return 'Leave for later';
    return parts.join(', ') + (later.length ? `, leave ${later.length}` : '');
}

function stepBar(idea) {
    const bar = el('div', null, 'review-bar');
    const step = button(`${stepLabel(picked(idea))} (Enter)`, null, takeStep, 'primary');
    step.id = 'review-step';
    bar.append(
        step,
        button('← Back', 'Previous idea', () => go(index - 1)),
        button('Skip →', 'Skip this idea for now', () => go(index + 1)),
    );
    if (history.length) bar.append(button('Undo (z)', 'Undo the last step', undoStep));
    return bar;
}

function ideaHead(idea) {
    const head = el('div', null, 'review-idea-head');
    const facts = [idea.category];
    facts.push(idea.due_at ? `next post from ${formatWhen(idea.due_at)}` : 'can post right away');
    head.append(el('h3', idea.topic), el('span', facts.filter(Boolean).join(' · '), 'muted'));
    if (settled.has(idea.idea_id)) head.append(el('span', 'decided', 'muted'));
    if (idea.link_url) head.append(el('span', idea.link_url, 'muted review-link'));
    if (idea.source_text.trim()) {
        const own = el('details', null, 'review-more');
        own.append(el('summary', 'Your own text'), el('div', idea.source_text, 'draft-body'));
        head.append(own);
    }
    return head;
}

function finished() {
    const box = el('div', null, 'card review-finished');
    const open = ideas.filter((idea) => !settled.has(idea.idea_id)).length; // skipped, or a text left
    box.append(el('h3', open ? 'End of the list' : 'All reviewed'));
    if (tally.approved || tally.dropped) {
        box.append(el('p', `${plural(tally.approved, 'text')} approved, ${tally.dropped} dropped.`));
    }
    const actions = el('div', null, 'row-actions');
    if (open) {
        box.append(el('p', `${plural(open, 'idea')} still ${open === 1 ? 'has' : 'have'} texts to decide.`));
        actions.append(button('Go through them', null, () => go(nextOpen(0)), 'primary'));
    }
    if (history.length) actions.append(button('Undo (z)', 'Undo the last step', undoStep));
    box.append(actions);
    return box;
}

function render() {
    const list = byId('review-list');
    const summary = byId('review-summary');
    const idea = current();
    byId('review-keys').hidden = !ideas.length;
    if (!ideas.length) {
        summary.textContent = 'Nothing to review.';
        list.replaceChildren(...(history.length ? [finished()] : []));
        return;
    }
    if (!idea) {
        summary.textContent = `${settled.size} of ${ideas.length} ideas reviewed.`;
        list.replaceChildren(finished());
        return;
    }
    summary.textContent = `Idea ${index + 1} of ${ideas.length} · ${settled.size} reviewed`;
    const section = el('section', null, 'review-idea');
    section.setAttribute('aria-label', `Drafts for ${idea.topic}`);
    section.dataset.idea = idea.idea_id;
    const grid = el('div', null, 'review-grid');
    grid.append(...idea.drafts.map((draft, at) => card(draft, at + 1, idea.topic)));
    section.append(
        ideaHead(idea),
        idea.drafts.length ? grid : el('p', 'Nothing left to review for this idea.', 'muted'),
        stepBar(idea),
    );
    list.replaceChildren(section);
}

// A new round over what waits now. `startAt` opens on that idea.
export function startRound(found, startAt = null) {
    ideas = found;
    settled.clear();
    choices.clear();
    tally.approved = 0;
    tally.dropped = 0;
    editing = null;
    say('');
    const at = startAt ? ideas.findIndex((idea) => idea.idea_id === startAt) : 0;
    index = Math.max(0, at);
    if (startAt && at < 0) {
        say('That idea has nothing to review now: it is paused, archived, turned off on its '
            + 'platforms, or already has an approved text waiting.');
    }
    render();
    if (ideas.length) focusDraft();
}

// Called by the global key handler while the Review page is visible.
export function reviewKey(event) {
    if (event.key === 'z') {
        if (!event.repeat) undoStep();
        return true;
    }
    const idea = current();
    if (!idea) return false;
    const all = cards();
    const at = all.findIndex((node) => node.contains(document.activeElement));
    if (event.key === 'Enter') {
        // Enter on a button or a "Details" line belongs to that control.
        if (event.target.closest?.('button, a, summary')) return false;
        if (!event.repeat) takeStep();
        return true;
    }
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        if (editing || busy) return true;
        go(index + (event.key === 'ArrowRight' ? 1 : -1));
        return true;
    }
    if (event.key === 'j' || event.key === 'k') {
        if (!all.length) return false;
        const next = at === -1 ? 0 : at + (event.key === 'j' ? 1 : -1);
        const node = all[Math.max(0, Math.min(next, all.length - 1))];
        node.focus();
        node.scrollIntoView({ block: 'nearest' });
        return true;
    }
    if (/^[1-9]$/.test(event.key)) {
        const draft = idea.drafts[Number(event.key) - 1];
        if (!draft || editing) return false;
        toggle(draft);
        return true;
    }
    if (event.key === 'e' || event.key === 'r') {
        const draft = idea.drafts[Math.max(0, at)];
        if (!draft) return false;
        if (event.key === 'e') openEditor(draft);
        else newVersion(draft);
        return true;
    }
    return false;
}
