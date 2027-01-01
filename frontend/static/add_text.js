// frontend/static/add_text.js
// One more text for an idea (M50): same topic, platforms, link and rhythm. The
// texts take turns; the new one gets its drafts at once, which wait in Review.

import { sendJSON } from './api.js';
import { tell } from './help.js';
import { refreshIdeaSurface, setPageTab } from './ideas_state.js';
import { openView } from './shared.js';

const byId = (id) => document.getElementById(id);
let idea = null;

export function openAddText(first, count) {
    idea = first;
    byId('add-text-title').textContent = `Text ${count + 1} for ${first.topic || 'this idea'}`;
    byId('add-text-status').textContent = '';
    byId('add-text-dialog').showModal();
    byId('add-text-content').focus();
}

export function bindAddText() {
    const dialog = byId('add-text-dialog');
    const input = byId('add-text-content');
    const save = byId('add-text-save');
    byId('add-text-cancel').addEventListener('click', () => dialog.close());
    byId('add-text-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        const content = input.value.trim();
        if (!content) {
            byId('add-text-status').textContent = 'Write a text first.';
            input.focus();
            return;
        }
        save.disabled = true;
        try {
            const { idea_id: added } = await sendJSON('POST', `/api/ideas/${encodeURIComponent(idea.id)}/texts`, { content });
            input.value = '';
            dialog.close();
            setPageTab('text');
            await refreshIdeaSurface();
            openView('ideas', { item: added });
            tell('Text added. Its posts are being written and will wait in Review.');
        } catch (err) {
            byId('add-text-status').textContent = `Not added: ${err.message}`;
        } finally {
            save.disabled = false;
        }
    });
}
