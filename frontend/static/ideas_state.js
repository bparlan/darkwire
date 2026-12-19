// frontend/static/ideas_state.js
// State the Ideas modules share (open rows, approval notes, the idea a create
// asked to reveal) and the refresh they all call. It imports no other Ideas
// module: ideas.js registers the loaders, so actions can refresh the list
// without an import cycle.

export const expandedIdeas = new Set();
export const approvalNotes = new Map();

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

export function revealCreatedIdea(ideaId) {
    createdIdeaToReveal = ideaId;
}

// The idea a successful create asked to open once its dialog closes; read once.
export function takeCreatedIdeaToReveal() {
    const ideaId = createdIdeaToReveal;
    if (!ideaId) return ideaId;
    createdIdeaToReveal = null;
    return ideaId;
}

export function closeIdeaDetails() {
    expandedIdeas.clear();
    for (const detail of document.querySelectorAll('.detail-row')) detail.hidden = true;
    for (const button of document.querySelectorAll('[data-idea-toggle][data-idea-role="disclosure"]')) {
        button.setAttribute('aria-expanded', 'false');
        button.textContent = '▸';
    }
}
