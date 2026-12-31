// frontend/static/articles.js
//
// Library → Articles (M43S1): texts for the operator's website, written here or
// in any editor through a Markdown file. #articles is the list, #articles/<id>
// one article. No model reads an article. What is
// typed and not saved stays in this page until it is saved or taken back.
// Checks and approval (M43S2) are for the saved version on screen. Publish (M43S3)
// only starts the way: the worker does the steps, and this page asks how far it is.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { showMarkdown } from './markdown.js';
import { formatAge, formatWhen, openView } from './shared.js';
import { confirmAction } from './ui.js';
import { showUndo } from './undo.js';

const FILE_BYTES_MAX = 800_000; // more than the longest article in any script
const PREVIEW_WAIT_MS = 250;
const WAY_WAIT_MS = 3_000; // between two questions how far an article is
const LINES = ['title', 'name', 'description', 'lang', 'section', 'series', 'translation_of', 'image'];
const LISTS = ['categories', 'tags'];
const FIELDS = [...LINES, ...LISTS, 'body'];
const LANGUAGES = { en: 'English', tr: 'Turkish' };

let ticket = 0; // only the newest answer is shown
let archived = false; // which list is shown
let open = null; // the article in the editor, as the server has it
let preview = null; // timer
let checked = null; // what the open article still needs: { version, ready, problems, held }
let asking = null; // timer
const WAY_MARKS = { publishing: 'Publishing', stuck: 'Needs you', published: 'Published' };
const unsaved = new Map(); // article id → { version, fields } typed and not saved

let shown = Promise.resolve(); // settles when the page asked for last is read

const byId = (id) => document.getElementById(id);
const field = (name) => byId(`article-${name.replace('_', '-')}`);
const articleUrl = (id, act = '') => `/api/articles/${encodeURIComponent(id)}${act}`;

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function say(text, tone = 'muted') {
    const node = byId(open ? 'article-status' : 'articles-summary');
    node.textContent = text;
    node.dataset.tone = tone;
}

// Run a press once at a time; a failure is said, never lost.
async function press(button, run) {
    if (button.disabled) return;
    button.disabled = true;
    try {
        await run();
    } catch (err) {
        say(err.message, 'error');
    }
    button.disabled = false;
}

function button(text, label, run) {
    const node = el('button', text);
    node.type = 'button';
    node.setAttribute('aria-label', label);
    node.addEventListener('click', () => press(node, run));
    return node;
}

// Open the list or one article, and wait until it is on screen.
function go(id = '') {
    openView('articles', { item: id }); // calls loadArticles below
    return shown;
}

const countWords = (text) => (text.match(/\S+/g) || []).length;

// --- the list ----------------------------------------------------------------
function row(article) {
    const item = el('li', null, 'site-post');
    const title = helped(el('a', article.title, 'site-title'), 'article.open');
    title.href = `#articles/${encodeURIComponent(article.id)}`;
    title.lang = article.lang;
    title.addEventListener('click', (event) => {
        event.preventDefault();
        openView('articles', { item: article.id });
    });
    const facts = [
        LANGUAGES[article.lang],
        article.section,
        `${article.chars.toLocaleString('en')} characters`,
        `saved ${formatAge(article.saved_at)}`,
    ];
    const line = el('p', facts.filter(Boolean).join(' · '), 'muted site-facts');
    line.title = formatWhen(article.saved_at);
    item.append(title, line);
    if (article.description) item.append(el('p', article.description, 'site-about'));
    const marks = el('div', null, 'row-actions');
    if (archived) {
        marks.append(
            helped(button('Restore', `Restore: ${article.title}`, async () => {
                await sendJSON('POST', articleUrl(article.id, '/restore'));
                notesChanged();
                await showList();
            }), 'article.restore'),
            helped(button('Delete for good', `Delete for good: ${article.title}`, () => deleteForGood(article)), 'any.delete'),
        );
    }
    const way = WAY_MARKS[article.post?.state];
    if (way) marks.append(el('span', way, 'site-mark'));
    else if (article.approved) marks.append(el('span', 'Approved', 'site-mark'));
    if (unsaved.has(article.id)) marks.append(el('span', 'Unsaved changes', 'site-mark'));
    if (article.agents_may_read) marks.append(el('span', 'Agents may read this', 'muted'));
    if (marks.childElementCount) item.append(marks);
    return item;
}

function fillChoices(id, values) {
    byId(id).replaceChildren(...values.map((value) => {
        const option = el('option');
        option.value = value;
        return option;
    }));
}

function renderFilter(count) {
    const toggle = byId('articles-archived');
    toggle.textContent = archived ? 'Back to articles' : `Archived · ${count}`;
    toggle.hidden = !archived && !count;
}

async function readList() {
    const answer = await getJSON(`/api/articles?archived=${archived}`);
    fillChoices('article-sections', answer.sections);
    fillChoices('article-serieses', answer.series);
    byId('article-categories-known').textContent = answer.categories.length ? `On your site: ${answer.categories.join(', ')}` : '';
    return answer;
}

async function showList() {
    const mine = ++ticket;
    byId('articles-page').hidden = false;
    byId('article-page').hidden = true;
    open = null;
    try {
        const { articles, archived: count } = await readList();
        if (mine !== ticket) return;
        renderFilter(count);
        byId('articles-list').replaceChildren(...articles.map(row));
        if (articles.length) say('Private until you publish one; no model reads these.');
        else say(archived ? 'Nothing is archived.' : 'No articles yet. Start one, import a Markdown file, or make one from a note.');
    } catch (err) {
        if (mine === ticket) say(`Could not read the articles: ${err.message}`, 'error');
    }
}

async function deleteForGood(article) {
    const sure = await confirmAction({
        title: 'Delete this article for good?',
        message: `"${article.title}" and all its versions. This cannot be undone. Database backups keep them until they expire.`,
        confirmLabel: 'Delete for good',
        danger: true,
    });
    if (!sure) return;
    await sendJSON('DELETE', articleUrl(article.id));
    unsaved.delete(article.id);
    await showList();
}

// A note's state follows from its articles.
function notesChanged() {
    document.dispatchEvent(new CustomEvent('autonomedia:notes'));
}

// --- the editor --------------------------------------------------------------
function typed() {
    const fields = Object.fromEntries(LINES.map((name) => [name, field(name).value.trim()]));
    for (const name of LISTS) {
        fields[name] = field(name).value.split(',').map((item) => item.trim()).filter(Boolean);
    }
    return { ...fields, body: field('body').value };
}

const same = (one, other) => FIELDS.every((name) => JSON.stringify(one[name]) === JSON.stringify(other[name]));

function fill(fields) {
    for (const name of LINES) field(name).value = fields[name];
    for (const name of LISTS) field(name).value = fields[name].join(', ');
    field('body').value = fields.body;
}

function renderPreview() {
    clearTimeout(preview);
    const title = el('h3', field('title').value.trim() || 'No title');
    const body = el('div');
    showMarkdown(body, field('body').value);
    const box = byId('article-preview');
    box.lang = field('lang').value;
    box.replaceChildren(title, ...body.childNodes);
}

function renderCounts() {
    byId('article-words').textContent = `${countWords(field('body').value).toLocaleString('en')} words`;
    const length = field('description').value.trim().length;
    byId('article-description-count').textContent = `${length} characters; 50 to 160 read best in search results`;
}

function renderSaved() {
    const waiting = unsaved.has(open.id);
    byId('article-save').disabled = !waiting;
    byId('article-discard').hidden = !waiting;
    if (waiting) say('Unsaved changes.');
    else say(`Version ${open.version}, saved ${formatAge(open.saved_at)}${open.origin === 'operator' ? '' : ` by an ${open.origin}`}.`);
    byId('article-heading').textContent = open.title;
    renderReady();
}

// --- checks, approval, rehearsal ---------------------------------------------
const onItsWay = () => ['publishing', 'stuck'].includes(open.post?.state);
const isPublished = () => open.post?.state === 'published';

function readyText(waiting) {
    if (isPublished()) return `Published ${formatAge(open.post.published_at)}. The file on your site is the true one now: change it there.`;
    if (open.post?.state === 'stuck') return 'It stopped on the way and needs you.';
    if (onItsWay()) return 'On its way to your website. You can leave this page.';
    if (open.archived_at !== null) return 'Archived. Restore it to approve it.';
    if (waiting) return 'Save your changes first: the checks read the saved text.';
    if (open.approved) return `You approved this version ${formatAge(open.approved_at)}. A later change needs a new approval. Nothing is published yet.${checked?.held ? ` ${checked.held}` : ''}`;
    if (!checked) return 'Checking…';
    const before = open.approved_version ? `You approved version ${open.approved_version}; this is version ${open.version}. ` : '';
    if (!checked.ready) return `${before}Not ready yet.`;
    return before + (checked.problems.length ? 'Ready, once you have looked at these.' : 'Every check passed.');
}

function problemRow({ must, text }) {
    const item = el('li', null, must ? 'must' : 'look');
    item.append(el('strong', must ? 'Needed: ' : 'Look: '), text);
    return item;
}

function renderReady() {
    const waiting = unsaved.has(open.id);
    const sent = onItsWay() || isPublished();
    const live = open.archived_at === null && !sent;
    const settled = live && !waiting;
    byId('article-publish').hidden = !settled || !open.approved;
    byId('article-publish').disabled = !checked?.ready || Boolean(checked.held);
    for (const name of FIELDS) field(name).disabled = sent;
    byId('article-read').disabled = sent;
    byId('article-archive').disabled = onItsWay();
    renderWay();
    byId('article-ready-title').textContent = isPublished() ? 'On your website' : 'Before it is published';
    byId('article-ready-status').textContent = readyText(waiting);
    byId('article-problems').replaceChildren(...(settled && checked ? checked.problems.map(problemRow) : []));
    byId('article-approve').hidden = !live || open.approved;
    byId('article-approve').disabled = !settled || !checked?.ready;
    byId('article-approve').textContent = `Approve version ${open.version}`;
    byId('article-rehearse').hidden = !settled || !open.approved;
    byId('article-unapprove').hidden = !live || !open.approved;
    if (!settled || !open.approved) byId('article-rehearsal').hidden = true;
}

async function runChecks() {
    const { id, version, archived_at: away } = open;
    checked = null;
    renderReady();
    if (away !== null) return;
    let found;
    try {
        found = await getJSON(articleUrl(id, '/check'));
    } catch (err) {
        if (open?.id === id && open.version === version) byId('article-ready-status').textContent = `Could not check it: ${err.message}`;
        return;
    }
    if (open?.id !== id || open.version !== found.version) return;
    checked = found;
    renderReady();
}

// Keep the answer only while the same article is on screen.
async function decide(act, body) {
    const { id } = open;
    const article = await sendJSON('POST', articleUrl(id, act), body);
    if (open?.id !== id) return;
    open = article;
    renderSaved();
}

// What is done, what is waited for, and the operator's buttons.
function renderWay() {
    const { post } = open;
    byId('article-way').hidden = !post;
    clearTimeout(asking);
    if (!post) return;
    const steps = [
        ['Sent to GitHub', post.commit_sha],
        ['Pull request opened', post.pull_number],
        ['Your site’s check passed, merged', post.merged_at],
        ['Live on your site', post.published_at],
    ];
    const next = steps.findIndex(([, done]) => !done);
    byId('article-steps').hidden = post.state === 'ended';
    byId('article-steps').replaceChildren(...steps.map(([text, done], index) => {
        const item = el('li', `${done ? '✓' : '·'} ${text}`);
        item.dataset.step = done ? 'done' : 'open';
        if (index === next && onItsWay()) item.setAttribute('aria-current', 'step');
        return item;
    }));
    const note = post.state === 'ended' ? `Not published: ${post.reason}` : post.reason || post.note || '';
    byId('article-way-note').textContent = note;
    byId('article-links').replaceChildren(...[
        ['Open the page', isPublished() && post.url],
        ['Pull request', post.pull_url],
        ['Merge the removal on GitHub', post.removal_url],
    ].filter(([, url]) => url).map(([text, url]) => {
        const link = el('a', text);
        link.href = url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        return link;
    }));
    byId('article-look-again').hidden = post.state !== 'stuck';
    byId('article-stop').hidden = !onItsWay() || Boolean(post.merged_at);
    byId('article-take-back').hidden = !isPublished() || Boolean(post.removal_url);
    if (post.state === 'publishing') asking = setTimeout(askHowFar, WAY_WAIT_MS);
}

async function askHowFar() {
    if (!open) return;
    const { id } = open;
    try {
        const { post } = await getJSON(articleUrl(id, '/post'));
        if (open?.id !== id || !post) return;
        if (post.state !== 'ended') {
            open = { ...open, post };
            renderReady();
            return;
        }
        await showArticle(id); // the approval is gone with it
    } catch {
        if (open?.id === id) asking = setTimeout(askHowFar, WAY_WAIT_MS);
    }
}

async function onTheWay(act, body) {
    const { id } = open;
    await sendJSON('POST', articleUrl(id, act), body);
    if (open?.id === id) await showArticle(id);
}

async function publish() {
    const { version, title } = open;
    const sure = await confirmAction({
        title: 'Publish on your website?',
        message: `"${title}" goes to your site's public repository and, once its check passes, live. GitHub keeps the text for good, even if you take the page back later.`,
        confirmLabel: 'Publish',
    });
    if (sure) await onTheWay('/publish', { version });
}

async function takeBack() {
    const sure = await confirmAction({
        title: 'Take this article back?',
        message: 'ownwire opens a pull request that removes it. The page goes away once you merge that on GitHub, but the text stays in the history there.',
        confirmLabel: 'Open the pull request',
    });
    if (sure) await onTheWay('/take-back');
}

async function rehearse() {
    const { id } = open;
    const made = await sendJSON('POST', articleUrl(id, '/rehearse'));
    if (open?.id !== id) return;
    byId('article-rehearsal-about').textContent = `Written on this computer only: ${made.file}. Published today, it would be ${made.path} in your site's repository, and open at ${made.address}`;
    byId('article-rehearsal-file').textContent = made.text;
    byId('article-rehearsal').hidden = false;
}

function onTyping() {
    const fields = typed();
    if (same(fields, open)) unsaved.delete(open.id);
    else unsaved.set(open.id, { version: unsaved.get(open.id)?.version ?? open.version, fields });
    renderSaved();
    renderCounts();
    clearTimeout(preview);
    preview = setTimeout(renderPreview, PREVIEW_WAIT_MS);
}

function renderArticle(article) {
    open = article;
    fill(unsaved.get(article.id)?.fields || article);
    const away = article.archived_at !== null;
    byId('article-archive').textContent = away ? 'Restore' : 'Archive';
    byId('article-agents').checked = article.agents_may_read;
    byId('article-note').hidden = !article.source_note_id;
    byId('article-versions').replaceChildren();
    byId('article-versions-box').open = false;
    byId('article-rehearsal').hidden = true;
    runChecks();
    renderSaved();
    renderCounts();
    renderPreview();
    if (away) say('Archived. Restore it to save changes.');
}

async function showArticle(id) {
    const mine = ++ticket;
    if (open?.id !== id) {
        open = null;
        byId('article-page').hidden = true;
    }
    try {
        const [article] = await Promise.all([getJSON(articleUrl(id)), readList()]);
        if (mine !== ticket) return;
        byId('articles-page').hidden = true;
        byId('article-page').hidden = false;
        renderArticle(article);
    } catch (err) {
        if (mine !== ticket) return;
        await showList();
        say(`Could not open the article: ${err.message}`, 'error');
    }
}

// Keep the text; when another version was saved meanwhile, say how to go on.
async function save() {
    const { id } = open;
    const change = unsaved.get(id); // none: there is nothing to save
    if (!change) return;
    let article;
    try {
        article = await sendJSON('PUT', articleUrl(id), { version: change.version, ...change.fields });
    } catch (err) {
        if (err.status !== 409) throw err;
        throw new Error(`${err.message}. Your text is still here: copy what you need, then press Discard changes to see the newer version.`);
    }
    // Typed on while it was being saved: keep what is there now.
    if (unsaved.get(id) === change) unsaved.delete(id);
    else unsaved.get(id).version = article.version;
    if (open?.id !== id) return;
    if (unsaved.has(id)) {
        open = article;
        runChecks();
        renderSaved();
    } else {
        renderArticle(article);
    }
}

async function discard() {
    const { id } = open;
    const kept = unsaved.get(id);
    unsaved.delete(id);
    await showArticle(id);
    showUndo('Changes discarded', async () => {
        unsaved.set(id, kept);
        await go(id);
    });
}

async function showVersions() {
    const { id } = open;
    const { versions } = await getJSON(articleUrl(id, '/versions'));
    if (open?.id !== id) return;
    byId('article-versions').replaceChildren(...versions.map((version) => {
        const item = el('li');
        const by = version.origin === 'operator' ? '' : ` · by an ${version.origin}`;
        const text = el('span', `Version ${version.version} · ${formatAge(version.saved_at)} · ${version.chars.toLocaleString('en')} characters${by} `);
        text.title = formatWhen(version.saved_at);
        item.append(text);
        if (version.version !== open.version) {
            item.append(helped(button('Open in the editor', `Open version ${version.version} in the editor`, () => useVersion(version.version)), 'article.version'));
        }
        return item;
    }));
}

// An old text goes into the editor; saving makes it the newest version.
async function useVersion(number) {
    const { id } = open;
    const old = await getJSON(articleUrl(id, `/versions/${number}`));
    if (open?.id !== id) return;
    const before = typed();
    fill(old);
    onTyping();
    renderPreview();
    say(`This is version ${number}. Save to make it the newest one.`);
    showUndo(`Version ${number} is in the editor`, async () => {
        if (open?.id !== id) return;
        fill(before);
        onTyping();
        renderPreview();
    });
}

async function archive() {
    const { id, archived_at: away } = open;
    const act = async (name) => {
        await sendJSON('POST', articleUrl(id, name));
        notesChanged();
    };
    if (away !== null) {
        await act('/restore');
        await showArticle(id);
        return;
    }
    await act('/archive');
    archived = false;
    await go();
    showUndo('Article archived', async () => {
        await act('/restore');
        await go(id);
    });
}

// --- files -------------------------------------------------------------------
async function importFile(input, into) {
    const [file] = input.files;
    input.value = ''; // the same file can be chosen again
    if (!file) return;
    if (file.size > FILE_BYTES_MAX) throw new Error('This file is too large for an article.');
    if (into && unsaved.has(into.id)) throw new Error('Save or discard your changes first, then read the file.');
    const { article, not_kept: left } = await sendJSON('POST', '/api/articles/import', {
        filename: file.name,
        text: await file.text(),
        ...(into ? { article_id: into.id, version: into.version } : {}),
    });
    if (into) renderArticle(article);
    else await go(article.id);
    const same = into && article.version === into.version;
    const kept = same ? 'The file holds the same text.' : `Read from ${file.name}.`;
    say(left.length ? `${kept} Not kept from its header: ${left.join(', ')}.` : kept);
}

export async function makeArticle(note) {
    const article = await sendJSON('POST', '/api/articles', { source_note_id: note.id });
    notesChanged();
    await go(article.id);
    showUndo('Article started from the note', async () => {
        await sendJSON('POST', articleUrl(article.id, '/archive'));
        notesChanged();
        openView('notes');
    });
}

async function start() {
    const input = byId('article-new-title');
    const title = input.value.trim();
    if (!title) {
        say('Give it a title first; you can change it later.');
        input.focus();
        return;
    }
    const article = await sendJSON('POST', '/api/articles', { title });
    input.value = '';
    await go(article.id);
    field('body').focus();
}

export function loadArticles(id = '') {
    shown = id ? showArticle(id) : showList();
    return shown;
}

export function bindArticles() {
    const on = (id, run) => byId(id).addEventListener('click', () => press(byId(id), run));
    on('article-start', start);
    byId('article-new-title').addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' || event.isComposing) return;
        event.preventDefault();
        press(byId('article-start'), start);
    });
    on('articles-archived', () => {
        archived = !archived;
        return showList();
    });
    on('article-back', () => go());
    on('article-discard', discard);
    on('article-archive', archive);
    on('article-rehearse', rehearse);
    on('article-look-again', () => onTheWay('/look-again'));
    on('article-stop', () => onTheWay('/stop'));
    on('article-take-back', takeBack);
    // Not through press(), as with Approve below.
    byId('article-publish').addEventListener('click', () => publish().catch((err) => say(err.message, 'error')));
    on('article-unapprove', () => decide('/unapprove'));
    // Not through press(): the button's state is what the checks say.
    byId('article-approve').addEventListener('click', async () => {
        try {
            await decide('/approve', { version: open.version });
        } catch (err) {
            say(err.message, 'error');
        }
    });
    byId('article-save').addEventListener('click', () => save().catch((err) => say(err.message, 'error')));
    byId('article-export').addEventListener('click', () => {
        if (unsaved.has(open.id)) {
            say('Save your changes first: the file holds the saved text.');
            return;
        }
        const link = el('a');
        link.href = articleUrl(open.id, '/file');
        link.download = '';
        link.click();
    });
    for (const [pick, input, into] of [
        ['articles-import', 'articles-file', () => null],
        ['article-read', 'article-file', () => open],
    ]) {
        byId(pick).addEventListener('click', () => byId(input).click());
        byId(input).addEventListener('change', () => press(byId(pick), () => importFile(byId(input), into())));
    }
    byId('article-agents').addEventListener('change', async (event) => {
        const box = event.target;
        try {
            open = { ...open, ...await sendJSON('POST', articleUrl(open.id, '/agents'), { allowed: box.checked }) };
        } catch (err) {
            box.checked = !box.checked;
            say(err.message, 'error');
        }
    });
    byId('article-versions-box').addEventListener('toggle', (event) => {
        if (event.target.open) showVersions().catch((err) => say(err.message, 'error'));
    });
    const form = byId('article-form');
    form.addEventListener('input', onTyping);
    form.addEventListener('submit', (event) => event.preventDefault());
    byId('article-page').addEventListener('keydown', (event) => {
        if (event.key.toLowerCase() !== 's' || !(event.metaKey || event.ctrlKey)) return;
        event.preventDefault();
        if (open) save().catch((err) => say(err.message, 'error'));
    });
    window.addEventListener('beforeunload', (event) => {
        if (unsaved.size) event.preventDefault();
    });
}
