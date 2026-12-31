// frontend/static/use_connection.js
//
// Connecting an account switches nothing on by itself. This is the one button that
// does: post through the connection, turn the platform on, and check it. Nothing
// but the operator's click starts it; the first post stays theirs, too.

import { sendJSON } from './api.js';
import { helped } from './help.js';
import { refreshRail } from './rail.js';

function el(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
}

const byBrowser = (row) => Boolean(row.settings.api_name) && row.settings.through === 'browser';

// Whether the button has anything to do for this platform.
export function canUse(row) {
    return byBrowser(row) || !row.on;
}

function whatItDoes(row, name) {
    const parts = [
        byBrowser(row) && `lets ownwire post through ${row.settings.api_name === 'official API' ? 'the official API' : row.settings.api_name}`,
        !row.on && `turns ${name} on`,
        'checks the connection',
    ].filter(Boolean);
    const last = parts.pop();
    return `Connected, but not in use yet. This ${parts.length ? `${parts.join(', ')} and ` : ''}${last}. Nothing is posted by this: you publish the first post on ${name} yourself.`;
}

// `done(row)` runs when it worked, with the platform as it is now.
export function useConnection(row, done) {
    const name = row.label || row.platform;
    const path = `/api/connections/${encodeURIComponent(row.platform)}`;
    const status = el('p', { className: 'muted' });
    status.setAttribute('role', 'status');
    const button = helped(el('button', { type: 'button', className: 'primary', textContent: 'Post here' }), 'platform.use');
    button.setAttribute('aria-label', `Post here: ${name}`);
    const box = el('div', { className: 'use-connection' }, el('p', { textContent: whatItDoes(row, name) }), button, status);
    button.addEventListener('click', async () => {
        button.disabled = true;
        status.textContent = 'Checking…';
        try {
            if (byBrowser(row)) await sendJSON('PUT', `${path}/settings`, { through: 'api' });
            if (!row.on) await sendJSON('POST', `${path}/switch`, { on: true });
            const now = await sendJSON('POST', `${path}/refresh`);
            refreshRail();
            const good = now.status === 'green';
            box.replaceChildren(el('p', {
                className: good ? 'success' : 'error',
                textContent: good
                    ? `${name} is on${now.handle ? ` as ${now.handle}` : ''}. Next: write an idea and approve its text.`
                    : `${name} is on, but the check did not succeed: ${now.state_reason}`,
            }));
            await done?.(now);
        } catch (err) {
            status.textContent = err.message;
            button.disabled = false;
        }
    });
    return box;
}
