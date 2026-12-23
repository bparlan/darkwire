// frontend/static/app.js
// Dashboard entry: wires the page's buttons and dialogs, then starts polling.

import { installActivityTracking } from './activity.js';
import { bindCategories } from './categories.js';
import { bindBrandInserter, bindIdeaEditor } from './idea_edit.js';
import { fitWordmark, startRail } from './rail.js';
import { loadReview, reviewIdeaNext } from './review.js';
import { reviewKey } from './review_steps.js';
import { bindTimeline } from './timeline.js';
import { bindTopics } from './topics.js';
import { bindStats } from './stats.js';
import { bindInbox } from './inbox.js';
import { bindSuggestions } from './suggestions.js';
import { bindChat } from './chat.js';
import { updateHealth } from './status.js';
import { connectPlatform, loadConnections, refreshPlatform, removePlatform } from './platforms.js';
import { openConnectDialog } from './connect_dialog.js';
import { loadIdeas, renderIdeasLegend, toggleIdeaDetail } from './ideas.js';
import { buildPlatformPicker, closeIdeaDialog, createIdea, openIdeaDialog, setPlatformPicker, setSourceTopic, topicDraft } from './idea_form.js';
import { closeIdeaDetails, refreshIdeaSurface, takeCreatedIdeaToReveal } from './ideas_state.js';
import { PAGES, startViews, switchView } from './views.js';
import { bindToday } from './today.js';
import { bindUndo, undoLast } from './undo.js';
import { isEditing } from './shared.js';
import { clearSchedulerHalt, closeSchedulerDetails, haltScheduler, loadScheduler, renderHalt, setSchedulerShowPaused } from './scheduler.js';
import { closeDraftDialog, loadContents, onDraftDialogClosed, saveDraftDialog } from './contents.js';
import { addBrand, loadBrands, openBrandDialog } from './brands.js';

// Initial update
buildPlatformPicker('create-platforms');
buildPlatformPicker('idea-edit-platforms');
bindCategories();
renderIdeasLegend();
for (const button of document.querySelectorAll('[data-picker-target]')) {
    button.addEventListener('click', () => {
        setPlatformPicker(
            button.dataset.pickerTarget,
            button.dataset.pickerAction === 'select',
        );
    });
}
document.addEventListener('autonomedia:rail', (event) => {
    const scheduler = event.detail.scheduler || {};
    renderHalt({ halted: scheduler.halted, platform_halts: scheduler.platform_halts });
});
updateHealth();
bindToday();
bindUndo();
for (const button of document.querySelectorAll('[data-go]')) {
    button.addEventListener('click', () => switchView(button.dataset.go));
}
startRail();
bindStats();
loadConnections();
refreshIdeaSurface();
function refreshHealthSurface() {
    if (document.hidden) return;
    updateHealth();
    if (!isEditing()) loadConnections();
}
// Health and connections have no write path; ideas refresh on actions and
// when the tab becomes visible, so a focused form is never replaced underneath
// the operator.
setInterval(refreshHealthSurface, 60000);
document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    updateHealth();
    if (isEditing()) return;
    loadConnections();
    refreshIdeaSurface();
});

document.getElementById('create-btn').addEventListener('click', createIdea);
document.getElementById('draft-dialog-save')?.addEventListener('click', saveDraftDialog);
document.getElementById('draft-dialog-cancel')?.addEventListener('click', closeDraftDialog);
document.getElementById('draft-dialog')?.addEventListener('close', onDraftDialogClosed);

// "Use topic" on the Topics page: a one-shot idea, prefilled, for the operator
// to comment on and send through the usual draft → check → approve path.
document.addEventListener('autonomedia:use-topic', (event) => {
    const topic = event.detail;
    switchView('ideas');
    document.getElementById('topic-input').value = topic.title;
    const content = document.getElementById('content-input');
    content.value = topicDraft(topic);
    document.getElementById('create-status').textContent = '';
    setSourceTopic(topic);
    openIdeaDialog();
    content.focus();
    content.setSelectionRange('Your take: '.length, 'Your take: '.length);
    content.scrollTop = 0;
});
// "Review" on an idea: the Review page opens on that idea.
document.addEventListener('autonomedia:review-idea', (event) => {
    reviewIdeaNext(event.detail);
    switchView('review');
});
document.getElementById('idea-from-topic-clear')?.addEventListener('click', () => setSourceTopic(null));

document.getElementById('open-idea-dialog')?.addEventListener('click', () => openIdeaDialog());
document.getElementById('rail-new-idea').addEventListener('click', () => openIdeaDialog());
bindIdeaEditor();
bindTopics();
bindInbox();
bindSuggestions();
bindChat();
installActivityTracking();
bindBrandInserter('content-input', 'create-brand', 'create-brands');
document.getElementById('close-idea-dialog')?.addEventListener('click', closeIdeaDialog);
document.getElementById('idea-dialog')?.addEventListener('close', () => {
    setSourceTopic(null);
    const ideaId = takeCreatedIdeaToReveal();
    if (!ideaId) return;
    switchView('ideas');
    const rowButton = [...document.querySelectorAll('[data-idea-role="disclosure"]')]
        .find((button) => button.dataset.ideaToggle === ideaId);
    if (!rowButton) return;
    rowButton.scrollIntoView({ block: 'center' });
    toggleIdeaDetail({ id: ideaId }, rowButton);
});
document.getElementById('refresh-ideas-btn')?.addEventListener('click', loadIdeas);
document.getElementById('refresh-contents-btn')?.addEventListener('click', loadContents);
document.getElementById('open-brand-dialog')?.addEventListener('click', openBrandDialog);
document.getElementById('brand-form')?.addEventListener('submit', (event) => {
    event.preventDefault();
    addBrand();
});
document.getElementById('brand-cancel-btn')?.addEventListener('click', () => {
    document.getElementById('brand-dialog')?.close();
});
document.getElementById('brand-refresh-btn')?.addEventListener('click', loadBrands);
document.getElementById('brand-include-archived')?.addEventListener('change', loadBrands);
document.getElementById('sched-refresh-btn')?.addEventListener('click', loadScheduler);
document.getElementById('sched-show-paused')?.addEventListener('change', (event) => {
    setSchedulerShowPaused(event.target.checked);
    loadScheduler();
});
document.getElementById('ideas-filter-btn').addEventListener('click', loadIdeas);
document.getElementById('contents-filter-btn').addEventListener('click', loadContents);
for (const id of ['ideas-search', 'ideas-batch', 'contents-search']) {
    document.getElementById(id).addEventListener('keydown', (event) => {
        if (event.key !== 'Enter') return;
        event.preventDefault();
        if (id.startsWith('ideas')) loadIdeas();
        else loadContents();
    });
}
for (const id of ['ideas-status', 'ideas-platform']) {
    document.getElementById(id).addEventListener('change', loadIdeas);
}
for (const id of ['contents-status', 'contents-platform', 'contents-latest-only']) {
    document.getElementById(id).addEventListener('change', loadContents);
}
document.getElementById('view-platforms').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-action]');
    if (!button) return;
    const platform = button.dataset.platform;
    if (button.dataset.action === 'connect') {
        connectPlatform(platform, button);
    } else if (button.dataset.action === 'setup') {
        openConnectDialog(platform);
    } else if (button.dataset.action === 'refresh') {
        refreshPlatform(platform, button);
    } else if (button.dataset.action === 'remove') {
        removePlatform(platform, button);
    }
});
document.addEventListener('darkwire:connected', () => loadConnections());
document.querySelectorAll('.nav-item[data-view]').forEach((button) => {
    button.addEventListener('click', () => switchView(button.dataset.view));
});
document.querySelectorAll('.nav-item[data-open]').forEach((button) => {
    button.addEventListener('click', () => switchView(PAGES[button.dataset.open][0]));
});
// A card of "Needs you" opens Contents on the drafts it is about.
const CARD_FILTERS = { unproven: 'needs_review', failed: 'failed' };
document.addEventListener('darkwire:open', async (event) => {
    const { view, platform, card } = event.detail;
    if (CARD_FILTERS[card]) document.getElementById('contents-status').value = CARD_FILTERS[card];
    await switchView(view);
    if (platform) {
        document.querySelector(`.platform-card[data-platform="${platform}"]`)?.scrollIntoView({ block: 'start' });
    } else if (card === 'fit') {
        document.getElementById('categories-title').scrollIntoView({ block: 'start' });
    }
});
document.getElementById('nav-toggle').addEventListener('click', () => {
    const open = document.body.classList.toggle('nav-open');
    document.getElementById('nav-toggle').setAttribute('aria-expanded', String(open));
    fitWordmark(); // hidden until now, so it could not be measured
});
document.addEventListener('keydown', (event) => {
    if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
    const typing = event.target instanceof HTMLElement
        && (['INPUT', 'TEXTAREA', 'SELECT'].includes(event.target.tagName)
            || event.target.isContentEditable);
    if (event.key === 'Escape' && document.querySelector('dialog[open]')) return;
    if (event.key === 'Escape') {
        if (document.body.classList.contains('nav-open')) {
            document.body.classList.remove('nav-open');
            const toggle = document.getElementById('nav-toggle');
            toggle.setAttribute('aria-expanded', 'false');
            toggle.focus();
        }
        closeIdeaDetails();
        closeSchedulerDetails();
        return;
    }
    if (typing || document.querySelector('dialog[open]')) return;
    if (!document.getElementById('view-review').hidden && reviewKey(event)) {
        event.preventDefault();
        return;
    }
    if (event.key === 'z') {
        if (!event.repeat && undoLast()) event.preventDefault();
    } else if (event.key === 'n') {
        event.preventDefault();
        openIdeaDialog();
    } else if (event.key === '/') {
        const filter = document.querySelector('.view:not([hidden]) .filters');
        if (!filter) return;
        event.preventDefault();
        filter.querySelector('input[type="text"]')?.focus();
    } else if (event.key === 'j' || event.key === 'k') {
        if (document.getElementById('view-ideas').hidden) return;
        const rows = Array.from(document.querySelectorAll('#ideas-tbody [data-idea-role="disclosure"]'));
        if (!rows.length) return;
        event.preventDefault();
        const current = rows.indexOf(document.activeElement);
        let next;
        if (current === -1) next = event.key === 'j' ? 0 : rows.length - 1;
        else next = event.key === 'j'
            ? Math.min(current + 1, rows.length - 1)
            : Math.max(current - 1, 0);
        rows[next].focus();
        rows[next].scrollIntoView({ block: 'nearest' });
    }
});

document.getElementById('clear-halt-btn').addEventListener('click', async (event) => {
    await clearSchedulerHalt(event.currentTarget);
});
document.getElementById('sched-clear-halt-btn')?.addEventListener('click', async (event) => {
    await clearSchedulerHalt(event.currentTarget);
});
document.getElementById('sched-halt-btn')?.addEventListener('click', async (event) => {
    await haltScheduler(event.currentTarget);
});

document.getElementById('review-refresh-btn')?.addEventListener('click', loadReview);
bindTimeline();
startViews();
