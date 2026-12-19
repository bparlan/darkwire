import { getJSON } from './api.js';
import { loadEngagement, refreshEngagement } from './inbox.js';
// frontend/static/stats.js
//
// The Stats view, rendered from GET /api/stats?days=N. Read-only: the server
// computes every number (the same ones the CLI and the rail show).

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
                header(`${item.topic} (${item.idea_id})`),
                item.type,
                item.platform,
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

export async function loadStats() {
    const days = document.getElementById('stats-days').value || '30';
    const summary = document.getElementById('stats-summary');
    summary.textContent = 'Loading…';
    summary.dataset.tone = 'muted';
    try {
        const data = await getJSON(`/api/stats?days=${encodeURIComponent(days)}`);
        renderSummary(data);
        renderPlatforms(data);
        renderOverdue(data);
        renderDaily(data);
        loadEngagement(days);
    } catch (err) {
        summary.textContent = `Stats failed to load: ${err.message}`;
        summary.dataset.tone = 'error';
    }
}

export function bindStats() {
    document.getElementById('stats-days')?.addEventListener('change', loadStats);
    document.getElementById('stats-refresh-btn')?.addEventListener('click', loadStats);
    document.getElementById('engagement-refresh')?.addEventListener('click', refreshEngagement);
}
