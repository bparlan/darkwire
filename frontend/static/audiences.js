// frontend/static/audiences.js
// Setup → Audiences (M49): who reads each platform. A rewrite for a platform
// with an audience gets its own text; nothing is in use until it is saved.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { platformIcon } from './icons.js';
import { formatWhen } from './shared.js';

let maxChars = 400;

function byId(id) {
    return document.getElementById(id);
}

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(text, label, help, onClick, className) {
    const node = helped(el('button', text, className), help);
    node.type = 'button';
    node.setAttribute('aria-label', label);
    node.addEventListener('click', onClick);
    return node;
}

function say(text, tone = 'muted') {
    const status = byId('audiences-status');
    status.textContent = text;
    status.dataset.tone = tone;
}

// Only this platform's card is drawn again: the others may hold unsaved words.
async function save(row, text, card) {
    try {
        const saved = await sendJSON('PUT', `/api/audiences/${row.platform}`, { text });
        const fresh = audienceCard(saved);
        card.replaceWith(fresh);
        fresh.querySelector('textarea').focus();
        say(saved.text ? `New texts for ${row.label} speak to this audience.` : `${row.label} has no audience now.`, 'ok');
    } catch (err) {
        say(`Could not save ${row.label}: ${err.message}`, 'error');
    }
}

function earlierVersions(row, fill) {
    const box = el('details', null, 'audience-earlier');
    box.append(helped(el('summary', `Earlier versions (${row.earlier.length})`), 'audience.earlier'));
    const list = el('ul');
    for (const version of row.earlier) {
        const when = formatWhen(version.saved_at);
        const item = el('li');
        item.append(
            el('span', when, 'muted'),
            el('p', version.text),
            button('Put in the box', `Put the ${row.label} version of ${when} in the box`, 'audience.bring', () => fill(version.text)),
        );
        list.append(item);
    }
    box.append(list);
    return box;
}

function audienceCard(row) {
    const card = el('section', null, 'audience');
    card.setAttribute('aria-label', `${row.label} audience`);
    card.dataset.platform = row.platform;
    const title = el('h3', null, 'platform-inline');
    title.append(platformIcon(row.platform), row.label);
    const state = el('p', row.text ? `In use since ${formatWhen(row.saved_at)}` : `Not in use. Suggested: ${row.approach}`, 'muted');

    const input = helped(el('textarea'), 'audience.text');
    input.id = `audience-${row.platform}`;
    input.rows = 4;
    input.maxLength = maxChars;
    input.value = row.text || row.suggestion;
    input.setAttribute('aria-label', `Audience for ${row.label}`);
    const count = el('span', null, 'muted');

    const words = () => input.value.trim();
    const use = button(row.text ? 'Save' : 'Use this', row.text ? `Save the ${row.label} audience` : `Use this audience for ${row.label}`,
        'audience.save', () => save(row, words(), card), 'primary');
    const suggested = button('Back to the suggestion', `Put the suggested ${row.label} audience in the box`, 'audience.suggestion',
        () => fill(row.suggestion));
    const sync = () => {
        count.textContent = `${input.value.length}/${maxChars}`;
        use.disabled = !words() || words() === row.text;
        suggested.hidden = words() === row.suggestion;
    };
    function fill(text) {
        input.value = text;
        sync();
        input.focus();
    }
    input.addEventListener('input', sync);
    sync();

    const actions = el('div', null, 'row-actions');
    actions.append(use, suggested);
    if (row.text) {
        actions.append(button('Turn off', `Turn off the ${row.label} audience`, 'audience.off', () => save(row, '', card)));
    }
    actions.append(count);
    card.append(title, state, input, actions);
    if (row.earlier.length) card.append(earlierVersions(row, fill));
    return card;
}

export async function loadAudiences() {
    try {
        const data = await getJSON('/api/audiences');
        maxChars = data.max_chars;
        const off = data.platforms.filter((row) => !row.on);
        byId('audiences-model').hidden = data.model;
        byId('audiences-list').replaceChildren(...data.platforms.filter((row) => row.on).map(audienceCard));
        byId('audiences-off-list').replaceChildren(...off.map(audienceCard));
        byId('audiences-off').hidden = !off.length;
        say('');
    } catch (err) {
        say(`Could not load the audiences: ${err.message}`, 'error');
    }
}
