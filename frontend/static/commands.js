// frontend/static/commands.js
//
// What the command box can find (M39S2): pages, campaigns, platforms, everyday
// commands and settings. A command presses the button that already exists or
// calls the function behind it, so it asks, undoes and refuses the same way.
// Approving is not here: Review shows the text first.

import { getJSON } from './api.js';
import { changeIdeas, openBulkDialog } from './bulk.js';
import { chatEnabled, openChat } from './chat.js';
import { reviewIdea } from './idea_actions.js';
import { openIdeaDialog } from './idea_form.js';
import { openIdeaPage } from './ideas_state.js';
import { categoryText, coverage, groupIdeas, groupStatus, ideaIds, nextTodo, pausedCount } from './library_rows.js';
import { switchPlatform } from './platforms.js';
import { SETTING_WORDS } from './settings.js';
import { STATUS_LABELS, openView } from './shared.js';
import { PAGES, switchView } from './views.js';
import { writeDrafts } from './writing.js';

// Same page size as the Library list.
const IDEAS_LIMIT = 500;
const MAX_RESULTS = 12;
const EXCERPT_CHARS = 80;
const MODE_SETTING = 'scheduler_mode'; // the mode has commands of its own

// Earlier and everyday names of the pages, so nothing has to be relearned.
const PAGE_WORDS = {
    today: 'overview start home next posts needs you',
    review: 'approve reject decide queue waiting drafts',
    suggestions: 'progress quests recap streak trust cards',
    ideas: 'library campaigns list',
    notes: 'thoughts inbox private write down',
    articles: 'write blog post essay draft markdown website',
    site: 'website blog articles essays my posts',
    contents: 'contents drafts versions',
    topics: 'hot topics research news',
    brands: 'brand ledger mentions handles hashtags',
    week: 'calendar schedule plan move time posts days',
    scheduler: 'queue halt mode gates',
    history: 'timeline past events problems log',
    results: 'stats statistics numbers engagement what worked likes',
    inbox: 'replies mentions comments',
    platforms: 'connections connect accounts sign in sessions',
    audiences: 'readers audience tone rewrite prompt',
    categories: 'frequency rhythm how often fit #ad',
    settings: 'defaults limits options advanced',
};
const PAGE_NAMES = { today: 'Today', library: 'Library', calendar: 'Calendar', inbox: 'Inbox', setup: 'Setup' };

let rail = {}; // the left panel's last poll: mode and halt

function press(id) {
    document.getElementById(id).click();
}

function pageEntries() {
    return Object.entries(PAGES).flatMap(([page, views]) => views.map((view) => {
        const label = document.querySelector(`#page-tabs [data-view="${view}"] .nav-label`)?.textContent;
        const title = view === 'today' ? 'Today' : label || PAGE_NAMES[page];
        return {
            kind: 'Page',
            title,
            detail: title === PAGE_NAMES[page] ? '' : `in ${PAGE_NAMES[page]}`,
            words: PAGE_WORDS[view] || '',
            start: true,
            run: () => switchView(view),
        };
    }));
}

function modeEntries() {
    const now = rail.mode?.value;
    return [
        ['off', 'Mode: Off', 'scheduler stop'],
        ['dry', 'Mode: Rehearsal', 'scheduler dry test'],
        ['live', 'Mode: Live', 'scheduler start on real posting'],
    ].filter(([mode]) => mode !== now).map(([mode, title, words]) => ({
        kind: 'Command',
        title,
        words,
        run: () => document.querySelector(`[data-scheduler-mode="${mode}"]`).click(),
    }));
}

function commandEntries() {
    const halted = Boolean(rail.scheduler?.halted);
    const command = (title, words, run) => ({ kind: 'Command', title, words, run });
    return [
        command('New idea', 'add create write text post', () => openIdeaDialog()),
        command('New note', 'add write keep thought', async () => {
            await switchView('notes');
            document.getElementById('note-input').focus();
        }),
        ...(chatEnabled() ? [command('Open Chat', 'ask question ai', () => openChat())] : []),
        ...modeEntries(),
        halted
            ? command('Clear the halt', 'resume scheduler continue', () => press('sched-clear-halt-btn'))
            : command('Halt the scheduler', 'stop everything emergency block', () => press('sched-halt-btn')),
        command('Check for new replies', 'inbox refresh read mentions', async () => {
            await switchView('inbox');
            press('inbox-refresh');
        }),
        command('Research hot topics', 'run news find', async () => {
            await switchView('topics');
            press('research-run-btn');
        }),
    ];
}

function platformEntries(rows) {
    return rows.filter((row) => row.connectable !== false).flatMap((row) => {
        const name = row.label || row.platform;
        const words = `${row.platform} platform`;
        const found = [{
            kind: 'Platform',
            title: name,
            detail: row.on === false ? 'off' : '',
            words,
            run: () => openView('platforms', { platform: row.platform }),
        }];
        if (typeof row.on === 'boolean') {
            found.push({
                kind: 'Command',
                title: `Turn ${name} ${row.on ? 'off' : 'on'}`,
                words: `${words} switch ${row.on ? 'disable' : 'enable'}`,
                verbs: row.on ? ['turn', 'switch', 'off', 'disable'] : ['turn', 'switch', 'on', 'enable'],
                run: () => switchPlatform(row.platform, name, !row.on),
            });
        }
        return found;
    });
}

function campaignEntries(ideas, campaigns) {
    return groupIdeas(ideas, campaigns).flatMap((group) => {
        const ids = ideaIds(group);
        const paused = pausedCount(group);
        const words = [...ids, ...group.ideas.map((idea) => idea.topic)].join(' ');
        const status = groupStatus(group);
        // Two ideas can share a name; their first words tell them apart.
        const [first] = group.ideas;
        const about = ids.length > 1 ? `${ids.length} texts` : String(first.base_content || '').slice(0, EXCERPT_CHARS);
        const command = (title, verbs, run) => ({
            kind: 'Command', title: `${title} ${group.name}`, detail: about, words: `${words} ${verbs.join(' ')}`, verbs, run,
        });
        const { drafted, targets } = coverage(group);
        const found = [{
            kind: ids.length > 1 ? 'Campaign' : 'Idea',
            title: group.name,
            detail: [categoryText(group), STATUS_LABELS[status] || status, about].join(' · '),
            words,
            text: group.ideas.map((idea) => idea.base_content).join(' '),
            run: () => openIdeaPage(group.key),
        }];
        const todo = nextTodo(group);
        if (todo.what === 'review') found.push(command('Review', ['review'], () => reviewIdea(todo.idea)));
        if (drafted < targets) {
            const missing = group.ideas.filter((idea) => Number(idea.coverage?.drafted || 0) < Number(idea.coverage?.targets || 0));
            found.push(command('Write drafts for', ['write', 'drafts', 'generate'], () => Promise.all(missing.map((idea) => writeDrafts(idea.id)))));
        }
        found.push(command('Change', ['change', 'edit', 'frequency', 'category'], () => openBulkDialog(ids, group.name)));
        if (paused < ids.length) found.push(command('Pause', ['pause', 'stop'], () => changeIdeas(ids, { paused: true }, `${group.name} paused`)));
        if (paused) found.push(command('Resume', ['resume', 'continue', 'unpause'], () => changeIdeas(ids, { paused: false }, `${group.name} resumed`)));
        found.push(command('Archive', ['archive', 'remove', 'delete'], () => changeIdeas(ids, { archived: true }, `${group.name} archived`)));
        return found;
    });
}

function settingEntries(rows) {
    return rows.filter((row) => row.key !== MODE_SETTING).map((row) => ({
        kind: 'Setting',
        title: row.label,
        detail: row.place === 'platforms' ? 'on each platform card' : row.group,
        words: `${row.key.replaceAll('_', ' ')} ${row.group} ${SETTING_WORDS[row.key] || ''}`,
        text: row.help,
        run: () => (row.place === 'platforms' ? switchView('platforms') : switchView('settings', row.key)),
    }));
}

const read = { ideas: [], campaigns: [], platforms: [], settings: [] };

// Read what the entries are made of; `arrived` is told after each part, and a
// part that fails keeps its last answer.
export async function readEntries(arrived) {
    const part = async (name, url, pick = (data) => data) => {
        try {
            read[name] = pick(await getJSON(url));
        } catch {
            return;
        }
        arrived();
    };
    await Promise.all([
        part('ideas', `/api/ideas?limit=${IDEAS_LIMIT}`),
        part('campaigns', '/api/campaigns', (data) => data.campaigns),
        part('platforms', '/api/connections'),
        part('settings', '/api/settings', (data) => data.settings),
    ]);
}

export function entries() {
    return [
        ...pageEntries(),
        ...campaignEntries(read.ideas, read.campaigns),
        ...commandEntries(),
        ...platformEntries(read.platforms),
        ...settingEntries(read.settings),
    ];
}

function plain(text) {
    return String(text || '').toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
}

function wordsOf(text) {
    return plain(text).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
}

// How well one entry fits what was typed: 0 is not at all, more is better. A
// page's other name counts like its own; a setting never beats a page by its
// first word alone.
function score(entry, typed, terms) {
    const title = wordsOf(entry.title);
    const words = wordsOf(entry.words);
    const starts = (list, term) => list.some((word) => word.startsWith(term));
    // A verb needs its object: "pause" alone would list every campaign.
    if (entry.verbs && (terms.length < 2 || !terms.some((term) => term.length > 1 && starts(entry.verbs, term)))) return 0;
    if (plain(entry.title) === typed) return 100;
    let total = entry.kind !== 'Setting' && plain(entry.title).startsWith(typed) ? 40 : 0;
    for (const term of terms) {
        if (title.includes(term)) total += 12;
        else if (starts(title, term)) total += 10;
        else if (words.includes(term)) total += entry.start ? 30 : 7;
        else if (starts(words, term)) total += 5;
        else if (term.length > 2 && plain(entry.text).includes(term)) total += 1;
        else return 0;
    }
    return total;
}

// The entries for what was typed, best first; ties keep the order of `all`.
export function find(all, text) {
    const typed = plain(text).trim();
    const terms = wordsOf(typed);
    const found = terms.length
        ? all.map((entry) => ({ entry, points: score(entry, typed, terms) }))
            .filter(({ points }) => points)
            .sort((a, b) => b.points - a.points)
            .slice(0, MAX_RESULTS)
            .map(({ entry }) => entry)
        : all.filter((entry) => entry.start);
    if (terms.length && chatEnabled()) {
        found.push({ kind: 'Chat', title: `Ask Chat: ${text.trim()}`, run: () => openChat(text.trim()) });
    }
    return found;
}

export function bindCommands() {
    document.addEventListener('autonomedia:rail', (event) => {
        rail = event.detail;
    });
}
