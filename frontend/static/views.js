// frontend/static/views.js
//
// Which view is on screen (M37S1). Five pages in the menu; a page has one or
// more tabs, and a tab is one view with its own address (#review). Opening a
// view adds a history entry, so Back works, and a reload stays where it was.
// After a slash the address names one item of the view (#ideas/<campaign>).

import { loadReview } from './review.js';
import { loadSettings, showSetting } from './settings.js';
import { loadCalendar } from './calendar.js';
import { loadHistory } from './history.js';
import { loadToday } from './today.js';
import { loadTopics } from './topics.js';
import { loadResults } from './results.js';
import { loadInbox } from './inbox.js';
import { loadSuggestions } from './suggestions.js';
import { loadConnections } from './platforms.js';
import { loadScheduler } from './scheduler.js';
import { loadContents } from './contents.js';
import { loadBrands } from './brands.js';
import { loadAudiences } from './audiences.js';
import { loadCategories } from './categories.js';
import { loadNotes } from './notes.js';
import { loadArticles } from './articles.js';
import { loadSite } from './site_posts.js';
import { showIdeas } from './ideas.js';
import { openView } from './shared.js';

// Menu entry → its tabs, the first one opens. The tabs' names are in index.html.
export const PAGES = {
    today: ['today', 'review', 'suggestions'],
    library: ['ideas', 'notes', 'articles', 'site', 'contents', 'topics', 'brands'],
    calendar: ['week', 'scheduler', 'history', 'results'],
    inbox: ['inbox'],
    setup: ['platforms', 'audiences', 'categories', 'settings'],
};
const START = 'today';
// Pages that got another name; bookmarks still open them (M40S2).
const RENAMED = { timeline: 'history', stats: 'results' };
const PAGE_OF = new Map(Object.entries(PAGES).flatMap(([page, views]) => views.map((view) => [view, page])));

// What a view reads when it opens. The ideas themselves load at the start and
// after changes.
const LOADERS = {
    today: () => loadToday(),
    review: () => loadReview(),
    suggestions: () => loadSuggestions(),
    ideas: showIdeas,
    notes: (id) => loadNotes(id),
    articles: (id) => loadArticles(id),
    site: () => loadSite(),
    contents: () => loadContents(),
    topics: () => loadTopics(),
    brands: () => loadBrands(),
    week: () => loadCalendar(),
    scheduler: () => loadScheduler(),
    history: () => loadHistory(),
    results: () => loadResults(),
    inbox: (id) => loadInbox(id),
    platforms: () => loadConnections(),
    audiences: () => loadAudiences(),
    categories: () => loadCategories(),
    settings: async (key) => {
        await loadSettings();
        if (key) showSetting(key);
    },
};

// Views a change made elsewhere must not read again: a review in progress would
// lose its place, an article or audience its text; the ideas refresh by themselves.
const KEEP_AS_IS = new Set(['review', 'ideas', 'articles', 'audiences']);

let shown = null; // the address on screen, without its #

function mark(button, current) {
    if (current) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
}

function show(address) {
    const [view, item = ''] = address.split('/');
    const page = PAGE_OF.get(view);
    for (const name of PAGE_OF.keys()) {
        document.getElementById(`view-${name}`).hidden = name !== view;
    }
    for (const button of document.querySelectorAll('.nav-item[data-open]')) {
        mark(button, button.dataset.open === page);
    }
    const tabs = document.getElementById('page-tabs');
    tabs.hidden = PAGES[page].length < 2;
    for (const tab of tabs.querySelectorAll('[data-view]')) {
        tab.hidden = tab.dataset.page !== page;
        mark(tab, tab.dataset.view === view);
    }
    const tab = tabs.querySelector(`[data-view="${view}"] .nav-label`)?.textContent;
    document.title = view === START ? 'ownwire' : `${tab || 'Inbox'} · ownwire`;
    document.body.classList.remove('nav-open');
    document.getElementById('nav-toggle').setAttribute('aria-expanded', 'false');
    const moved = shown !== address;
    shown = address;
    if (moved) document.getElementById('main-content').scrollTop = 0;
    return Promise.resolve(LOADERS[view]?.(decodeURIComponent(item)));
}

// Open a view, or one item of it; settles when it has read what it shows.
export function switchView(view, item = '') {
    if (!PAGE_OF.has(view)) return Promise.resolve();
    const address = item ? `${view}/${encodeURIComponent(item)}` : view;
    if (location.hash !== `#${address}`) history.pushState(null, '', `#${address}`);
    return show(address);
}

// Something changed beside the page (a confirmed chat proposal): read it again.
export async function refreshView() {
    const [view] = shown.split('/');
    if (!KEEP_AS_IS.has(view)) await LOADERS[view]?.('');
}

function viewInAddress() {
    const address = location.hash.slice(1);
    return PAGE_OF.has(address.split('/')[0]) ? address : null;
}

// Chat was a page until M39S2; its address now opens the drawer on Today.
function openOldChat() {
    if (location.hash !== '#chat') return;
    history.replaceState(null, '', `#${START}`);
    openView('chat');
}

function followRenamed() {
    const name = RENAMED[location.hash.slice(1)];
    if (name) history.replaceState(null, '', `#${name}`);
}

// Open what the address names, and follow Back, Forward and typed addresses.
export function startViews() {
    openOldChat();
    followRenamed();
    show(viewInAddress() || START);
    window.addEventListener('popstate', () => {
        openOldChat();
        followRenamed();
        const view = viewInAddress() || (location.hash ? null : START);
        if (view && view !== shown) show(view); // "#main-content" is the skip link
    });
}
