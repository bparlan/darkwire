// frontend/static/timeline.js
//
// The Timeline view (plan P5.4): past events ← now → the forecast. The past
// comes from the event log; the forecast is the real scheduler run on a
// simulated clock over a copy of the database (nothing is posted). Times are
// shown in the operator's timezone.

import { getJSON } from './api.js';
import { platformIcon } from './icons.js';
import { PLATFORM_LABELS, modeWord } from './shared.js';

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function formatter(timezone) {
    try {
        return new Intl.DateTimeFormat('en-GB', {
            weekday: 'short', day: '2-digit', month: 'short',
            hour: '2-digit', minute: '2-digit', hour12: false, timeZone: timezone,
        });
    } catch {
        return new Intl.DateTimeFormat('en-GB', {
            weekday: 'short', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit',
        });
    }
}

// The platform's icon in its own column, so rows line up; its name stays for
// screen readers and as the tooltip. An event without a platform keeps the gap.
function platformCell(platform) {
    const cell = el('span', null, 'timeline-platform');
    if (!platform) return cell;
    const name = PLATFORM_LABELS[platform] || platform;
    cell.title = name;
    cell.append(platformIcon(platform), el('span', name, 'sr-only'));
    return cell;
}

function pastItem(event, fmt) {
    const item = el('li', null, `timeline-item tone-${event.kind.split('.')[1] || 'info'}`);
    const when = el('time', fmt.format(new Date(event.ts)), 'timeline-when');
    when.dateTime = event.ts;
    item.append(when, platformCell(event.platform), el('span', event.summary, 'timeline-what'));
    const url = event.data?.url;
    if (url && /^https?:\/\//i.test(url)) {
        const link = el('a', 'open post', 'timeline-link');
        link.href = url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        item.append(link);
    }
    return item;
}

function futureItem(pick, fmt) {
    const item = el('li', null, 'timeline-item tone-forecast');
    const when = el('time', fmt.format(new Date(pick.at)), 'timeline-when');
    when.dateTime = pick.at;
    const what = `${pick.idea_topic} (${pick.idea_id})`;
    item.append(when, platformCell(pick.platform), el('span', what, 'timeline-what'));
    if (pick.overdue_days != null) {
        const owed = pick.overdue_days === 'never shown'
            ? 'owes first post' : `overdue ${Math.ceil(pick.overdue_days)} d`;
        item.append(el('span', owed, 'chip needs_review'));
    }
    item.append(el('p', pick.excerpt, 'timeline-excerpt muted'));
    return item;
}

export async function loadTimeline(fresh = false) {
    const summary = document.getElementById('timeline-summary');
    const days = document.getElementById('timeline-days').value;
    summary.textContent = 'Working out the forecast…';
    let data;
    try {
        data = await getJSON(`/api/timeline?days=${days}${fresh ? '&fresh=true' : ''}`);
    } catch (err) {
        summary.textContent = `Could not load the timeline: ${err.message}`;
        return;
    }
    const ahead = data.forecast;
    const fmt = formatter(ahead.timezone);
    const live = ahead.scheduler_mode === 'live' && ahead.publish_enabled;
    summary.textContent = `${data.past.length} event(s) in the last ${data.days} day(s); `
        + `${ahead.picks.length} post(s) forecast for the next ${ahead.days}. `
        + (live ? 'The scheduler is live: these will go out.'
            : `The mode is ${modeWord(ahead.scheduler_mode).toLowerCase()}${ahead.publish_enabled ? '' : ', publishing off'}: `
              + 'these would go out once it is live.');
    document.getElementById('timeline-assumes').textContent =
        `Forecast assumes ${ahead.assumes}. Windows ${ahead.windows} (${ahead.timezone}).`;
    const pastList = document.getElementById('timeline-past');
    pastList.replaceChildren(...data.past.map((event) => pastItem(event, fmt)));
    if (!data.past.length) pastList.append(el('li', 'Nothing happened in this period.', 'muted'));
    const futureList = document.getElementById('timeline-future');
    futureList.replaceChildren(...ahead.picks.map((pick) => futureItem(pick, fmt)));
    if (!ahead.picks.length) {
        futureList.append(el('li', 'Nothing would post: no approved, unspent variant is due.', 'muted'));
    }
    document.getElementById('timeline-now').textContent = `Now · ${fmt.format(new Date(ahead.start))}`;
}

export function bindTimeline() {
    document.getElementById('timeline-refresh-btn')?.addEventListener('click', () => loadTimeline(true));
    document.getElementById('timeline-days')?.addEventListener('change', () => loadTimeline());
}
