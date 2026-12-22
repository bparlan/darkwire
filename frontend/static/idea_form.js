// frontend/static/idea_form.js
// The new-idea dialog and its platform picker, plus the policy form.

import { getJSON, sendJSON } from './api.js';
import { platformIcon } from './icons.js';
import { updateHealth } from './status.js';
import { PLATFORM_LABELS, PLATFORM_ORDER } from './shared.js';
import { loadContents } from './contents.js';
import { reloadIdeas, revealCreatedIdea } from './ideas_state.js';

export async function createIdea() {
    const topicInput = document.getElementById('topic-input');
    const contentInput = document.getElementById('content-input');
    const createBtn = document.getElementById('create-btn');

    const topic = topicInput.value.trim();
    const content = contentInput.value.trim();
    const status = document.getElementById('create-status');
    status.textContent = '';
    if (!topic || !content) {
        status.textContent = 'Please enter topic and content.';
        (topic ? contentInput : topicInput).focus();
        return;
    }

    const platforms = selectedPlatforms('create-platforms');
    if (!platforms.length) {
        status.textContent = 'Choose at least one target platform.';
        document.querySelector('#create-platforms input')?.focus();
        return;
    }

    const payload = { topic, content, platforms };
    const sourceTopic = document.getElementById('source-topic-input').value;
    if (sourceTopic) payload.source_topic_id = Number(sourceTopic);
    const cooldownRaw = document.getElementById('cooldown-input').value.trim();
    const lifetimeRaw = document.getElementById('lifetime-input').value.trim();
    if (cooldownRaw !== '') payload.cooldown_hours = Number(cooldownRaw);
    if (lifetimeRaw !== '') payload.lifetime_days = Number(lifetimeRaw);
    payload.kind = document.getElementById('kind-input').value;
    const maxGapRaw = document.getElementById('max-gap-input').value.trim();
    if (payload.kind === 'recurring' && maxGapRaw !== '') {
        payload.max_gap_days = Number(maxGapRaw);
    }

    createBtn.disabled = true;
    status.textContent = `Creating "${topic}"…`;

    try {
        const result = await sendJSON('POST', '/api/ideas', payload);
        document.getElementById('policy-idea-id').value = result.idea_id;
        revealCreatedIdea(result.idea_id);
        document.getElementById('ideas-search').value = '';
        document.getElementById('ideas-status').value = '';
        document.getElementById('ideas-platform').value = '';
        document.getElementById('ideas-batch').value = '';
        updateHealth();
        await Promise.all([reloadIdeas(), loadContents()]);
        closeIdeaDialog();
    } catch (err) {
        status.textContent = err.message;
    } finally {
        createBtn.disabled = false;
    }
}

// The interval policy card (Settings) offers every idea by topic.
export async function loadPolicyIdeas() {
    const list = document.getElementById('policy-ideas');
    try {
        const data = await getJSON('/api/ideas?limit=500');
        const ideas = Array.isArray(data) ? data : data.ideas || data.items || [];
        list.replaceChildren(...ideas.map((idea) => new Option(idea.topic || idea.id, idea.id)));
    } catch {
        list.replaceChildren(); // the id can still be typed
    }
}

export async function applyPolicy() {
    const ideaIdInput = document.getElementById('policy-idea-id');
    const cooldownInput = document.getElementById('policy-cooldown');
    const ideaId = ideaIdInput.value.trim();
    const outputPre = document.getElementById('policy-output-pre');
    const button = document.getElementById('policy-btn');
    const status = document.getElementById('policy-status');
    status.textContent = '';
    if (!ideaId) {
        status.textContent = 'Choose the idea whose policy you want to change.';
        ideaIdInput.focus();
        return;
    }
    const cooldownRaw = cooldownInput.value.trim();
    if (cooldownRaw === '') {
        status.textContent = 'Enter the minimum hours between repeats.';
        cooldownInput.focus();
        return;
    }
    const payload = { cooldown_hours: Number(cooldownRaw) };
    const lifetimeRaw = document.getElementById('policy-lifetime').value.trim();
    if (lifetimeRaw !== '') payload.lifetime_days = Number(lifetimeRaw);

    button.disabled = true;
    outputPre.textContent = `Applying policy to ${ideaId}...`;

    try {
        const result = await sendJSON(
            'POST',
            `/api/ideas/${encodeURIComponent(ideaId)}/policy`,
            payload,
        );
        outputPre.textContent = JSON.stringify(result, null, 2);
        reloadIdeas();
    } catch (err) {
        outputPre.textContent = `Error: ${err.message}`;
    } finally {
        button.disabled = false;
    }
}

export function buildPlatformPicker(containerId) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.replaceChildren(...PLATFORM_ORDER.map((platform) => {
        const choice = document.createElement('label');
        choice.className = 'platform-choice';
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.name = containerId;
        input.value = platform;
        const name = PLATFORM_LABELS[platform] || platform;
        choice.append(input, platformIcon(platform), document.createTextNode(name));
        return choice;
    }));
    container.addEventListener('change', () => updatePlatformCount(containerId));
    updatePlatformCount(containerId);
}

export function selectedPlatforms(containerId) {
    return [...document.querySelectorAll(`#${containerId} input:checked`)]
        .map((input) => input.value);
}

export function updatePlatformCount(containerId) {
    const count = document.querySelector(`[data-picker-count="${containerId}"]`);
    if (!count) return;
    const selected = selectedPlatforms(containerId).length;
    count.textContent = selected ? `${selected} selected` : (count.dataset.emptyLabel || '0 selected');
}

export function setPlatformPicker(containerId, checked) {
    for (const input of document.querySelectorAll(`#${containerId} input[type="checkbox"]`)) {
        input.checked = checked;
    }
    updatePlatformCount(containerId);
}
// The longest gap only means something for a recurring idea.
export function syncKindInputs() {
    const gap = document.getElementById('max-gap-input');
    if (!gap) return;
    gap.disabled = document.getElementById('kind-input').value !== 'recurring';
}

export function openIdeaDialog() {
    const dialog = document.getElementById('idea-dialog');
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    const topic = document.getElementById('topic-input');
    if (!topic.value) topic.focus();
}

export function closeIdeaDialog() {
    document.getElementById('idea-dialog')?.close();
}

// Phase 7 lineage: an idea started from a hot topic remembers it.
export function setSourceTopic(topic) {
    document.getElementById('source-topic-input').value = topic ? String(topic.id) : '';
    document.getElementById('idea-from-topic-title').textContent = topic ? topic.title : '';
    document.getElementById('idea-from-topic').hidden = !topic;
}

export function topicDraft(topic) {
    const lead = topic.items?.[0];
    const lines = ['Your take: ', ''];
    if (topic.context) lines.push(topic.context);
    if (lead?.url) lines.push(`Source: ${lead.url}`);
    return lines.join('\n').trim();
}
