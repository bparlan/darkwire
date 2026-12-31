// frontend/static/review.js
//
// The Review page: loads what waits and hands it to the one-idea-at-a-time
// screen (review_steps.js), with the trusted scopes and auto-approve below it
// (M31). Nothing here publishes.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { startRound } from './review_steps.js';
import { confirmAction, noticeAction } from './ui.js';

const PLATFORM_NAMES = {
    x: 'X',
    linkedin: 'LinkedIn',
    facebook_pages: 'Facebook Pages',
    mastodon: 'Mastodon',
    threads: 'Threads',
    bluesky: 'Bluesky',
    farcaster: 'Farcaster',
    nostr: 'Nostr',
    lens: 'Lens',
};

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function say(text) {
    document.getElementById('review-note').textContent = text;
}

// Decide one auto-approved draft: keep it (approve) or veto it (reject).
async function act(item, action) {
    try {
        await sendJSON('POST', `/api/contents/${encodeURIComponent(item.id)}/${action}`);
    } catch (err) {
        await noticeAction({ title: `${action} failed`, message: err.message });
        return;
    }
    await loadReview();
}

let openOn = null; // the idea the next load opens on

// "Review" on an idea: the page opens on that idea.
export function reviewIdeaNext(ideaId) {
    openOn = ideaId;
}

// Drafts for a platform that is off are not asked about; say so.
function renderPlatformsOff(platforms) {
    const line = document.getElementById('review-off');
    const names = platforms.map((name) => PLATFORM_NAMES[name] || name).join(', ');
    line.textContent = `Not shown: drafts for ${names} (turned off on the Platforms page).`;
    line.hidden = !platforms.length;
}

export async function loadReview() {
    const startAt = openOn;
    openOn = null;
    let data;
    try {
        data = await getJSON('/api/review/ideas');
    } catch (err) {
        document.getElementById('review-summary').textContent =
            `Could not load the review: ${err.message}`;
        return;
    }
    startRound(data.ideas, startAt);
    renderPlatformsOff(data.platforms_off || []);
    renderScopes(data.trusted_scopes || []);
    await renderConfidence();
    document.getElementById('review-trust').hidden = !(data.trusted_scopes || []).length
        && document.getElementById('review-confidence').hidden;
}

// Auto-approve (M31S2): the offer per scope, the switch, and the veto list.
async function renderConfidence() {
    const box = document.getElementById('review-confidence');
    if (!box) return;
    let data;
    try {
        data = await getJSON('/api/confidence');
    } catch {
        box.hidden = true;
        return;
    }
    const scopes = data.scopes || [];
    const waiting = data.waiting || [];
    box.hidden = !scopes.length && !waiting.length;
    document.getElementById('confidence-scopes').replaceChildren(...scopes.map(scopeItem));
    document.getElementById('confidence-waiting').replaceChildren(
        ...(waiting.length ? waiting.map(waitingItem) : [el('li', 'Nothing waiting.', 'muted')]),
    );
}

function scopeItem(scope) {
    const name = `${scope.origin} · ${PLATFORM_NAMES[scope.platform] || scope.platform} · ${scope.kind}`;
    const item = el('li', null, 'inbox-item');
    item.dataset.scope = scope.scope;
    const head = el('div', null, 'inbox-head');
    head.append(el('strong', name), el('span', scope.delegated
        ? `Delegated · ${scope.auto_approved_today}/${scope.daily_cap} today`
        : (scope.offer.eligible ? 'Auto-approve offered' : 'Trusted'), 'muted'));
    item.append(head);
    const facts = el('ul', null, 'review-facts');
    for (const fact of scope.offer.facts) {
        facts.append(el('li', `${fact.ok ? '✓' : '○'} ${fact.name}: ${fact.detail}`));
    }
    item.append(facts);
    if (scope.delegated || scope.offer.eligible) {
        const button = el('button', scope.delegated ? 'Turn off auto-approve' : 'Turn on auto-approve',
            scope.delegated ? '' : 'primary');
        button.type = 'button';
        button.addEventListener('click', async () => {
            const turningOn = !scope.delegated;
            if (turningOn) {
                const ok = await confirmAction({
                    title: `Auto-approve ${name}?`,
                    message: `ownwire will approve up to ${scope.daily_cap} passing drafts of this scope a day. `
                        + `Each waits ${scope.veto_hours} h before it can post; reject it there to veto. Never for a `
                        + 'first post, a new link or handle, or an idea you edited. Any rejection, edit, '
                        + 'needs-review, halt or drop in engagement turns this off.',
                    confirmLabel: 'Turn on',
                });
                if (!ok) return;
            }
            button.disabled = true;
            try {
                await sendJSON('POST', '/api/confidence/delegate', { scope: scope.scope, on: turningOn });
                await loadReview();
            } catch (err) {
                button.disabled = false;
                await noticeAction({ title: 'Auto-approve', message: err.message });
            }
        });
        item.append(button);
    }
    return item;
}

function waitingItem(row) {
    const item = el('li', null, 'inbox-item');
    item.dataset.id = row.id;
    const platform = PLATFORM_NAMES[row.platform] || row.platform;
    item.append(
        el('div', `${platform} · ${row.idea_topic} · veto until ${new Date(row.veto_until).toLocaleString()}`, 'inbox-head'),
        el('p', row.body, 'inbox-text'),
    );
    const actions = el('div', null, 'inbox-actions');
    const veto = el('button', 'Veto');
    veto.type = 'button';
    veto.setAttribute('aria-label', `Veto the auto-approved ${platform} draft for ${row.idea_topic}`);
    helped(veto, 'review.veto');
    veto.addEventListener('click', () => act(row, 'reject'));
    const now = el('button', 'Approve now');
    now.type = 'button';
    helped(now, 'review.now');
    now.addEventListener('click', () => act(row, 'approve'));
    actions.append(veto, now);
    item.append(actions);
    return item;
}

// Trusted scopes (M31S1): approve every passing draft of one scope in a click.
function renderScopes(scopes) {
    const bar = document.getElementById('review-scopes');
    if (!bar) return;
    bar.replaceChildren(...scopes.map((scope) => {
        const item = el('li');
        const name = `${scope.origin} · ${PLATFORM_NAMES[scope.platform] || scope.platform} · ${scope.kind}`;
        item.append(el('strong', name), ' ', el('span', 'Trusted', 'muted'), ' ');
        const button = el('button', `Approve ${scope.passing} passing`);
        button.type = 'button';
        button.setAttribute('aria-label', `Approve ${scope.passing} passing drafts of ${name}`);
        button.addEventListener('click', async () => {
            button.disabled = true;
            try {
                const result = await sendJSON('POST', '/api/review/scopes/approve-passing', {
                    origin: scope.origin, platform: scope.platform, kind: scope.kind,
                });
                await loadReview();
                say(`Approved ${result.approved.length} draft(s) of ${name}.`);
            } catch (err) {
                button.disabled = false;
                await noticeAction({ title: 'Approve failed', message: err.message });
            }
        });
        item.append(button);
        return item;
    }));
}
