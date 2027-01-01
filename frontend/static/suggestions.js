// frontend/static/suggestions.js
//
// The Suggestions view (M29): setup progress, quests and the scorecard
// (M29S2) below the suggestion cards (M29S1): cards that rules derived from the operator's own
// posts of the last 90 days. Each card proposes one change and shows the
// numbers and posts behind it. Accept runs that one change; Dismiss hides the
// card until its proposal changes. No card posts or approves anything.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { PLATFORM_LABELS } from './shared.js';

const RECHECK_MS = 5000;

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function label(platform) {
    return PLATFORM_LABELS[platform] || platform;
}

function safeLink(url, text) {
    if (!/^https?:\/\//i.test(url || '')) return el('span', text);
    const link = el('a', text);
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
}

function setNavCount(count) {
    const metric = document.getElementById('status-suggestions');
    if (!metric || count == null) return;
    metric.textContent = String(count);
    metric.dataset.tone = count ? 'warn' : 'muted';
}

function say(text, tone) {
    const summary = document.getElementById('suggestions-summary');
    summary.textContent = text;
    summary.dataset.tone = tone || 'muted';
}

function proposal(card) {
    const input = card.input || {};
    if (card.action === 'settings.set') return `Set ${input.key} to “${input.value}”`;
    if (card.action === 'settings.set_hint') {
        return `Set the ${label(input.platform)} rewrite note to “${input.note}”`;
    }
    if (card.action === 'brands.add') {
        return `Add ${input.username} on ${label(input.platform)} to brand “${input.display_name || input.key}”`;
    }
    return `${card.action} ${JSON.stringify(input)}`;
}

function evidenceList(card) {
    const evidence = card.evidence || {};
    const box = el('details', null, 'suggestion-evidence');
    box.append(helped(el('summary', 'Why'), 'suggest.why'));
    const facts = el('ul');
    for (const block of evidence.blocks || []) {
        facts.append(el('li', `${block.window}: ${block.posts} posts, ${block.engagement} likes, reposts and replies`));
    }
    if (evidence.current) facts.append(el('li', `Now: ${evidence.current}`));
    if (evidence.mentions) facts.append(el('li', `Mentioned in ${evidence.mentions} posts`));
    if (facts.children.length) box.append(facts);
    const examples = el('ol', null, 'suggestion-examples');
    for (const post of evidence.examples || []) {
        const item = el('li');
        item.append(el('span', `${label(post.platform)} · ${new Date(post.posted_at).toLocaleString()} `, 'muted'));
        item.append(helped(safeLink(post.url, 'open'), 'any.post'));
        item.append(el('p', post.text, 'suggestion-text'));
        examples.append(item);
    }
    if (examples.children.length) box.append(examples);
    return box;
}

function decideButton(text, card, verb, primary) {
    const button = helped(el('button', text, primary ? 'primary' : ''), `suggest.${verb}`);
    button.type = 'button';
    button.addEventListener('click', async () => {
        button.disabled = true;
        try {
            await sendJSON('POST', `/api/suggestions/${card.id}/${verb}`, {});
            say(verb === 'accept' ? `Done: ${proposal(card)}.` : 'Dismissed until the data changes.', 'ok');
            await loadSuggestions({ keepSummary: true });
        } catch (err) {
            button.disabled = false;
            say(err.message, 'error');
        }
    });
    return button;
}

function cardItem(card) {
    const row = el('li', null, 'suggestion');
    row.dataset.cardId = String(card.id);
    const head = el('div', null, 'inbox-head');
    head.append(el('span', card.platform ? label(card.platform) : 'All platforms', 'inbox-platform'));
    row.append(head, el('h3', card.title, 'suggestion-title'), el('p', card.detail, 'muted'));
    row.append(el('p', proposal(card), 'suggestion-change'), evidenceList(card));
    const actions = el('div', null, 'inbox-actions');
    actions.append(decideButton('Accept', card, 'accept', true), decideButton('Dismiss', card, 'dismiss', false));
    row.append(actions);
    return row;
}

function renderReads(reads) {
    const list = document.getElementById('suggestions-sources');
    const entries = Object.entries(reads || {});
    if (!entries.length) {
        list.replaceChildren(el('li', 'No connected platform can be read yet (any API platform but X, LinkedIn and Facebook can).', 'muted'));
        return;
    }
    list.replaceChildren(...entries.map(([platform, read]) => {
        const item = el('li');
        item.append(el('strong', label(platform)), ' ');
        if (!read) {
            item.append(el('span', 'not read yet', 'muted'));
            return item;
        }
        item.append(el('span', `read ${new Date(read.at).toLocaleString()}, ${read.stored} posts`, 'muted'));
        for (const error of read.errors || []) item.append(el('span', error, 'engagement-error'));
        return item;
    }));
}

const LEVEL_LABELS = { observe: 'Observe', draft: 'Draft', rehearse: 'Rehearse', live: 'Live' };

// The platforms that are off: one line, for no step matters there until they are on.
function offLines(lines) {
    const off = lines.filter((line) => !line.on);
    const names = (connected) => off.filter((line) => line.connected === connected).map((line) => label(line.platform)).join(', ');
    return [
        ['Turned off, but connected', names(true)],
        ['Turned off and not connected', names(false)],
    ].filter(([, who]) => who).map(([what, who]) => {
        const item = el('li', null, 'progress-line progress-off');
        item.append(el('strong', `${what}: `), el('span', who, 'muted'));
        return item;
    });
}

function ladderLine(line) {
    const item = el('li', null, 'progress-line');
    item.dataset.platform = line.platform;
    const head = el('div', null, 'inbox-head');
    const facts = [
        line.level ? `Level: ${LEVEL_LABELS[line.level] || line.level}` : 'Not connected',
        `${line.done} of ${line.steps.length}`,
        line.steps[0].detail, // what "Connected" rests on: the last check, or what is missing
    ];
    head.append(el('strong', label(line.platform)), el('span', facts.filter(Boolean).join(' · '), 'muted'));
    const steps = el('div', null, 'progress-steps');
    for (const step of line.steps) {
        const chip = el('span', `${step.done ? '✓' : '○'} ${step.label}`, `progress-step${step.done ? ' progress-step--done' : ''}`);
        chip.title = `${step.detail} — ${step.unlocks}`;
        steps.append(chip);
    }
    item.append(head, steps);
    const next = line.steps.find((step) => step.key === line.next);
    item.append(el('p', next ? `Next: ${next.label}. Unlocks: ${next.unlocks}` : 'Every step done.', 'progress-next'));
    return item;
}

function questItem(quest) {
    const item = el('li', null, 'inbox-item');
    item.dataset.questId = quest.id;
    item.append(el('p', quest.title, 'inbox-text'));
    const how = quest.action ? `Work it: ${quest.action} ${JSON.stringify(quest.input)}` : `Worked by ${quest.worked_by}`;
    item.append(el('p', how, 'muted'));
    return item;
}

function scoreRow(scope) {
    const row = el('tr');
    const pct = scope.unchanged_pct == null ? '·' : `${scope.unchanged_pct}%`;
    for (const value of [scope.origin, label(scope.platform), scope.kind, scope.reviewed, pct, scope.edited, scope.rejected, scope.band_name, scope.next]) {
        row.append(el('td', value));
    }
    return row;
}

const WEEK_STATES = { kept: '●', grace: '◐', missed: '○', running: '…' };
const RECAP_LABELS = { posts: 'Posts', engagement: 'Likes, reposts and replies', replies_read: 'Replies read' };

function renderWeek(streak, recap) {
    const weeks = streak.weeks || [];
    document.getElementById('progress-streak').textContent = weeks.length
        ? `Posting streak: ${streak.current} ${streak.current === 1 ? 'week' : 'weeks'} (best ${streak.best})`
          + (streak.grace_weeks ? `, ${streak.grace_weeks} on a break or halt` : '')
        : 'No streak yet: it starts with your first published post.';
    document.getElementById('progress-weeks').replaceChildren(...[...weeks].reverse().map((week) => {
        const chip = el('li', `${WEEK_STATES[week.state] || ''} ${week.start.slice(5)}`, `progress-step${week.state === 'kept' ? ' progress-step--done' : ''}`);
        chip.title = `${week.state}: ${week.posts} posts`;
        return chip;
    }));
    const head = document.getElementById('progress-recap-head');
    const list = document.getElementById('progress-recap');
    if (!recap.numbers) {
        head.textContent = '';
        list.replaceChildren();
        return;
    }
    head.textContent = `Week of ${recap.week_start} against your ${recap.baseline_days}-day weekly average`;
    list.replaceChildren(...Object.entries(recap.numbers).map(([name, value]) => {
        const delta = value.delta_pct == null ? '' : ` (${value.delta_pct >= 0 ? '+' : ''}${value.delta_pct}%)`;
        return el('li', `${RECAP_LABELS[name] || name}: ${value.week} vs ${value.baseline}${delta}`);
    }));
    if (recap.suggestion) list.append(el('li', `One suggestion: ${recap.suggestion.title}`, 'muted'));
}

async function loadProgress() {
    try {
        const data = await getJSON('/api/progress');
        renderWeek(data.streak || {}, data.recap || {});
        for (const id of ['progress-week-card', 'progress-setup-card', 'progress-quests-card']) {
            document.getElementById(id).hidden = !data.show_progress;
        }
        document.getElementById('progress-ladder').replaceChildren(
            ...(data.ladder || []).filter((line) => line.on).map(ladderLine),
            ...offLines(data.ladder || []),
        );
        const quests = data.quests || [];
        document.getElementById('progress-quests').replaceChildren(
            ...(quests.length ? quests.map(questItem) : [el('li', 'No quests open.', 'muted')]),
        );
        const scopes = data.scorecard || [];
        const body = document.getElementById('progress-scorecard');
        if (!scopes.length) {
            const empty = el('tr');
            const cell = el('td', 'No reviewed drafts with a known origin yet.', 'muted');
            cell.colSpan = 9;
            empty.append(cell);
            body.replaceChildren(empty);
        } else {
            body.replaceChildren(...scopes.map(scoreRow));
        }
    } catch (err) {
        say(`Progress failed to load: ${err.message}`, 'error');
    }
}

export async function loadSuggestions(options = {}) {
    loadProgress();
    try {
        const data = await getJSON('/api/suggestions');
        renderReads(data.reads);
        const cards = data.suggestions || [];
        setNavCount(cards.length);
        if (!options.keepSummary) {
            say(cards.length ? `${cards.length} open` : 'Nothing to suggest right now.', cards.length ? 'warn' : 'muted');
        }
        document.getElementById('suggestions-list').replaceChildren(...cards.map(cardItem));
        document.getElementById('suggestions-card').hidden = !cards.length;
    } catch (err) {
        say(`Suggestions failed to load: ${err.message}`, 'error');
    }
}

export function bindSuggestions() {
    const button = document.getElementById('suggestions-read');
    button?.addEventListener('click', async () => {
        button.disabled = true;
        try {
            const result = await sendJSON('POST', '/api/suggestions/read', {});
            if (!result.queued.length) {
                say('No connected platform can be read yet.', 'muted');
                button.disabled = false;
                return;
            }
            say(result.worker
                ? `Reading ${result.queued.map(label).join(', ')}…`
                : 'Queued; the worker runs only under `just start`.', 'muted');
            setTimeout(() => { loadSuggestions(); button.disabled = false; }, RECHECK_MS);
        } catch (err) {
            button.disabled = false;
            say(err.message, 'error');
        }
    });
}
