// frontend/static/stats_details.js
//
// Calendar → Results → Details: outcomes, runway, numbers per platform and post,
// overdue ideas and posts per day (GET /api/stats and /api/engagement).
// Read-only: the server computes every number, the same ones the CLI shows.

import { helped } from './help.js';
import { getJSON } from './api.js';
import { PLATFORM_LABELS, formatAge } from './shared.js';

const METRICS = ['likes', 'reposts', 'replies', 'quotes', 'views'];

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function dash(value, suffix = '') {
    return value === null || value === undefined ? '—' : `${value}${suffix}`;
}

function row(cells) {
    const tr = document.createElement('tr');
    for (const cell of cells) tr.append(cell instanceof Node ? cell : el('td', cell));
    return tr;
}

function header(text) {
    const th = el('th', text);
    th.scope = 'row';
    return th;
}

function emptyRow(colspan, text) {
    const td = el('td', text, 'muted');
    td.colSpan = colspan;
    return row([td]);
}

function renderSummary(data) {
    const t = data.totals;
    const recurring = data.recurring.compliance_pct;
    document.getElementById('stats-summary').textContent = [
        `Last ${data.days} days (${data.timezone})`,
        `${t.posts} posts`,
        `${t.attempts} publish attempts`,
        `${t.ambiguous} ambiguous`,
        `${t.probe_refusals} probe refusals`,
        `queue ${t.queue}`,
        `recurring ${dash(recurring, '%')} inside ${data.recurring.window_days} days`,
    ].join(' · ');
}

function renderPlatforms(data) {
    const body = document.getElementById('stats-platforms');
    body.replaceChildren(
        ...data.platforms.map((p) => {
            const name = header(p.label);
            if (!p.publishable) name.append(el('span', ' compose-only', 'muted'));
            const recurring = p.recurring.targets
                ? `${p.recurring.within}/${p.recurring.targets} (${p.recurring.compliance_pct}%)`
                : '—';
            return row([
                name,
                p.posts,
                `${p.outcomes.published}/${p.attempts}`,
                p.outcomes.failed,
                p.ambiguous,
                p.outcomes.needs_auth,
                dash(p.proof_seconds.median),
                p.probe_refusals,
                p.queue,
                p.fresh,
                dash(p.runway_days),
                recurring,
            ]);
        }),
    );
}

function renderOverdue(data) {
    const overdue = data.recurring.overdue;
    document.getElementById('stats-recurring-note').textContent =
        'Recurring ideas must reach each platform they target at least once per their '
        + `longest gap (${data.recurring.window_days} days unless the idea sets its own). `
        + 'Paused ideas are left out.';
    const body = document.getElementById('stats-overdue');
    if (!overdue.length) {
        body.replaceChildren(emptyRow(4, 'Nothing overdue.'));
        return;
    }
    body.replaceChildren(
        ...overdue.map((item) =>
            row([
                header(item.topic),
                item.type,
                PLATFORM_LABELS[item.platform] || item.platform,
                item.days_since === null ? 'never' : `${item.days_since} days ago`,
            ]),
        ),
    );
}

function renderDaily(data) {
    const labels = Object.fromEntries(data.platforms.map((p) => [p.platform, p.label]));
    const platforms = Object.keys(data.daily.rows);
    const head = document.getElementById('stats-daily-head');
    const headRow = row([el('th', 'Date'), ...platforms.map((p) => el('th', labels[p] || p)), el('th', 'Total')]);
    for (const th of headRow.children) th.scope = 'col';
    head.replaceChildren(headRow);
    const dates = [...data.daily.dates].reverse(); // newest first
    const body = document.getElementById('stats-daily');
    body.replaceChildren(
        ...dates.map((day) => {
            const index = data.daily.dates.indexOf(day);
            const counts = platforms.map((p) => data.daily.rows[p][index]);
            const total = counts.reduce((a, b) => a + b, 0);
            const cells = counts.map((n) => el('td', n || '·', n ? 'stats-hit' : 'muted'));
            return row([header(day), ...cells, el('td', total || '·', total ? 'stats-hit' : 'muted')]);
        }),
    );
}

function numberCell(value) {
    return el('td', value == null ? '·' : value, value ? 'stats-hit' : 'muted');
}

function postCell(post) {
    const cell = el('td');
    const text = (post.text || '').replace(/\s+/g, ' ').slice(0, 80) || post.url || '(post)';
    if (!/^https?:\/\//i.test(post.url || '')) {
        cell.textContent = text;
        return cell;
    }
    const link = helped(el('a', text), 'any.post');
    link.href = post.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    cell.append(link);
    return cell;
}

function renderEngagement(data) {
    const label = (platform) => PLATFORM_LABELS[platform] || platform;
    document.getElementById('engagement-totals').replaceChildren(
        ...Object.entries(data.totals).map(([platform, sums]) => (
            row([header(label(platform)), sums.posts, ...METRICS.map((m) => numberCell(sums[m]))])
        )),
    );
    document.getElementById('engagement-posts').replaceChildren(
        ...data.posts.map((post) => row([
            el('td', formatAge(post.posted_at), 'muted'),
            label(post.platform),
            postCell(post),
            ...METRICS.map((m) => numberCell(post[m])),
        ])),
    );
    const errors = data.sources.flatMap((s) => (s.errors || []).map((e) => `${label(s.platform)}: ${e}`));
    const note = document.getElementById('engagement-note');
    if (!data.sources.length) note.textContent = 'No platform has API credentials yet, so no numbers are read.';
    else if (errors.length) note.textContent = `The last read was incomplete. ${errors.join(' · ')}`;
    else note.textContent = 'Read through the official APIs, also for posts published through the browser where the API can find them.';
}

let ticket = 0; // only the newest answer is shown

export async function loadStatsDetails(days) {
    const mine = ++ticket;
    const summary = document.getElementById('stats-summary');
    try {
        const [stats, engagement] = await Promise.all([
            getJSON(`/api/stats?days=${days}`),
            getJSON(`/api/engagement?days=${days}`),
        ]);
        if (mine !== ticket) return;
        renderSummary(stats);
        renderPlatforms(stats);
        renderOverdue(stats);
        renderDaily(stats);
        renderEngagement(engagement);
    } catch (err) {
        if (mine === ticket) summary.textContent = `Details failed to load: ${err.message}`;
    }
}
