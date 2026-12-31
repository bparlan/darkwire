// frontend/static/activity.js
//
// The small lines of the screen in the left panel: what the app is doing right
// now. First: actions started from this page (every non-GET request made
// through api.js is labelled from its route, so no button needs wiring); the
// large line says them too (help.js). Second: what runs in the background, from
// the left panel's poll (no extra requests): scheduler mode and heartbeat,
// rewrite jobs running or queued.

import { onRequest } from './api.js';
import { tell } from './help.js';
import { modeWord } from './shared.js';

const RESULT_MS = 8000;
const TICK_MS = 1000;
// Quicker actions only say how they ended.
const BUSY_AFTER_MS = 300;
const ROUTES = [
    [/\/api\/contents\/[^/]+\/([^/]+)\/rerender$/, (m) => `Redrafting ${m[1]} (the model is writing)`],
    [/\/api\/contents\/[^/]+\/publish$/, () => 'Posting (the browser is working)'],
    [/\/api\/contents\/[^/]+\/retry$/, () => 'Retrying the post (the browser is working)'],
    [/\/api\/contents\/[^/]+\/attempts\/[^/]+\/link$/, () => 'Recording the post link'],
    [/\/api\/review\/decide$/, () => 'Saving the review'],
    [/\/api\/texts\/write$/, () => 'Writing new texts (the model is writing)'],
    [/\/api\/texts$/, () => 'Saving the text'],
    [/\/api\/review\/restore$/, () => 'Bringing back the earlier text'],
    [/\/api\/review\/undo$/, () => 'Undoing the review'],
    [/\/api\/contents\/[^/]+\/restore$/, () => 'Bringing back the earlier text'],
    [/\/api\/contents\/[^/]+\/(approve|pause|resume|reject)$/, (m) => `Draft: ${m[1]}`],
    [/\/api\/contents\/[^/]+\/time$/, () => 'Setting the time'],
    [/\/api\/contents\/[^/]+\/[^/]+$/, () => 'Saving the draft'],
    [/\/api\/ideas\/[^/]+\/preview$/, () => 'Generating drafts (the model is writing)'],
    [/\/api\/ideas\/[^/]+\/compose$/, () => 'Typing into the composer (a browser opens)'],
    [/\/api\/ideas\/[^/]+\/brand-tokens$/, () => 'Using brand tokens'],
    [/\/api\/ideas\/[^/]+\/approve-drafts$/, () => 'Approving the drafts'],
    [/\/api\/ideas\/[^/]+\/approve-passing$/, () => 'Approving the passing drafts'],
    [/\/api\/ideas\/[^/]+\/approve$/, () => 'Changing a platform approval'],
    [/\/api\/ideas\/[^/]+\/platforms\/([^/]+)\/draft$/, (m) => `Drafting for ${m[1]}`],
    [/\/api\/ideas\/[^/]+\/platforms\/([^/]+)\/publish$/, (m) => `Changing ${m[1]} publishing`],
    [/\/api\/ideas\/[^/]+\/platforms\/([^/]+)$/, (m) => `Changing the ${m[1]} target`],
    [/\/api\/ideas\/[^/]+\/(pause|resume|archive|unarchive|kind|policy)$/, (m) => `Idea: ${m[1]}`],
    [/\/api\/ideas\/read$/, () => 'Reading the text'],
    [/\/api\/ideas\/[^/]+\/write$/, () => 'Queueing the drafts'],
    [/\/api\/ideas\/[^/]+$/, () => 'Saving the idea'],
    [/\/api\/campaigns/, () => 'Saving a campaign'],
    [/\/api\/audiences/, () => 'Saving an audience'],
    [/\/api\/categories/, () => 'Saving a category'],
    [/\/api\/ideas$/, () => 'Creating the idea'],
    [/\/api\/brands/, () => 'Saving the Brand Ledger'],
    [/\/api\/connect\/start$/, () => 'Starting a platform connection'],
    [/\/api\/connect\/finish$/, () => 'Finishing a platform connection'],
    [/\/api\/connections\/([^/]+)\/connect$/, (m) => `Connecting ${m[1]} (a browser opens)`],
    [/\/api\/connections\/([^/]+)\/settings$/, (m) => `Changing ${m[1]}`],
    [/\/api\/connections\/([^/]+)\/switch$/, (m) => `Switching ${m[1]}`],
    [/\/api\/connections\/([^/]+)\/refresh$/, (m) => `Checking the ${m[1]} session`],
    [/\/api\/connections\/health$/, () => 'Checking every session (a browser opens)'],
    [/\/api\/connections\/([^/]+)$/, (m) => `Disconnecting ${m[1]}`],
    [/\/api\/first-post\/([^/]+)\/(confirm|unconfirm)$/, (m) => `First post on ${m[1]}: ${m[2]}`],
    [/\/api\/research\/runs$/, () => 'Queuing hot-topic research'],
    [/\/api\/engagement\/refresh$/, () => 'Queuing an engagement read'],
    [/\/api\/notes/, () => 'Saving a note'],
    [/\/api\/site\/posts\/.*\/share/, () => 'Sharing the post'],
    [/\/api\/site\/refresh/, () => 'Reading your website'],
    [/\/api\/questions/, () => 'Saving your answer'],
    [/\/api\/inbox\/(read|senders)$/, () => 'Updating the inbox'],
    [/\/api\/chat\/proposals\/[^/]+\/(confirm|dismiss)$/, (m) => `Proposal: ${m[1]}`],
    [/\/api\/chat$/, () => 'Asking the model'],
    [/\/api\/settings/, () => 'Saving settings'],
    [/\/api\/schedule\/mode$/, () => 'Changing the scheduler mode'],
    [/\/api\/schedule\/probe$/, () => 'Checking the sessions for the schedule'],
    [/\/api\/schedule\/(halt|clear-halt)$/, (m) => (m[1] === 'halt' ? 'Halting' : 'Clearing the halt')],
]

const running = new Map();
let installed = false;
let nextId = 0;
let resultTimer = null;
let result = null;

function byId(id) {
    return document.getElementById(id);
}

function labelFor(url) {
    const path = new URL(url, window.location.origin).pathname;
    for (const [pattern, label] of ROUTES) {
        const match = path.match(pattern);
        if (match) return label(match);
    }
    return 'Working';
}

function seconds(ms) {
    return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function renderNow() {
    const node = byId('activity-now');
    if (!node) return;
    if (running.size) {
        const items = [...running.values()];
        const oldest = Math.min(...items.map((item) => item.started));
        const counts = new Map();
        for (const item of items) counts.set(item.label, (counts.get(item.label) || 0) + 1);
        const text = [...counts].map(([label, n]) => (n > 1 ? `${label} ×${n}` : label)).join(' · ');
        node.textContent = `${text}… ${Math.floor((Date.now() - oldest) / 1000)} s`;
        node.dataset.tone = 'busy';
        return;
    }
    if (result) {
        node.textContent = result.text;
        node.dataset.tone = result.tone;
        return;
    }
    node.textContent = 'Ready';
    node.dataset.tone = 'idle';
}

function finish(id, ok, detail) {
    const item = running.get(id);
    running.delete(id);
    if (!item) return;
    const took = seconds(Date.now() - item.started);
    const what = item.label.replace(/\s*\(.*\)$/, ''); // the hint is for while it runs
    result = ok
        ? { text: `✓ ${what} · done in ${took}`, tone: 'ok' }
        : { text: `✗ ${what} · ${detail}`, tone: 'error' };
    tell(ok ? `${what}: done.` : `${what} did not work: ${detail}`, result.tone);
    clearTimeout(resultTimer);
    resultTimer = setTimeout(() => {
        result = null;
        renderNow();
    }, RESULT_MS);
    renderNow();
}

export function installActivityTracking() {
    if (installed) return;
    installed = true;
    // Every request goes through api.js; its hook reports the actions.
    onRequest(({ method, url }) => {
        if (method === 'GET' || method === 'HEAD') return undefined;
        const id = ++nextId;
        const label = labelFor(url);
        running.set(id, { label, started: Date.now() });
        setTimeout(() => {
            if (running.has(id)) tell(`${label}…`, 'busy');
        }, BUSY_AFTER_MS);
        renderNow();
        return (ok, detail) => finish(id, ok, detail);
    });
    // The elapsed seconds tick while something runs.
    setInterval(() => {
        if (running.size) renderNow();
    }, TICK_MS);
    document.addEventListener('autonomedia:rail', (event) => renderBackground(event.detail));
    renderNow();
}

function renderBackground(data) {
    const node = byId('activity-background');
    if (!node || !data) return;
    const parts = [];
    const scheduler = data.scheduler || {};
    parts.push(`${modeWord(data.mode?.value, data.publish_enabled)} · scheduler ${scheduler.state || '—'}`);
    const background = data.background || { running: [], queued: 0 };
    for (const job of background.running) {
        parts.push(`${job.label}${job.platform ? ` for ${job.platform}` : ''}`);
    }
    if (background.queued) parts.push(`${background.queued} job(s) queued`);
    if (!background.running.length && !background.queued) parts.push('no background jobs');
    node.textContent = parts.join(' · ');
    node.title = 'Background work, refreshed with the left panel every 20 s';
}
