// frontend/static/shared.js
// Formatting and labels every view uses: times, states, platform names.


export function parseWhen(value) {
    const text = String(value);
    const parsed = text.includes('T') ? text : `${text.replace(' ', 'T')}Z`;
    return new Date(parsed);
}

export function formatWhen(value) {
    if (!value) return '—';
    const date = parseWhen(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
}

export function formatWhenParts(value) {
    if (!value) return null;
    const date = parseWhen(value);
    if (Number.isNaN(date.getTime())) return null;
    return {
        date: date.toLocaleDateString(),
        time: date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    };
}

export function formatAge(value) {
    if (!value) return 'never';
    const date = parseWhen(value);
    if (Number.isNaN(date.getTime())) return String(value);
    const seconds = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
    if (seconds < 90) return 'just now';
    const minutes = Math.round(seconds / 60);
    if (minutes < 90) return `${minutes}m ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 36) return `${hours}h ago`;
    return `${Math.round(hours / 24)}d ago`;
}

// Derive a profile URL only where the platform pattern is unambiguous. A bare
// LinkedIn slug may be a person or a company page, and a Facebook handle may be
// a display name rather than a page vanity, so both stay unlinked unless the
// operator stored an explicit URL. An explicit URL must be http(s): a stored
// `javascript:` value would otherwise become a live href.
export function brandProfileUrl(platform, handle) {
    const raw = String((handle && handle.username) || '').trim();
    const explicit = String((handle && handle.profile_url) || '').trim();
    if (/^https?:\/\//i.test(explicit)) return explicit;
    if (/^https?:\/\//i.test(raw)) return raw;
    if (platform === 'mastodon') {
        const match = raw.match(/^@?([^@]+)@([^@]+)$/);
        return match ? `https://${match[2]}/@${match[1]}` : null;
    }
    if (platform === 'x') return `https://x.com/${raw.replace(/^@/, '')}`;
    if (platform === 'threads') return `https://www.threads.net/@${raw.replace(/^@/, '')}`;
    if (platform === 'bluesky') return `https://bsky.app/profile/${raw.replace(/^@/, '')}`;
    if (platform === 'farcaster') return `https://farcaster.xyz/${raw.replace(/^@/, '')}`;
    if (platform === 'nostr' && /^npub1[0-9a-z]+$/.test(raw)) return `https://njump.me/${raw}`;
    if (platform === 'lens') return `https://hey.xyz/u/${raw.replace(/^@/, '')}`;
    return null;
}

// Show the handle, not the profile URL, even when an old row stored a URL as
// its username. LinkedIn/Facebook URLs keep the slug in the path; Mastodon
// shows the local username while the link still points at the full profile.
export function brandHandleLabel(platform, handle) {
    const raw = String((handle && handle.username) || '').trim();
    if (!raw) return '';
    if (!/^https?:\/\//i.test(raw)) {
        if (platform === 'mastodon') {
            const match = raw.match(/^@?([^@\s]+)@[^@\s]+$/);
            if (match) return `@${match[1]}`;
        }
        return raw;
    }
    let parsed;
    try {
        parsed = new URL(raw);
    } catch {
        return raw;
    }
    const parts = parsed.pathname.split('/').filter(Boolean);
    if (platform === 'mastodon') {
        const account = parts.find((part) => part.startsWith('@'));
        return account ? `@${account.slice(1).split('@')[0]}` : (parts.at(-1) || raw);
    }
    if (platform === 'linkedin') {
        for (const marker of ['in', 'company', 'school', 'showcase']) {
            const index = parts.indexOf(marker);
            if (index >= 0 && parts[index + 1]) return parts[index + 1];
        }
        return parts.at(-1) || raw;
    }
    if (platform === 'facebook_pages') {
        return parts[0] === 'pages' && parts[1] ? parts[1] : (parts.at(-1) || raw);
    }
    if (platform === 'x' || platform === 'threads') {
        const slug = parts.at(-1);
        return slug ? `@${slug.replace(/^@/, '')}` : raw;
    }
    if (platform === 'bluesky') {
        if (parts[0] === 'profile' && parts[1]) return parts[1];
        return parsed.hostname || parts.at(-1) || raw;
    }
    return parts.at(-1) || raw;
}

export const EDITABLE_SELECTOR = 'input, textarea, select, [contenteditable="true"]';

export function isEditing() {
    const element = document.activeElement;
    return Boolean(element && element.matches(EDITABLE_SELECTOR));
}

export const STATUS_LABELS = {
    pending_rewrite: 'needs draft',
    needs_review: 'needs review',
    ready_to_post: 'ready',
    publishing: 'publishing',
    published: 'published',
    failed: 'failed',
    needs_auth: 'needs sign-in',
    composed: 'composed',
    draft: 'draft',
    approved: 'approved',
    paused: 'paused',
    retired: 'retired',
    eligible: 'eligible',
    used: 'used',
    archived: 'archived',
    idea_paused: 'idea paused',
    platform_paused: 'platform paused',
};

// Content states (plan D1), as core/content_state.py names them.
export const APPROVED_STATES = new Set(['approved', 'eligible', 'published', 'used', 'needs_review', 'failed']);
// Publish now: approved and not yet posted, or a definite failure to retry.
// needs_review may already be live, so it offers Record the real link instead.
export const PUBLISHABLE_STATES = new Set(['approved', 'eligible', 'failed']);

export function statusChip(status, label = STATUS_LABELS[status] || status) {
    const chip = document.createElement('span');
    chip.className = `chip ${status || 'unknown'}`;
    chip.textContent = label || status || 'unknown';
    return chip;
}

export const PLATFORM_LABELS = {
    x: 'X',
    linkedin: 'LinkedIn',
    facebook_pages: 'Facebook Pages',
    mastodon: 'Mastodon',
    threads: 'Threads',
    bluesky: 'Bluesky',
    farcaster: 'Farcaster',
    nostr: 'Nostr',
    lens: 'Lens',
};
export const PLATFORM_ORDER = [
    'mastodon',
    'linkedin',
    'x',
    'threads',
    'bluesky',
    'facebook_pages',
    'farcaster',
    'nostr',
    'lens',
];

// The action follows the row's own facts (an idea-level pause is resumed on
// the idea, not here); the chip shows the one state (plan D1).
export function draftStateAction(draft) {
    if (draft.paused_at) return 'resume';
    if (!draft.approved_at) return 'approve';
    return 'pause';
}

// The scheduler mode in the operator's words: "dry" posts nothing, it rehearses.
// Live with publishing off posts nothing either, so the word says so.
export function modeWord(mode, publishing = true) {
    if (mode === 'live' && publishing === false) return 'LIVE, BUT LOCKED';
    return mode === 'dry' ? 'REHEARSAL' : String(mode || 'off').toUpperCase();
}
export const MODE_TONES = { live: 'ok', dry: 'warn', off: 'muted' };

// Open a page from anywhere; app.js listens. `detail` tells it what to show.
export function openView(view, detail = {}) {
    document.dispatchEvent(new CustomEvent('darkwire:open', { detail: { ...detail, view } }));
}
