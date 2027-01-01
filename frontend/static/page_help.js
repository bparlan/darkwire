// frontend/static/page_help.js
// A page's explaining text, behind a small "?" beside its title (M48S3). The
// message screen shows it while the mouse or the keyboard is on the button; a
// press opens the whole text in place.
//
// In index.html such a text carries `data-about`. It belongs to the last heading
// or summary before it.

import { explained } from './help.js';

function titleBefore(text, titles) {
    return titles.filter((title) => title.compareDocumentPosition(text) & Node.DOCUMENT_POSITION_FOLLOWING).at(-1);
}

export function bindPageHelp() {
    for (const view of document.querySelectorAll('.view')) {
        const titles = [...view.querySelectorAll('h2, h3')];
        const asked = new Map(); // title → its texts
        for (const text of view.querySelectorAll('[data-about]')) {
            const title = titleBefore(text, titles);
            if (title) asked.set(title, [...(asked.get(title) || []), text]);
        }
        for (const [title, texts] of asked) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'about';
            button.textContent = '?';
            button.setAttribute('aria-label', `About ${title.textContent.trim()}`);
            button.setAttribute('aria-expanded', 'false');
            const words = texts.filter((text) => text.tagName === 'P').map((text) => text.textContent.replace(/\s+/g, ' ').trim());
            if (texts.length > words.length) words.unshift('Press for what the marks mean.');
            explained(button, words.join(' '));
            for (const text of texts) text.hidden = true;
            button.addEventListener('click', () => {
                const open = button.getAttribute('aria-expanded') !== 'true';
                button.setAttribute('aria-expanded', String(open));
                for (const text of texts) text.hidden = !open;
            });
            title.after(button);
        }
    }
}
