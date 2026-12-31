// frontend/static/site_posts.js
//
// Library → Site posts (M42S1): the posts of the operator's website, never
// shared first. The list comes from the web, so every text goes in as text and
// only https links are followed. Share opens a dialog; nothing here posts.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { openIdeaPage } from './ideas_state.js';
import { openShare } from './share_dialog.js';
import { formatAge, formatWhen, openView } from './shared.js';

const FIRST_LANGUAGE = 'en';
const SHOWN_MAX = 300; // rows drawn at once; searching narrows the rest
const SETTING = 'site_url';
const FEWER = 'fewer'; // the one refusal the operator can overrule

let data = { site: null, last: null, posts: [] };
let read = false; // the filters are filled after the first read
let ticket = 0; // only the newest answer is shown

const byId = (id) => document.getElementById(id);

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(text, label, run) {
    const node = el('button', text);
    node.type = 'button';
    if (label) node.setAttribute('aria-label', label);
    node.addEventListener('click', run);
    return node;
}

function languageName(code) {
    try {
        return new Intl.DisplayNames(['en'], { type: 'language' }).of(code) || code;
    } catch {
        return code;
    }
}

// A year, a month or a day, as the site gives it.
function dateText(date) {
    const [year, month, day] = date.split('-').map(Number);
    if (!month) return String(year);
    const options = { month: 'short', year: 'numeric', ...(day ? { day: 'numeric' } : {}) };
    return new Date(year, month - 1, day || 1).toLocaleDateString('en-GB', options);
}

function openable() {
    return data.posts.filter((post) => byId('site-show').value === 'all' || (post.shareable && !post.gone_at));
}

function matching() {
    const words = byId('site-search').value.toLowerCase().split(/\s+/).filter(Boolean);
    const lang = byId('site-lang').value;
    const section = byId('site-section').value;
    return openable().filter((post) => {
        const text = [post.title, post.description, post.name, ...post.tags].join(' ').toLowerCase();
        return (!lang || post.lang === lang) && (!section || post.section === section)
            && words.every((word) => text.includes(word));
    });
}

// Choices with how many posts each has now; the choice made stays.
function fillSelect(select, all, values, name, wanted) {
    const counts = new Map();
    for (const value of values) if (value) counts.set(value, (counts.get(value) || 0) + 1);
    const names = [...counts.keys()].sort((a, b) => counts.get(b) - counts.get(a));
    if (wanted && !counts.has(wanted)) wanted = '';
    select.replaceChildren(...[['', all], ...names.map((value) => [value, `${name(value)} (${counts.get(value)})`])]
        .map(([value, text]) => {
            const option = el('option', text);
            option.value = value;
            return option;
        }));
    select.value = wanted;
}

function fillFilters() {
    const lang = byId('site-lang');
    const section = byId('site-section');
    fillSelect(lang, 'All languages', openable().map((post) => post.lang), languageName,
        read ? lang.value : FIRST_LANGUAGE);
    fillSelect(section, 'All sections', openable().map((post) => post.section), (name) => name, section.value);
}

function row(post) {
    const item = el('li', null, 'site-post');
    const title = helped(el('a', post.title, 'site-title'), 'site.open');
    if (/^https:\/\//i.test(post.url)) {
        title.href = post.url;
        title.target = '_blank';
        title.rel = 'noopener noreferrer';
    }
    title.lang = post.lang;
    const facts = el('p', [dateText(post.date), post.section, languageName(post.lang)].filter(Boolean).join(' · '), 'muted site-facts');
    const about = el('p', post.description, 'site-about');
    about.lang = post.lang;
    item.append(title, facts, about);
    const marks = el('div', null, 'row-actions');
    if (post.shareable && !post.gone_at) {
        const text = post.idea ? 'Share again' : 'Share';
        marks.append(helped(button(text, `${text}: ${post.title}`, () => openShare(post, loadSite)), 'site.share'));
    }
    if (post.idea) marks.append(helped(button(`Shared as: ${post.idea.topic}`, `Open the idea ${post.idea.topic}`, () => openIdeaPage(post.idea.id)), 'ideas.open'));
    if (post.gone_at) marks.append(el('span', 'No longer on the site', 'site-mark'));
    else if (!post.shareable) marks.append(el('span', 'Not for sharing', 'site-mark'));
    if (marks.childElementCount) item.append(marks);
    return item;
}

function renderList() {
    const found = matching();
    byId('site-list').replaceChildren(...found.slice(0, SHOWN_MAX).map(row));
    const total = openable().length;
    let text = `${found.length} of ${total} posts`;
    if (found.length > SHOWN_MAX) text += `; the first ${SHOWN_MAX} are shown, search for the others`;
    else if (!found.length && total) text = 'No post fits these filters.';
    else if (!total) text = 'No posts yet.';
    byId('site-summary').textContent = text;
}

function renderRead() {
    const { last } = data;
    const note = byId('site-read');
    note.replaceChildren();
    if (!last) {
        note.textContent = 'The list was not read yet. Press Refresh.';
        return;
    }
    if (last.error) {
        const failed = el('span', `The last read failed: ${last.error}. The posts are as they were.`);
        failed.dataset.tone = 'error';
        note.append(failed, ' ');
        if (last.code === FEWER) note.append(helped(button('Use the new list', null, () => refresh(true)), 'site.fewer'), ' ');
    }
    if (last.read_at) {
        const parts = [`Read ${formatAge(last.read_at)}`];
        if (last.left_out) parts.push(`${last.left_out} left out: unusable, or a link off the site`);
        const good = el('span', `${parts.join(' · ')}.`);
        good.title = formatWhen(last.read_at);
        note.append(good);
    }
}

function render() {
    byId('site-none').hidden = Boolean(data.site);
    byId('site-posts').hidden = !data.site;
    byId('site-refresh').hidden = !data.site;
    if (!data.site) return;
    fillFilters();
    if (data.posts.length) read = true;
    renderRead();
    renderList();
}

export async function loadSite() {
    const mine = ++ticket;
    try {
        const answer = await getJSON('/api/site/posts');
        if (mine !== ticket) return;
        data = answer;
        render();
    } catch (err) {
        if (mine === ticket) byId('site-summary').textContent = `Could not read the posts: ${err.message}`;
    }
}

async function refresh(acceptFewer = false) {
    const press = byId('site-refresh');
    if (press.disabled) return;
    press.disabled = true;
    byId('site-read').textContent = 'Reading the list…';
    try {
        await sendJSON('POST', '/api/site/refresh', { accept_fewer: acceptFewer });
    } catch {
        // The reason comes with the posts: the server keeps it as the last read.
    }
    await loadSite();
    press.disabled = false;
}

export function bindSite() {
    byId('site-refresh').addEventListener('click', () => refresh());
    byId('site-set').addEventListener('click', () => openView('settings', { item: SETTING }));
    byId('site-search').addEventListener('input', renderList);
    for (const id of ['site-lang', 'site-section']) byId(id).addEventListener('change', renderList);
    byId('site-show').addEventListener('change', () => {
        fillFilters();
        renderList();
    });
}
