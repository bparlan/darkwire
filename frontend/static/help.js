// frontend/static/help.js
//
// The screen at the foot of the left panel: everything ownwire says to the
// operator at once. In this order: what just happened (`tell`), what the
// control under the mouse or the keyboard does, how things stand. Moving to
// another control asks a new question, so its answer takes the place of what
// happened; the small line below (activity.js) still holds that. The texts
// about controls are in help_texts.js.

import { HELP } from './help_texts.js';
import { PLATFORM_LABELS } from './shared.js';

const CONTROLS = 'button, a[href], input, select, textarea, summary, [tabindex="0"]';

let state = 'Loading…';
let shown = null; // the control being explained
let told = null; // { text, tone }: what just happened
let toldTimer = null;
const TOLD_MS = 8000;

function line() {
    return document.getElementById('help-line');
}

// Name a control's explanation while building it.
export function helped(node, key) {
    node.dataset.help = key;
    return node;
}

export function helpFor(node) {
    const control = node.closest?.(CONTROLS);
    const key = control?.closest('[data-help]')?.dataset.help;
    return (key && HELP[key]) || '';
}

function render() {
    const help = shown?.isConnected ? helpFor(shown) : '';
    if (!help) shown = null;
    line().textContent = told?.text || help || state;
    line().dataset.kind = told?.tone || (help ? 'help' : 'state');
}

// Say what just happened: tone `busy` (until the next word), `ok` or `error`.
export function tell(text, tone = 'ok') {
    clearTimeout(toldTimer);
    told = { text, tone };
    if (tone !== 'busy') {
        toldTimer = setTimeout(() => {
            told = null;
            render();
        }, TOLD_MS);
    }
    render();
}

function describe(node, on) {
    const ids = (node.getAttribute('aria-describedby') || '').split(' ').filter((id) => id && id !== 'help-line');
    if (on) ids.push('help-line');
    if (ids.length) node.setAttribute('aria-describedby', ids.join(' '));
    else node.removeAttribute('aria-describedby');
}

function show(node) {
    const control = node?.closest?.(CONTROLS) || null;
    if (control && control !== shown && helpFor(control)) told = null;
    shown = control;
    render();
}

function when(iso, timeZone) {
    const at = new Date(iso);
    const parts = { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false };
    try {
        return new Intl.DateTimeFormat('en-GB', { ...parts, timeZone }).format(at);
    } catch {
        return new Intl.DateTimeFormat('en-GB', parts).format(at); // unknown zone
    }
}

// How things stand, in one sentence or two.
export function stateText(data) {
    if (data.scheduler?.halted) return 'Posting has stopped. Look at the message at the top of the page.';
    if (data.moved) return 'This copy has moved to another machine. Nothing is posted from here.';
    const mode = data.mode?.value || 'off';
    if (mode === 'off') return 'Automatic posting is off. Approved texts wait.';
    if (mode === 'dry') return 'Rehearsal: nothing is posted.';
    if (data.safe_mode || data.publish_enabled === false) return 'Live, but locked: nothing is posted. Settings says what unlocks it.';
    const next = data.next_posts?.[0];
    if (!next) return 'Live. Nothing is due.';
    const platform = PLATFORM_LABELS[next.platform] || next.platform;
    return `Live. Next: ${next.idea_topic || next.idea_id} on ${platform}, ${when(next.at, data.timezone)}.`;
}

export function installHelp() {
    document.addEventListener('pointerover', (event) => {
        if (event.pointerType === 'mouse') show(event.target);
    });
    document.documentElement.addEventListener('pointerleave', () => show(null));
    document.addEventListener('focusin', (event) => {
        // Only the keyboard: a click has shown its explanation already.
        if (!event.target.matches(':focus-visible')) return;
        show(event.target);
        if (shown && helpFor(shown)) describe(shown, true);
    });
    document.addEventListener('focusout', (event) => {
        if (event.target.getAttribute?.('aria-describedby')?.includes('help-line')) describe(event.target, false);
        if (shown === event.target) show(null);
    });
    document.addEventListener('autonomedia:rail', (event) => {
        state = stateText(event.detail);
        render();
    });
    render();
}
