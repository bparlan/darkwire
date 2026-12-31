// frontend/static/campaigns.js
//
// Campaigns (M38): ideas on one topic whose texts take turns. The Ideas page
// shows topics that could become one; the operator joins them or says not now.
// Everything here can be undone; drafts and history never change.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { refreshRail } from './rail.js';
import { noticeAction } from './ui.js';
import { showUndo } from './undo.js';

const EMPTY = { campaigns: [], offers: [] };

let reload = async () => {}; // the Ideas list, set by ideas.js
let state = EMPTY;

export function onCampaignChange(load) {
    reload = load;
}

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

async function refresh() {
    await reload();
    refreshRail();
}

// Run a change with its undo; `undo` gets the answer of the change.
async function change(button, url, body, note, undo) {
    button.disabled = true;
    try {
        const answer = await sendJSON('POST', url, body);
        showUndo(note, async () => {
            await undo(answer);
            await refresh();
        });
        await refresh();
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: 'Campaign not changed', message: err.message });
    }
}

const restore = (answer) => sendJSON('POST', '/api/campaigns/restore', { before: answer.before });

function join(offer, button) {
    return change(
        button, '/api/campaigns/join', { idea_ids: offer.ideas.map((idea) => idea.id) },
        `${offer.topic} is one campaign of ${offer.ideas.length} texts`, restore,
    );
}

function notNow(offer, button) {
    return change(
        button, '/api/campaigns/offers', { topic: offer.topic, hidden: true },
        `${offer.topic} stays separate`,
        () => sendJSON('POST', '/api/campaigns/offers', { topic: offer.topic, hidden: false }),
    );
}

export function leaveCampaign(idea, button) {
    return change(
        button, '/api/campaigns/leave', { idea_ids: [idea.id] },
        `${idea.topic || idea.id} left its campaign`,
        async (answer) => {
            await restore(answer);
            await sendJSON('POST', '/api/campaigns/offers', { topic: idea.topic, hidden: false });
        },
    );
}

function offerCard(offer) {
    const item = el('li', null, 'campaign-offer');
    const text = el('div', null, 'campaign-offer-text');
    text.append(el('strong', `${offer.ideas.length} ideas are called ${offer.topic}`));
    const list = el('ul');
    for (const idea of offer.ideas) {
        const line = el('li', idea.excerpt || idea.id, 'muted');
        if (idea.paused) line.append(' ', el('span', 'paused', 'chip paused'));
        list.append(line);
    }
    text.append(list);
    const actions = el('div', null, 'row-actions');
    for (const [label, act, help] of [['Join', join, 'ideas.join'], ['Not now', notNow, 'ideas.not-now']]) {
        const button = helped(el('button', label), help);
        button.type = 'button';
        button.setAttribute('aria-label', `${label}: ${offer.topic}`);
        button.addEventListener('click', () => act(offer, button));
        actions.append(button);
    }
    item.append(text, actions);
    return item;
}

function renderOffers() {
    document.getElementById('campaign-offers-box').hidden = !state.offers.length;
    const count = state.offers.length;
    document.getElementById('campaign-offers-title').textContent = `${count} ${count === 1 ? 'topic has' : 'topics have'} several texts: join them so they take turns?`;
    document.getElementById('campaign-offers').replaceChildren(...state.offers.map(offerCard));
}

// Read campaigns and offers; the ideas list still shows when this fails.
export async function loadCampaigns() {
    try {
        state = await getJSON('/api/campaigns');
    } catch {
        state = EMPTY;
    }
    renderOffers();
    return state;
}

// Whether other texts take turns with this idea.
export function inCampaign(idea) {
    const found = state.campaigns.find((campaign) => campaign.id === idea.campaign_id);
    return Boolean(found && found.ideas.length > 1);
}
