// frontend/static/history.js
//
// Calendar → History (M40S2): what happened, in the operator's words. The
// server writes the lines (history.py); technical events show only when asked.
// What comes next is in Week and on Today.

import { getJSON } from './api.js';
import { platformIcon } from './icons.js';
import { PLATFORM_LABELS } from './shared.js';

let ticket = 0; // only the newest answer is shown

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function formats(timezone) {
    const make = (options) => {
        try {
            return new Intl.DateTimeFormat('en-GB', { ...options, timeZone: timezone });
        } catch {
            return new Intl.DateTimeFormat('en-GB', options);
        }
    };
    return {
        day: make({ weekday: 'long', day: 'numeric', month: 'long' }),
        time: make({ hour: '2-digit', minute: '2-digit', hour12: false }),
    };
}

// The platform's icon in its own column, so rows line up; its name stays for
// screen readers and as the tooltip. A line without a platform keeps the gap.
function platformCell(platform) {
    const cell = el('span', null, 'timeline-platform');
    if (!platform) return cell;
    const name = PLATFORM_LABELS[platform] || platform;
    cell.title = name;
    cell.append(platformIcon(platform), el('span', name, 'sr-only'));
    return cell;
}

function lineItem(line, format) {
    const item = el('li', null, `timeline-item tone-${line.kind.split('.')[1] || 'info'}`);
    if (line.level === 'error') item.classList.add('tone-failed');
    const when = el('time', format.time.format(new Date(line.ts)), 'timeline-when');
    when.dateTime = line.ts;
    const names = line.ideas.join(', ') + (line.more ? ` and ${line.more} more` : '');
    item.append(when, platformCell(line.platform), el('span', names ? `${line.text}: ${names}` : line.text, 'timeline-what'));
    if (/^https?:\/\//i.test(line.url || '')) {
        const link = el('a', 'open post', 'timeline-link');
        link.href = line.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        item.append(link);
    }
    if (line.detail) item.append(el('p', line.detail, 'timeline-excerpt muted'));
    return item;
}

function daySection(name, lines, format) {
    const section = el('section', null, 'history-day');
    const list = el('ol', null, 'timeline-list');
    list.append(...lines.map((line) => lineItem(line, format)));
    section.append(el('h3', name), list);
    return section;
}

export async function loadHistory() {
    const mine = ++ticket;
    const summary = document.getElementById('history-summary');
    const technical = document.getElementById('history-technical').checked;
    const params = new URLSearchParams({ days: document.getElementById('history-days').value });
    if (technical) params.set('technical', 'true');
    let data;
    try {
        data = await getJSON(`/api/history?${params}`);
    } catch (err) {
        if (mine === ticket) summary.textContent = `Could not load the history: ${err.message}`;
        return;
    }
    if (mine !== ticket) return;
    const format = formats(data.timezone);
    const days = new Map();
    for (const line of data.lines) {
        const name = format.day.format(new Date(line.ts));
        if (!days.has(name)) days.set(name, []);
        days.get(name).push(line);
    }
    const posted = data.lines.filter((line) => line.kind === 'publish.published').length;
    summary.textContent = data.lines.length
        ? `Last ${data.days} days: ${posted} ${posted === 1 ? 'post' : 'posts'} went out.`
            + (data.cut ? ' Only the newest lines are shown.' : '')
        : `Nothing happened in the last ${data.days} days.`;
    document.getElementById('history-lines').replaceChildren(
        ...[...days].map(([name, lines]) => daySection(name, lines, format)),
    );
}

export function bindHistory() {
    document.getElementById('history-days').addEventListener('change', loadHistory);
    document.getElementById('history-technical').addEventListener('change', loadHistory);
}
