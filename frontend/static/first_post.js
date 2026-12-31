// frontend/static/first_post.js
//
// The supervised first post (P2.4) on each platform card: a derived checklist
// from GET /api/first-post, plus the one stored decision, Confirm. The server
// decides every step; this module only renders it and sends the two actions.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { confirmAction, noticeAction } from './ui.js';

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function post(path, body) {
    return sendJSON('POST', path, body || {});
}

export async function loadFirstPosts() {
    try {
        const list = await getJSON('/api/first-post');
        return Object.fromEntries(list.map((item) => [item.platform, item]));
    } catch {
        return {};
    }
}

export function firstPostBlock(item, label, onChange) {
    const block = el('details', 'first-post');
    block.dataset.platform = item.platform;
    block.open = !item.confirmed;
    const summary = helped(el('summary', 'first-post-summary'), 'platform.first');
    summary.textContent = item.confirmed
        ? 'First post: confirmed, publishes by itself'
        : `First post: next, ${item.steps.find((s) => s.key === item.next)?.label.toLowerCase()}`;
    block.append(summary);

    const list = el('ol', 'first-post-steps');
    list.setAttribute('aria-label', `${label} first post checklist`);
    for (const step of item.steps) {
        const row = el('li', step.done ? 'done' : 'pending');
        row.append(el('span', 'first-post-mark', step.done ? '✓' : '○'));
        row.append(el('span', 'first-post-label', step.label));
        const detail = el('span', 'muted first-post-detail', step.detail);
        row.append(detail);
        if (step.evidence) {
            const link = helped(el('a', 'first-post-link', 'open post'), 'any.post');
            link.href = step.evidence;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            row.append(link);
        }
        if (!step.done && step.key === item.next) row.append(el('span', 'first-post-help', step.help));
        list.append(row);
    }
    block.append(list);

    const actions = el('div', 'platform-actions');
    if (item.can_confirm) {
        const confirm = helped(el('button', 'primary', 'Confirm first post'), 'platform.confirm');
        confirm.type = 'button';
        confirm.setAttribute('aria-label', `Confirm ${label} first post`);
        confirm.addEventListener('click', async () => {
            const ok = await confirmAction({
                title: `Let ${label} publish by itself?`,
                message: 'Confirm only after you opened the post and it looks right. '
                    + 'From then on the live scheduler may post here without you.',
                confirmLabel: 'Confirm first post',
            });
            if (!ok) return;
            confirm.disabled = true;
            try {
                await post(`/api/first-post/${item.platform}/confirm`);
                await onChange();
            } catch (err) {
                confirm.disabled = false;
                await noticeAction({ title: 'Confirm failed', message: err.message });
            }
        });
        actions.append(confirm);
    }
    if (item.confirmed) {
        const undo = helped(el('button', 'danger', 'Withdraw'), 'platform.withdraw');
        undo.type = 'button';
        undo.setAttribute('aria-label', `Withdraw ${label} first post confirmation`);
        undo.addEventListener('click', async () => {
            const ok = await confirmAction({
                title: `Stop ${label} publishing by itself?`,
                message: 'The scheduler will skip it until you confirm a first post again. Manual posts still work.',
                confirmLabel: 'Withdraw',
                danger: true,
            });
            if (!ok) return;
            undo.disabled = true;
            try {
                await post(`/api/first-post/${item.platform}/unconfirm`, { reason: 'withdrawn on the Platforms page' });
                await onChange();
            } catch (err) {
                undo.disabled = false;
                await noticeAction({ title: 'Withdraw failed', message: err.message });
            }
        });
        actions.append(undo);
    }
    if (actions.childElementCount) block.append(actions);
    return block;
}
