// frontend/static/review_steps.js
//
// Review one idea at a time (UX plan §4.2, M36S1): its texts side by side. A
// card is one text: the short or the long one, with every platform it goes to
// (M36S2), or one platform's own wording. Each passing draft starts as "will be approved"; the
// operator drops what is wrong, and one key takes the step and opens the next
// idea. A draft with a failed check is never part of that key unless the
// operator picks "Approve anyway" on it. Every step can be undone until the
// draft posts. Nothing here publishes.
//
// Where a platform has posted the idea before (M36S3), the card shows that text
// next to the new one, and the operator may keep it: "will keep the old text".
//
// The page has the same two rows for every idea: short above, long below. In a
// row the current text is on the left and its update, if any, on the right.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { platformIcon } from './icons.js';
import { altEditor, imagePreview } from './media.js';
import { openIdeaPage } from './ideas_state.js';
import { refreshRail } from './rail.js';
import { PLATFORM_LABELS, formatWhen } from './shared.js';
import { noticeAction } from './ui.js';

const SIZES = ['short', 'long']; // the rows, in order
const APPROVE = 'approve';
const DROP = 'drop';
const LATER = 'later';
const KEEP = 'keep'; // use the text posted last instead of the new one

// What a failed check means, in plain words; the exact detail is the tooltip.
const PROBLEMS = {
    link: () => 'The link is missing',
    brands: () => 'A brand name is not filled in',
    mentions: (detail) => `A mention is not official: ${detail}`,
    limit: (detail) => `Too long: ${detail}`,
    ending: (detail) => `The text looks cut off: it ${detail}`,
    referral: () => 'The text does not say that the link is your referral link',
    fresh: () => 'Nearly the same as an earlier text',
    image: () => 'The image has no alt text',
    said: (detail) => detail.replace(/^not in/, 'Not in'),
};

let ideas = []; // the round: every idea to review, in order
let index = 0;
const settled = new Set(); // idea ids decided in this round
const choices = new Map(); // draft id → APPROVE | DROP | LATER | KEEP, when changed
const history = []; // steps that can be undone, newest last
const tally = { approved: 0, dropped: 0 };
const shownOn = new Map(); // card key → the platform whose exact post is shown
let editing = null; // the open box: { key, draft } (draft: only that platform) or { key, wish: true }
const wishes = new Map(); // card key → what to change, until a new version is written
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
    const card = all.find((node) => (node.dataset.ids || '').split(' ').includes(draftId)) || all[0];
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

// The idea's cards: one per shared text, one per platform with its own wording.
function cardsOf(idea) {
    const found = new Map();
    for (const draft of idea.drafts) {
        const key = draft.text_id || draft.id;
        if (!found.has(key)) found.set(key, { key, shared: Boolean(draft.text_id), drafts: [] });
        found.get(key).drafts.push(draft);
    }
    const all = [...found.values()];
    return SIZES.flatMap((size) => all.filter((card) => card.drafts[0].size === size));
}

function shownDraft(card) {
    return card.drafts.find((draft) => draft.platform === shownOn.get(card.key)) || card.drafts[0];
}

// What a card says: dropped when all of it is, else approved when any of it is.
function cardChoice(card) {
    const all = card.drafts.map(choiceOf);
    if (all.every((choice) => choice === DROP)) return DROP;
    if (all.includes(KEEP)) return KEEP;
    return all.includes(APPROVE) ? APPROVE : LATER;
}

function names(drafts) {
    return drafts.map((draft) => platformName(draft.platform)).join(', ');
}

function picked(idea) {
    const by = (choice) => idea.drafts.filter((draft) => choiceOf(draft) === choice);
    return { approve: by(APPROVE), drop: by(DROP), keep: by(KEEP), later: by(LATER) };
}

async function takeStep() {
    const idea = current();
    if (!idea || busy) return;
    if (editing) {
        say('Save or cancel the open text first.');
        return;
    }
    const { approve, drop, keep, later } = picked(idea);
    if (!approve.length && !drop.length && !keep.length) {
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
            keep: keep.map((draft) => draft.id),
        });
        const kept = result.kept.map((row) => row.new);
        const ids = [...result.approved, ...result.rejected, ...result.kept.map((row) => row.old)];
        const step = { approved: result.approved.length + kept.length, dropped: result.rejected.length };
        const parts = [];
        if (result.approved.length) parts.push(`${result.approved.length} approved`);
        if (kept.length) parts.push(`${plural(kept.length, 'old text')} kept`);
        if (step.dropped) parts.push(`${step.dropped} dropped`);
        for (const row of result.skipped) {
            parts.push(`${row.platform ? platformName(row.platform) : 'one text'} left: ${row.reason}`);
        }
        if (ids.length) {
            history.push({ kind: 'decide', ideaId: idea.idea_id, topic: idea.topic, ids, kept, step });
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

// A restored text is a new row: older steps must name that row from now on.
function renameInHistory(moved) {
    const now = (id) => moved[id] || id;
    for (const step of history) {
        if (step.kind === 'decide') step.ids = step.ids.map(now); // kept texts never change
        else step.pairs = step.pairs.map((pair) => ({ ...pair, new: now(pair.new) }));
    }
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
        let moved = {};
        if (last.kind === 'decide') {
            const result = await sendJSON('POST', '/api/review/undo', {
                content_ids: last.ids, kept: last.kept,
            });
            tally.approved = Math.max(0, tally.approved - last.step.approved);
            tally.dropped = Math.max(0, tally.dropped - last.step.dropped);
            note = `${last.topic}: ${plural(result.returned.length, 'text')} back in review.`;
            if (result.kept.length) {
                note += ` ${plural(result.kept.length, 'text')} could not be taken back: already posting or posted.`;
            }
        } else {
            const result = await sendJSON('POST', '/api/review/restore', { pairs: last.pairs });
            moved = result.restored;
            note = `${last.topic}: the earlier ${last.pairs.length > 1 ? 'texts are' : 'text is'} back.`;
            if (result.kept.length) note += ` ${plural(result.kept.length, 'post')} had changed again and stayed.`;
        }
        history.pop();
        if (last.kind === 'text') renameInHistory(moved);
        settled.delete(last.ideaId);
        await reloadIdea(last.ideaId);
        const at = ideas.findIndex((idea) => idea.idea_id === last.ideaId);
        go(at >= 0 ? at : index);
        say(note);
    });
}

function setChoice(draft, choice) {
    if (choice === normalChoice(draft)) choices.delete(draft.id);
    else choices.set(draft.id, choice);
}

function choose(drafts, choice) {
    if (busy) return;
    for (const draft of drafts) setChoice(draft, choice || normalChoice(draft));
    render();
    // Back to the card: Enter then takes the step, not the button again.
    focusDraft(drafts[0].id);
}

// Drop the whole card, or keep it after all.
function toggle(card) {
    choose(card.drafts, cardChoice(card) === DROP ? null : DROP);
}

// Platforms of the card whose last post may be used again.
function keepable(card) {
    return card.drafts.filter((draft) => draft.posted?.keep_from);
}

// Use the text posted last instead of the new one, or the new one after all.
function toggleKeep(card) {
    if (busy || editing) return;
    const able = keepable(card);
    if (!able.length) {
        const why = card.drafts.find((draft) => draft.posted)?.posted.keep_problem;
        say(why ? `The old text cannot be kept: ${why}.` : 'There is no earlier post to keep.');
        return;
    }
    const keeping = cardChoice(card) === KEEP;
    choose(able, keeping ? null : KEEP);
    const rest = card.drafts.filter((draft) => !able.includes(draft) && choiceOf(draft) === APPROVE);
    if (!keeping && rest.length) say(`${names(rest)} still ${rest.length === 1 ? 'gets' : 'get'} the new text.`);
}

// --- text changes -----------------------------------------------------------

// `draft` set: change that one platform only.
function openEditor(card, draft = null) {
    if (busy || editing) return;
    editing = { key: card.key, draft };
    render();
    byId('review-list').querySelector('.review-edit textarea')?.focus();
}

function closeEditor(card) {
    editing = null;
    render();
    focusDraft(card.drafts[0].id);
}

// Drafts were replaced: show the new ones and remember how to go back.
async function changedTexts(idea, pairs) {
    if (pairs.length) history.push({ kind: 'text', ideaId: idea.idea_id, topic: idea.topic, pairs });
    for (const pair of pairs) if (pair.old) choices.delete(pair.old);
    await reloadIdea(idea.idea_id);
    editing = null;
    render();
    focusDraft(pairs[0]?.new);
}

function failures(result) {
    return result.failed
        .map((row) => `${row.platforms.map(platformName).join(', ')}: ${row.error}`)
        .join('; ');
}

async function saveEdit(card, body) {
    const idea = current();
    const only = editing.draft;
    const before = only || !card.shared ? shownDraft(card).body : idea.texts[card.key];
    if (!body.trim()) {
        say('The text is empty. Drop it instead.');
        return;
    }
    if (body.trim() === before.trim()) {
        closeEditor(card);
        return;
    }
    await working('Saving the text', async () => {
        let pairs;
        let left = '';
        if (only || !card.shared) {
            const draft = only || card.drafts[0];
            const row = await sendJSON(
                'PUT',
                `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}`,
                { body, replaces: draft.id },
            );
            pairs = [{ old: draft.id, new: row.id }];
        } else {
            const result = await sendJSON('PUT', '/api/texts', {
                idea_id: idea.idea_id, content_ids: card.drafts.map((draft) => draft.id), body,
            });
            pairs = result.changed.map((row) => ({ old: row.old, new: row.new }));
            if (result.failed.length) left = ` Not changed: ${failures(result)}.`;
        }
        await changedTexts(idea, pairs);
        say(`Text saved for ${plural(pairs.length, 'platform')}.${left} Press z to undo.`);
    });
}

// New wording from the model for these drafts; `fill` adds platforms without one.
async function writeTexts(drafts, options, what) {
    if (busy) return;
    if (editing) {
        say('Save or cancel the open text first.');
        return;
    }
    const idea = current();
    say(`${what}: the model is writing…`);
    await working(what, async () => {
        const result = await sendJSON('POST', '/api/texts/write', {
            idea_id: idea.idea_id, content_ids: drafts.map((draft) => draft.id), ...options,
        });
        const pairs = result.changed.map((row) => ({ old: row.old, new: row.new }));
        if (!pairs.length) {
            say(`No new text; the drafts are unchanged. ${failures(result)}`);
            return;
        }
        await changedTexts(idea, pairs);
        for (const draft of drafts) wishes.delete(draft.text_id || draft.id);
        const left = result.failed.length ? ` Unchanged: ${failures(result)}.` : '';
        const off = current()?.drafts.find((draft) => draft.id === pairs[0].new)?.provider === 'template';
        say(off
            ? `AI writing is off, so this is your own text again.${left} Press z to undo.`
            : `New text for ${plural(pairs.length, 'platform')}.${left} Press z to undo.`);
    });
}

// Ask what to change first; empty means other wording.
function newVersion(card) {
    if (busy || editing) return;
    editing = { key: card.key, wish: true };
    render();
    byId('review-list').querySelector('.review-wish input')?.focus();
}

async function writeVersion(card, wish) {
    wishes.set(card.key, wish);
    editing = null;
    render();
    focusDraft(card.drafts[0].id);
    await writeTexts(card.drafts, wish ? { wish } : { fresh: true }, 'New version');
}

// The first draft for platforms that have none; also adds a platform to the idea.
async function addTexts(idea, platforms) {
    if (busy) return;
    if (editing) {
        say('Save or cancel the open text first.');
        return;
    }
    say(`Writing for ${platforms.map(platformName).join(', ')}…`);
    await working('Writing the text', async () => {
        const made = [];
        try {
            for (const platform of platforms) {
                const path = `/api/ideas/${encodeURIComponent(idea.idea_id)}/platforms/${encodeURIComponent(platform)}/draft`;
                made.push((await sendJSON('POST', path, {})).draft);
            }
        } finally {
            if (made.length) await changedTexts(idea, made.map((draft) => ({ old: null, new: draft.id })));
        }
        say(`Text added for ${plural(made.length, 'platform')}. Press z to undo.`);
    });
}

// --- drawing ----------------------------------------------------------------

function editorFor(card, label, topic) {
    const { draft } = editing;
    const shared = card.shared && !draft;
    const box = el('div', null, 'review-edit');
    const area = document.createElement('textarea');
    area.value = shared ? current().texts[card.key] : (draft || card.drafts[0]).body;
    area.rows = Math.min(18, Math.max(6, area.value.split('\n').length + 3));
    area.setAttribute('aria-label', `Text of the ${label} for ${topic}`);
    helped(area, 'review.text');
    area.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') {
            event.preventDefault();
            closeEditor(card);
        } else if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            saveEdit(card, area.value);
        }
    });
    box.append(area);
    if (shared) {
        box.append(el('p', `Goes to ${names(card.drafts)}. Each platform's handle, tags and link are added; `
            + '{{brand:name}} becomes the handle.', 'muted'));
    } else if (draft) {
        box.append(el('p', `Changes ${platformName(draft.platform)} only; it then has its own card.`, 'muted'));
    }
    const row = el('div', null, 'row-actions');
    row.append(
        helped(button('Save', `Save the ${label} for ${topic}`, () => saveEdit(card, area.value), 'primary'), 'review.save'),
        helped(button('Cancel', `Cancel editing the ${label}`, () => closeEditor(card)), 'review.cancel'),
        el('span', 'Ctrl or Cmd + Enter saves · Esc cancels', 'muted'),
    );
    box.append(row);
    return box;
}

// What the operator wants changed, under the text it is about.
function wishBox(card, label, topic) {
    const form = el('form', null, 'review-wish');
    const input = document.createElement('input');
    input.type = 'text';
    input.maxLength = 500;
    input.value = wishes.get(card.key) || '';
    input.placeholder = 'For example: shorter, start with a question';
    const name = el('label', 'What should change? Leave it empty for other wording.');
    name.append(input);
    input.setAttribute('aria-label', `What to change in the ${label} for ${topic}`);
    helped(input, 'review.wish');
    input.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        closeEditor(card);
    });
    const write = el('button', 'Write it', 'primary');
    write.type = 'submit';
    helped(write, 'review.write');
    const row = el('div', null, 'row-actions');
    row.append(write, helped(button('Cancel', `Cancel the new ${label}`, () => closeEditor(card)), 'review.cancel'));
    form.append(name, row);
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        writeVersion(card, input.value.trim());
    });
    return form;
}

function problemText(check) {
    const describe = PROBLEMS[check.name];
    return describe ? describe(check.detail) : check.detail;
}

// Failed checks, each once, with the platforms it is about on a shared card.
function problemList(card) {
    const found = new Map();
    for (const draft of card.drafts) {
        for (const check of draft.checks.filter((item) => !item.ok)) {
            const text = problemText(check);
            if (!found.has(text)) found.set(text, { drafts: [], detail: `${check.name}: ${check.detail}` });
            found.get(text).drafts.push(draft);
        }
    }
    if (!found.size) return null;
    const list = el('ul', null, 'review-problems');
    list.setAttribute('aria-label', 'Problems');
    for (const [text, { drafts, detail }] of found) {
        const where = drafts.length < card.drafts.length ? `${names(drafts)}: ` : '';
        const item = el('li', where + text);
        item.title = detail;
        list.append(item);
    }
    return list;
}

// One button per platform of a shared card: shows that platform's exact post.
function platformTabs(card, topic) {
    const shown = shownDraft(card);
    const bar = el('div', null, 'review-tabs');
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', `Platforms of this text for ${topic}`);
    helped(bar, 'review.platform');
    for (const draft of card.drafts) {
        const name = platformName(draft.platform);
        const choice = choiceOf(draft);
        const tab = button(null, `Show the ${name} post, ${CHOICE_TEXT[choice].toLowerCase()}`, () => {
            shownOn.set(card.key, draft.platform);
            render();
            focusDraft(draft.id);
        }, 'review-tab');
        tab.dataset.choice = choice;
        tab.setAttribute('aria-pressed', String(draft === shown));
        tab.title = `${name}: ${CHOICE_TEXT[choice].toLowerCase()}`;
        tab.append(platformIcon(draft.platform));
        bar.append(tab);
    }
    return bar;
}

// What can be done to the shown platform alone.
function onlyHere(card, topic) {
    const draft = shownDraft(card);
    const name = platformName(draft.platform);
    const row = el('div', null, 'review-only');
    const dropped = choiceOf(draft) === DROP;
    row.append(
        el('span', `Only ${name}:`, 'muted'),
        helped(button('Edit', `Edit the ${name} post for ${topic} only`, () => openEditor(card, draft)), 'review.edit'),
        helped(button(dropped ? 'Keep' : 'Drop', `${dropped ? 'Keep' : 'Drop'} the ${name} post for ${topic} only`,
            () => choose([draft], dropped ? null : DROP)), dropped ? 'review.keep' : 'review.drop'),
    );
    return row;
}

function moreAbout(draft) {
    const box = el('details', null, 'review-more');
    const bits = ['Details'];
    if (draft.older.length) bits.push(plural(draft.older.length, 'older version'));
    box.append(helped(el('summary', bits.join(' · ')), 'review.details'));
    box.append(el('p', `Version ${draft.spec_id.replace(/^v/, '')}, written by ${draft.provider}`, 'muted'));
    const checks = el('ul', null, 'review-checks');
    for (const check of draft.checks) {
        checks.append(el('li', `${check.ok ? '✓' : '✗'} ${check.name}: ${check.detail}`,
            check.ok ? 'check-ok' : 'check-fail'));
    }
    box.append(checks);
    for (const spare of draft.older) {
        box.append(el('h5', `Version ${spare.spec_id.replace(/^v/, '')}`), el('div', spare.body, 'draft-body'));
    }
    return box;
}

const CHOICE_TEXT = {
    [APPROVE]: 'Will be approved',
    [DROP]: 'Will be dropped',
    [KEEP]: 'Will keep the old text',
    [LATER]: 'Needs a look',
};

function cardLabel(card) {
    if (!card.shared) return `${platformName(card.drafts[0].platform)} draft`;
    return `${card.drafts[0].size} text`;
}

// A text as runs of same and changed words; the changed ones are marked.
function markedText(runs) {
    const node = el('div', null, 'draft-body');
    for (const [text, changed] of runs) {
        node.append(changed && text.trim() ? el('mark', text) : document.createTextNode(text));
    }
    return node;
}

// The draft with what the operator never said marked (M41S3).
function draftText(draft) {
    const node = el('div', null, 'draft-body');
    let rest = draft.body;
    while (rest) {
        const hits = (draft.unsaid || [])
            .map((words) => [rest.indexOf(words), words])
            .filter(([at]) => at >= 0)
            .sort((a, b) => a[0] - b[0] || b[1].length - a[1].length);
        if (!hits.length) break;
        const [at, words] = hits[0];
        const mark = el('mark', words, 'unsaid');
        mark.title = 'Not in your words';
        node.append(rest.slice(0, at), mark);
        rest = rest.slice(at + words.length);
    }
    node.append(rest);
    return node;
}

const ownNotes = new Map(); // note id → the promise of it

// The words the idea was made from. The page reads the private note itself: the
// review data, which agents may read, holds only its id.
function ownWords(noteId) {
    const box = el('section', null, 'review-own');
    box.setAttribute('aria-label', 'Your words');
    const title = el('h5', 'Your words');
    const text = el('div', 'Loading…', 'draft-body');
    box.append(title, text);
    if (!ownNotes.has(noteId)) ownNotes.set(noteId, getJSON(`/api/notes/${encodeURIComponent(noteId)}`));
    ownNotes.get(noteId).then((note) => {
        text.textContent = note.text;
        if (note.question) title.textContent = `Your answer to: ${note.question}`;
    }, (err) => {
        ownNotes.delete(noteId);
        text.textContent = `Could not read your note: ${err.message}`;
    });
    return box;
}

// What went out last on the shown platform, next to the new text.
function comparison(draft) {
    const { posted } = draft;
    const box = el('div', null, 'review-compare');
    const old = el('section', null, 'review-old');
    old.setAttribute('aria-label', 'Last posted text');
    old.append(el('h5', `Last posted ${formatWhen(posted.at)}`), markedText(posted.changes.old));
    const next = el('section', null, 'review-new');
    next.setAttribute('aria-label', 'New text');
    next.append(el('h5', 'New text'), markedText(posted.changes.new));
    box.append(old, next);
    return box;
}

// Nothing went out before: the text keeps its place on the left.
function single(draft) {
    const box = el('div', null, 'review-compare');
    const text = el('section', null, 'review-new');
    text.setAttribute('aria-label', 'New text');
    text.append(el('h5', 'New text'), draftText(draft));
    const noteId = current().source_note_id;
    if (noteId) {
        box.append(text, ownWords(noteId));
        return box;
    }
    const side = el('section', null, 'review-side');
    side.append(el('p', `Not posted on ${platformName(draft.platform)} before, so there is nothing to compare.`, 'muted'));
    box.append(text, side);
    return box;
}

// What the choice means where the platform has posted before.
function returnNote(draft, choice) {
    const { posted } = draft;
    if (choice === KEEP) return `The old text goes out again, not before ${formatWhen(posted.keep_from)}.`;
    if (choice === DROP && draft.refreshes) {
        return 'Nothing goes out here until you write a new text; no other one is written by itself.';
    }
    return posted.keep_problem ? `The old text cannot be kept: ${posted.keep_problem}.` : null;
}

function cardNode(card, number, topic) {
    const draft = shownDraft(card);
    const label = cardLabel(card);
    const choice = cardChoice(card);
    const node = el('article', null, `review-card review-card--${choice}`);
    node.tabIndex = 0;
    node.dataset.ids = card.drafts.map((item) => item.id).join(' ');
    node.dataset.choice = choice;
    helped(node, 'review.card');
    node.setAttribute('aria-label', `${label} for ${topic}: ${CHOICE_TEXT[choice].toLowerCase()}`);

    const head = el('header', null, 'review-card-head');
    const title = el('strong', null, 'review-platform');
    if (card.shared) title.append(el('span', draft.size === 'long' ? 'Long text' : 'Short text'));
    else title.append(platformIcon(draft.platform), el('span', platformName(draft.platform)));
    head.append(el('kbd', number), title);
    if (!card.shared) head.append(el('span', `${draft.chars}/${draft.limit}`, 'muted review-length'));
    head.append(el('span', CHOICE_TEXT[choice], 'review-choice'));
    node.append(head);

    if (editing?.key === card.key && !editing.wish) {
        const only = editing.draft;
        node.append(editorFor(card, only ? `${platformName(only.platform)} post` : label, topic));
        return node;
    }
    if (card.shared) {
        node.append(platformTabs(card, topic));
        node.append(el('span', `As posted on ${platformName(draft.platform)} · ${draft.chars}/${draft.limit}`,
            'muted review-length'));
    }
    if (draft.posted) {
        node.append(comparison(draft));
        const note = returnNote(draft, choiceOf(draft));
        if (note) node.append(el('p', note, 'muted'));
    } else {
        node.append(single(draft));
    }
    const problems = problemList(card);
    if (problems) node.append(problems);
    if (draft.media) {
        const image = helped(el('div', null, 'review-image'), 'review.alt');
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

    if (editing?.key === card.key) {
        node.append(wishBox(card, label, topic));
        return node;
    }
    const actions = el('div', null, 'row-actions');
    if (choice === DROP) {
        actions.append(helped(button('Keep', `Keep the ${label} for ${topic}`, () => toggle(card)), 'review.keep'));
    } else {
        const waiting = card.drafts.filter((item) => choiceOf(item) === LATER);
        if (waiting.length) {
            const where = card.shared ? ` on ${names(waiting)}` : '';
            actions.append(helped(button(`Approve${where} anyway`, `Approve the ${label} for ${topic}${where} anyway`,
                () => choose(waiting, APPROVE)), 'review.approve'));
        }
        actions.append(helped(button('Drop', `Drop the ${label} for ${topic}`, () => toggle(card)), 'review.drop'));
        if (keepable(card).length) {
            const keeping = choice === KEEP;
            actions.append(helped(button(keeping ? 'Use the new text' : 'Keep the old text',
                keeping ? `Use the new ${label} for ${topic}` : `Keep the old ${label} for ${topic}`,
                () => toggleKeep(card)), 'review.old'));
        }
    }
    actions.append(
        helped(button('Edit', `Edit the ${label} for ${topic}`, () => openEditor(card)), 'review.edit'),
        helped(button('New version', `Write a new ${label} for ${topic}`, () => newVersion(card)), 'review.new'),
    );
    node.append(actions);
    if (card.shared && card.drafts.length > 1) node.append(onlyHere(card, topic));
    node.append(moreAbout(draft));
    return node;
}

// Where the idea's other platforms stand, in the order they are listed.
const STANDS = {
    review: () => 'To review here',
    approved: () => 'Approved, waits to post',
    posted: () => 'Posted, no new text needed yet',
    problem: () => 'Last post needs a look',
    paused: () => 'Paused',
    dropped: () => 'Dropped',
    none: () => 'No text yet',
    off: () => 'Platform turned off',
    unused: () => 'Not used by this idea',
};

function platformsOf(idea, size) {
    const list = el('ul', null, 'review-stands');
    list.setAttribute('aria-label', `Platforms with the ${size} text`);
    for (const [state, words] of Object.entries(STANDS)) {
        const rows = idea.platforms.filter((row) => row.size === size && row.state === state);
        if (!rows.length) continue;
        const item = el('li', null, `review-stand review-stand--${state}`);
        item.append(el('span', `${words()}:`));
        for (const row of rows) {
            const name = el('span', null, 'platform-inline');
            const when = state === 'posted' && row.at ? ` (${formatWhen(row.at)})` : '';
            name.append(platformIcon(row.platform), platformName(row.platform) + when);
            if (state === 'unused') {
                name.append(helped(button('Add', `Add ${platformName(row.platform)} to ${idea.topic}`,
                    () => addTexts(idea, [row.platform])), 'review.add'));
            }
            item.append(name);
        }
        if (state === 'none') {
            item.append(helped(button('Write', `Write the missing ${size} texts for ${idea.topic}`,
                () => addTexts(idea, rows.map((row) => row.platform))), 'review.missing'));
        }
        list.append(item);
    }
    return list;
}

// One row of the page. Both are always there, so nothing moves between ideas.
function sizeRow(idea, size) {
    const row = el('section', null, 'review-size');
    row.dataset.size = size;
    const name = size === 'long' ? 'Long form' : 'Short form';
    row.setAttribute('aria-label', name);
    const found = cardsOf(idea).map((card, at) => [card, at + 1]).filter(([card]) => card.drafts[0].size === size);
    row.append(el('h4', name), platformsOf(idea, size));
    if (found.length) row.append(...found.map(([card, number]) => cardNode(card, number, idea.topic)));
    else row.append(el('p', `No ${size} text to review.`, 'muted review-empty'));
    return row;
}

function stepLabel({ approve, drop, keep, later }) {
    const parts = [];
    if (approve.length) parts.push(`approve ${plural(approve.length, 'post')}`);
    if (keep.length) parts.push(`keep ${plural(keep.length, 'old text')}`);
    if (drop.length) parts.push(`drop ${drop.length}`);
    if (!parts.length) return 'Leave for later';
    if (later.length) parts.push(`leave ${later.length}`);
    const text = parts.join(', ');
    return text[0].toUpperCase() + text.slice(1);
}

function stepBar(idea) {
    const bar = el('div', null, 'review-bar');
    const step = button(`${stepLabel(picked(idea))} (Enter)`, null, takeStep, 'primary');
    step.id = 'review-step';
    helped(step, 'review.step');
    bar.append(
        step,
        helped(button('← Back', 'Previous idea', () => go(index - 1)), 'review.back'),
        helped(button('Skip →', 'Skip this idea for now', () => go(index + 1)), 'review.skip'),
    );
    if (history.length) bar.append(helped(button('Undo (z)', 'Undo the last step', undoStep), 'review.undo'));
    return bar;
}

function ideaHead(idea) {
    const head = el('div', null, 'review-idea-head');
    const facts = [idea.category];
    facts.push(idea.due_at ? `next post from ${formatWhen(idea.due_at)}` : 'can post right away');
    head.append(el('h3', idea.topic), el('span', facts.filter(Boolean).join(' · '), 'muted'));
    if (settled.has(idea.idea_id)) head.append(el('span', 'decided', 'muted'));
    head.append(helped(button('Open the idea', `Open ${idea.topic}: text, platforms, all drafts`, () => openIdeaPage(idea.idea_id, 'drafts')), 'review.open'));
    if (idea.link_url) head.append(el('span', idea.link_url, 'muted review-link'));
    if (idea.source_text.trim()) {
        const own = el('details', null, 'review-more');
        own.append(helped(el('summary', 'Your own text'), 'review.own'), el('div', idea.source_text, 'draft-body'));
        head.append(own);
    }
    if (idea.shareable.length) {
        // Drafts from before M36S2: one wording per platform.
        const offer = el('div', null, 'review-offer');
        const drafts = idea.drafts.filter((draft) => idea.shareable.includes(draft.id));
        const handmade = drafts.filter((draft) => draft.provider === 'operator').length;
        offer.append(
            helped(button('Write shared texts', `Write shared texts for ${idea.topic}`,
                () => writeTexts(drafts, { fill: true }, 'Shared texts')), 'review.shared'),
            el('span', `Writes at most one short and one long text in place of these ${drafts.length} drafts`
                + `${handmade ? `, ${handmade} of them saved by hand` : ''}. Can be undone.`, 'muted'),
        );
        head.append(offer);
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
        actions.append(helped(button('Go through them', null, () => go(nextOpen(0)), 'primary'), 'review.rest'));
    }
    if (history.length) actions.append(helped(button('Undo (z)', 'Undo the last step', undoStep), 'review.undo'));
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
    grid.append(...SIZES.map((size) => sizeRow(idea, size)));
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
    shownOn.clear();
    wishes.clear();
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
    if (event.key === 'j') {
        if (!all.length) return false;
        const node = all[(at + 1) % all.length]; // after the last text, the first
        node.focus();
        node.scrollIntoView({ block: 'nearest' });
        return true;
    }
    if (/^[1-9]$/.test(event.key)) {
        const card = cardsOf(idea)[Number(event.key) - 1];
        if (!card || editing) return false;
        toggle(card);
        return true;
    }
    if (event.key === 'k') {
        const card = cardsOf(idea)[Math.max(0, at)];
        if (!card) return false;
        if (!event.repeat) toggleKeep(card);
        return true;
    }
    if (event.key === 'e' || event.key === 'r') {
        const card = cardsOf(idea)[Math.max(0, at)];
        if (!card) return false;
        if (event.key === 'e') openEditor(card);
        else newVersion(card);
        return true;
    }
    return false;
}
