// frontend/static/topics.js
//
// The Topics view (plan Phase 7). "Research now" queues one run; the
// background worker reads the public feeds and groups them into topics. Every
// run is kept: the list on the left is the archive, the cards on the right are
// the selected run's topics, each with the items it cites. "Use topic" hands
// the topic to the New idea dialog (event `autonomedia:use-topic`).

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';

const SOURCE_LABELS = {
    google_news: 'Google News',
    google_trends: 'Google Trends',
    hacker_news: 'Hacker News',
    reddit: 'Reddit',
    mastodon: 'Mastodon',
    bluesky: 'Bluesky',
};
const SIGNAL_LABELS = {
    google_trends: 'searches',
    hacker_news: 'points',
    mastodon: 'uses today',
};
const POLL_MS = 3000;

let selectedRun = null;
let pollTimer = null;
let loadTicket = 0;

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function when(iso) {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    const minutes = Math.round((Date.now() - date.getTime()) / 60000);
    if (minutes < 1) return 'just now';
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 48) return `${hours} h ago`;
    return date.toLocaleDateString();
}

function stamp(iso) {
    const date = new Date(iso);
    return Number.isNaN(date.getTime()) ? String(iso || '') : date.toLocaleString([], {
        day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit',
    });
}

function safeLink(url, text) {
    if (!/^https?:\/\//i.test(url || '')) return el('span', text);
    const link = helped(el('a', text), 'topics.source');
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
}

function statusTone(status) {
    return { done: 'ok', partial: 'warn', failed: 'error', queued: 'muted', running: 'warn' }[status] || 'muted';
}

function sourceLine(stats) {
    const sources = stats?.sources || {};
    const parts = Object.entries(sources).map(([key, stat]) => {
        const name = SOURCE_LABELS[key] || key;
        if (!stat.ok) return `${name} failed`;
        if (stat.note) return `${name}: ${stat.note}`;
        return `${name} ${stat.items}`;
    });
    return parts.join(' · ');
}

function renderRuns(runs) {
    const list = document.getElementById('research-runs');
    list.replaceChildren();
    if (!runs.length) {
        list.append(el('li', 'No runs yet.', 'muted'));
        return;
    }
    for (const run of runs) {
        const item = el('li');
        const button = el('button', null, 'research-run');
        button.type = 'button';
        button.dataset.runId = run.id;
        if (run.id === selectedRun) button.setAttribute('aria-current', 'true');
        const status = el('span', run.status, 'status-value');
        status.dataset.tone = statusTone(run.status);
        button.append(
            el('span', stamp(run.created_at), 'research-run-when'),
            status,
            el('span', `${run.topic_count} topics`, 'muted'),
        );
        button.addEventListener('click', () => selectRun(run.id));
        item.append(button);
        list.append(item);
    }
}

function topicCard(topic) {
    const card = el('article', null, 'card topic-card');
    card.dataset.topicId = topic.id;
    card.append(el('h3', topic.title, 'topic-title'));
    if (topic.context) card.append(el('p', topic.context, 'topic-context'));

    const chips = el('div', null, 'topic-chips');
    for (const tag of topic.tags || []) chips.append(el('span', `#${tag}`, 'chip topic-tag'));
    for (const key of topic.brand_keys || []) {
        const chip = el('span', key, 'chip topic-brand');
        chip.title = 'Brand in the ledger, matched in the sources';
        chips.append(chip);
    }
    if (chips.childElementCount) card.append(chips);

    const sources = el('ul', null, 'topic-sources');
    for (const item of topic.items || []) {
        const row = el('li');
        const signal = item.signal != null && SIGNAL_LABELS[item.source]
            ? ` · ${Math.round(item.signal).toLocaleString()} ${SIGNAL_LABELS[item.source]}` : '';
        const meta = `${SOURCE_LABELS[item.source] || item.source}${item.published_at ? ` · ${when(item.published_at)}` : ''}${signal}`;
        row.append(el('span', meta, 'topic-source-meta'), safeLink(item.url, item.title));
        sources.append(row);
    }
    card.append(sources);

    if (topic.ideas?.length) {
        const related = el('p', null, 'muted topic-ideas');
        related.append('Related ideas: ', topic.ideas.map((idea) => idea.topic).join(' · '));
        card.append(related);
    }

    const actions = el('div', null, 'topic-actions');
    const use = helped(el('button', 'Use topic', 'primary'), 'topics.use');
    use.type = 'button';
    use.setAttribute('aria-label', `Use topic ${topic.title}`);
    use.addEventListener('click', () => {
        document.dispatchEvent(new CustomEvent('autonomedia:use-topic', { detail: topic }));
    });
    actions.append(use);
    if (topic.used) actions.append(el('span', `used in ${topic.used} idea${topic.used === 1 ? '' : 's'}`, 'muted'));
    card.append(actions);
    return card;
}

function renderRun(run) {
    const meta = document.getElementById('topics-run-meta');
    const list = document.getElementById('topics-list');
    list.replaceChildren();
    if (!run) {
        meta.textContent = 'Press Research now to read the sources. Nothing is posted.';
        return;
    }
    const method = run.method === 'model' ? 'grouped by the model' : run.method === 'code' ? 'grouped by shared words' : '';
    const parts = [
        `Run ${run.id} · ${stamp(run.created_at)} · ${run.status}`,
        method,
        `${run.item_count} items`,
        run.unclustered ? `${run.unclustered} in no topic` : '',
    ].filter(Boolean);
    meta.textContent = parts.join(' · ');
    const sources = sourceLine(run.source_stats);
    if (sources) meta.append(el('br'), sources);
    if (run.source_stats?.note) meta.append(el('br'), run.source_stats.note);
    if (run.error) meta.append(el('br'), run.error);
    if (run.status === 'queued' || run.status === 'running') {
        list.append(el('p', run.status === 'queued'
            ? 'Waiting for the background worker…' : 'Reading sources and grouping topics…', 'muted'));
        return;
    }
    if (!run.topics.length) {
        list.append(el('p', 'No topics in this run.', 'muted'));
        return;
    }
    for (const topic of run.topics) list.append(topicCard(topic));
}

async function selectRun(runId) {
    selectedRun = runId;
    for (const button of document.querySelectorAll('.research-run')) {
        if (Number(button.dataset.runId) === runId) button.setAttribute('aria-current', 'true');
        else button.removeAttribute('aria-current');
    }
    const ticket = ++loadTicket;
    try {
        const run = await getJSON(`/api/research/runs/${runId}`);
        if (ticket === loadTicket) renderRun(run);
    } catch (err) {
        if (ticket === loadTicket) document.getElementById('topics-run-meta').textContent = err.message;
    }
}

function schedulePoll(active) {
    clearTimeout(pollTimer);
    pollTimer = null;
    if (active && !document.getElementById('view-topics').hidden) {
        pollTimer = setTimeout(() => loadTopics({ keepSelection: true }), POLL_MS);
    }
}

export async function loadTopics({ keepSelection = false } = {}) {
    const summary = document.getElementById('topics-summary');
    try {
        const [{ runs }, sources] = await Promise.all([
            getJSON('/api/research/runs'),
            getJSON('/api/research/sources'),
        ]);
        const on = sources.sources.filter((source) => source.enabled).map((source) => source.label);
        const terms = sources.terms.length ? `watching ${sources.terms.join(', ')}` : 'no watch terms or brands yet';
        document.getElementById('topics-sources').textContent =
            `${on.length ? on.join(' · ') : 'No source switched on'} — ${terms}. Change them in Setup → Settings.`;
        const active = runs.find((run) => run.status === 'queued' || run.status === 'running');
        document.getElementById('research-run-btn').disabled = Boolean(active) || !on.length;
        summary.textContent = active
            ? `Run ${active.id} is ${active.status}${sources.worker ? '' : ' — the background worker is not running in this process'}.`
            : runs.length ? `${runs.length} run${runs.length === 1 ? '' : 's'} kept.` : 'No research yet.';
        if (!keepSelection || !runs.some((run) => run.id === selectedRun)) {
            selectedRun = runs[0]?.id ?? null;
        }
        renderRuns(runs);
        if (selectedRun != null) await selectRun(selectedRun);
        else renderRun(null);
        schedulePoll(Boolean(active));
    } catch (err) {
        summary.textContent = `Could not load topics: ${err.message}`;
    }
}

async function startResearch(button) {
    button.disabled = true;
    try {
        const { run } = await sendJSON('POST', '/api/research/runs');
        selectedRun = run.id;
        await loadTopics({ keepSelection: true });
    } catch (err) {
        document.getElementById('topics-summary').textContent = err.message;
        button.disabled = false;
    }
}

export function bindTopics() {
    const button = document.getElementById('research-run-btn');
    button?.addEventListener('click', () => startResearch(button));
}
