// frontend/static/views.js
//
// Which view is on screen (M37S1). Five pages in the menu; a page has one or
// more tabs, and a tab is one view with its own address (#review). Opening a
// view adds a history entry, so Back works, and a reload stays where it was.

import { loadReview } from './review.js';
import { loadSettings } from './settings.js';
import { loadTimeline } from './timeline.js';
import { loadToday } from './today.js';
import { loadTopics } from './topics.js';
import { loadStats } from './stats.js';
import { loadInbox } from './inbox.js';
import { loadSuggestions } from './suggestions.js';
import { loadChat } from './chat.js';
import { loadConnections } from './platforms.js';
import { loadScheduler } from './scheduler.js';
import { loadContents } from './contents.js';
import { loadBrands } from './brands.js';
import { loadCategories } from './categories.js';

// Menu entry → its tabs, the first one opens. The tabs' names are in index.html.
export const PAGES = {
    today: ['today', 'review', 'suggestions', 'chat'],
    library: ['ideas', 'contents', 'topics', 'brands'],
    calendar: ['scheduler', 'timeline', 'stats'],
    inbox: ['inbox'],
    setup: ['platforms', 'settings'],
};
const START = 'today';
const PAGE_OF = new Map(Object.entries(PAGES).flatMap(([page, views]) => views.map((view) => [view, page])));

// What a view reads when it opens. Ideas load at the start and after changes.
const LOADERS = {
    today: () => loadToday(),
    review: loadReview,
    suggestions: loadSuggestions,
    chat: loadChat,
    contents: loadContents,
    topics: loadTopics,
    brands: loadBrands,
    scheduler: loadScheduler,
    timeline: () => loadTimeline(),
    stats: loadStats,
    inbox: loadInbox,
    platforms: loadConnections,
    settings: () => Promise.all([loadSettings(), loadCategories()]),
};

let shown = null;

function mark(button, current) {
    if (current) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
}

function show(view) {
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
    document.title = view === START ? 'Darkwire' : `${tab || 'Inbox'} · Darkwire`;
    document.body.classList.remove('nav-open');
    document.getElementById('nav-toggle').setAttribute('aria-expanded', 'false');
    const moved = shown !== view;
    shown = view;
    if (moved) document.getElementById('main-content').scrollTop = 0;
    return Promise.resolve(LOADERS[view]?.());
}

// Open a view; the promise settles when it has read what it shows.
export function switchView(view) {
    if (!PAGE_OF.has(view)) return Promise.resolve();
    if (location.hash !== `#${view}`) history.pushState(null, '', `#${view}`);
    return show(view);
}

function viewInAddress() {
    const name = location.hash.slice(1);
    return PAGE_OF.has(name) ? name : null;
}

// Open what the address names, and follow Back, Forward and typed addresses.
export function startViews() {
    show(viewInAddress() || START);
    window.addEventListener('popstate', () => {
        const view = viewInAddress() || (location.hash ? null : START);
        if (view && view !== shown) show(view); // "#main-content" is the skip link
    });
}
