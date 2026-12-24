// frontend/static/writing.js
//
// New ideas whose first drafts are being written in the background (M39S1).
// The left panel's poll says which; while there are any it asks more often, and
// when one is done the ideas on screen are read again.

import { sendJSON } from './api.js';
import { refreshIdeaSurface } from './ideas_state.js';
import { refreshRail } from './rail.js';
import { isEditing } from './shared.js';

const LOOK_AGAIN_MS = 2000;

let writing = new Set();
let timer = null;
let owed = false; // drafts are done, but the operator was in a field

export const isWriting = (ideaId) => writing.has(ideaId);

// Queue the drafts; the idea is saved already, so a failure is only told.
export async function writeDrafts(ideaId) {
    await sendJSON('POST', `/api/ideas/${encodeURIComponent(ideaId)}/write`, {});
    writing.add(ideaId);
    refreshRail();
}

// Reading again would take a field from under the operator: it waits until they
// have left it.
function showWritten() {
    if (!owed || isEditing()) return;
    owed = false;
    refreshIdeaSurface();
}

export function bindWriting() {
    document.addEventListener('focusout', () => setTimeout(showWritten));
    document.addEventListener('autonomedia:rail', (event) => {
        const now = new Set(event.detail.background?.writing || []);
        const done = [...writing].some((id) => !now.has(id));
        writing = now;
        owed ||= done;
        showWritten();
        clearTimeout(timer);
        if (writing.size) timer = setTimeout(refreshRail, LOOK_AGAIN_MS);
    });
}
