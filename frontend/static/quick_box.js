// frontend/static/quick_box.js
//
// The quick box of New idea (M39S1): one text field and a line that says what
// was read from it. The server reads the text in code (POST /api/ideas/read)
// and stores nothing. The answer fills the form's own fields, which stay folded
// until you ask for them, so both ways of adding an idea save the same thing.

import { sendJSON } from './api.js';

const READ_DELAY_MS = 250;
const byId = (id) => document.getElementById(id);

function hostOf(link) {
    try {
        return new URL(link).host.replace(/^www\./, '');
    } catch {
        return link;
    }
}

// `fill(read, joined)` writes what was read into the form's fields, `parts()`
// says them as [text, id of the field] and `expand(id)` unfolds the form there.
// `noteId()` names the note the text comes from: an answer about a campaign
// offers that campaign.
export function quickBox({ fill, parts, expand, noteId }) {
    const input = byId('content-input');
    const line = byId('quick-line');
    const offer = byId('quick-campaign');
    const join = byId('quick-join');
    let quick = true;
    let found = null; // the last answer, for the text it was read from
    let timer = null;
    let asked = 0;

    function renderLine() {
        const known = quick && found && input.value.trim();
        line.replaceChildren(...(known ? parts() : []).map(([text, id]) => {
            const part = document.createElement('button');
            part.type = 'button';
            part.className = 'quick-part';
            part.textContent = text;
            part.title = 'Change it in the full form';
            part.addEventListener('click', () => expand(id));
            return part;
        }));
        const handles = (known && found.unknown_handles) || [];
        byId('quick-note').textContent = handles.length
            ? `${handles.join(', ')}: no brand has this handle, so it goes out as typed everywhere.` : '';
    }

    function renderOffer() {
        const campaign = found?.campaign;
        offer.hidden = !campaign;
        if (!campaign) {
            join.checked = false;
            return;
        }
        const count = campaign.idea_ids.length;
        byId('quick-join-text').textContent = `Add to campaign ${campaign.topic}: it takes turns with ${count} ${count === 1 ? 'text' : 'texts'}`;
    }

    async function read() {
        clearTimeout(timer);
        const text = input.value;
        if (found?.text === text) return;
        const request = ++asked;
        const answer = text.trim() ? await sendJSON('POST', '/api/ideas/read', { text, note_id: noteId() }) : null;
        if (request !== asked || !quick) return;
        if (answer?.campaign?.topic !== found?.campaign?.topic) join.checked = false;
        found = answer && { ...answer, text };
        if (found) await fill(found, join.checked);
        renderOffer();
        renderLine();
    }

    input.addEventListener('input', () => {
        if (!quick) return;
        clearTimeout(timer);
        timer = setTimeout(() => read().catch(() => {}), READ_DELAY_MS); // adding reads again and says why
    });
    join.addEventListener('change', async () => {
        await fill(found, join.checked);
        renderLine();
    });

    return {
        get quick() {
            return quick;
        },
        // Fold or unfold. Unfolding puts the text as it was read into the field.
        setQuick(on) {
            if (!on && quick && found?.text === input.value) input.value = found.content;
            quick = on;
            clearTimeout(timer);
            asked += 1;
            byId('idea-dialog').classList.toggle('quick', on);
            byId('idea-more').hidden = on;
            byId('quick-more').hidden = !on;
            renderLine();
            input.dispatchEvent(new Event('input', { bubbles: true }));
        },
        clear() {
            found = null;
            join.checked = false;
            renderOffer();
            renderLine();
        },
        // The text to save, read to its last letter.
        async settle() {
            if (!quick) return input.value.trim();
            while (input.value.trim() && found?.text !== input.value) await read();
            return input.value.trim() ? found.content : '';
        },
        read,
        joined: () => (join.checked && found?.campaign ? found.campaign.idea_ids : []),
        hostOf,
    };
}
