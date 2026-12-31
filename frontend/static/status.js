// frontend/static/status.js
// Header status: health, session, review, approved and schedule indicators.

import { getJSON } from './api.js';
import { MODE_TONES, modeWord } from './shared.js';

export function indicator(name, status) {
    const row = document.createElement('div');
    row.className = 'indicator';
    const dot = document.createElement('span');
    dot.className = `dot ${status}`;
    const text = document.createElement('span');
    text.textContent = `${name}: ${status}`;
    row.append(dot, text);
    return row;
}

export async function updateHealth() {
    try {
        const data = await getJSON('/api/health');
        // Shape: {version, increment, db, runtime, tests, src}
        setStatusValue('status-version', data.version || 'unknown', 'muted');
    } catch (err) {
        setStatusValue('status-version', 'unknown', 'muted');
    }
}

export function setStatusValue(id, value, tone = 'muted') {
    const node = document.getElementById(id);
    if (!node) return;
    node.textContent = String(value);
    node.dataset.tone = tone;
}

export function updateSessionStatus(rows) {
    const operable = rows.filter((row) => row.connectable !== false);
    const connected = operable.filter((row) => row.status === 'green').length;
    if (!operable.length) {
        setStatusValue('status-sessions', '—', 'muted');
        return;
    }
    const tone = connected === operable.length ? 'ok' : 'warn';
    setStatusValue('status-sessions', `${connected}/${operable.length}`, tone);
}

export function updateReviewStatus(count) {
    if (count == null) {
        setStatusValue('status-review', '—', 'muted');
        return;
    }
    setStatusValue('status-review', String(count), count > 0 ? 'warn' : 'ok');
}

export function updateApprovedStatus(count) {
    if (count == null) {
        setStatusValue('status-approved', '—', 'muted');
        return;
    }
    setStatusValue('status-approved', String(count), count > 0 ? 'neutral' : 'muted');
}

export function updateScheduleStatus(data) {
    setStatusValue('status-mode', modeWord(data.mode, data.publish_enabled), data.publish_enabled === false && data.mode === 'live' ? 'warn' : MODE_TONES[data.mode] || 'muted');
    setStatusValue(
        'status-publish',
        data.publish_enabled ? 'ON' : 'OFF',
        data.publish_enabled ? 'ok' : 'warn',
    );
    updateReviewStatus(data.counts?.review);
    updateApprovedStatus(data.counts?.approved);
}
