// frontend/static/review.js
//
// The Review view (plan P4.3): drafts waiting for the operator, each with its
// mechanical checks (P4.2) and the pair's last published post. Keys: j/k move
// between drafts, a approves, r rejects. "Approve all passing" approves every
// draft of one idea whose checks all pass. Nothing here publishes.

import { getJSON, sendJSON } from './api.js';
import { confirmAction, noticeAction } from './ui.js';
import { altEditor, imagePreview } from './media.js';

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

function cards() {
    return Array.from(document.querySelectorAll('#review-list .review-card'));
}

function post(url) {
    return sendJSON('POST', url);
}

// Act on one draft, then reload and keep the focus at the same position.
async function act(item, action) {
    const position = cards().findIndex((card) => card.dataset.id === item.id);
    try {
        if (action === 'approve') await post(`/api/contents/${encodeURIComponent(item.id)}/approve`);
        else await post(`/api/contents/${encodeURIComponent(item.id)}/reject`);
    } catch (err) {
        await noticeAction({ title: `${action} failed`, message: err.message });
        return;
    }
    await loadReview();
    const left = cards();
    if (left.length) left[Math.min(Math.max(position, 0), left.length - 1)].focus();
}

async function approveIdea(ideaId, topic, button) {
    button.disabled = true;
    try {
        const result = await post(`/api/ideas/${encodeURIComponent(ideaId)}/approve-passing`);
        await loadReview();
        const skipped = result.skipped.length;
        document.getElementById('review-summary').textContent =
            `Approved ${result.approved.length} draft(s) of ${topic}`
            + (skipped ? `; ${skipped} left for a look (a check failed, or it has an image).` : '.');
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: 'Approve failed', message: err.message });
    }
}

function checkList(item) {
    const list = el('ul', null, 'review-checks');
    for (const check of item.checks) {
        const entry = el('li', null, check.ok ? 'check-ok' : 'check-fail');
        entry.append(
            el('span', check.ok ? '✓' : '✗', 'check-mark'),
            el('span', ` ${check.name}: `, 'check-name'),
            el('span', check.detail),
        );
        entry.setAttribute(
            'aria-label',
            `${check.name} ${check.ok ? 'passed' : 'failed'}: ${check.detail}`,
        );
        list.append(entry);
    }
    return list;
}

function card(item) {
    const platform = PLATFORM_NAMES[item.platform] || item.platform;
    const node = el('article', null, `review-card${item.ok ? '' : ' failing'}`);
    node.tabIndex = 0;
    node.dataset.id = item.id;
    node.setAttribute(
        'aria-label',
        `${platform} draft ${item.spec_id} for ${item.idea_topic}, `
        + `${item.ok ? 'all checks pass' : 'a check failed'}`,
    );
    const head = el('header', null, 'review-card-head');
    head.append(
        el('strong', `${platform} · ${item.spec_id}`),
        el('span', item.provider, 'muted'),
    );
    if (item.likely_fine) {
        const tag = el('span', 'likely fine', 'review-likely');
        tag.title = `Its scope (${item.scope}) has a good review record and every check passes.`;
        head.append(tag);
    }
    const body = el('div', item.body, 'draft-body');
    node.append(head, body);
    if (item.media) {
        // M32S2: the draft's image and its alt text, which approval needs.
        const image = el('div', null, 'review-image');
        image.append(
            imagePreview(item.media.id, item.media.alt_text, 'media-thumb'),
            altEditor(item.media, item.idea_topic, () => loadReview()),
        );
        node.append(image);
    }
    node.append(checkList(item));
    if (item.last_published) {
        const before = el('details', null, 'review-last');
        before.append(el('summary', 'Last published on this platform'), el('div', item.last_published, 'draft-body'));
        node.append(before);
    }
    const actions = el('div', null, 'row-actions');
    const approve = el('button', 'Approve (a)', 'primary');
    approve.type = 'button';
    approve.setAttribute('aria-label', `Approve the ${platform} draft for ${item.idea_topic}`);
    approve.addEventListener('click', () => act(item, 'approve'));
    const reject = el('button', 'Reject (r)');
    reject.type = 'button';
    reject.setAttribute('aria-label', `Reject the ${platform} draft for ${item.idea_topic}`);
    reject.addEventListener('click', () => act(item, 'reject'));
    actions.append(approve, reject);
    node.append(actions);
    node.reviewItem = item;
    return node;
}

function group(ideaId, items) {
    const first = items[0];
    const section = el('section', null, 'review-group');
    section.setAttribute('aria-label', `Drafts for ${first.idea_topic}`);
    const head = el('div', null, 'review-group-head');
    const title = el('h3', `${first.idea_topic} (${ideaId})`);
    if (first.idea_kind === 'recurring') title.append(' ', el('span', 'recurring', 'chip eligible'));
    const passing = items.filter((item) => item.ok).length;
    const bulk = el('button', `Approve all passing (${passing})`);
    bulk.type = 'button';
    bulk.disabled = passing === 0;
    bulk.setAttribute('aria-label', `Approve all passing drafts for ${first.idea_topic}`);
    bulk.addEventListener('click', () => approveIdea(ideaId, first.idea_topic, bulk));
    head.append(title, bulk);
    section.append(head, ...items.map(card));
    return section;
}

export async function loadReview() {
    const list = document.getElementById('review-list');
    const summary = document.getElementById('review-summary');
    let data;
    try {
        data = await getJSON('/api/review');
    } catch (err) {
        summary.textContent = `Could not load the review queue: ${err.message}`;
        return;
    }
    const groups = new Map();
    for (const item of data.items) {
        if (!groups.has(item.idea_id)) groups.set(item.idea_id, []);
        groups.get(item.idea_id).push(item);
    }
    const failing = data.items.filter((item) => !item.ok).length;
    summary.textContent = data.count
        ? `${data.count} draft(s) to review over ${groups.size} idea(s); ${failing} with a failed check.`
        : 'Nothing to review.';
    const metric = document.getElementById('status-reviewq');
    if (metric) {
        metric.textContent = String(data.count);
        metric.dataset.tone = data.count ? 'warn' : 'ok';
    }
    list.replaceChildren(...Array.from(groups, ([ideaId, items]) => group(ideaId, items)));
    renderScopes(data.trusted_scopes || []);
    await renderConfidence();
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
                    message: `Darkwire will approve up to ${scope.daily_cap} passing drafts of this scope a day. `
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
    veto.addEventListener('click', () => act(row, 'reject'));
    const now = el('button', 'Approve now');
    now.type = 'button';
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
                document.getElementById('review-summary').textContent =
                    `Approved ${result.approved.length} draft(s) of ${name}.`;
                await loadReview();
            } catch (err) {
                button.disabled = false;
                await noticeAction({ title: 'Approve failed', message: err.message });
            }
        });
        item.append(button);
        return item;
    }));
}

// Called by the global key handler while the Review view is visible.
export function reviewKey(event) {
    const all = cards();
    if (!all.length) return false;
    const current = all.indexOf(document.activeElement);
    if (event.key === 'j' || event.key === 'k') {
        let next;
        if (current === -1) next = event.key === 'j' ? 0 : all.length - 1;
        else next = event.key === 'j' ? Math.min(current + 1, all.length - 1) : Math.max(current - 1, 0);
        all[next].focus();
        all[next].scrollIntoView({ block: 'nearest' });
        return true;
    }
    if ((event.key === 'a' || event.key === 'r') && current !== -1) {
        act(all[current].reviewItem, event.key === 'a' ? 'approve' : 'reject');
        return true;
    }
    return false;
}
