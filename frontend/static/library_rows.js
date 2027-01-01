// frontend/static/library_rows.js
//
// Library rows (M38S2): ideas grouped into campaigns, and what a row says about
// all its texts together. No requests and no page state here.

import { APPROVED_STATES, PLATFORM_LABELS, PLATFORM_ORDER } from './shared.js';
import { rhythmText } from './frequency_field.js';

// The most urgent state of a campaign's texts is the row's state.
const STATE_ORDER = ['failed', 'needs_review', 'pending_rewrite', 'publishing', 'ready_to_post', 'published', 'draft'];

// Where the server says the idea stands, read from its texts.
const stateOf = (idea) => idea.state || idea.status;

// One group per campaign, or per idea on its own, in the order of the ideas.
export function groupIdeas(ideas, campaigns) {
    const names = new Map(campaigns.map((campaign) => [campaign.id, campaign.name]));
    const groups = new Map();
    for (const idea of ideas) {
        const key = idea.campaign_id || idea.id;
        if (!groups.has(key)) groups.set(key, { key, ideas: [] });
        groups.get(key).ideas.unshift(idea); // the list is newest first; Text 1 is the oldest
    }
    return [...groups.values()].map((group) => {
        const [first] = group.ideas;
        const alone = group.ideas.length === 1;
        const name = (alone ? null : names.get(group.key)) || first.topic || '(untitled)';
        // Alone, a former campaign goes by its idea, as before joining.
        return { ...group, key: alone ? first.id : group.key, name };
    });
}

export function findGroup(groups, key) {
    return groups.find((group) => group.key === key || group.ideas.some((idea) => idea.id === key));
}

export const ideaIds = (group) => group.ideas.map((idea) => idea.id);

export function matches(group, { q, status, platform, category }) {
    const words = q.toLowerCase();
    const found = (idea) => (
        (!words || [group.name, idea.topic, idea.base_content, idea.id, idea.batch_id]
            .some((text) => String(text || '').toLowerCase().includes(words)))
        && (!status || status === 'archived' || stateOf(idea) === status)
        && (!platform || idea.platforms.includes(platform))
        && (!category || idea.category === category)
    );
    return group.ideas.some(found);
}

function shared(values, mixed) {
    return new Set(values).size === 1 ? values[0] : mixed;
}

export function categoryText(group) {
    return shared(group.ideas.map((idea) => idea.category_label || idea.type || 'idea'), 'several categories');
}

export function rhythmOf(group) {
    const text = shared(group.ideas.map(rhythmText), 'different rhythms');
    return group.ideas.some((idea) => !idea.follows_category) ? `${text} (own)` : text;
}

export function coverage(group) {
    const total = { targets: 0, drafted: 0, approved: 0, warnings: 0 };
    for (const idea of group.ideas) {
        for (const name of Object.keys(total)) total[name] += Number(idea.coverage?.[name] || 0);
    }
    return total;
}

export function pausedCount(group) {
    return group.ideas.filter((idea) => idea.paused_at).length;
}

export function groupStatus(group) {
    if (pausedCount(group) === group.ideas.length) return 'paused';
    const found = group.ideas.filter((idea) => !idea.paused_at).map(stateOf);
    return STATE_ORDER.find((status) => found.includes(status)) || found[0];
}

// The same rule as the Review page: a button never leads to an empty one.
export function waitsForReview(idea) {
    return (idea.platform_states || []).some((row) => row.targeted && row.stands === 'review');
}

// The text whose drafts wait for review, else one that has no draft yet.
export function nextTodo(group) {
    const count = (idea, name) => Number(idea.coverage?.[name] || 0);
    const review = group.ideas.find(waitsForReview);
    if (review) return { what: 'review', idea: review };
    const empty = group.ideas.find((idea) => count(idea, 'targets') && !count(idea, 'drafted'));
    if (empty) return { what: 'generate', idea: empty };
    return { what: 'nothing', idea: group.ideas[0] };
}

// What one platform mark says for the whole campaign.
export function platformSummary(group) {
    return PLATFORM_ORDER.map((platform) => {
        const states = group.ideas.map((idea) => (
            (idea.platform_states || []).find((row) => row.platform === platform)
            || { targeted: idea.platforms.includes(platform), state: null }
        ));
        const targeted = states.filter((row) => row.targeted);
        const rows = targeted.length ? targeted : states;
        const drafts = rows.map((row) => row.state).filter(Boolean);
        return {
            platform,
            name: PLATFORM_LABELS[platform] || platform,
            targeted: targeted.length,
            texts: states.length,
            drafted: drafts.length > 0,
            approved: rows.some((row) => row.stands === 'ready' || APPROVED_STATES.has(row.state)),
            waiting: rows.some((row) => row.stands === 'review'),
        };
    });
}

// The newest attempt on any platform, or null.
export function lastAttempt(group) {
    let newest = null;
    for (const idea of group.ideas) {
        for (const [platform, post] of Object.entries(idea.latest_posts || {})) {
            if (!newest || post.created_at > newest.created_at) newest = { ...post, platform };
        }
    }
    return newest;
}
