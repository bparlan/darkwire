// frontend/static/results.js
//
// Calendar → Results (M40S2): what worked, from the numbers the platforms gave.
// Everything the Stats page had is under Details, read when that is opened.

import { getJSON } from './api.js';
import { platformIcon } from './icons.js';
import { checkNow } from './inbox.js';
import { PLATFORM_LABELS, formatWhenParts } from './shared.js';
import { loadStatsDetails } from './stats_details.js';

const COUNTS = [['likes', 'like'], ['reposts', 'repost'], ['replies', 'reply'], ['quotes', 'quote'], ['views', 'view']];
const PLURALS = { reply: 'replies' };
const EXCERPT = 180;

let ticket = 0; // only the newest answer is shown

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function count(number, word) {
    return `${number} ${number === 1 ? word : PLURALS[word] || `${word}s`}`;
}

function days() {
    return document.getElementById('results-days').value;
}

function bestPost(post) {
    const item = el('li', null, 'result-post');
    const name = PLATFORM_LABELS[post.platform] || post.platform;
    const mark = el('span', null, 'timeline-platform');
    mark.title = name;
    mark.append(platformIcon(post.platform), el('span', name, 'sr-only'));
    const numbers = COUNTS.filter(([key]) => post[key]).map(([key, word]) => count(post[key], word));
    const head = el('div', null, 'result-head');
    head.append(mark, el('strong', numbers.join(' · ')), el('span', formatWhenParts(post.posted_at)?.date, 'muted'));
    if (/^https?:\/\//i.test(post.url || '')) {
        const link = el('a', 'open post');
        link.href = post.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        head.append(link);
    }
    const text = (post.text || '').replace(/\s+/g, ' ');
    const short = text.length > EXCERPT ? `${text.slice(0, EXCERPT)}…` : text;
    item.append(head, el('p', short || post.idea_topic || '(no text)', 'result-text'));
    return item;
}

// One row per platform or idea; a dash where no number was read.
function resultRow(row, name) {
    const tr = el('tr');
    const head = el('th');
    head.scope = 'row';
    head.append(name);
    const read = row.measured > 0;
    tr.append(head, el('td', row.posts), el('td', read ? row.reactions : '—'), el('td', read ? row.per_post : '—'), el('td', row.views ?? '—'));
    return tr;
}

function ideaName(row) {
    const link = el('a', row.topic || row.idea_id);
    link.href = `#ideas/${encodeURIComponent(row.idea_id)}`;
    return link;
}

function fill(id, rows, name) {
    const body = document.getElementById(id);
    if (rows.length) {
        body.replaceChildren(...rows.map((row) => resultRow(row, name(row))));
        return;
    }
    const cell = el('td', 'No posts yet.', 'muted');
    cell.colSpan = 5;
    const tr = el('tr');
    tr.append(cell);
    body.replaceChildren(tr);
}

function summaryText(data) {
    if (!data.posts) return `No posts in the last ${data.days} days.`;
    const read = data.measured === data.posts ? '' : `, numbers read for ${data.measured} of them`;
    return `${count(data.posts, 'post')} in the last ${data.days} days${read}: `
        + `${count(data.reactions, 'reaction')}${data.views == null ? '' : `, ${count(data.views, 'view')}`}.`;
}

export async function loadResults() {
    const mine = ++ticket;
    const summary = document.getElementById('results-summary');
    let data;
    try {
        data = await getJSON(`/api/results?days=${days()}`);
    } catch (err) {
        if (mine === ticket) summary.textContent = `Results failed to load: ${err.message}`;
        return;
    }
    if (mine !== ticket) return;
    summary.textContent = summaryText(data);
    const failed = data.sources.filter((source) => source.errors?.length)
        .map((source) => PLATFORM_LABELS[source.platform] || source.platform);
    document.getElementById('results-note').textContent = failed.length
        ? `The last read was incomplete for ${failed.join(', ')}; the reasons are under Details.` : '';
    const best = document.getElementById('results-best');
    best.replaceChildren(...(data.best.length
        ? data.best.map(bestPost)
        : [el('li', 'No reactions or views in this period yet.', 'muted')]));
    fill('results-platforms', data.platforms, (row) => PLATFORM_LABELS[row.platform] || row.platform);
    fill('results-ideas', data.ideas, ideaName);
    if (document.getElementById('results-details').open) await loadStatsDetails(days());
}

export function bindResults() {
    document.getElementById('results-days').addEventListener('change', loadResults);
    document.getElementById('results-details').addEventListener('toggle', (event) => {
        if (event.currentTarget.open) loadStatsDetails(days());
    });
    const refresh = document.getElementById('results-refresh');
    refresh.addEventListener('click', async () => {
        document.getElementById('results-note').textContent = await checkNow(refresh, loadResults);
    });
}
