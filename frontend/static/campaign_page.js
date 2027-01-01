// frontend/static/campaign_page.js
//
// One campaign as a page of the Library (M38S2): its texts, their drafts, when
// they post and what came of it. An idea on its own is a campaign of one.

import { openAddText } from './add_text.js';
import { helped } from './help.js';
import { getJSON } from './api.js';
import { changeFrom, openBulkDialog } from './bulk.js';
import { forecastFailed, picksFor } from './forecast.js';
import { platformIcon } from './icons.js';
import { buildIdeaContentCards, ideaTextPanel } from './idea_detail.js';
import { pageTab, setPageTab } from './ideas_state.js';
import { categoryText, coverage, ideaIds, pausedCount, rhythmOf } from './library_rows.js';
import { schedulerRows } from './scheduler.js';
import { PLATFORM_LABELS, formatWhen, openView, statusChip } from './shared.js';

const TABS = [['text', 'Text'], ['drafts', 'Drafts'], ['schedule', 'Schedule'], ['results', 'Results']];

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function button(text, label, act) {
    const node = el('button', text);
    node.type = 'button';
    node.setAttribute('aria-label', label);
    node.addEventListener('click', () => act(node));
    return node;
}

// Which text of the campaign a line is about; nothing for an idea on its own.
function textNumber(group, ideaId) {
    if (group.ideas.length < 2) return '';
    return `Text ${group.ideas.findIndex((idea) => idea.id === ideaId) + 1}`;
}

function platformCell(platform) {
    const cell = el('span', null, 'timeline-platform');
    const name = PLATFORM_LABELS[platform] || platform;
    cell.title = name;
    cell.append(platformIcon(platform), el('span', name, 'sr-only'));
    return cell;
}

function line(when, platform, ...parts) {
    const item = el('li', null, 'timeline-item');
    item.append(el('time', formatWhen(when), 'timeline-when'), platformCell(platform), ...parts);
    return item;
}

function list(items, empty) {
    if (!items.length) return el('p', empty, 'muted');
    const node = el('ul', null, 'timeline-list campaign-lines');
    node.append(...items);
    return node;
}

// The whole campaign's buttons. An idea on its own has them on its text.
function campaignActions(group) {
    const actions = el('div', null, 'row-actions');
    const ids = ideaIds(group);
    const paused = pausedCount(group) === ids.length;
    actions.append(
        helped(button('Change…', `Change the campaign ${group.name}`, () => openBulkDialog(ids, group.name)), 'ideas.change'),
        helped(button(paused ? 'Resume' : 'Pause', `${paused ? 'Resume' : 'Pause'} the campaign ${group.name}`, (node) => (
            changeFrom(node, ids, { paused: !paused }, `${group.name} ${paused ? 'resumed' : 'paused'}`)
        )), paused ? 'ideas.resume' : 'ideas.pause'),
    );
    const archived = Boolean(group.ideas[0].archived_at);
    actions.append(helped(button(archived ? 'Bring back' : 'Archive', `${archived ? 'Bring back' : 'Archive'} the campaign ${group.name}`, async (node) => {
        const note = archived ? `${group.name} is back` : `${group.name} archived; its drafts and posts are kept`;
        if (await changeFrom(node, ids, { archived: !archived }, note)) openView('ideas');
    }), 'ideas.archive'));
    return actions;
}

function ideaSections(group, build) {
    return group.ideas.map((idea) => {
        const section = el('section', null, 'campaign-text');
        section.id = `idea-detail-${idea.id}`;
        const number = textNumber(group, idea.id);
        section.setAttribute('aria-label', [number, idea.topic || idea.id].filter(Boolean).join(': '));
        if (number) section.append(el('h3', number));
        section.append(build(idea));
        return section;
    });
}

function schedulePanel(group) {
    const ids = ideaIds(group);
    const picks = picksFor(ids);
    const panel = el('div');
    panel.append(el('h3', 'Next 7 days'));
    if (picks) {
        panel.append(list(
            picks.map((pick) => line(pick.at, pick.platform, el('span', textNumber(group, pick.idea_id), 'muted'), el('p', pick.excerpt, 'timeline-excerpt muted'))),
            'Nothing of it posts in the next 7 days.',
        ));
    } else {
        panel.append(el('p', forecastFailed() ? 'The forecast failed; Calendar → Week can try again.' : 'Working out the forecast…', 'muted'));
    }
    panel.append(el('h3', 'Approved drafts'));
    const rows = schedulerRows.filter((row) => ids.includes(row.idea_id));
    panel.append(list(
        rows.map((row) => {
            const later = !row.eligible && row.next_due && new Date(row.next_due) > new Date();
            const item = el('li', null, 'timeline-item');
            item.append(
                platformCell(row.platform),
                el('span', later ? `not before ${formatWhen(row.next_due)}` : row.eligible ? 'may post now' : 'waits', 'timeline-when'),
                el('span', textNumber(group, row.idea_id), 'muted'),
                el('span', row.eligible ? '' : row.blocked_reason || '', 'timeline-what muted'),
            );
            return item;
        }),
        'No approved draft, so nothing is scheduled.',
    ));
    return panel;
}

function attempt(group, post) {
    const parts = [statusChip(post.status), el('span', textNumber(group, post.idea_id), 'muted')];
    if (/^https?:\/\//i.test(post.published_url || '')) {
        const link = helped(el('a', 'open post', 'timeline-link'), 'any.post');
        link.href = post.published_url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        parts.push(link);
    }
    if (post.error_log && post.status !== 'published') parts.push(el('p', post.error_log, 'timeline-excerpt muted'));
    return line(post.created_at, post.platform, ...parts);
}

function resultsPanel(group) {
    const panel = el('div');
    panel.append(el('p', 'Loading…', 'muted'));
    Promise.all(ideaIds(group).map((id) => getJSON(`/api/ideas/${encodeURIComponent(id)}/posts`)))
        .then((answers) => {
            const posts = answers.flatMap((answer) => answer.posts).sort((a, b) => b.id - a.id);
            panel.replaceChildren(list(posts.map((post) => attempt(group, post)), 'Never posted yet.'));
        })
        .catch((err) => panel.replaceChildren(el('p', `Could not read the results: ${err.message}`, 'muted')));
    return panel;
}

const PANELS = {
    text: (group) => ideaSections(group, ideaTextPanel),
    drafts: (group) => ideaSections(group, buildIdeaContentCards),
    schedule: (group) => [schedulePanel(group)],
    results: (group) => [resultsPanel(group)],
};

function tabBar(group, redraw) {
    const bar = el('div', null, 'campaign-tabs');
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', 'Parts of this page');
    for (const [name, text] of TABS) {
        const tab = button(text, `${text} of ${group.name}`, () => {
            setPageTab(name);
            redraw();
        });
        helped(tab, `idea.tab-${name}`);
        tab.setAttribute('aria-pressed', String(name === pageTab()));
        bar.append(tab);
    }
    return bar;
}

function facts(group) {
    const { drafted, targets, approved } = coverage(group);
    const texts = group.ideas.length > 1 ? `${group.ideas.length} texts take turns · ` : '';
    return `${texts}${categoryText(group)} · ${rhythmOf(group)} · ${approved} approved, ${drafted} of ${targets} drafts written`;
}

// Fill `box` with the page of `group`; `redraw` draws it again from new data.
export function renderCampaignPage(box, group, redraw) {
    const head = el('div', null, 'view-head');
    const title = el('h2', group.name, 'page-title');
    head.append(title);
    if (!group.ideas[0].archived_at) {
        const add = helped(button('+ Add a text', `Add a text to ${group.name}`, () => openAddText(group.ideas[0], group.ideas.length)), 'idea.add-text');
        add.className = 'add-text';
        head.append(add);
    }
    if (group.ideas.length > 1) head.append(campaignActions(group));
    const back = button('← All ideas', 'Back to all ideas', () => openView('ideas'));
    helped(back, 'ideas.back').className = 'link-button';
    const panel = el('div', null, 'campaign-panel');
    panel.append(...PANELS[pageTab()](group));
    box.setAttribute('aria-label', `Campaign ${group.name}`);
    box.replaceChildren(back, head, el('p', facts(group), 'view-summary'), tabBar(group, redraw), panel);
}
