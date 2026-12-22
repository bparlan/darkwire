// frontend/static/views.js
// Which section is on screen, and loading it when it opens.

import { loadReview } from './review.js';
import { loadSettings } from './settings.js';
import { loadTimeline } from './timeline.js';
import { loadTopics } from './topics.js';
import { loadStats } from './stats.js';
import { loadInbox } from './inbox.js';
import { loadSuggestions } from './suggestions.js';
import { loadChat } from './chat.js';
import { loadConnections } from './platforms.js';
import { loadScheduler } from './scheduler.js';
import { loadContents } from './contents.js';
import { loadBrands } from './brands.js';
import { loadPolicyIdeas } from './idea_form.js';

// Sidebar navigation: swap views without a page reload.
export const VIEW_NAMES = ['ideas', 'topics', 'contents', 'review', 'inbox', 'suggestions', 'chat', 'brands', 'platforms', 'scheduler', 'timeline', 'stats', 'settings'];

export function switchView(viewName) {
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
    } else if (viewName === 'suggestions') {
        loadSuggestions();
    } else if (viewName === 'chat') {
        loadChat();
    } else if (viewName === 'timeline') {
        loadTimeline();
    } else if (viewName === 'stats') {
        loadStats();
    } else if (viewName === 'settings') {
        loadSettings();
        loadPolicyIdeas();
    }
}
