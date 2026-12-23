// frontend/static/ideas_state.js
// State the Ideas modules share (approval notes, the open tab of a campaign's
// page, the idea a create asked to reveal) and the refresh they all call. It
// imports no other Ideas module: ideas.js registers the loaders, so actions can
// refresh the list without an import cycle.

import { openView } from './shared.js';

export const approvalNotes = new Map();

let tab = 'text'; // the open tab of a campaign's page
let createdIdeaToReveal = null;
let loaders = { loadIdeas: async () => {}, loadScheduler: async () => {} };

// Called once by ideas.js with the list loader and the scheduler loader.
export function registerIdeaLoaders(next) {
    loaders = { ...loaders, ...next };
}

export function reloadIdeas() {
    return loaders.loadIdeas();
}

export async function refreshIdeaSurface() {
    await Promise.all([loaders.loadScheduler(), loaders.loadIdeas()]);
}

const FILTERS = ['ideas-search', 'ideas-status', 'ideas-platform', 'ideas-category'];

export function clearIdeaFilters() {
    for (const id of FILTERS) document.getElementById(id).value = '';
}

export function pageTab() {
    return tab;
}

export function setPageTab(name) {
    tab = name;
}

// Open the page of the campaign (or single idea) with this id.
export function openIdeaPage(id, name = 'text') {
    tab = name;
    openView('ideas', { item: id });
}

export function revealCreatedIdea(ideaId) {
    createdIdeaToReveal = ideaId;
}

// The idea a successful create asked to open once its dialog closes; read once.
export function takeCreatedIdeaToReveal() {
    const ideaId = createdIdeaToReveal;
    createdIdeaToReveal = null;
    return ideaId;
}
