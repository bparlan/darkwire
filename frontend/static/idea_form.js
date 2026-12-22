// frontend/static/idea_form.js
// The new-idea dialog and the platform pickers.

import { sendJSON } from './api.js';
import { frequencyField, parseHashtags } from './frequency_field.js';
import { platformIcon } from './icons.js';
import { updateHealth } from './status.js';
import { PLATFORM_LABELS, PLATFORM_ORDER } from './shared.js';
import { loadContents } from './contents.js';
import { attachImage } from './media.js';
import { noticeAction } from './ui.js';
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
    const rhythm = createFrequency().read();
    if (rhythm.error) {
        status.textContent = rhythm.error;
        return;
    }
    Object.assign(payload, rhythm);
    const link = document.getElementById('link-input').value.trim();
    if (link) payload.link_url = link;
    payload.hashtags = parseHashtags(document.getElementById('hashtags-input').value);
    const image = document.getElementById('image-input').files?.[0];

    createBtn.disabled = true;
    status.textContent = `Creating "${topic}"…`;

    try {
        const result = await sendJSON('POST', '/api/ideas', payload);
        if (image) {
            try {
                await attachImage(result.idea_id, image);
            } catch (err) {
                await noticeAction({ title: 'The idea was saved without its image', message: `${err.message} You can attach it in Edit idea.` });
            }
        }
        revealCreatedIdea(result.idea_id);
        document.getElementById('ideas-search').value = '';
        document.getElementById('ideas-status').value = '';
        document.getElementById('ideas-platform').value = '';
        document.getElementById('ideas-batch').value = '';
        updateHealth();
        await Promise.all([reloadIdeas(), loadContents()]);
        closeIdeaDialog();
        clearIdeaForm();
    } catch (err) {
        status.textContent = err.message;
    } finally {
        createBtn.disabled = false;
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
export function setPlatforms(containerId, platforms) {
    for (const input of document.querySelectorAll(`#${containerId} input[type="checkbox"]`)) {
        input.checked = platforms.includes(input.value);
    }
    updatePlatformCount(containerId);
}

// Built once; loaded with fresh categories each time the dialog opens empty.
let frequency = null;
let tagsFromCategory = '';

function createFrequency() {
    if (frequency) return frequency;
    const container = document.getElementById('create-frequency');
    frequency = frequencyField(container, 'create', {
        platforms: () => selectedPlatforms('create-platforms'),
        onCategory: (category) => {
            if (category.platforms.length) setPlatforms('create-platforms', category.platforms);
            // The category's hashtags, unless the operator typed their own.
            const tags = document.getElementById('hashtags-input');
            if (tags.value.trim() === tagsFromCategory) {
                tagsFromCategory = category.hashtags.join(' ');
                tags.value = tagsFromCategory;
            }
        },
    });
    document.getElementById('create-platforms').addEventListener('change', () => frequency.refresh());
    return frequency;
}

let formReady = false;

function clearIdeaForm() {
    for (const id of ['topic-input', 'content-input', 'link-input', 'hashtags-input', 'image-input']) {
        const input = document.getElementById(id);
        input.value = '';
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }
    tagsFromCategory = '';
    setPlatforms('create-platforms', []);
    formReady = false;
}

export function openIdeaDialog() {
    const dialog = document.getElementById('idea-dialog');
    if (!dialog) return;
    if (!formReady) {
        formReady = true;
        createFrequency().load(null).catch((err) => {
            formReady = false;
            document.getElementById('create-status').textContent = `Could not load categories: ${err.message}`;
        });
    }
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
