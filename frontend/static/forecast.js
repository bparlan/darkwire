// frontend/static/forecast.js
//
// The 7-day forecast as the Library uses it (M38S2): when does an idea post
// next? It is worked out on the server and takes seconds, so rows show first
// and their "Next" fills in when the answer is there.

import { getJSON } from './api.js';

let picks = null; // null: not known (yet)
let failed = false;
let asked = 0;

// Read the forecast; false when a newer request took over.
export async function loadForecast(fresh = false) {
    const request = ++asked;
    try {
        const answer = await getJSON(`/api/forecast${fresh ? '?fresh=true' : ''}`);
        if (request !== asked) return false;
        picks = answer.picks;
        failed = false;
    } catch {
        if (request !== asked) return false;
        picks = null;
        failed = true; // the list works without it
    }
    return true;
}

// Coming posts of these ideas, soonest first; null while unknown.
export function picksFor(ids) {
    return picks && picks.filter((pick) => ids.includes(pick.idea_id));
}

export function forecastFailed() {
    return failed;
}
