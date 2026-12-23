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

export const isWriting = (ideaId) => writing.has(ideaId);

// Queue the drafts; the idea is saved already, so a failure is only told.
export async function writeDrafts(ideaId) {
    await sendJSON('POST', `/api/ideas/${encodeURIComponent(ideaId)}/write`, {});
    writing.add(ideaId);
    refreshRail();
}

export function bindWriting() {
    document.addEventListener('autonomedia:rail', (event) => {
        const now = new Set(event.detail.background?.writing || []);
        const done = [...writing].some((id) => !now.has(id));
        writing = now;
        if (done && !isEditing()) refreshIdeaSurface();
        clearTimeout(timer);
        if (writing.size) timer = setTimeout(refreshRail, LOOK_AGAIN_MS);
    });
}
