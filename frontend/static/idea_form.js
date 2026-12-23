// frontend/static/idea_form.js
// The new-idea dialog and the platform pickers. It opens as the quick box
// (quick_box.js); More unfolds the same form.

import { sendJSON } from './api.js';
import { frequencyField, parseHashtags } from './frequency_field.js';
import { platformIcon } from './icons.js';
import { updateHealth } from './status.js';
import { PLATFORM_LABELS, PLATFORM_ORDER } from './shared.js';
import { loadContents } from './contents.js';
import { attachImage } from './media.js';
import { refreshRail } from './rail.js';
import { quickBox } from './quick_box.js';
import { noticeAction } from './ui.js';
import { showUndo } from './undo.js';
import { clearIdeaFilters, refreshIdeaSurface, reloadIdeas, revealCreatedIdea } from './ideas_state.js';
import { writeDrafts } from './writing.js';

export async function createIdea() {
    const topicInput = document.getElementById('topic-input');
    const contentInput = document.getElementById('content-input');
    const createBtn = document.getElementById('create-btn');

    const status = document.getElementById('create-status');
    status.textContent = '';
    const quick = box.quick;
    let content;
    createBtn.disabled = true;
    try {
        content = await box.settle();
    } catch (err) {
        status.textContent = `Could not read the text: ${err.message}`;
        return;
    } finally {
        createBtn.disabled = false;
    }
    const topic = topicInput.value.trim();
    if (quick && !content) {
        status.textContent = 'Write a few words: the posts are made from them.';
        contentInput.focus();
        return;
    }
    if (!topic || !content) {
        status.textContent = 'Please enter topic and content.';
        (topic ? contentInput : topicInput).focus();
        return;
    }

    const platforms = selectedPlatforms('create-platforms');
    if (!platforms.length) {
        status.textContent = 'Choose at least one target platform.';
        box.setQuick(false);
        document.querySelector('#create-platforms input')?.focus();
        return;
    }

    const payload = { topic, content, platforms, join_ideas: box.joined() };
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
        if (!quick) {
            revealCreatedIdea(result.idea_id);
            clearIdeaFilters();
        }
        // The idea is saved: without its drafts it still offers Generate drafts.
        await writeDrafts(result.idea_id).catch(() => {});
        updateHealth();
        await Promise.all([reloadIdeas(), loadContents()]);
        closeIdeaDialog();
        clearIdeaForm();
        if (quick) sayAdded(topic, result.idea_id);
    } catch (err) {
        status.textContent = err.message;
    } finally {
        createBtn.disabled = false;
    }
}

function sayAdded(topic, ideaId) {
    showUndo(`${topic} added; its drafts are being written`, async () => {
        await sendJSON('POST', `/api/ideas/${encodeURIComponent(ideaId)}/archive`);
        await refreshIdeaSurface();
        refreshRail();
    });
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

let formReady = null; // the promise of the loaded categories, once asked for
let box = null;

// Put what the quick box read into the form's fields.
async function fillForm(read, joined) {
    await formReady;
    const campaign = joined ? read.campaign : null;
    document.getElementById('topic-input').value = campaign ? campaign.topic : read.topic;
    document.getElementById('link-input').value = read.link_url || '';
    document.getElementById('hashtags-input').value = '';
    tagsFromCategory = '';
    setPlatforms('create-platforms', read.platforms);
    createFrequency().choose(campaign ? campaign.category : read.category);
    if (read.hashtags.length) document.getElementById('hashtags-input').value = read.hashtags.join(' ');
}

function formParts() {
    const count = selectedPlatforms('create-platforms').length;
    const link = document.getElementById('link-input').value;
    const tags = document.getElementById('hashtags-input').value;
    return [
        [document.getElementById('topic-input').value, 'topic-input'],
        [createFrequency().describe(), 'create-category'],
        [`${count} ${count === 1 ? 'platform' : 'platforms'}`, 'create-platforms'],
        ...(link ? [[box.hostOf(link), 'link-input']] : []),
        ...(tags ? [[tags, 'hashtags-input']] : []),
    ];
}

function unfold(fieldId) {
    box.setQuick(false);
    const field = document.getElementById(fieldId);
    (field.matches('input, select') ? field : field.querySelector('input'))?.focus();
}

export function bindIdeaForm() {
    box = quickBox({ fill: fillForm, parts: formParts, expand: unfold });
    document.getElementById('create-btn').addEventListener('click', createIdea);
    document.getElementById('quick-more').addEventListener('click', async () => {
        await box.read().catch(() => {}); // unread, the form opens with the text alone
        unfold('topic-input');
    });
    document.getElementById('content-input').addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' || event.isComposing) return;
        if (event.metaKey || event.ctrlKey || (box.quick && !event.shiftKey)) {
            event.preventDefault();
            if (!document.getElementById('create-btn').disabled) createIdea();
        }
    });
}

function clearIdeaForm() {
    for (const id of ['topic-input', 'content-input', 'link-input', 'hashtags-input', 'image-input']) {
        const input = document.getElementById(id);
        input.value = '';
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }
    tagsFromCategory = '';
    setPlatforms('create-platforms', []);
    formReady = null;
    box.clear();
}

// `full` opens the whole form; else the box, or whatever was left open.
export function openIdeaDialog({ full = false } = {}) {
    const dialog = document.getElementById('idea-dialog');
    if (!dialog) return;
    if (!formReady) {
        box.setQuick(!full);
        formReady = createFrequency().load(null).catch((err) => {
            formReady = null;
            document.getElementById('create-status').textContent = `Could not load categories: ${err.message}`;
        });
    } else if (full) {
        box.setQuick(false);
    }
    if (!dialog.open) dialog.showModal();
    document.getElementById('content-input').focus();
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
