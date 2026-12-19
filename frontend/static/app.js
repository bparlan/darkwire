// frontend/static/app.js

import { installActivityTracking } from './activity.js';
import { firstPostBlock, loadFirstPosts } from './first_post.js';
import { platformIcon } from './icons.js';
import { bindBrandInserter, bindIdeaEditor, openIdeaEditor, useBrandTokens } from './idea_edit.js';
import { brandUsageFor, loadBrandUsage, renderBrandUsage } from './brand_usage.js';
import { refreshRail, startRail } from './rail.js';
import { loadReview, reviewKey } from './review.js';
import { loadSettings } from './settings.js';
import { bindTimeline, loadTimeline } from './timeline.js';
import { bindTopics, loadTopics } from './topics.js';
import { bindStats, loadStats } from './stats.js';
import { bindInbox, loadInbox } from './inbox.js';
import { confirmAction, noticeAction, promptAction } from './ui.js';

function indicator(name, status) {
    const row = document.createElement('div');
    row.className = 'indicator';
    const dot = document.createElement('span');
    dot.className = `dot ${status}`;
    const text = document.createElement('span');
    text.textContent = `${name}: ${status}`;
    row.append(dot, text);
    return row;
}

async function updateHealth() {
    try {
        const response = await fetch('/api/health');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        // Shape: {version, increment, db, runtime, tests, src}
        setStatusValue('status-version', data.version || 'unknown', 'muted');
    } catch (err) {
        setStatusValue('status-version', 'unknown', 'muted');
    }
}

function setStatusValue(id, value, tone = 'muted') {
    const node = document.getElementById(id);
    if (!node) return;
    node.textContent = String(value);
    node.dataset.tone = tone;
}

function updateSessionStatus(rows) {
    const operable = rows.filter((row) => row.connectable !== false);
    const connected = operable.filter((row) => row.status === 'green').length;
    if (!operable.length) {
        setStatusValue('status-sessions', '—', 'muted');
        return;
    }
    const tone = connected === operable.length ? 'ok' : 'warn';
    setStatusValue('status-sessions', `${connected}/${operable.length}`, tone);
}

function updateReviewStatus(count) {
    if (count == null) {
        setStatusValue('status-review', '—', 'muted');
        return;
    }
    setStatusValue('status-review', String(count), count > 0 ? 'warn' : 'ok');
}

function updateApprovedStatus(count) {
    if (count == null) {
        setStatusValue('status-approved', '—', 'muted');
        return;
    }
    setStatusValue('status-approved', String(count), count > 0 ? 'neutral' : 'muted');
}

function updateScheduleStatus(data) {
    const mode = String(data.mode || 'off').toUpperCase();
    const modeTone = mode === 'LIVE' ? 'warn' : mode === 'DRY' ? 'ok' : 'muted';
    setStatusValue('status-mode', mode, modeTone);
    setStatusValue(
        'status-publish',
        data.publish_enabled ? 'ON' : 'OFF',
        data.publish_enabled ? 'ok' : 'warn',
    );
    updateReviewStatus(data.counts?.review);
    updateApprovedStatus(data.counts?.approved);
}

function actionButton(row, action, text, extraClass) {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.action = action;
    button.dataset.platform = row.platform;
    button.textContent = text;
    button.setAttribute('aria-label', `${text} ${row.label || row.platform}`);
    if (extraClass) button.className = extraClass;
    return button;
}

function platformCard(row, typedHandles, firstPost) {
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
        // Official API (Settings > Publishing): no browser profile is used.
        path.textContent = row.via ? `posts through ${row.via}` : 'posts through the official API';
        card.classList.add('platform-card--api');
    } else {
        path.textContent = row.profile_path;
        path.title = row.profile_path;
    }
    status.append(account, verified, path);
    card.appendChild(status);
    if (row.transport === 'api') {
        const actions = document.createElement('div');
        actions.className = 'platform-actions';
        actions.append(actionButton(row, 'refresh', 'Check'));
        card.appendChild(actions);
        if (firstPost) {
            card.appendChild(firstPostBlock(firstPost, row.label || row.platform, async () => {
                await loadConnections();
                refreshRail();
            }));
        }
        return card;
    }

    const group = document.createElement('div');
    group.className = 'form-group';
    const label = document.createElement('label');
    label.htmlFor = `handle-${row.platform}`;
    label.textContent = 'Account handle';
    const input = document.createElement('input');
    input.type = 'text';
    input.id = `handle-${row.platform}`;
    input.dataset.handle = row.platform;
    input.placeholder = row.handle_placeholder || '';
    input.value = typedHandles[row.platform] ?? row.handle ?? '';
    group.append(label, input);
    card.appendChild(group);

    const actions = document.createElement('div');
    actions.className = 'platform-actions';
    actions.append(
        actionButton(row, 'connect', 'Connect'),
        actionButton(row, 'refresh', 'Check'),
        actionButton(row, 'remove', 'Remove', 'danger')
    );
    card.appendChild(actions);
    if (firstPost) {
        card.appendChild(firstPostBlock(firstPost, row.label || row.platform, async () => {
            await loadConnections();
            refreshRail();
        }));
    }
    return card;
}

function renderPlatformCards(rows, firstPosts = {}) {
    const grid = document.getElementById('platform-grid');
    // Keep a half-typed handle across the periodic refresh.
    const typed = {};
    for (const input of grid.querySelectorAll('[data-handle]')) {
        typed[input.dataset.handle] = input.value;
    }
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
    grid.replaceChildren(...ordered.map((row) => platformCard(row, typed, firstPosts[row.platform])));
    for (const block of grid.querySelectorAll('details.first-post')) {
        if (block.dataset.platform in open) block.open = open[block.dataset.platform];
    }
}

function renderPlatformOptions(rows) {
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

async function loadConnections() {
    try {
        const [response, firstPosts] = await Promise.all([
            fetch('/api/connections'),
            loadFirstPosts(),
        ]);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const rows = await response.json();
        updateSessionStatus(rows);
        renderPlatformCards(rows, firstPosts);
        renderPlatformOptions(rows);
    } catch (err) {
        updateSessionStatus([]);
    }
}

async function connectPlatform(platform, button) {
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
        const response = await fetch(`/api/connections/${platform}/connect`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ handle }),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await loadConnections();
    } catch (err) {
        status.textContent = `Connect failed: ${err.message}`;
    } finally {
        button.disabled = false;
    }
}

async function refreshPlatform(platform, button) {
    // Checks the session against the platform itself: one headless browser.
    button.disabled = true;
    const label = button.textContent;
    button.textContent = 'Checking…';
    try {
        const response = await fetch(`/api/connections/${platform}/refresh`, {
            method: 'POST',
        });
        if (!response.ok) {
            const detail = await response.json().catch(() => ({}));
            throw new Error(detail.detail || `HTTP ${response.status}`);
        }
        await loadConnections();
        refreshRail();
    } catch (err) {
        await noticeAction({ title: 'Check failed', message: err.message });
    } finally {
        button.textContent = label;
        button.disabled = false;
    }
}

async function removePlatform(platform, button) {
    const ok = await confirmAction({
        title: `Remove ${platform}?`,
        message: `This wipes its local browser profile and recorded account. The platform can be connected again later.`,
        confirmLabel: 'Remove platform',
        danger: true,
    });
    if (!ok) return;
    button.disabled = true;
    try {
        const response = await fetch(`/api/connections/${platform}?confirm=true`, {
            method: 'DELETE',
        });
        if (!response.ok) {
            const detail = await response.json().catch(() => ({}));
            throw new Error(detail.detail || `HTTP ${response.status}`);
        }
        await loadConnections();
    } catch (err) {
        await noticeAction({ title: 'Remove failed', message: err.message });
        button.disabled = false;
    }
}

async function createIdea() {
    const topicInput = document.getElementById('topic-input');
    const contentInput = document.getElementById('content-input');
    const createBtn = document.getElementById('create-btn');

    const topic = topicInput.value.trim();
    const content = contentInput.value.trim();
    const status = document.getElementById('create-status');
    status.textContent = '';
    if (!topic || !content) {
        status.textContent = 'Please enter topic and content.';
        (topic ? contentInput : topicInput).focus();
        return;
    }

    const platforms = selectedPlatforms('create-platforms');
    if (!platforms.length) {
        status.textContent = 'Choose at least one target platform.';
        document.querySelector('#create-platforms input')?.focus();
        return;
    }

    const payload = { topic, content, platforms };
    const sourceTopic = document.getElementById('source-topic-input').value;
    if (sourceTopic) payload.source_topic_id = Number(sourceTopic);
    const cooldownRaw = document.getElementById('cooldown-input').value.trim();
    const lifetimeRaw = document.getElementById('lifetime-input').value.trim();
    if (cooldownRaw !== '') payload.cooldown_hours = Number(cooldownRaw);
    if (lifetimeRaw !== '') payload.lifetime_days = Number(lifetimeRaw);
    payload.kind = document.getElementById('kind-input').value;
    const maxGapRaw = document.getElementById('max-gap-input').value.trim();
    if (payload.kind === 'recurring' && maxGapRaw !== '') {
        payload.max_gap_days = Number(maxGapRaw);
    }

    createBtn.disabled = true;
    status.textContent = `Creating "${topic}"…`;

    try {
        const response = await fetch('/api/ideas', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        document.getElementById('policy-idea-id').value = result.idea_id;
        createdIdeaToReveal = result.idea_id;
        document.getElementById('ideas-search').value = '';
        document.getElementById('ideas-status').value = '';
        document.getElementById('ideas-platform').value = '';
        document.getElementById('ideas-batch').value = '';
        updateHealth();
        await Promise.all([loadIdeas(), loadContents()]);
        closeIdeaDialog();
    } catch (err) {
        status.textContent = err.message;
    } finally {
        createBtn.disabled = false;
    }
}

async function applyPolicy() {
    const ideaIdInput = document.getElementById('policy-idea-id');
    const cooldownInput = document.getElementById('policy-cooldown');
    const ideaId = ideaIdInput.value.trim();
    const outputPre = document.getElementById('policy-output-pre');
    const button = document.getElementById('policy-btn');
    const status = document.getElementById('policy-status');
    status.textContent = '';
    if (!ideaId) {
        status.textContent = 'Enter the idea id whose policy you want to change.';
        ideaIdInput.focus();
        return;
    }
    const cooldownRaw = cooldownInput.value.trim();
    if (cooldownRaw === '') {
        status.textContent = 'Enter the minimum hours between repeats.';
        cooldownInput.focus();
        return;
    }
    const payload = { cooldown_hours: Number(cooldownRaw) };
    const lifetimeRaw = document.getElementById('policy-lifetime').value.trim();
    if (lifetimeRaw !== '') payload.lifetime_days = Number(lifetimeRaw);

    button.disabled = true;
    outputPre.textContent = `Applying policy to ${ideaId}...`;

    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(ideaId)}/policy`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            }
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        outputPre.textContent = JSON.stringify(result, null, 2);
        loadIdeas();
    } catch (err) {
        outputPre.textContent = `Error: ${err.message}`;
    } finally {
        button.disabled = false;
    }
}

// Sidebar navigation: swap views without a page reload.
const VIEW_NAMES = ['ideas', 'topics', 'contents', 'review', 'inbox', 'brands', 'platforms', 'scheduler', 'timeline', 'stats', 'settings'];

function switchView(viewName) {
    for (const name of VIEW_NAMES) {
        const section = document.getElementById(`view-${name}`);
        const button = document.querySelector(`.nav-item[data-view="${name}"]`);
        if (name === viewName) {
            section.hidden = false;
            button.setAttribute('aria-current', 'page');
        } else {
            section.hidden = true;
            button.removeAttribute('aria-current');
        }
    }
    document.body.classList.remove('nav-open');
    document.getElementById('nav-toggle').setAttribute('aria-expanded', 'false');
    if (viewName === 'platforms') {
        loadConnections();
    } else if (viewName === 'contents') {
        loadContents();
    } else if (viewName === 'review') {
        loadReview();
    } else if (viewName === 'brands') {
        loadBrands();
    } else if (viewName === 'scheduler') {
        loadScheduler();
    } else if (viewName === 'topics') {
        loadTopics();
    } else if (viewName === 'inbox') {
        loadInbox();
    } else if (viewName === 'timeline') {
        loadTimeline();
    } else if (viewName === 'stats') {
        loadStats();
    } else if (viewName === 'settings') {
        loadSettings();
    }
}

function parseWhen(value) {
    const text = String(value);
    const parsed = text.includes('T') ? text : `${text.replace(' ', 'T')}Z`;
    return new Date(parsed);
}

function formatWhen(value) {
    if (!value) return '—';
    const date = parseWhen(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
}

function formatWhenParts(value) {
    if (!value) return null;
    const date = parseWhen(value);
    if (Number.isNaN(date.getTime())) return null;
    return {
        date: date.toLocaleDateString(),
        time: date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    };
}

function formatAge(value) {
    if (!value) return 'never';
    const date = parseWhen(value);
    if (Number.isNaN(date.getTime())) return String(value);
    const seconds = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
    if (seconds < 90) return 'just now';
    const minutes = Math.round(seconds / 60);
    if (minutes < 90) return `${minutes}m ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 36) return `${hours}h ago`;
    return `${Math.round(hours / 24)}d ago`;
}

// Derive a profile URL only where the platform pattern is unambiguous. A bare
// LinkedIn slug may be a person or a company page, and a Facebook handle may be
// a display name rather than a page vanity, so both stay unlinked unless the
// operator stored an explicit URL. An explicit URL must be http(s): a stored
// `javascript:` value would otherwise become a live href.
function brandProfileUrl(platform, handle) {
    const raw = String((handle && handle.username) || '').trim();
    const explicit = String((handle && handle.profile_url) || '').trim();
    if (/^https?:\/\//i.test(explicit)) return explicit;
    if (/^https?:\/\//i.test(raw)) return raw;
    if (platform === 'mastodon') {
        const match = raw.match(/^@?([^@]+)@([^@]+)$/);
        return match ? `https://${match[2]}/@${match[1]}` : null;
    }
    if (platform === 'x') return `https://x.com/${raw.replace(/^@/, '')}`;
    if (platform === 'threads') return `https://www.threads.net/@${raw.replace(/^@/, '')}`;
    if (platform === 'bluesky') return `https://bsky.app/profile/${raw.replace(/^@/, '')}`;
    if (platform === 'farcaster') return `https://farcaster.xyz/${raw.replace(/^@/, '')}`;
    if (platform === 'nostr' && /^npub1[0-9a-z]+$/.test(raw)) return `https://njump.me/${raw}`;
    if (platform === 'lens') return `https://hey.xyz/u/${raw.replace(/^@/, '')}`;
    return null;
}

// Show the handle, not the profile URL, even when an old row stored a URL as
// its username. LinkedIn/Facebook URLs keep the slug in the path; Mastodon
// shows the local username while the link still points at the full profile.
function brandHandleLabel(platform, handle) {
    const raw = String((handle && handle.username) || '').trim();
    if (!raw) return '';
    if (!/^https?:\/\//i.test(raw)) {
        if (platform === 'mastodon') {
            const match = raw.match(/^@?([^@\s]+)@[^@\s]+$/);
            if (match) return `@${match[1]}`;
        }
        return raw;
    }
    let parsed;
    try {
        parsed = new URL(raw);
    } catch {
        return raw;
    }
    const parts = parsed.pathname.split('/').filter(Boolean);
    if (platform === 'mastodon') {
        const account = parts.find((part) => part.startsWith('@'));
        return account ? `@${account.slice(1).split('@')[0]}` : (parts.at(-1) || raw);
    }
    if (platform === 'linkedin') {
        for (const marker of ['in', 'company', 'school', 'showcase']) {
            const index = parts.indexOf(marker);
            if (index >= 0 && parts[index + 1]) return parts[index + 1];
        }
        return parts.at(-1) || raw;
    }
    if (platform === 'facebook_pages') {
        return parts[0] === 'pages' && parts[1] ? parts[1] : (parts.at(-1) || raw);
    }
    if (platform === 'x' || platform === 'threads') {
        const slug = parts.at(-1);
        return slug ? `@${slug.replace(/^@/, '')}` : raw;
    }
    if (platform === 'bluesky') {
        if (parts[0] === 'profile' && parts[1]) return parts[1];
        return parsed.hostname || parts.at(-1) || raw;
    }
    return parts.at(-1) || raw;
}

const EDITABLE_SELECTOR = 'input, textarea, select, [contenteditable="true"]';

function isEditing() {
    const element = document.activeElement;
    return Boolean(element && element.matches(EDITABLE_SELECTOR));
}

const STATUS_LABELS = {
    pending_rewrite: 'needs draft',
    needs_review: 'needs review',
    ready_to_post: 'ready',
    publishing: 'publishing',
    published: 'published',
    failed: 'failed',
    needs_auth: 'needs sign-in',
    composed: 'composed',
    draft: 'draft',
    approved: 'approved',
    paused: 'paused',
    retired: 'retired',
    eligible: 'eligible',
    used: 'used',
    archived: 'archived',
    idea_paused: 'idea paused',
    platform_paused: 'platform paused',
};

// Content states (plan D1), as core/content_state.py names them.
const APPROVED_STATES = new Set(['approved', 'eligible', 'published', 'used', 'needs_review', 'failed']);
// Publish now: approved and not yet posted, or a definite failure to retry.
// needs_review may already be live, so it offers Record the real link instead.
const PUBLISHABLE_STATES = new Set(['approved', 'eligible', 'failed']);

function statusChip(status, label = STATUS_LABELS[status] || status) {
    const chip = document.createElement('span');
    chip.className = `chip ${status || 'unknown'}`;
    chip.textContent = label || status || 'unknown';
    return chip;
}

const PLATFORM_LABELS = {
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
const PLATFORM_ORDER = [
    'mastodon',
    'linkedin',
    'x',
    'threads',
    'bluesky',
    'facebook_pages',
    'farcaster',
    'nostr',
    'lens',
];

function buildPlatformPicker(containerId) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.replaceChildren(...PLATFORM_ORDER.map((platform) => {
        const choice = document.createElement('label');
        choice.className = 'platform-choice';
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.name = containerId;
        input.value = platform;
        const name = PLATFORM_LABELS[platform] || platform;
        choice.append(input, platformIcon(platform), document.createTextNode(name));
        return choice;
    }));
    container.addEventListener('change', () => updatePlatformCount(containerId));
    updatePlatformCount(containerId);
}

function selectedPlatforms(containerId) {
    return [...document.querySelectorAll(`#${containerId} input:checked`)]
        .map((input) => input.value);
}

function updatePlatformCount(containerId) {
    const count = document.querySelector(`[data-picker-count="${containerId}"]`);
    if (!count) return;
    const selected = selectedPlatforms(containerId).length;
    count.textContent = selected ? `${selected} selected` : (count.dataset.emptyLabel || '0 selected');
}

function setPlatformPicker(containerId, checked) {
    for (const input of document.querySelectorAll(`#${containerId} input[type="checkbox"]`)) {
        input.checked = checked;
    }
    updatePlatformCount(containerId);
}

// Coverage marks are pure target toggles: no draft generation, no approval.
// When the server sends per-platform states, use them instead of scanning drafts.
function platformMark(idea, platform, targeted, platformState) {
    const drafts = Array.isArray(idea.contents) ? idea.contents : [];
    const draft = platformState
        ? (platformState.state ? { state: platformState.state } : null)
        : drafts.find((item) => item.platform === platform);
    const name = PLATFORM_LABELS[platform] || platform;
    const state = !draft ? 'no draft yet' : (STATUS_LABELS[draft.state] || draft.state);
    const wrap = document.createElement('button');
    wrap.type = 'button';
    wrap.className = 'platform-mark';
    wrap.classList.add(targeted ? 'targeted' : 'untargeted');
    if (draft) wrap.classList.add('has-draft');
    else if (targeted) wrap.classList.add('needs-draft');
    if (draft && APPROVED_STATES.has(draft.state)) {
        wrap.classList.add('draft-ready');
    }
    wrap.disabled = Boolean(idea.publishing);
    wrap.setAttribute('aria-pressed', String(targeted));
    wrap.setAttribute('aria-label', `${name}: ${targeted ? 'targeted' : 'not targeted'}, ${state}`);
    wrap.title = `${name}: ${targeted ? 'targeted' : 'not targeted'}, ${state}. `
        + (targeted ? 'Press to remove the target.' : 'Press to target this platform.');
    wrap.addEventListener('click', () => setPlatformTarget(idea, platform, wrap, targeted));
    wrap.appendChild(platformIcon(platform));
    return wrap;
}

function platformPills(idea) {
    const wrap = document.createElement('div');
    wrap.className = 'platform-list';
    const states = Array.isArray(idea.platform_states) ? idea.platform_states : null;
    if (states) {
        for (const state of states) {
            wrap.appendChild(platformMark(idea, state.platform, state.targeted, state));
        }
        return wrap;
    }
    const platforms = Array.isArray(idea.platforms) ? idea.platforms : [];
    for (const platform of PLATFORM_ORDER) {
        wrap.appendChild(platformMark(idea, platform, platforms.includes(platform)));
    }
    return wrap;
}

async function setPlatformTarget(idea, platform, button, targeted) {
    const name = PLATFORM_LABELS[platform] || platform;
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/platforms/${encodeURIComponent(platform)}`,
            {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ targeted: !targeted }),
            },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        approvalNotes.set(idea.id, targeted
            ? `${name} removed. Its stored drafts stay, but any approval was cleared.`
            : `${name} targeted. Generate drafts to fill the gap.`);
        await refreshIdeaSurface();
    } catch (err) {
        button.disabled = false;
        await noticeAction({
            title: 'Target change failed',
            message: `Could not change the ${name} target: ${err.message}`,
        });
    }
}

function metaEntry(list, label, value) {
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

// The action follows the row's own facts (an idea-level pause is resumed on
// the idea, not here); the chip shows the one state (plan D1).
function draftStateAction(draft) {
    if (draft.paused_at) return 'resume';
    if (!draft.approved_at) return 'approve';
    return 'pause';
}

function draftStateLabel(action) {
    return action === 'approve' ? 'Approve' : action === 'pause' ? 'Pause' : 'Resume';
}

function scheduledRow(contentId) {
    return schedulerRows.find((row) => row.content_id === contentId);
}

async function refreshIdeaSurface() {
    await Promise.all([loadScheduler(), loadIdeas()]);
}

const approvalNotes = new Map();

function contentCard(idea, draft) {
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
        const link = document.createElement('a');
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
    const editButton = document.createElement('button');
    editButton.type = 'button';
    editButton.textContent = 'Edit';
    editButton.setAttribute('aria-label', `Edit ${draft.platform} draft for ${idea.id}`);
    editButton.title = 'Append a new spec and revoke this draft’s approval.';
    editButton.addEventListener('click', () => openDraftDialog(draft, refreshIdeaSurface));
    actions.appendChild(editButton);
    const button = document.createElement('button');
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
    ));
    actions.appendChild(button);
    card.appendChild(actions);
    return card;
}

function buildIdeaContentCards(idea) {
    const section = document.createElement('div');
    const heading = document.createElement('div');
    heading.className = 'section-heading';
    const title = document.createElement('h4');
    const contents = Array.isArray(idea.contents) ? idea.contents : [];
    title.textContent = `Drafts (${contents.length})`;
    heading.appendChild(title);

    const coverage = idea.coverage || {};
    const pendingApproval = Number(coverage.drafted || 0) > Number(coverage.approved || 0);
    if (contents.length && pendingApproval) {
        const approve = document.createElement('button');
        approve.type = 'button';
        approve.textContent = 'Approve latest drafts';
        approve.setAttribute(
            'aria-label',
            `Approve the latest draft on every platform for idea ${idea.id}`,
        );
        approve.addEventListener('click', () => approveLatestDrafts(idea, approve));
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
        empty.textContent = 'No drafts yet. Use Generate drafts in this idea\'s row to create one per targeted platform.';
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

async function approveLatestDrafts(idea, button) {
    const skippedNames = (Array.isArray(idea.contents) ? idea.contents : [])
        .filter((draft) => draft.provider === 'operator')
        .map((draft) => draft.platform);
    const skippedNote = skippedNames.length
        ? ` Operator-edited drafts will be skipped: ${skippedNames.join(', ')}.`
        : '';
    const confirmed = await confirmAction({
        title: 'Approve latest drafts',
        message: `This approves the latest draft on every platform for idea ${idea.id}.${skippedNote}`,
        confirmLabel: 'Approve drafts',
    });
    if (!confirmed) return;
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/approve-drafts`,
            { method: 'POST' },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        const skipped = Array.isArray(result.skipped) ? result.skipped : [];
        const approved = Array.isArray(result.approved) ? result.approved : [];
        const skippedNames = skipped.map((row) => row.platform).join(', ');
        approvalNotes.set(
            idea.id,
            `${approved.length} draft(s) approved${skipped.length ? `; skipped operator-edited ${skippedNames}` : ''}.`,
        );
        await refreshIdeaSurface();
    } catch (err) {
        await noticeAction({ title: 'Bulk approval failed', message: err.message });
        button.disabled = false;
    }
}

async function toggleIdeaPause(idea, button) {
    const action = idea.paused_at ? 'resume' : 'pause';
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/${action}`,
            { method: 'POST' },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await refreshIdeaSurface();
    } catch (err) {
        await noticeAction({ title: `${action} failed`, message: err.message });
        button.disabled = false;
    }
}

// Plan D2: a recurring idea must reach every platform it targets at least
// once per its longest gap; a one-shot idea promises nothing.
function ideaKindText(idea) {
    if (idea.kind !== 'recurring') return 'one-shot';
    const gap = idea.max_gap_days_effective;
    const own = idea.max_gap_days == null ? '' : ' (its own gap)';
    return `recurring: at least every ${gap} d on each platform${own}`;
}

async function setIdeaKind(idea, kind, button) {
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/kind`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ kind }),
            },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await refreshIdeaSurface();
    } catch (err) {
        await noticeAction({ title: 'Kind change failed', message: err.message });
        button.disabled = false;
    }
}

async function generateDrafts(idea, button) {
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/preview`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({}),
            },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        const results = result.results && typeof result.results === 'object' ? result.results : {};
        const failed = Object.values(results).filter((entry) => entry.status === 'failed').length;
        approvalNotes.set(
            idea.id,
            `${Object.keys(results).length - failed} draft(s) ready, ${failed} failed. Nothing posted.`,
        );
        closeIdeaDetails();
        expandedIdeas.add(idea.id);
        await refreshIdeaSurface();
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: 'Draft generation failed', message: err.message });
    }
}

// Nothing deletes an idea (plan D9): archiving hides it and keeps it whole.
async function archiveIdea(idea, button) {
    const action = idea.archived_at ? 'unarchive' : 'archive';
    if (action === 'archive') {
        const confirmed = await confirmAction({
            title: 'Archive idea',
            message: `Archive ${idea.topic || idea.id}? It leaves the Ideas list and the queue; `
                + 'its drafts and posting history are kept, and Archived in the filter brings it back.',
            confirmLabel: 'Archive idea',
        });
        if (!confirmed) return;
    }
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/ideas/${encodeURIComponent(idea.id)}/${action}`,
            { method: 'POST' },
        );
        if (response.ok) {
            expandedIdeas.delete(idea.id);
            approvalNotes.delete(idea.id);
            await refreshIdeaSurface();
            return;
        }
        const result = await response.json().catch(() => ({}));
        throw new Error(result.detail || `HTTP ${response.status}`);
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: `${action} failed`, message: err.message });
    }
}

function buildIdeaDetailRow(idea, expanded) {
    const detail = document.createElement('tr');
    detail.className = 'detail-row';
    detail.id = `idea-detail-${idea.id}`;
    detail.hidden = !expanded;
    const cell = document.createElement('td');
    cell.colSpan = 7;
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
    metaEntry(meta, 'Type', idea.type || 'idea');
    metaEntry(meta, 'Topic', idea.topic || '(untitled)');
    if (idea.batch_id) metaEntry(meta, 'Batch', idea.batch_id);
    const cadenceHours = idea.cooldown_hours == null ? 168 : Number(idea.cooldown_hours);
    const cadenceWindow =
        idea.lifetime_days == null ? 'evergreen' : `${idea.lifetime_days} d`;
    metaEntry(meta, 'Cadence', `every ${cadenceHours} h, ${cadenceWindow}`);
    metaEntry(meta, 'Kind', ideaKindText(idea));
    if (idea.link_url) {
        if (/^https?:\/\//i.test(idea.link_url)) {
            const link = document.createElement('a');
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
        const convert = document.createElement('button');
        convert.type = 'button';
        convert.textContent = 'Use brand tokens';
        convert.setAttribute('aria-label', `Use brand tokens in ${idea.topic || idea.id}`);
        convert.addEventListener('click', async () => {
            convert.disabled = true;
            try {
                await useBrandTokens(idea.id);
                closeIdeaDetails();
                expandedIdeas.add(idea.id);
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

    const right = document.createElement('div');
    const controlsTitle = document.createElement('h4');
    controlsTitle.textContent = 'Idea controls';
    const controlsNote = document.createElement('p');
    controlsNote.className = 'muted';
    controlsNote.textContent = idea.paused_at
        ? 'This idea is paused. Every approved draft stays approved but cannot post.'
        : 'Pausing stops every approved draft on this idea at once.';
    const pauseButton = document.createElement('button');
    pauseButton.type = 'button';
    pauseButton.textContent = idea.paused_at ? 'Resume idea' : 'Pause idea';
    pauseButton.setAttribute(
        'aria-label',
        `${idea.paused_at ? 'Resume' : 'Pause'} idea ${idea.id} on every platform`,
    );
    pauseButton.addEventListener('click', () => toggleIdeaPause(idea, pauseButton));

    const targeted = Array.isArray(idea.platforms) ? idea.platforms : [];
    const generateButton = document.createElement('button');
    generateButton.type = 'button';
    generateButton.textContent = 'Generate drafts';
    generateButton.disabled = Boolean(idea.publishing) || !targeted.length;
    generateButton.setAttribute('aria-label', `Generate drafts for idea ${idea.topic || idea.id}`);
    generateButton.addEventListener('click', () => generateDrafts(idea, generateButton));

    const archiveButton = document.createElement('button');
    archiveButton.type = 'button';
    archiveButton.textContent = idea.archived_at ? 'Unarchive idea' : 'Archive idea';
    archiveButton.setAttribute(
        'aria-label',
        `${archiveButton.textContent} ${idea.topic || idea.id}`,
    );
    archiveButton.addEventListener('click', () => archiveIdea(idea, archiveButton));

    const kindButton = document.createElement('button');
    kindButton.type = 'button';
    const toRecurring = idea.kind !== 'recurring';
    kindButton.textContent = toRecurring ? 'Make recurring' : 'Make one-shot';
    kindButton.setAttribute(
        'aria-label',
        `${kindButton.textContent} idea ${idea.topic || idea.id}`,
    );
    kindButton.addEventListener('click', () => setIdeaKind(
        idea, toRecurring ? 'recurring' : 'one_shot', kindButton,
    ));

    const editButton = document.createElement('button');
    editButton.type = 'button';
    editButton.textContent = 'Edit idea';
    editButton.setAttribute('aria-label', `Edit idea ${idea.topic || idea.id}`);
    editButton.addEventListener('click', () => openIdeaEditor(idea, async (ideaId) => {
        closeIdeaDetails();
        expandedIdeas.add(ideaId);
        await refreshIdeaSurface();
    }));

    const detailActions = document.createElement('div');
    detailActions.className = 'row-actions';
    detailActions.append(editButton, pauseButton, kindButton, generateButton, archiveButton);
    right.append(controlsTitle, controlsNote, detailActions);

    grid.append(left, right);
    cell.append(grid, buildIdeaContentCards(idea));
    detail.appendChild(cell);
    return detail;
}

function ideaQuery() {
    const params = new URLSearchParams();
    params.set('limit', '500');
    const q = document.getElementById('ideas-search').value.trim();
    const status = document.getElementById('ideas-status').value;
    const platform = document.getElementById('ideas-platform').value;
    const batch = document.getElementById('ideas-batch').value.trim();
    if (q) params.set('q', q);
    // "Archived" is not an idea status: it lists the archived ideas instead.
    if (status === 'archived') params.set('archived', 'true');
    else if (status) params.set('status', status);
    if (platform) params.set('platform', platform);
    if (batch) params.set('batch_id', batch);
    return params;
}

const expandedIdeas = new Set();
let createdIdeaToReveal = null;
let schedulerRows = [];
let schedulerShowPaused = false;

let ideasPoll = null;

function scheduleIdeasPoll(ideas) {
    clearTimeout(ideasPoll);
    if (document.hidden || isEditing()) return;
    if (ideas.some((idea) => idea.status === 'publishing')) {
        ideasPoll = setTimeout(loadIdeas, 2000);
    }
}

async function updateIdeasSummary() {
    const targets = [
        document.getElementById('ideas-summary'),
        document.getElementById('contents-summary'),
    ].filter(Boolean);
    if (!targets.length) return;
    try {
        const response = await fetch('/api/ideas/summary');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const counts = await response.json();
        const text = `${counts.needs_review} need review · ${counts.drafts} drafts · ${counts.approved} approved`;
        for (const target of targets) target.textContent = text;
    } catch (err) {
        for (const target of targets) target.textContent = 'Counts unavailable';
    }
}

function closeIdeaDetails() {
    expandedIdeas.clear();
    for (const detail of document.querySelectorAll('.detail-row')) detail.hidden = true;
    for (const button of document.querySelectorAll('[data-idea-toggle][data-idea-role="disclosure"]')) {
        button.setAttribute('aria-expanded', 'false');
        button.textContent = '▸';
    }
}

function toggleIdeaDetail(idea, button) {
    const detail = document.getElementById(`idea-detail-${idea.id}`);
    if (!detail) return;
    const open = detail.hidden;
    closeIdeaDetails();
    if (!open) return;
    expandedIdeas.add(idea.id);
    detail.hidden = false;
    for (const control of document.querySelectorAll(`[data-idea-toggle="${idea.id}"][data-idea-role="disclosure"]`)) {
        control.setAttribute('aria-expanded', 'true');
        control.textContent = '▾';
    }
    button.focus();
}

function resetIdeaFilters() {
    document.getElementById('ideas-search').value = '';
    document.getElementById('ideas-status').value = '';
    document.getElementById('ideas-platform').value = '';
    document.getElementById('ideas-batch').value = '';
    loadIdeas();
}

function ideaDisclosureCell(idea) {
    const cell = document.createElement('td');
    cell.className = 'disclosure-cell';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'disclosure-button';
    button.dataset.ideaToggle = idea.id;
    button.dataset.ideaRole = 'disclosure';
    button.setAttribute('aria-expanded', String(expandedIdeas.has(idea.id)));
    button.setAttribute('aria-controls', `idea-detail-${idea.id}`);
    button.setAttribute('aria-label', `Toggle details for ${idea.topic || idea.id}`);
    button.textContent = expandedIdeas.has(idea.id) ? '▾' : '▸';
    button.addEventListener('click', () => toggleIdeaDetail(idea, button));
    cell.appendChild(button);
    return cell;
}

function ideaCoverageCell(idea) {
    const cell = document.createElement('td');
    cell.className = 'coverage-cell';
    cell.appendChild(platformPills(idea));
    return cell;
}

function ideaDraftsCell(idea) {
    const cell = document.createElement('td');
    cell.className = 'num-cell';
    const coverage = idea.coverage || {};
    const approved = Number(coverage.approved || 0);
    const targets = Number(coverage.targets || 0);
    const drafted = Number(coverage.drafted || 0);
    const warnings = Number(coverage.warnings || 0);
    const value = document.createElement('span');
    value.textContent = `${drafted}/${targets}`;
    if (!drafted) value.className = 'muted';
    cell.appendChild(value);
    if (warnings) {
        const badge = document.createElement('span');
        badge.className = 'draft-warning';
        badge.textContent = `⚠ ${warnings}`;
        badge.title = `${warnings} warning(s) on the latest targeted drafts.`;
        badge.setAttribute('aria-label', `${warnings} warnings on the latest targeted drafts`);
        cell.append(' ', badge);
    }
    cell.title = `${drafted} of ${targets} targeted platform(s) have a draft; `
        + `${approved} approved; ${warnings} warning(s).`;
    return cell;
}

function ideaActionsCell(idea) {
    const cell = document.createElement('td');
    const actions = document.createElement('div');
    actions.className = 'row-actions idea-row-actions';
    const coverage = idea.coverage || {};
    const targets = Number(coverage.targets || 0);
    const drafted = Number(coverage.drafted || 0);
    const approved = Number(coverage.approved || 0);
    const topic = idea.topic || idea.id;

    if (drafted > approved) {
        const approve = document.createElement('button');
        approve.type = 'button';
        approve.className = 'primary';
        approve.dataset.ideaRole = 'approve-drafts';
        approve.textContent = 'Approve latest drafts';
        approve.disabled = Boolean(idea.publishing);
        approve.setAttribute('aria-label', `Approve latest drafts for idea ${topic}`);
        approve.addEventListener('click', () => approveLatestDrafts(idea, approve));
        actions.appendChild(approve);
    } else if (drafted) {
        const done = document.createElement('span');
        done.className = 'muted';
        done.textContent = 'Approved';
        done.title = `All ${drafted} targeted draft(s) are approved.`;
        actions.appendChild(done);
    } else {
        const generate = document.createElement('button');
        generate.type = 'button';
        generate.className = 'primary';
        generate.dataset.ideaRole = 'generate';
        generate.textContent = 'Generate drafts';
        generate.disabled = Boolean(idea.publishing) || !targets;
        generate.setAttribute('aria-label', `Generate drafts for idea ${topic}`);
        generate.addEventListener('click', () => generateDrafts(idea, generate));
        actions.appendChild(generate);
    }
    cell.appendChild(actions);
    return cell;
}

function ideaFocusKey() {
    const tbody = document.getElementById('ideas-tbody');
    const active = document.activeElement;
    if (!tbody || !active || !tbody.contains(active)) return null;
    return active.getAttribute('aria-label');
}

function restoreIdeaFocus(key) {
    if (!key) return;
    const tbody = document.getElementById('ideas-tbody');
    const match = Array.from(tbody.querySelectorAll('[aria-label]'))
        .find((node) => node.getAttribute('aria-label') === key);
    if (match) {
        match.focus();
        return;
    }
    const expanded = expandedIdeas.values().next().value;
    if (expanded) {
        tbody.querySelector(`[data-idea-toggle="${CSS.escape(expanded)}"]`)?.focus();
    }
}

// Several actions refresh the list at once; only the newest answer renders,
// so an older response can never paint over a newer one.
let ideasTicket = 0;

async function loadIdeas() {
    const ticket = ++ideasTicket;
    const tbody = document.getElementById('ideas-tbody');
    const focusKey = ideaFocusKey();
    const fragment = document.createDocumentFragment();
    updateIdeasSummary();
    try {
        const params = ideaQuery();
        const suffix = params.toString() ? `?${params}` : '';
        const response = await fetch(`/api/ideas${suffix}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const ideas = await response.json();
        if (ticket !== ideasTicket) return;
        // Ideas that share a topic (imported twins) get a line of their text.
        const topicCount = new Map();
        for (const idea of ideas) topicCount.set(idea.topic, (topicCount.get(idea.topic) || 0) + 1);
        if (!ideas.length) {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            cell.colSpan = 7;
            cell.className = 'empty-state';
            const filtered = ['q', 'status', 'platform', 'batch_id'].some((key) => params.has(key));
            if (filtered) {
                const message = document.createElement('p');
                message.textContent = params.get('status') === 'needs_review'
                    ? 'Nothing needs review. The queue is clear.'
                    : 'No ideas match these filters.';
                const reset = document.createElement('button');
                reset.type = 'button';
                reset.textContent = 'Show all ideas';
                reset.addEventListener('click', resetIdeaFilters);
                cell.append(message, reset);
            } else {
                const message = document.createElement('p');
                message.textContent = 'No ideas yet.';
                const add = document.createElement('button');
                add.type = 'button';
                add.textContent = 'Add the first idea';
                add.addEventListener('click', () => openIdeaDialog());
                cell.append(message, add);
            }
            row.appendChild(cell);
            fragment.appendChild(row);
            tbody.replaceChildren(fragment);
            restoreIdeaFocus(focusKey);
            return;
        }
        for (const idea of ideas) {
            const row = document.createElement('tr');
            row.className = 'idea-row';
            const ideaCell = document.createElement('td');
            const topic = document.createElement('div');
            topic.className = 'idea-topic';
            topic.textContent = idea.topic || '(untitled)';
            topic.title = idea.topic || '(untitled)';
            const shortId = document.createElement('span');
            shortId.className = 'muted-id';
            shortId.textContent = idea.id;
            shortId.title = idea.id;
            ideaCell.append(topic, shortId);
            if (topicCount.get(idea.topic) > 1) {
                const excerpt = document.createElement('div');
                excerpt.className = 'idea-excerpt';
                const text = (idea.base_content || '').replace(/\s+/g, ' ').trim();
                excerpt.textContent = text.length > 70 ? `${text.slice(0, 70)}…` : text;
                excerpt.title = `${topicCount.get(idea.topic)} ideas share this topic; this one starts: ${text.slice(0, 200)}`;
                ideaCell.append(excerpt);
            }

            const statusCell = document.createElement('td');
            statusCell.appendChild(statusChip(idea.status));

            const updatedCell = document.createElement('td');
            updatedCell.className = 'updated-cell';
            const updatedValue = idea.latest_draft_at || idea.created_at;
            const updatedParts = formatWhenParts(updatedValue);
            if (!updatedParts) {
                updatedCell.textContent = '—';
            } else {
                const dateLine = document.createElement('span');
                dateLine.className = 'updated-date';
                dateLine.textContent = updatedParts.date;
                const timeLine = document.createElement('span');
                timeLine.className = 'updated-time';
                timeLine.textContent = updatedParts.time;
                updatedCell.title = formatWhen(updatedValue);
                updatedCell.append(dateLine, timeLine);
            }
            row.append(
                ideaDisclosureCell(idea),
                ideaCell,
                ideaCoverageCell(idea),
                ideaDraftsCell(idea),
                statusCell,
                updatedCell,
                ideaActionsCell(idea),
            );
            fragment.appendChild(row);
            fragment.appendChild(buildIdeaDetailRow(idea, expandedIdeas.has(idea.id)));
        }
        tbody.replaceChildren(fragment);
        restoreIdeaFocus(focusKey);
        scheduleIdeasPoll(ideas);
    } catch (err) {
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = 7;
        cell.textContent = `Error: ${err.message}`;
        row.appendChild(cell);
        fragment.appendChild(row);
        tbody.replaceChildren(fragment);
    }
}

function contentsQuery() {
    const params = new URLSearchParams();
    params.set('limit', '500');
    if (document.getElementById('contents-latest-only').checked) {
        params.set('latest_only', 'true');
    }
    const q = document.getElementById('contents-search').value.trim();
    const platform = document.getElementById('contents-platform').value;
    const status = document.getElementById('contents-status').value;
    if (q) params.set('q', q);
    if (platform) params.set('platform', platform);
    if (status) params.set('status', status);
    return params;
}

async function setContentState(contentId, action, button, refresh = loadContents) {
    button.disabled = true;
    try {
        const response = await fetch(
            `/api/contents/${encodeURIComponent(contentId)}/${action}`,
            { method: 'POST' },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await refresh();
    } catch (err) {
        await noticeAction({ title: `${action} failed`, message: err.message });
        button.disabled = false;
    }
}

let openContentId = null;

function resetContentFilters() {
    document.getElementById('contents-search').value = '';
    document.getElementById('contents-platform').value = '';
    document.getElementById('contents-status').value = '';
    document.getElementById('contents-latest-only').checked = false;
    loadContents();
}

function closeContentDetails() {
    openContentId = null;
    for (const detail of document.querySelectorAll('.content-detail-row')) detail.hidden = true;
    for (const button of document.querySelectorAll('[data-content-toggle]')) {
        button.setAttribute('aria-expanded', 'false');
    }
}

function toggleContentDetail(draft, button) {
    const detail = document.getElementById(`content-detail-${draft.id}`);
    if (!detail) return;
    const wasOpen = openContentId === draft.id;
    closeContentDetails();
    if (wasOpen) {
        button.focus();
        return;
    }
    openContentId = draft.id;
    detail.hidden = false;
    for (const control of document.querySelectorAll(`[data-content-toggle="${draft.id}"]`)) {
        control.setAttribute('aria-expanded', 'true');
    }
    button.focus();
}

function contentStateAction(draft) {
    return draftStateAction(draft);
}

let draftDialogContext = null;
let draftDialogReturnFocus = null;

function openDraftDialog(draft, onSaved) {
    const dialog = document.getElementById('draft-dialog');
    if (!dialog) return;
    const platform = PLATFORM_LABELS[draft.platform] || draft.platform;
    document.getElementById('draft-dialog-title').textContent = `Edit ${platform} draft`;
    document.getElementById('draft-dialog-message').textContent =
        `Idea ${draft.idea_id} · ${draft.spec_id}. Saving appends a new spec and revokes its approval.`;
    document.getElementById('draft-dialog-body').value = draft.body || '';
    document.getElementById('draft-dialog-status').textContent = '';
    document.getElementById('draft-dialog-save').disabled = false;
    draftDialogContext = { draft, onSaved };
    draftDialogReturnFocus = document.activeElement;
    if (!dialog.open) dialog.showModal();
    document.getElementById('draft-dialog-body').focus();
}

function closeDraftDialog() {
    document.getElementById('draft-dialog')?.close();
    draftDialogContext = null;
    if (draftDialogReturnFocus && typeof draftDialogReturnFocus.focus === 'function') {
        draftDialogReturnFocus.focus();
    }
    draftDialogReturnFocus = null;
}

async function saveDraftDialog() {
    if (!draftDialogContext) return;
    const { draft, onSaved } = draftDialogContext;
    const bodyInput = document.getElementById('draft-dialog-body');
    const status = document.getElementById('draft-dialog-status');
    const save = document.getElementById('draft-dialog-save');
    const body = bodyInput.value.trim();
    status.textContent = '';
    if (!body) {
        status.textContent = 'Draft body must not be empty.';
        bodyInput.focus();
        return;
    }
    save.disabled = true;
    try {
        const response = await fetch(
            `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}`,
            {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                // Continue this variant's line, not whichever is newest.
                body: JSON.stringify({ body, replaces: draft.id || null }),
            },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        closeDraftDialog();
        if (onSaved) await onSaved();
    } catch (err) {
        save.disabled = false;
        status.textContent = err.message;
    }
}

function contentActionRow(draft, versionsHost) {
    const actions = document.createElement('div');
    actions.className = 'row-actions';
    if (!draft.is_latest) {
        const stale = document.createElement('span');
        stale.className = 'muted';
        stale.textContent = 'superseded by a newer spec';
        actions.appendChild(stale);
        return actions;
    }
    const editBtn = document.createElement('button');
    editBtn.type = 'button';
    editBtn.textContent = 'Edit';
    editBtn.setAttribute('aria-label', `Edit draft for ${draft.idea_id} on ${draft.platform}`);
    editBtn.addEventListener('click', () => openDraftDialog(draft, loadContents));
    actions.appendChild(editBtn);
    if (draft.transport === 'api') {
        // Official API: nothing to type into; Publish now is the real check.
        const viaApi = document.createElement('span');
        viaApi.className = 'muted';
        viaApi.textContent = 'posts through the API';
        actions.appendChild(viaApi);
    } else {
        const checkBtn = document.createElement('button');
        checkBtn.type = 'button';
        checkBtn.textContent = 'Composer check';
        checkBtn.setAttribute(
            'aria-label',
            `Type the ${draft.platform} draft for ${draft.idea_id} into its composer without submitting`,
        );
        checkBtn.addEventListener('click', () => runComposerCheck(draft.idea_id, draft.platform, checkBtn));
        actions.appendChild(checkBtn);
    }
    const rerenderBtn = document.createElement('button');
    rerenderBtn.type = 'button';
    rerenderBtn.textContent = 'Re-render';
    rerenderBtn.setAttribute(
        'aria-label',
        `Re-resolve brand handles and rerender the ${draft.platform} draft for ${draft.idea_id}`,
    );
    rerenderBtn.addEventListener('click', () => rerenderDraft(draft, rerenderBtn));
    actions.appendChild(rerenderBtn);
    const versionsBtn = document.createElement('button');
    versionsBtn.type = 'button';
    versionsBtn.textContent = 'Versions';
    versionsBtn.setAttribute(
        'aria-label',
        `List stored versions for the ${draft.platform} draft of ${draft.idea_id}`,
    );
    versionsBtn.addEventListener('click', () => toggleVariants(draft, versionsHost, versionsBtn));
    actions.appendChild(versionsBtn);
    const stateAction = contentStateAction(draft);
    const stateButton = document.createElement('button');
    stateButton.type = 'button';
    stateButton.textContent = stateAction === 'approve'
        ? 'Approve'
        : stateAction === 'pause'
            ? 'Pause'
            : 'Resume';
    stateButton.setAttribute(
        'aria-label',
        `${stateButton.textContent} ${draft.spec_id} for ${draft.idea_id} on ${draft.platform}`,
    );
    stateButton.addEventListener('click', () => setContentState(draft.id, stateAction, stateButton));
    actions.appendChild(stateButton);
    if (['published', 'used'].includes(draft.state)) {
        // Posted once already: a repeat is a fresh rewrite, so the page offers
        // no second click. The deliberate override lives in the CLI.
        const done = document.createElement('span');
        done.className = 'muted';
        done.textContent = 'Published; a repeat needs a fresh rewrite';
        done.title = `To post this same text again: autonomedia-ideas publish --repost ${draft.id}`;
        actions.appendChild(done);
    } else if (PUBLISHABLE_STATES.has(draft.state)) {
        const publishBtn = document.createElement('button');
        publishBtn.type = 'button';
        publishBtn.className = 'primary';
        publishBtn.textContent = 'Publish now';
        publishBtn.setAttribute(
            'aria-label',
            `Publish the ${draft.platform} draft for ${draft.idea_id} now`,
        );
        const note = document.createElement('span');
        note.className = 'publish-note';
        note.setAttribute('role', 'status');
        publishBtn.addEventListener('click', () => publishNow(draft, publishBtn, note));
        actions.append(publishBtn, note);
    }
    return actions;
}

// Manual publish (the first post on a platform, or any explicit post). The
// server clicks Publish in the background; the row follows the attempt.
const PUBLISH_POLL_MS = 3000;
const PUBLISH_WAIT_MS = 5 * 60 * 1000;

async function publishNow(draft, button, note) {
    const ok = await confirmAction({
        title: `Publish to ${draft.platform} now?`,
        message: 'This posts the approved draft publicly from your account. '
            + 'A browser opens the platform, types it, clicks Publish and looks for the post.',
        confirmLabel: 'Publish now',
        danger: true,
    });
    if (!ok) return;
    button.disabled = true;
    note.textContent = 'Publishing…';
    note.dataset.tone = 'muted';
    try {
        const response = await fetch(`/api/contents/${draft.id}/publish`, { method: 'POST' });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await followPublish(draft, note);
    } catch (err) {
        note.textContent = '';
        await noticeAction({ title: 'Publish refused', message: err.message });
    } finally {
        button.disabled = false;
        refreshRail();
    }
}

async function followPublish(draft, note) {
    const started = Date.now();
    let seenAttempt = null;
    while (Date.now() - started < PUBLISH_WAIT_MS) {
        await new Promise((resolve) => setTimeout(resolve, PUBLISH_POLL_MS));
        const response = await fetch(`/api/contents/${draft.id}/publish`);
        if (!response.ok) continue;
        const { attempt } = await response.json();
        if (!attempt) continue;
        if (seenAttempt === null) seenAttempt = attempt.id;
        if (attempt.status === 'attempting') {
            note.textContent = 'Publishing… (browser at work)';
            continue;
        }
        if (attempt.status === 'published') {
            note.replaceChildren('Published: ');
            const link = document.createElement('a');
            link.href = attempt.published_url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            link.textContent = 'open post';
            note.append(link);
            note.dataset.tone = 'ok';
        } else {
            note.textContent = `${attempt.status}: ${attempt.error_log || 'see the event log'}`;
            note.dataset.tone = 'error';
        }
        loadConnections();
        return;
    }
    note.textContent = 'Still running; check Last activity in the panel.';
}

// The last publish attempt of a draft. When its post may exist (needs review)
// or its recorded link is wrong, the operator can paste the real address.
const LINKABLE_ATTEMPTS = new Set(['published', 'needs_review']);

async function renderLastAttempt(draft, host) {
    let attempt = null;
    try {
        const response = await fetch(`/api/contents/${draft.id}/publish`);
        if (response.ok) ({ attempt } = await response.json());
    } catch (_err) {
        return;
    }
    host.replaceChildren();
    if (!attempt) return;
    const line = document.createElement('p');
    line.className = 'attempt-note';
    line.classList.add(attempt.status === 'published' ? 'published' : 'failed');
    line.append(`Last publish attempt: ${attempt.status.replace('_', ' ')}`);
    if (attempt.published_url) {
        const link = document.createElement('a');
        link.href = attempt.published_url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = 'open post';
        line.append(' · ', link);
    } else if (attempt.error_log) {
        line.append(` · ${attempt.error_log}`);
    }
    host.appendChild(line);
    if (!LINKABLE_ATTEMPTS.has(attempt.status)) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = attempt.published_url ? 'Correct the link' : 'Record the real link';
    button.setAttribute(
        'aria-label',
        `${button.textContent} of the ${draft.platform} post for ${draft.idea_id}`,
    );
    button.addEventListener('click', () => recordRealLink(draft, attempt, host));
    host.appendChild(button);
}

async function recordRealLink(draft, attempt, host) {
    const url = await promptAction({
        title: `Record the real ${draft.platform} link`,
        message: 'Open your profile on the platform, find this post, open it and copy '
            + 'its address. Nothing is posted or clicked.',
        label: 'Post address',
        value: attempt.published_url || '',
        confirmLabel: 'Record link',
    });
    if (url == null || !url.trim()) return;
    try {
        const response = await fetch(
            `/api/contents/${draft.id}/attempts/${attempt.id}/link`,
            {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ url: url.trim() }),
            },
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        if (result.was_status === 'needs_review') {
            await noticeAction({
                title: 'Link recorded',
                message: `The ${draft.platform} post is now published with its link. `
                    + 'If the platform is still halted, clear it in the panel when you are ready.',
            });
        }
    } catch (err) {
        await noticeAction({ title: 'Link not recorded', message: err.message });
    } finally {
        await renderLastAttempt(draft, host);
        loadConnections();
        refreshRail();
    }
}

function buildContentDetailRow(draft, open) {
    const row = document.createElement('tr');
    row.className = 'detail-row content-detail-row';
    row.id = `content-detail-${draft.id}`;
    row.hidden = !open;
    const cell = document.createElement('td');
    cell.colSpan = 7;
    const grid = document.createElement('div');
    grid.className = 'detail-grid';

    const bodySection = document.createElement('div');
    bodySection.className = 'content-detail-body';
    const bodyHeading = document.createElement('h4');
    bodyHeading.textContent = draft.is_latest ? 'Draft body' : 'Draft body (superseded)';
    const body = document.createElement('pre');
    body.className = 'detail-body';
    body.textContent = draft.body;
    const limit = draft.limit == null ? 'no limit' : draft.limit;
    const meta = document.createElement('p');
    meta.className = 'attempt-note';
    meta.textContent = `${draft.chars}/${limit} chars · ${draft.provider}/${draft.model}`;
    bodySection.append(bodyHeading, body, meta);
    const warnings = Array.isArray(draft.warnings) ? draft.warnings : [];
    if (warnings.length) {
        meta.classList.add('failed');
        const heading = document.createElement('h5');
        heading.textContent = `${warnings.length} unresolved brand token${warnings.length === 1 ? '' : 's'}`;
        const list = document.createElement('ul');
        list.className = 'warning-list';
        for (const warning of warnings) {
            const item = document.createElement('li');
            const token = warning.key || warning.token || 'brand handle';
            item.textContent = `${token}: ${warning.reason || 'unresolved brand'}`;
            list.appendChild(item);
        }
        bodySection.append(heading, list);
    }

    const actionSection = document.createElement('div');
    const actionHeading = document.createElement('h4');
    actionHeading.textContent = 'Actions';
    const actionHost = document.createElement('div');
    const versionsHost = document.createElement('div');
    actionHost.appendChild(contentActionRow(draft, versionsHost));
    const note = document.createElement('p');
    note.className = 'attempt-note';
    note.textContent = draft.is_latest
        ? 'Editing stores a new spec; approval applies to one exact draft only.'
        : 'Old specs stay readable and are never approved for publishing.';
    const attemptHost = document.createElement('div');
    attemptHost.className = 'last-attempt';
    actionSection.append(actionHeading, actionHost, note, attemptHost, versionsHost);
    renderLastAttempt(draft, attemptHost);
    grid.append(bodySection, actionSection);
    cell.appendChild(grid);
    row.appendChild(cell);
    return row;
}

async function loadContents() {
    const tbody = document.getElementById('contents-tbody');
    tbody.innerHTML = '';
    closeContentDetails();
    try {
        const params = contentsQuery();
        const suffix = params.toString() ? `?${params}` : '';
        const response = await fetch(`/api/contents${suffix}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const rows = await response.json();
        if (!rows.length) {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            cell.colSpan = 7;
            cell.className = 'empty-state';
            const message = document.createElement('p');
            message.textContent = 'No drafts match these filters.';
            const reset = document.createElement('button');
            reset.type = 'button';
            reset.textContent = 'Show all drafts';
            reset.addEventListener('click', resetContentFilters);
            cell.append(message, reset);
            row.appendChild(cell);
            tbody.appendChild(row);
            return;
        }
        for (const draft of rows) {
            const row = document.createElement('tr');
            const topicCell = document.createElement('td');
            const topicButton = document.createElement('button');
            topicButton.type = 'button';
            topicButton.className = 'row-toggle';
            topicButton.dataset.contentToggle = draft.id;
            topicButton.setAttribute('aria-expanded', 'false');
            topicButton.setAttribute('aria-controls', `content-detail-${draft.id}`);
            topicButton.textContent = draft.idea_topic || draft.idea_id;
            topicButton.addEventListener('click', () => toggleContentDetail(draft, topicButton));
            const ideaId = document.createElement('span');
            ideaId.className = 'muted-id';
            ideaId.textContent = draft.idea_id;
            ideaId.title = draft.idea_id;
            topicCell.append(topicButton, ideaId);

            const platformCell = document.createElement('td');
            platformCell.textContent = PLATFORM_LABELS[draft.platform] || draft.platform;
            const specCell = document.createElement('td');
            const spec = document.createElement('div');
            spec.textContent = draft.spec_id;
            const source = document.createElement('span');
            source.className = 'muted-id';
            source.textContent = `${draft.provider}/${draft.model}`;
            source.title = source.textContent;
            specCell.append(spec, source);
            const statusCell = document.createElement('td');
            statusCell.appendChild(statusChip(draft.state));
            if (!draft.is_latest) {
                const stale = document.createElement('span');
                stale.className = 'muted-id';
                stale.textContent = 'superseded';
                statusCell.appendChild(stale);
            }
            const charsCell = document.createElement('td');
            charsCell.className = 'nowrap';
            const limit = draft.limit == null ? 'no limit' : draft.limit;
            charsCell.textContent = `${draft.chars}/${limit}`;
            const warningsCell = document.createElement('td');
            const warningCount = Array.isArray(draft.warnings) ? draft.warnings.length : 0;
            if (warningCount) {
                warningsCell.className = 'warning-cell';
                const count = document.createElement('span');
                count.textContent = `${warningCount} warning${warningCount === 1 ? '' : 's'}`;
                const warningText = draft.warnings
                    .map((warning) => `${warning.key || warning.token}: ${warning.reason || 'unresolved brand'}`)
                    .join('\n');
                const details = document.createElement('span');
                details.className = 'sr-only';
                details.textContent = `: ${warningText.replace(/\n/g, '; ')}`;
                warningsCell.title = warningText;
                warningsCell.append(count, details);
            } else {
                warningsCell.textContent = 'clean';
                warningsCell.title = 'No unresolved brand tokens';
            }
            const updatedCell = document.createElement('td');
            updatedCell.className = 'updated-cell';
            const updatedParts = formatWhenParts(draft.created_at);
            if (!updatedParts) {
                updatedCell.textContent = '—';
            } else {
                const dateLine = document.createElement('span');
                dateLine.className = 'updated-date';
                dateLine.textContent = updatedParts.date;
                const timeLine = document.createElement('span');
                timeLine.className = 'updated-time';
                timeLine.textContent = updatedParts.time;
                updatedCell.title = formatWhen(draft.created_at);
                updatedCell.append(dateLine, timeLine);
            }
            row.className = 'content-row';
            row.addEventListener('click', (event) => {
                if (event.target.closest('button, a, input, select, textarea, label, summary')) return;
                if (String(window.getSelection() || '').trim()) return;
                toggleContentDetail(draft, topicButton);
            });
            row.append(topicCell, platformCell, specCell, statusCell, charsCell, warningsCell, updatedCell);
            tbody.appendChild(row);
            tbody.appendChild(buildContentDetailRow(draft, false));
        }
    } catch (err) {
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = 7;
        cell.textContent = `Error: ${err.message}`;
        row.appendChild(cell);
        tbody.appendChild(row);
    }
}

function renderHalt(data) {
    const banner = document.getElementById('halt-banner');
    const reason = document.getElementById('halt-reason');
    banner.hidden = !data.halted;
    reason.textContent = data.halted
        ? String(data.halted)
        : 'an interrupted publish attempt needs review';

    // Per-platform halts (P2.2): one line and one Clear button each.
    const halts = Object.entries(data.platform_halts || {});
    document.getElementById('platform-halts').hidden = halts.length === 0;
    const list = document.getElementById('platform-halt-list');
    // Rebuild only on change: the 20 s poll must not swap a button mid-click.
    const signature = JSON.stringify(halts);
    if (list.dataset.signature !== signature) {
        list.dataset.signature = signature;
        list.replaceChildren(
            ...halts.map(([platform, why]) => {
                const item = document.createElement('li');
                const text = document.createElement('span');
                text.textContent = `${platform}: ${why}`;
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = 'Clear';
                button.setAttribute('aria-label', `Clear ${platform} halt`);
                button.addEventListener('click', () => clearSchedulerHalt(button, platform));
                item.append(text, ' ', button);
                return item;
            }),
        );
    }
    const summary = [];
    if (data.halted) summary.push(`everything: ${data.halted}`);
    for (const [platform] of halts) summary.push(platform);
    document.getElementById('sched-halted').textContent = summary.length ? summary.join(', ') : 'no';
}

function renderSchedulerControls(data) {
    const mode = data.mode || 'off';
    for (const button of document.querySelectorAll('[data-scheduler-mode]')) {
        const active = button.dataset.schedulerMode === mode;
        button.setAttribute('aria-pressed', String(active));
        button.classList.toggle('active', active);
    }
    const haltButton = document.getElementById('sched-halt-btn');
    if (haltButton) haltButton.disabled = Boolean(data.halted);
    const clearButton = document.getElementById('sched-clear-halt-btn');
    if (clearButton) clearButton.disabled = !data.halted;

    const note = document.getElementById('sched-control-note');
    if (!note) return;
    const source = {
        operator: `saved setting (without it: ${data.configured_mode})`,
        env: 'SCHEDULER_MODE in .env',
        default: 'the default',
    }[data.mode_source] || data.mode_source;
    const publishNote = data.publish_enabled === false
        ? ' Publishing is disabled in Settings; every live publish is blocked.'
        : '';
    const platformNote = mode === 'live' && Array.isArray(data.publishable_platforms)
        ? ` Live publishing is enabled for: ${data.publishable_platforms.join(', ') || 'no platforms'}.`
        : '';
    note.textContent = `Mode source: ${source}. Changes apply to a running loop on its next tick.${publishNote}${platformNote}`;
}

function scheduleActionCell(row) {
    const cell = document.createElement('td');
    const actions = document.createElement('div');
    actions.className = 'row-actions';
    if (row.last_published_url) {
        const link = document.createElement('a');
        link.href = row.last_published_url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = 'Last post';
        link.className = 'action-link';
        actions.appendChild(link);
    }
    if (row.idea_paused) {
        const note = document.createElement('span');
        note.className = 'muted';
        note.textContent = 'resume the idea';
        actions.appendChild(note);
    } else {
        const action = row.content_paused ? 'resume' : 'pause';
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = action === 'pause' ? 'Pause' : 'Resume';
        button.setAttribute(
            'aria-label',
            `${button.textContent} ${row.spec_id} for ${row.idea_id} on ${row.platform}`,
        );
        button.addEventListener('click', () => setContentState(
            row.content_id,
            action,
            button,
            refreshIdeaSurface,
        ));
        actions.appendChild(button);
    }
    cell.appendChild(actions);
    return cell;
}

const SCHEDULER_TIMING_REASONS = [
    'platform minimum gap',
    'global minimum gap',
    'daily cap reached',
    'repeat not due',
    'link used within the window',
];

function schedulerGateState(entry) {
    if (entry.state) {
        if (entry.state === 'ready') return { status: 'eligible', label: 'ready' };
        return { status: entry.state, label: entry.state };
    }
    if (entry.eligible) return { status: 'eligible', label: 'eligible' };
    const reasons = schedulerReasons(entry);
    const timingOnly = reasons.length > 0 && reasons.every((reason) =>
        SCHEDULER_TIMING_REASONS.some((prefix) => reason.includes(prefix)),
    );
    return timingOnly
        ? { status: 'waiting', label: 'waiting' }
        : { status: 'blocked', label: 'blocked' };
}

function schedulerGateCell(entry) {
    const cell = document.createElement('td');
    const gate = schedulerGateState(entry);
    cell.appendChild(statusChip(gate.status, gate.label));
    // P5.2: the order eligible rows go in, and why one jumps the queue.
    if (entry.rank) {
        const rank = statusChip('eligible', entry.rank === 1 ? 'next' : `#${entry.rank}`);
        rank.title = `turn order ${entry.rank}; seed ${entry.turn_seed}`;
        cell.appendChild(rank);
    }
    if (entry.overdue_days != null) {
        const owed = entry.overdue_days === 'never shown'
            ? 'owes first post'
            : `overdue ${Math.ceil(entry.overdue_days)} d`;
        cell.appendChild(statusChip('needs_review', owed));
    }
    // The gate says whether it may post now; the content state says what it
    // has been through (plan D1). Shown when it adds something.
    if (['published', 'used', 'needs_review', 'failed'].includes(entry.content_state)) {
        cell.appendChild(statusChip(entry.content_state));
    }
    if (entry.retired) cell.appendChild(statusChip('retired'));
    if (entry.content_paused) cell.appendChild(statusChip('paused'));
    if (entry.idea_paused) cell.appendChild(statusChip('idea_paused', 'idea paused'));
    if (entry.platform_paused) cell.appendChild(statusChip('platform_paused', 'platform paused'));
    const reasons = Array.isArray(entry.blocks) && entry.blocks.length
        ? entry.blocks
        : entry.blocked_reason
            ? [entry.blocked_reason]
            : [];
    if (reasons.length) {
        const reason = document.createElement('span');
        reason.className = 'gate-reason';
        const extra = reasons.length - 1;
        reason.textContent = `${reasons[0]}${extra > 0 ? ` +${extra}` : ''}`;
        if (extra > 0) {
            const fullReasons = document.createElement('span');
            fullReasons.className = 'sr-only';
            fullReasons.textContent = `: ${reasons.join('; ')}`;
            reason.appendChild(fullReasons);
        }
        cell.appendChild(reason);
    } else if (entry.state_reason) {
        const reason = document.createElement('span');
        reason.className = 'gate-reason';
        reason.textContent = entry.state_reason;
        cell.appendChild(reason);
    }
    if (!entry.eligible && entry.next_action) {
        const next = document.createElement('span');
        next.className = 'gate-next muted';
        next.textContent = `Next: ${entry.next_action}`;
        cell.appendChild(next);
    }
    return cell;
}

function schedulerReasons(entry) {
    if (Array.isArray(entry.blocks) && entry.blocks.length) return entry.blocks;
    return entry.blocked_reason ? [entry.blocked_reason] : [];
}

function closeSchedulerDetails() {
    for (const detail of document.querySelectorAll('.scheduler-detail-row')) detail.hidden = true;
    for (const button of document.querySelectorAll('[data-scheduler-toggle]')) {
        button.setAttribute('aria-expanded', 'false');
    }
}

function toggleSchedulerDetail(index, button) {
    const detail = document.getElementById(`scheduler-detail-${index}`);
    if (!detail) return;
    const wasOpen = !detail.hidden;
    closeSchedulerDetails();
    if (wasOpen) {
        button.focus();
        return;
    }
    detail.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    button.focus();
}

function schedulerDetailRow(entry, index) {
    const row = document.createElement('tr');
    row.className = 'detail-row scheduler-detail-row';
    row.id = `scheduler-detail-${index}`;
    row.hidden = true;
    const cell = document.createElement('td');
    cell.colSpan = 6;
    const grid = document.createElement('div');
    grid.className = 'detail-grid';

    const blockers = document.createElement('div');
    const blockersHeading = document.createElement('h4');
    blockersHeading.textContent = 'Blockers';
    blockers.appendChild(blockersHeading);
    const reasons = schedulerReasons(entry);
    if (reasons.length) {
        const list = document.createElement('ul');
        list.className = 'blocker-list';
        for (const reason of reasons) {
            const item = document.createElement('li');
            item.textContent = reason;
            list.appendChild(item);
        }
        blockers.appendChild(list);
    } else {
        const clear = document.createElement('p');
        clear.className = 'muted';
        clear.textContent = 'No blockers; eligible now.';
        blockers.appendChild(clear);
    }

    const draftSection = document.createElement('div');
    const draftHeading = document.createElement('h4');
    draftHeading.textContent = 'Approved draft';
    const draft = document.createElement('pre');
    draft.className = 'detail-body';
    draft.textContent = entry.body || '(empty draft)';
    draftSection.append(draftHeading, draft);

    grid.append(blockers, draftSection);
    if (entry.next_action) {
        const next = document.createElement('p');
        next.className = 'muted';
        next.textContent = `Next: ${entry.next_action}`;
        blockers.appendChild(next);
    }
    cell.appendChild(grid);
    row.appendChild(cell);
    return row;
}

async function loadScheduler() {
    const tbody = document.getElementById('sched-tbody');
    try {
        const response = await fetch('/api/schedule');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        schedulerRows = Array.isArray(data.rows) ? data.rows : [];
        updateScheduleStatus(data);
        renderHalt(data);
        renderSchedulerControls(data);
        document.getElementById('sched-mode').textContent = data.mode || 'off';
        const publish = document.getElementById('sched-publish');
        if (publish) {
            const enabled = data.publish_enabled !== false;
            publish.textContent = enabled
                ? `enabled${Array.isArray(data.publishable_platforms) ? ` for ${data.publishable_platforms.join(', ') || 'no platforms'}` : ''}`
                : 'disabled (PUBLISH_ENABLED=false)';
            publish.dataset.tone = enabled ? 'ok' : 'warn';
        }
        const visibleRows = schedulerShowPaused
            ? schedulerRows
            : schedulerRows.filter((row) => !row.paused);
        const hiddenPaused = schedulerRows.length - visibleRows.length;
        document.getElementById('sched-queue-count').textContent = String(visibleRows.length);
        document.getElementById('sched-queue-total').textContent = String(schedulerRows.length);
        const counts = data.counts || {};
        const actionableCount = visibleRows.filter((row) => row.state === 'ready').length;
        const waitingCount = visibleRows.filter((row) => row.state === 'waiting').length
            + visibleRows.filter((row) => row.state === 'blocked').length;
        document.getElementById('sched-eligible-count').textContent =
            String(counts.actionable ?? actionableCount);
        document.getElementById('sched-blocked-count').textContent = String(waitingCount);
        const eligible = visibleRows.find((row) => row.state === 'ready');
        document.getElementById('sched-next').textContent = eligible
            ? `${eligible.idea_topic || eligible.idea_id} on ${eligible.platform} now`
            : 'nothing actionable';
        const publishable = Array.isArray(data.publishable_platforms)
            ? data.publishable_platforms
            : [];
        const scopeNote = document.getElementById('sched-scope-note');
        const mastodonOnly = data.mode === 'live'
            && publishable.length === 1
            && publishable[0] === 'mastodon';
        scopeNote.hidden = !mastodonOnly;
        scopeNote.textContent = mastodonOnly
            ? 'Publishing is Mastodon-only on this build. Other platforms stay in compose-only mode until they gain a publish path.'
            : '';
        const mode = data.mode || 'off';
        document.getElementById('sched-mode-note').textContent = mode === 'off'
            ? 'Scheduler is off. No loop acts; approved drafts wait for an explicit publish.'
            : mode === 'dry'
                ? 'Dry mode logs the chosen content every tick and publishes nothing.'
                : 'Live mode publishes at most one eligible content per tick.';

        if (!visibleRows.length) {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            cell.colSpan = 6;
            cell.className = 'muted';
            cell.textContent = schedulerRows.length
                ? `${hiddenPaused} paused content(s) hidden. Tick Show paused to review them.`
                : 'No approved drafts. Approve a draft in Ideas or Contents first.';
            row.appendChild(cell);
            tbody.replaceChildren(row);
            return;
        }

        const fragment = document.createDocumentFragment();
        visibleRows.forEach((entry, index) => {
            const row = document.createElement('tr');
            row.className = 'scheduler-row';
            const topicCell = document.createElement('td');
            const topic = document.createElement('button');
            topic.type = 'button';
            topic.className = 'row-toggle scheduler-toggle';
            topic.dataset.schedulerToggle = String(index);
            topic.setAttribute('aria-expanded', 'false');
            topic.setAttribute('aria-controls', `scheduler-detail-${index}`);
            topic.setAttribute('aria-label', `Show blockers and full draft for ${entry.idea_topic || entry.idea_id} on ${entry.platform}`);
            topic.textContent = entry.idea_topic || entry.idea_id;
            topic.addEventListener('click', () => toggleSchedulerDetail(index, topic));
            const ideaId = document.createElement('span');
            ideaId.className = 'muted-id';
            ideaId.textContent = entry.idea_id;
            ideaId.title = entry.idea_id;
            topicCell.append(topic, ideaId);
            const platformCell = document.createElement('td');
            const platformWrap = document.createElement('span');
            platformWrap.className = 'platform-inline';
            platformWrap.append(
                platformIcon(entry.platform),
                document.createTextNode(PLATFORM_LABELS[entry.platform] || entry.platform),
            );
            platformCell.appendChild(platformWrap);
            const dueCell = document.createElement('td');
            const dueParts = entry.state === 'ready' ? null : formatWhenParts(entry.next_due);
            if (dueParts) {
                const dateLine = document.createElement('span');
                dateLine.className = 'updated-date';
                dateLine.textContent = dueParts.date;
                const timeLine = document.createElement('span');
                timeLine.className = 'updated-time';
                timeLine.textContent = dueParts.time;
                dueCell.append(dateLine, timeLine);
                dueCell.title = formatWhen(entry.next_due);
            } else {
                dueCell.textContent = entry.state === 'ready' ? 'now' : '—';
            }
            if (entry.last_published_at) {
                dueCell.title = `${dueCell.title ? `${dueCell.title}\n` : ''}last published ${formatWhen(entry.last_published_at)}`;
            }
            const draftCell = document.createElement('td');
            const draftBody = document.createElement('div');
            draftBody.className = 'draft-body schedule-draft';
            draftBody.textContent = entry.body || '(empty draft)';
            draftBody.title = entry.body || '(empty draft)';
            draftCell.appendChild(draftBody);
            row.append(
                topicCell,
                platformCell,
                schedulerGateCell(entry),
                dueCell,
                draftCell,
                scheduleActionCell(entry),
            );
            fragment.append(row, schedulerDetailRow(entry, index));
        });
        tbody.replaceChildren(fragment);
    } catch (err) {
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = 6;
        cell.textContent = `Error: ${err.message}`;
        row.appendChild(cell);
        tbody.replaceChildren(row);
    }
}

// Composer check: type one stored draft into the real post box, never submit.
function resetComposerPanel(platform) {
    document.getElementById('composer-check').hidden = false;
    document.getElementById('composer-platform').textContent = platform;
    document.getElementById('composer-draft').textContent = '\u2026';
    document.getElementById('composer-observed').textContent = '\u2026';
    const image = document.getElementById('composer-image');
    image.hidden = true;
    image.removeAttribute('src');
    return document.getElementById('composer-note');
}

async function runComposerCheck(ideaId, platform, button) {
    const note = resetComposerPanel(platform);
    note.className = 'composer-note muted';
    note.textContent = `Typing the stored draft into ${platform}'s composer. Nothing is submitted.`;
    button.disabled = true;
    try {
        const response = await fetch(`/api/ideas/${encodeURIComponent(ideaId)}/compose`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ platform }),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        renderComposerCheck(result);
    } catch (err) {
        note.className = 'composer-note error';
        note.textContent = `Composer check failed: ${err.message}`;
    } finally {
        button.disabled = false;
    }
}

function renderComposerCheck(result) {
    const note = document.getElementById('composer-note');
    const attempt = result.attempt;
    document.getElementById('composer-draft').textContent =
        result.draft ? result.draft.body : '(no draft recorded for this attempt)';
    document.getElementById('composer-observed').textContent =
        attempt && attempt.observed_text ? attempt.observed_text : '(nothing read back)';
    if (attempt && attempt.evidence_path) {
        const image = document.getElementById('composer-image');
        image.src = `${result.evidence_url}?t=${Date.now()}`;
        image.alt = `Screenshot of the ${result.platform} post box holding the draft`;
        image.hidden = false;
    }
    note.className = 'composer-note';
    if (!attempt || attempt.status !== 'composed') {
        note.classList.add('error');
        const reason = (attempt && attempt.error) || 'no attempt recorded';
        note.textContent = `Composer check failed on ${result.platform}: ${reason}`;
    } else if (attempt.text_matches) {
        note.classList.add('healthy');
        note.textContent = `${result.platform}'s post box holds the draft verbatim. Nothing was submitted.`;
    } else {
        note.classList.add('warning');
        note.textContent = `The ${result.platform} post box text differs from the draft; compare both panes.`;
    }
}

// Brands: one handle per platform, resolved into every draft before it ships.
let brandPlatformsCache = null;

async function loadBrandPlatforms() {
    if (brandPlatformsCache) return brandPlatformsCache;
    try {
        const response = await fetch('/api/connections');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const rows = await response.json();
        brandPlatformsCache = rows
            .filter((row) => row.connectable !== false)
            .map((row) => row.platform)
            .sort((a, b) => PLATFORM_ORDER.indexOf(a) - PLATFORM_ORDER.indexOf(b));
    } catch (err) {
        brandPlatformsCache = [];
    }
    return brandPlatformsCache;
}

function setBrandStatus(message, tone) {
    const status = document.getElementById('brand-status');
    status.textContent = message || '';
    status.className = tone === 'error' ? 'composer-note error' : 'muted';
    const dialogStatus = document.getElementById('brand-dialog-status');
    if (dialogStatus) {
        dialogStatus.textContent = tone === 'error' ? message || '' : '';
    }
}

// ``prefill`` is a key to start from (an untracked handle); a click passes an
// event instead, which starts empty.
function openBrandDialog(prefill) {
    const dialog = document.getElementById('brand-dialog');
    if (!dialog) return;
    setBrandStatus('');
    const key = document.getElementById('brand-key');
    const name = document.getElementById('brand-name');
    const hashtag = document.getElementById('brand-hashtag');
    key.value = typeof prefill === 'string' ? prefill : '';
    name.value = '';
    hashtag.value = '';
    if (!dialog.open) dialog.showModal();
    key.focus();
    key.select();
}

async function brandRequest(path, options) {
    const response = await fetch(path, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
    return data;
}

async function addBrand() {
    const button = document.getElementById('brand-add-btn');
    if (button.disabled) return;
    const keyInput = document.getElementById('brand-key');
    const nameInput = document.getElementById('brand-name');
    const hashtagInput = document.getElementById('brand-hashtag');
    const key = keyInput.value.trim();
    const displayName = nameInput.value.trim();
    const hashtag = hashtagInput.value.trim();
    if (!key) {
        setBrandStatus('A key is required.', 'error');
        keyInput.focus();
        return;
    }
    button.disabled = true;
    try {
        await brandRequest('/api/brands', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                key,
                display_name: displayName || null,
                hashtag: hashtag || null,
            }),
        });
        keyInput.value = '';
        nameInput.value = '';
        hashtagInput.value = '';
        document.getElementById('brand-dialog')?.close();
        setBrandStatus(`Added ${key}.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`Add failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

async function saveBrandHandle(key, platform, button) {
    const username = await promptAction({
        title: `Set ${platform} handle for ${key}`,
        message: 'The handle is stored on the brand ledger; stored drafts are not rewritten.',
        label: 'Username',
        value: button.dataset.current || '',
        confirmLabel: 'Save handle',
    });
    if (username === null) return;
    const trimmed = username.trim();
    if (!trimmed) {
        setBrandStatus('A handle cannot be empty.', 'error');
        return;
    }
    button.disabled = true;
    try {
        const profileUrl = (button.dataset.profileUrl || '').trim();
        const payload = { username: trimmed };
        if (profileUrl) payload.profile_url = profileUrl;
        await brandRequest(
            `/api/brands/${encodeURIComponent(key)}/handles/${encodeURIComponent(platform)}`,
            {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            },
        );
        setBrandStatus(`Saved ${key} on ${platform}.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`Handle save failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

async function saveBrandHashtag(brand, button) {
    const value = await promptAction({
        title: `Set baseline hashtag for ${brand.key}`,
        message:
            'Used when a platform has no handle; clear it to derive from the display name. Stored drafts keep their text until re-rendered.',
        label: 'Baseline hashtag',
        value: brand.hashtag || '',
        confirmLabel: 'Save hashtag',
    });
    if (value === null) return;
    button.disabled = true;
    try {
        await brandRequest(`/api/brands/${encodeURIComponent(brand.key)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ hashtag: value.trim() }),
        });
        setBrandStatus(`Saved ${brand.key} baseline hashtag.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`Hashtag update failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

async function brandAction(key, action, button) {
    button.disabled = true;
    try {
        await brandRequest(
            `/api/brands/${encodeURIComponent(key)}/${action}`,
            { method: 'POST' },
        );
        const label = action === 'recheck' ? 'Mark checked' : action;
        setBrandStatus(`${label} applied to ${key}.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`${action} failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

async function rerenderDraft(draft, button) {
    button.disabled = true;
    try {
        await brandRequest(
            `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}/rerender`,
            { method: 'POST' },
        );
        await loadContents();
    } catch (err) {
        await noticeAction({ title: 'Re-render failed', message: err.message });
    } finally {
        button.disabled = false;
    }
}

async function toggleVariants(draft, cell, button) {
    const open = cell.querySelector('.variant-list');
    if (open) {
        open.remove();
        button.textContent = 'Versions';
        return;
    }
    button.disabled = true;
    try {
        const rows = await brandRequest(
            `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}/variants`,
        );
        const list = document.createElement('div');
        list.className = 'variant-list';
        for (const row of rows) {
            const line = document.createElement('div');
            line.className = 'attempt-note';
            const limit = row.limit == null ? 'no limit' : row.limit;
            line.textContent = `${row.spec_id} · ${row.created_at} · ${row.provider}/${row.model} · ${row.chars}/${limit} chars`;
            const body = document.createElement('div');
            body.className = 'draft-body';
            body.textContent = row.body;
            list.append(line, body);
        }
        cell.appendChild(list);
        button.textContent = 'Hide versions';
    } catch (err) {
        await noticeAction({ title: 'Versions failed', message: err.message });
    } finally {
        button.disabled = false;
    }
}

async function renameBrand(brand, button) {
    const displayName = await promptAction({
        title: `Rename ${brand.key}`,
        message: 'The key and stored draft text stay unchanged.',
        label: 'Display name',
        value: brand.display_name,
        confirmLabel: 'Save name',
    });
    if (displayName == null) return;
    const trimmed = displayName.trim();
    if (!trimmed) {
        setBrandStatus('Display name must not be empty.', 'error');
        return;
    }
    button.disabled = true;
    try {
        await brandRequest(`/api/brands/${encodeURIComponent(brand.key)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ display_name: trimmed }),
        });
        setBrandStatus(`Renamed ${brand.key} to ${trimmed}.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`Rename failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

function buildBrandHead(platforms) {
    const head = document.getElementById('brand-head-row');
    head.innerHTML = '';
    const columns = [
        { label: 'Brand' },
        { label: '#', aria: 'Baseline hashtag', title: 'Baseline hashtag: used where a brand has no handle' },
        ...platforms.map((platform) => ({ label: platform, platform })),
        { label: 'Checked' },
        { label: 'Actions' },
    ];
    const widths = [
        '9%',
        '11%',
        ...platforms.map((platform) => (platform === 'facebook_pages' ? '11.5%' : '8.6%')),
        '7%',
        '17%',
    ];
    const table = head.closest('table');
    let colgroup = table.querySelector('colgroup');
    if (!colgroup) {
        colgroup = document.createElement('colgroup');
        table.prepend(colgroup);
    }
    colgroup.innerHTML = '';
    for (const width of widths) {
        const col = document.createElement('col');
        col.style.width = width;
        colgroup.appendChild(col);
    }
    for (const column of columns) {
        const th = document.createElement('th');
        th.scope = 'col';
        th.title = column.title || column.label;
        if (column.platform) {
            // Icon only; the name stays for screen readers and the tooltip.
            th.className = 'platform-col';
            th.setAttribute('aria-label', column.label);
            th.appendChild(platformIcon(column.platform));
        } else {
            if (column.aria) th.setAttribute('aria-label', column.aria);
            th.appendChild(document.createTextNode(column.label));
        }
        head.appendChild(th);
    }
}

async function loadBrands() {
    const tbody = document.getElementById('brands-tbody');
    tbody.innerHTML = '';
    let platformCount = 0;
    try {
        const includeArchived = document.getElementById('brand-include-archived').checked;
        const platforms = await loadBrandPlatforms();
        platformCount = platforms.length;
        buildBrandHead(platforms);
        const [brands, coverage, usage] = await Promise.all([
            brandRequest(`/api/brands?include_archived=${includeArchived}`),
            brandRequest('/api/brands/coverage'),
            loadBrandUsage(),
        ]);
        renderBrandUsage(usage, { onChanged: loadBrands, onAddBrand: openBrandDialog });
        const gaps = coverage.filter((entry) => (entry.missing || []).length);
        const missing = gaps.reduce((total, entry) => total + entry.missing.length, 0);
        const handles = brands.reduce((total, brand) => total + Object.keys(brand.handles || {}).length, 0);
        document.getElementById('brand-summary').textContent = `${brands.length} brands · ${handles} handles${missing ? ` · ${missing} N/A` : ''}`;
        // The full gap list is the hover text; the panel below ranks the gaps
        // that matter (the handles your ideas use).
        const coverageText = !brands.length
            ? 'No active brands yet.'
            : gaps.length
                ? `${missing} platforms have no handle (N/A): those brands are never tagged there; their hashtag stands in.`
                : 'Every active brand has a handle on every connectable platform.';
        const coverageLine = document.getElementById('brand-coverage');
        coverageLine.textContent = coverageText;
        coverageLine.title = gaps.map((entry) => `${entry.key}: ${entry.missing.join(', ')}`).join('\n');
        if (!brands.length) {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            cell.colSpan = platforms.length + 4;
            cell.className = 'empty-state';
            const title = document.createElement('strong');
            title.textContent = 'No brands yet.';
            const copy = document.createElement('p');
            copy.className = 'muted';
            copy.textContent = 'Add a key, display name and optional baseline hashtag above, then set each platform handle. Drafts reference the brand with {{brand:key}}; unresolved tokens block publishing.';
            const action = document.createElement('button');
            action.type = 'button';
            action.textContent = 'Add the first brand';
            action.addEventListener('click', openBrandDialog);
            cell.append(title, copy, action);
            row.appendChild(cell);
            tbody.appendChild(row);
            return;
        }
        for (const brand of brands) {
            const row = document.createElement('tr');
            const brandCell = document.createElement('td');
            const name = document.createElement('div');
            name.textContent = brand.display_name;
            const token = document.createElement('code');
            token.className = 'muted-id';
            token.title = `{{brand:${brand.key}}}`;
            token.append('{{brand:', document.createElement('wbr'), `${brand.key}}}`);
            brandCell.append(name, token);
            const used = brandUsageFor(usage, brand.key);
            const usedIn = used ? used.ideas.length : 0;
            const typedIn = used ? used.typed_ideas.length : 0;
            const useLine = document.createElement('div');
            useLine.className = 'muted-id brand-use-line';
            useLine.textContent = usedIn || typedIn
                ? `in ${usedIn} idea${usedIn === 1 ? '' : 's'}${typedIn ? ` · typed in ${typedIn}` : ''}`
                : 'not used yet';
            if (typedIn) useLine.dataset.tone = 'warn';
            brandCell.appendChild(useLine);
            if (brand.archived_at) {
                const archived = document.createElement('span');
                archived.className = 'chip paused';
                archived.textContent = 'archived';
                brandCell.appendChild(archived);
            }

            const hashtagCell = document.createElement('td');
            hashtagCell.className = 'hashtag-cell';
            const hashtagText = document.createElement('span');
            hashtagText.className = 'hashtag-name';
            hashtagText.textContent = brand.hashtag || '—';
            hashtagText.title = brand.hashtag || '';
            if (!brand.hashtag) hashtagText.classList.add('muted');
            const hashtagButton = document.createElement('button');
            hashtagButton.type = 'button';
            hashtagButton.className = 'hashtag-edit';
            hashtagButton.textContent = 'Edit';
            hashtagButton.setAttribute(
                'aria-label',
                `Edit ${brand.key} baseline hashtag`,
            );
            hashtagButton.addEventListener('click', () => saveBrandHashtag(brand, hashtagButton));
            hashtagCell.append(hashtagText, hashtagButton);

            const handleCells = [];
            for (const platform of platforms) {
                const handle = (brand.handles || {})[platform];
                const cell = document.createElement('td');
                cell.className = 'handle-cell';
                const text = document.createElement('span');
                text.className = 'handle-name';
                const profileUrl = handle ? brandProfileUrl(platform, handle) : null;
                if (!handle) {
                    // No official account here: never tagged, the hashtag stands in.
                    text.textContent = 'N/A';
                    text.title = `${brand.display_name} has no ${platform} account; posts use ${brand.hashtag}`;
                    text.classList.add('muted');
                } else {
                    const label = brandHandleLabel(platform, handle);
                    text.title = label;
                    if (profileUrl) {
                        const link = document.createElement('a');
                        link.href = profileUrl;
                        link.target = '_blank';
                        link.rel = 'noopener noreferrer';
                        link.className = 'handle-link';
                        link.textContent = label;
                        link.setAttribute(
                            'aria-label',
                            `${brand.key} ${platform} profile: ${label}`,
                        );
                        text.appendChild(link);
                    } else {
                        text.textContent = label;
                    }
                }
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'handle-edit';
                button.textContent = handle ? 'Edit' : 'Set';
                button.dataset.current = handle ? handle.username : '';
                button.dataset.profileUrl = profileUrl || '';
                button.dataset.platform = platform;
                button.setAttribute(
                    'aria-label',
                    `${handle ? 'Edit' : 'Set'} ${brand.key} ${platform} handle`,
                );
                button.addEventListener('click', () => saveBrandHandle(brand.key, platform, button));
                cell.append(text, button);
                handleCells.push(cell);
            }

            const checkedCell = document.createElement('td');
            const chip = document.createElement('span');
            chip.className = `chip ${brand.stale ? 'stale' : 'fresh'}`;
            chip.textContent = brand.stale ? 'stale' : 'checked';
            const when = document.createElement('div');
            when.className = 'muted-id';
            when.textContent = formatAge(brand.checked_at);
            if (brand.checked_at) when.title = formatWhen(brand.checked_at);
            checkedCell.append(chip, when);

            const actionsCell = document.createElement('td');
            const actions = document.createElement('div');
            actions.className = 'row-actions brand-actions';
            const renameButton = document.createElement('button');
            renameButton.type = 'button';
            renameButton.textContent = 'Rename';
            renameButton.setAttribute('aria-label', `Rename ${brand.key}`);
            renameButton.addEventListener('click', () => renameBrand(brand, renameButton));
            actions.appendChild(renameButton);
            const recheckButton = document.createElement('button');
            recheckButton.type = 'button';
            recheckButton.textContent = 'Check';
            recheckButton.setAttribute('aria-label', `Mark ${brand.key} handles checked now`);
            recheckButton.addEventListener('click', () => brandAction(brand.key, 'recheck', recheckButton));
            actions.appendChild(recheckButton);
            const archiveAction = brand.archived_at ? 'unarchive' : 'archive';
            const archiveButton = document.createElement('button');
            archiveButton.type = 'button';
            archiveButton.textContent = brand.archived_at ? 'Unarchive' : 'Archive';
            archiveButton.setAttribute('aria-label', `${archiveButton.textContent} ${brand.key}`);
            archiveButton.addEventListener('click', () => brandAction(brand.key, archiveAction, archiveButton));
            actions.appendChild(archiveButton);
            actionsCell.appendChild(actions);

            row.append(brandCell, hashtagCell, ...handleCells, checkedCell, actionsCell);
            tbody.appendChild(row);
        }
    } catch (err) {
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = platformCount + 4;
        cell.textContent = `Error: ${err.message}`;
        row.appendChild(cell);
        tbody.appendChild(row);
    }
}

// Initial update
buildPlatformPicker('create-platforms');
for (const button of document.querySelectorAll('[data-picker-target]')) {
    button.addEventListener('click', () => {
        setPlatformPicker(
            button.dataset.pickerTarget,
            button.dataset.pickerAction === 'select',
        );
    });
}
document.addEventListener('autonomedia:rail', (event) => {
    const scheduler = event.detail.scheduler || {};
    renderHalt({ halted: scheduler.halted, platform_halts: scheduler.platform_halts });
});
updateHealth();
startRail();
bindStats();
loadConnections();
refreshIdeaSurface();
function refreshHealthSurface() {
    if (document.hidden) return;
    updateHealth();
    if (!isEditing()) loadConnections();
}
// Health and connections have no write path; ideas refresh on actions and
// when the tab becomes visible, so a focused form is never replaced underneath
// the operator.
setInterval(refreshHealthSurface, 60000);
document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    updateHealth();
    if (isEditing()) return;
    loadConnections();
    refreshIdeaSurface();
});

document.getElementById('create-btn').addEventListener('click', createIdea);
document.getElementById('policy-btn').addEventListener('click', applyPolicy);
document.getElementById('draft-dialog-save')?.addEventListener('click', saveDraftDialog);
document.getElementById('draft-dialog-cancel')?.addEventListener('click', closeDraftDialog);
document.getElementById('draft-dialog')?.addEventListener('close', () => {
    if (!draftDialogContext) return;
    draftDialogContext = null;
    if (draftDialogReturnFocus && typeof draftDialogReturnFocus.focus === 'function') {
        draftDialogReturnFocus.focus();
    }
    draftDialogReturnFocus = null;
});
// The longest gap only means something for a recurring idea.
function syncKindInputs() {
    const gap = document.getElementById('max-gap-input');
    if (!gap) return;
    gap.disabled = document.getElementById('kind-input').value !== 'recurring';
}
document.getElementById('kind-input')?.addEventListener('change', syncKindInputs);

function openIdeaDialog() {
    const dialog = document.getElementById('idea-dialog');
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    const topic = document.getElementById('topic-input');
    if (!topic.value) topic.focus();
}

function closeIdeaDialog() {
    document.getElementById('idea-dialog')?.close();
}

// Phase 7 lineage: an idea started from a hot topic remembers it.
function setSourceTopic(topic) {
    document.getElementById('source-topic-input').value = topic ? String(topic.id) : '';
    document.getElementById('idea-from-topic-title').textContent = topic ? topic.title : '';
    document.getElementById('idea-from-topic').hidden = !topic;
}

function topicDraft(topic) {
    const lead = topic.items?.[0];
    const lines = ['Your take: ', ''];
    if (topic.context) lines.push(topic.context);
    if (lead?.url) lines.push(`Source: ${lead.url}`);
    return lines.join('\n').trim();
}

// "Use topic" on the Topics page: a one-shot idea, prefilled, for the operator
// to comment on and send through the usual draft → check → approve path.
document.addEventListener('autonomedia:use-topic', (event) => {
    const topic = event.detail;
    switchView('ideas');
    document.getElementById('topic-input').value = topic.title;
    const content = document.getElementById('content-input');
    content.value = topicDraft(topic);
    document.getElementById('kind-input').value = 'one_shot';
    syncKindInputs();
    document.getElementById('create-status').textContent = '';
    setSourceTopic(topic);
    openIdeaDialog();
    content.focus();
    content.setSelectionRange('Your take: '.length, 'Your take: '.length);
    content.scrollTop = 0;
});
document.getElementById('idea-from-topic-clear')?.addEventListener('click', () => setSourceTopic(null));

document.getElementById('open-idea-dialog')?.addEventListener('click', () => openIdeaDialog());
bindIdeaEditor();
bindTopics();
bindInbox();
installActivityTracking();
bindBrandInserter('content-input', 'create-brand', 'create-brands');
document.getElementById('close-idea-dialog')?.addEventListener('click', closeIdeaDialog);
document.getElementById('idea-dialog')?.addEventListener('close', () => {
    setSourceTopic(null);
    if (!createdIdeaToReveal) return;
    const ideaId = createdIdeaToReveal;
    createdIdeaToReveal = null;
    const rowButton = [...document.querySelectorAll('[data-idea-role="disclosure"]')]
        .find((button) => button.dataset.ideaToggle === ideaId);
    if (!rowButton) return;
    rowButton.scrollIntoView({ block: 'center' });
    toggleIdeaDetail({ id: ideaId }, rowButton);
});
document.getElementById('refresh-ideas-btn')?.addEventListener('click', loadIdeas);
document.getElementById('refresh-contents-btn')?.addEventListener('click', loadContents);
document.getElementById('open-brand-dialog')?.addEventListener('click', openBrandDialog);
document.getElementById('brand-form')?.addEventListener('submit', (event) => {
    event.preventDefault();
    addBrand();
});
document.getElementById('brand-cancel-btn')?.addEventListener('click', () => {
    document.getElementById('brand-dialog')?.close();
});
document.getElementById('brand-refresh-btn')?.addEventListener('click', loadBrands);
document.getElementById('brand-include-archived')?.addEventListener('change', loadBrands);
document.getElementById('sched-refresh-btn')?.addEventListener('click', loadScheduler);
document.getElementById('sched-show-paused')?.addEventListener('change', (event) => {
    schedulerShowPaused = event.target.checked;
    loadScheduler();
});
document.getElementById('ideas-filter-btn').addEventListener('click', loadIdeas);
document.getElementById('contents-filter-btn').addEventListener('click', loadContents);
for (const id of ['ideas-search', 'ideas-batch', 'contents-search']) {
    document.getElementById(id).addEventListener('keydown', (event) => {
        if (event.key !== 'Enter') return;
        event.preventDefault();
        if (id.startsWith('ideas')) loadIdeas();
        else loadContents();
    });
}
for (const id of ['ideas-status', 'ideas-platform']) {
    document.getElementById(id).addEventListener('change', loadIdeas);
}
for (const id of ['contents-status', 'contents-platform', 'contents-latest-only']) {
    document.getElementById(id).addEventListener('change', loadContents);
}
document.getElementById('view-platforms').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-action]');
    if (!button) return;
    const platform = button.dataset.platform;
    if (button.dataset.action === 'connect') {
        connectPlatform(platform, button);
    } else if (button.dataset.action === 'refresh') {
        refreshPlatform(platform, button);
    } else if (button.dataset.action === 'remove') {
        removePlatform(platform, button);
    }
});
document.querySelectorAll('.nav-item[data-view]').forEach((button) => {
    button.addEventListener('click', () => switchView(button.dataset.view));
});
document.getElementById('nav-toggle').addEventListener('click', () => {
    const open = document.body.classList.toggle('nav-open');
    document.getElementById('nav-toggle').setAttribute('aria-expanded', String(open));
});
document.addEventListener('keydown', (event) => {
    if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
    const typing = event.target instanceof HTMLElement
        && (['INPUT', 'TEXTAREA', 'SELECT'].includes(event.target.tagName)
            || event.target.isContentEditable);
    if (event.key === 'Escape' && document.querySelector('dialog[open]')) return;
    if (event.key === 'Escape') {
        if (document.body.classList.contains('nav-open')) {
            document.body.classList.remove('nav-open');
            const toggle = document.getElementById('nav-toggle');
            toggle.setAttribute('aria-expanded', 'false');
            toggle.focus();
        }
        closeIdeaDetails();
        closeSchedulerDetails();
        return;
    }
    if (typing || document.querySelector('dialog[open]')) return;
    if (!document.getElementById('view-review').hidden && reviewKey(event)) {
        event.preventDefault();
        return;
    }
    if (event.key === 'n') {
        event.preventDefault();
        openIdeaDialog();
    } else if (event.key === '/') {
        const filter = document.querySelector('.view:not([hidden]) .filters');
        if (!filter) return;
        event.preventDefault();
        filter.querySelector('input[type="text"]')?.focus();
    } else if (event.key === 'j' || event.key === 'k') {
        if (document.getElementById('view-ideas').hidden) return;
        const rows = Array.from(document.querySelectorAll('#ideas-tbody [data-idea-role="disclosure"]'));
        if (!rows.length) return;
        event.preventDefault();
        const current = rows.indexOf(document.activeElement);
        let next;
        if (current === -1) next = event.key === 'j' ? 0 : rows.length - 1;
        else next = event.key === 'j'
            ? Math.min(current + 1, rows.length - 1)
            : Math.max(current - 1, 0);
        rows[next].focus();
        rows[next].scrollIntoView({ block: 'nearest' });
    }
});
async function clearSchedulerHalt(button, platform = null) {
    button.disabled = true;
    try {
        const response = await fetch('/api/schedule/clear-halt', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ platform }),
        });
        if (!response.ok) {
            const detail = await response.json().catch(() => ({}));
            throw new Error(detail.detail || `HTTP ${response.status}`);
        }
        await loadScheduler();
        refreshRail();
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: 'Clear halt failed', message: err.message });
    }
}

async function setSchedulerMode(mode, button) {
    if (mode === 'live' && !(await confirmAction({
        title: 'Switch to live?',
        message: 'Live mode publishes approved drafts when PUBLISH_ENABLED=true. Continue?',
        confirmLabel: 'Switch to live',
        danger: true,
    }))) {
        return;
    }
    button.disabled = true;
    try {
        const response = await fetch('/api/schedule/mode', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode }),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await loadScheduler();
        refreshRail();
    } catch (err) {
        await noticeAction({ title: 'Scheduler mode change failed', message: err.message });
    } finally {
        button.disabled = false;
    }
}

async function haltScheduler(button) {
    if (!(await confirmAction({
        title: 'Halt the scheduler?',
        message: 'Every publish is blocked immediately. Approved drafts stay queued until you clear the halt.',
        confirmLabel: 'Halt scheduler',
        danger: true,
    }))) {
        return;
    }
    button.disabled = true;
    try {
        const response = await fetch('/api/schedule/halt', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason: 'operator halted from the rail' }),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        await loadScheduler();
        refreshRail();
    } catch (err) {
        button.disabled = false;
        await noticeAction({ title: 'Halt failed', message: err.message });
    }
}

document.getElementById('clear-halt-btn').addEventListener('click', async (event) => {
    await clearSchedulerHalt(event.currentTarget);
});
document.getElementById('sched-clear-halt-btn')?.addEventListener('click', async (event) => {
    await clearSchedulerHalt(event.currentTarget);
});
document.getElementById('sched-halt-btn')?.addEventListener('click', async (event) => {
    await haltScheduler(event.currentTarget);
});
for (const button of document.querySelectorAll('[data-scheduler-mode]')) {
    button.addEventListener('click', () => {
        setSchedulerMode(button.dataset.schedulerMode, button);
    });
}

document.getElementById('review-refresh-btn')?.addEventListener('click', loadReview);
bindTimeline();
