// frontend/static/platforms.js
// Platforms view: connection cards, connect, refresh and remove.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { firstPostBlock, loadFirstPosts } from './first_post.js';
import { platformIcon } from './icons.js';
import { refreshRail } from './rail.js';
import { confirmAction, noticeAction } from './ui.js';
import { indicator, updateSessionStatus } from './status.js';
import { platformSettings, unsavedValues } from './platform_settings.js';
import { PLATFORM_ORDER } from './shared.js';
import { showUndo } from './undo.js';
import { useConnection } from './use_connection.js';

export function actionButton(row, action, text, extraClass) {
    const button = helped(document.createElement('button'), `platform.${action}`);
    button.type = 'button';
    button.dataset.action = action;
    button.dataset.platform = row.platform;
    button.textContent = text;
    button.setAttribute('aria-label', `${text} ${row.label || row.platform}`);
    if (extraClass) button.className = extraClass;
    return button;
}

// Turn a platform on or off: whether ownwire may publish there (the
// `publishable_platforms` setting). Turning on asks first, since a live
// scheduler acts; false when the operator said no.
export async function switchPlatform(platform, name, on) {
    if (on && !await confirmAction({
        title: `Turn ${name} on?`,
        message: `ownwire may then publish approved drafts to ${name} when the scheduler is live, once its first post is confirmed.`,
        confirmLabel: 'Turn on',
    })) return false;
    const send = async (value) => {
        await sendJSON('POST', `/api/connections/${platform}/switch`, { on: value });
        await loadConnections();
        refreshRail();
    };
    await send(on);
    if (!on) showUndo(`${name} turned off`, () => send(true));
    return true;
}

function platformSwitch(row) {
    const name = row.label || row.platform;
    const label = document.createElement('label');
    label.className = 'platform-switch';
    const box = helped(document.createElement('input'), 'platform.on');
    box.type = 'checkbox';
    box.checked = Boolean(row.on);
    box.setAttribute('aria-label', `${name} on`);
    box.addEventListener('change', async () => {
        const on = box.checked;
        box.disabled = true;
        try {
            if (!await switchPlatform(row.platform, name, on)) box.checked = false;
        } catch (err) {
            box.checked = !on;
            await noticeAction({ title: 'Not changed', message: err.message });
        } finally {
            box.disabled = false;
        }
    });
    label.append(box, row.on ? 'On' : 'Off');
    return label;
}

function platformCard(row, typedHandles, firstPost, way, kept) {
    const { methods } = way;
    const card = document.createElement('div');
    card.className = 'platform-card';
    card.dataset.platform = row.platform;

    // Connection status border color: green for connected, red for
    // error/expired, yellow for review-worthy states, muted otherwise.
    const statusClass = {
        green: 'connected',
        expired: 'error',
        stale: 'expired',
        uninitialized: 'error',
        planned: 'error',
        error: 'error',
        needs_review: 'needs_review',
        paused: 'paused',
        blocked: 'blocked',
        retired: 'retired'
    }[row.status];
    if (statusClass) card.classList.add(`platform-card--${statusClass}`);

    const heading = document.createElement('h3');
    heading.append(platformIcon(row.platform), row.label || row.platform);
    if (typeof row.on === 'boolean') {
        heading.append(platformSwitch(row));
        card.classList.toggle('platform-card--off', !row.on);
    }
    card.appendChild(heading);

    if (row.blurb) {
        const blurb = document.createElement('p');
        blurb.className = 'muted';
        blurb.textContent = row.blurb;
        card.appendChild(blurb);
    }

    const status = document.createElement('div');
    status.className = 'platform-status';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');

    if (row.connectable === false) {
        // Declared, not enabled: a label and a note, never controls for a
        // connector that does not exist.
        card.classList.add('planned');
        status.appendChild(indicator('status', row.status));
        const note = document.createElement('span');
        note.className = 'muted';
        note.textContent = 'No connector yet - status only.';
        status.appendChild(note);
        card.appendChild(status);
        return card;
    }

    status.appendChild(indicator('status', row.status));
    const account = document.createElement('span');
    account.className = 'muted';
    account.textContent = row.handle ? `account ${row.handle}` : 'no account recorded';
    const verified = document.createElement('span');
    verified.className = 'muted';
    // The one session truth (core/sessions.py): why this status, and from what.
    verified.textContent = row.state_reason || 'never verified';
    if (row.verified_at) {
        verified.title = `last verified ${row.verified_at} by ${row.state_source || 'connect'}`;
    }
    const path = document.createElement('span');
    path.className = 'muted';
    if (row.transport === 'api') {
        // Official API (chosen below on the card): no browser profile is used.
        path.textContent = row.via ? `posts through ${row.via}` : 'posts through the official API';
        card.classList.add('platform-card--api');
    } else {
        path.textContent = row.profile_path;
        path.title = row.profile_path;
    }
    // All is well: one line says so, and the rest is on it.
    if (row.status === 'green') {
        account.title = `${verified.textContent}; ${path.textContent}`;
        status.append(account);
    } else status.append(account, verified, path);
    card.appendChild(status);
    // The rest is the same however it posts.
    const finish = () => {
        if (firstPost) {
            card.append(firstPostBlock(firstPost, row.label || row.platform, async () => {
                await loadConnections();
                refreshRail();
            }));
        }
        card.append(platformSettings(row, kept, loadConnections));
        return card;
    };
    if (row.transport === 'api') {
        const actions = document.createElement('div');
        actions.className = 'platform-actions';
        if (methods.length) {
            // Connect without pasting a key (M28): opens the connect dialog.
            actions.append(actionButton(row, 'setup', 'Connect'));
        }
        actions.append(actionButton(row, 'refresh', 'Check'));
        card.appendChild(actions);
        return finish();
    }

    const group = document.createElement('div');
    group.className = 'form-group';
    const label = document.createElement('label');
    label.htmlFor = `handle-${row.platform}`;
    label.textContent = 'Account handle';
    const input = helped(document.createElement('input'), 'platform.handle');
    input.type = 'text';
    input.id = `handle-${row.platform}`;
    input.dataset.handle = row.platform;
    input.placeholder = row.handle_placeholder || '';
    input.value = typedHandles[row.platform] ?? row.handle ?? '';
    group.append(label, input);
    card.appendChild(group);

    // An account connected the official way, but not in use: posts would still
    // look for a browser sign-in that is not there.
    if (methods.length && way.api_ready && row.status !== 'green') {
        card.append(useConnection(row, loadConnections));
    }
    const actions = document.createElement('div');
    actions.className = 'platform-actions';
    // The official way first, where there is one: no password reaches a browser here.
    if (methods.length) actions.append(actionButton(row, 'setup', 'Connect'));
    actions.append(
        actionButton(row, 'connect', methods.length ? 'Browser sign-in' : 'Connect'),
        actionButton(row, 'refresh', 'Check'),
        actionButton(row, 'remove', 'Remove', 'danger')
    );
    card.appendChild(actions);
    return finish();
}

export function renderPlatformCards(rows, firstPosts = {}, methods = {}) {
    const grid = document.getElementById('platform-grid');
    // Keep a half-typed handle across the periodic refresh.
    const typed = {};
    for (const input of grid.querySelectorAll('[data-handle]')) {
        typed[input.dataset.handle] = input.value;
    }
    const kept = unsavedValues(grid);
    const focused = grid.contains(document.activeElement) ? document.activeElement.id : '';
    // Keep an operator-opened checklist open across the periodic refresh.
    const open = {};
    for (const block of grid.querySelectorAll('details.first-post')) {
        open[block.dataset.platform] = block.open;
    }
    // The rail's order, so a tile and its card sit in the same place.
    const rank = (row) => {
        const at = PLATFORM_ORDER.indexOf(row.platform);
        return at === -1 ? PLATFORM_ORDER.length : at;
    };
    const ordered = [...rows].sort((a, b) => rank(a) - rank(b));
    grid.replaceChildren(...ordered.map((row) => platformCard(row, typed, firstPosts[row.platform], methods[row.platform] || { methods: [] }, kept)));
    if (focused) document.getElementById(focused)?.focus({ preventScroll: true });
    for (const block of grid.querySelectorAll('details.first-post')) {
        if (block.dataset.platform in open) block.open = open[block.dataset.platform];
    }
}

export function renderPlatformOptions(rows) {
    for (const id of ['ideas-platform', 'contents-platform']) {
        const select = document.getElementById(id);
        if (!select) continue;
        const current = select.value;
        select.replaceChildren(new Option('All platforms', ''));
        for (const row of rows) {
            select.appendChild(new Option(row.platform, row.platform));
        }
        if ([...select.options].some((option) => option.value === current)) {
            select.value = current;
        }
    }
}

export async function loadConnections() {
    try {
        const [rows, firstPosts, methods] = await Promise.all([
            getJSON('/api/connections'),
            loadFirstPosts(),
            loadConnectMethods(),
        ]);
        updateSessionStatus(rows);
        // The warning is about posting through the browser; official ways need none.
        document.getElementById('browser-caution').hidden = !rows.some((row) => row.on && row.transport !== 'api');
        renderPlatformCards(rows, firstPosts, methods);
        renderPlatformOptions(rows);
    } catch (err) {
        updateSessionStatus([]);
    }
}

// Which platforms the connect dialog can set up, from /api/connect/status.
async function loadConnectMethods() {
    try {
        const status = await getJSON('/api/connect/status');
        return Object.fromEntries((status.platforms || []).map((row) => [row.platform, { methods: row.methods || [], api_ready: row.api_ready }]));
    } catch (err) {
        return {};
    }
}

export async function connectPlatform(platform, button) {
    const card = button.closest('.platform-card');
    const input = card.querySelector('[data-handle]');
    const handle = input.value.trim();
    if (!handle) {
        await noticeAction({ title: 'Handle required', message: `Enter your ${platform} handle before connecting.` });
        input.focus();
        return;
    }
    const status = card.querySelector('.platform-status');
    button.disabled = true;
    status.textContent = `Waiting for ${platform} sign-in in the browser window...`;
    try {
        await sendJSON('POST', `/api/connections/${platform}/connect`, { handle });
        await loadConnections();
    } catch (err) {
        status.textContent = `Connect failed: ${err.message}`;
    } finally {
        button.disabled = false;
    }
}

export async function refreshPlatform(platform, button) {
    // Checks the session against the platform itself: one headless browser.
    button.disabled = true;
    const label = button.textContent;
    button.textContent = 'Checking…';
    try {
        await sendJSON('POST', `/api/connections/${platform}/refresh`);
        await loadConnections();
        refreshRail();
    } catch (err) {
        await noticeAction({ title: 'Check failed', message: err.message });
    } finally {
        button.textContent = label;
        button.disabled = false;
    }
}

export async function removePlatform(platform, button) {
    const ok = await confirmAction({
        title: `Remove ${platform}?`,
        message: `This wipes its local browser profile and recorded account, and deletes the API credentials ownwire stored for it (a token or signer from Connect). Credentials set in .env stay until you remove them there. The platform can be connected again later.`,
        confirmLabel: 'Remove platform',
        danger: true,
    });
    if (!ok) return;
    button.disabled = true;
    try {
        const result = await sendJSON('DELETE', `/api/connections/${platform}?confirm=true`);
        await loadConnections();
        if (result && result.forgotten && result.forgotten.still_connected) {
            await noticeAction({ title: 'Still connected through .env', message: result.forgotten.detail });
        }
    } catch (err) {
        await noticeAction({ title: 'Remove failed', message: err.message });
        button.disabled = false;
    }
}
