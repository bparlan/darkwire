// frontend/static/share_dialog.js
//
// Share a post of the website (M42S2). Up to three texts, each another angle: the
// description, a passage of the post, a question. Every one becomes an idea whose
// drafts wait for review. Texts from the site go in as text only.

import { getJSON, sendJSON } from './api.js';
import { loadContents } from './contents.js';
import { selectedPlatforms, setPlatforms } from './idea_form.js';
import { refreshIdeaSurface } from './ideas_state.js';
import { refreshRail } from './rail.js';
import { updateHealth } from './status.js';
import { showUndo } from './undo.js';

let post = null; // the post being shared
let ticket = 0; // only the newest offer is shown
let done = () => {}; // reads the list again

const byId = (id) => document.getElementById(id);

function shareUrl(name) {
    return `/api/site/posts/${encodeURIComponent(name)}/share`;
}

function say(text, tone = 'muted') {
    byId('share-status').textContent = text;
    byId('share-status').dataset.tone = tone;
}

function option(value, text) {
    const node = document.createElement('option');
    node.value = value;
    node.textContent = text;
    return node;
}

function short(text) {
    return text.length > 90 ? `${text.slice(0, 90)}…` : text;
}

// A list to choose from that fills a field; the field can be changed after.
function offer(select, field, first, texts) {
    select.replaceChildren(option('', first), ...texts.map((text, at) => option(String(at), short(text))));
    select.disabled = !texts.length;
    select.onchange = () => {
        field.value = select.value === '' ? '' : texts[Number(select.value)];
        updateButton();
        field.focus();
        field.setSelectionRange(0, 0); // read from its start
        field.scrollTop = 0;
    };
}

function angles() {
    return {
        description: byId('share-description').checked,
        passage: byId('share-passage').value.trim(),
        question: byId('share-question').value.trim(),
    };
}

function updateButton() {
    const { description, passage, question } = angles();
    const count = [description, passage, question].filter(Boolean).length;
    const button = byId('share-go');
    button.textContent = count > 1 ? `Make ${count} ideas` : 'Make the idea';
    button.disabled = !count || !post;
}

function fill(data) {
    post = data.post;
    const known = new Set(data.shared.map((idea) => idea.text));
    const used = known.has(post.description);
    byId('share-description').checked = !used && Boolean(post.description);
    byId('share-description').disabled = used || !post.description;
    byId('share-description-text').textContent = post.description || 'The site gives no description.';
    byId('share-description-used').hidden = !used;
    const fresh = (texts) => texts.filter((text) => !known.has(text));
    offer(byId('share-passages'), byId('share-passage'), 'No passage', fresh(data.passages));
    offer(byId('share-questions'), byId('share-question'), 'No question', fresh(data.questions));
    byId('share-passage').lang = post.lang;
    byId('share-question').lang = post.lang;
    byId('share-tags').textContent = data.hashtags.length ? `Hashtags: ${data.hashtags.join(' ')}` : 'No hashtags.';
    setPlatforms('share-platforms', data.platforms);
    if (data.problem) say(`Only the description and your own question can be shared: ${data.problem}.`, 'error');
    else if (data.shared.length) say(`${data.shared.length} ${data.shared.length === 1 ? 'idea shares' : 'ideas share'} this post already. New ones join in one campaign.`);
    else say('');
    updateButton();
}

// `reload` reads the list again once something was shared, or undone.
export async function openShare(chosen, reload) {
    const mine = ++ticket;
    post = null;
    done = reload;
    byId('share-title').textContent = chosen.title;
    byId('share-title').lang = chosen.lang;
    byId('share-passage').value = '';
    byId('share-question').value = '';
    byId('share-form').hidden = true;
    say('Reading the post…');
    updateButton();
    byId('share-dialog').showModal();
    try {
        const data = await getJSON(shareUrl(chosen.name));
        if (mine !== ticket) return;
        byId('share-form').hidden = false;
        fill(data);
    } catch (err) {
        if (mine === ticket) say(err.message, 'error');
    }
}

async function changed() {
    updateHealth();
    refreshRail();
    await Promise.all([refreshIdeaSurface(), loadContents(), done()]);
}

async function share() {
    const platforms = selectedPlatforms('share-platforms');
    if (!platforms.length) {
        say('Choose at least one platform.', 'error');
        return;
    }
    const button = byId('share-go');
    button.disabled = true;
    say('Making the ideas…');
    try {
        const { ideas } = await sendJSON('POST', shareUrl(post.name), { ...angles(), platforms });
        const { title } = post;
        byId('share-dialog').close();
        const what = ideas.length === 1 ? 'an idea' : `${ideas.length} ideas`;
        showUndo(`${title}: ${what} added; the drafts are being written`, async () => {
            for (const idea of ideas) await sendJSON('POST', `/api/ideas/${encodeURIComponent(idea.id)}/archive`);
            await changed();
        });
        await changed();
    } catch (err) {
        say(err.message, 'error');
        updateButton();
    }
}

export function bindShare() {
    byId('share-go').addEventListener('click', share);
    byId('share-cancel').addEventListener('click', () => byId('share-dialog').close());
    byId('share-dialog').addEventListener('close', () => {
        ticket += 1;
    });
    for (const id of ['share-description', 'share-passage', 'share-question']) {
        byId(id).addEventListener('input', updateButton);
    }
}
