// frontend/static/app.js
// Dashboard entry: wires the page's buttons and dialogs, then starts polling.

import { installActivityTracking } from './activity.js';
import { installHelp } from './help.js';
import { bindPageHelp } from './page_help.js';
import { bindAddText } from './add_text.js';
import { bindKeys, navigationKey } from './keys.js';
import { bindCategories } from './categories.js';
import { bindBrandInserter, bindIdeaEditor } from './idea_edit.js';
import { fitWordmark, startRail } from './rail.js';
import { loadReview, reviewIdeaNext } from './review.js';
import { reviewKey } from './review_steps.js';
import { bindCalendar } from './calendar.js';
import { bindHistory } from './history.js';
import { bindNotes } from './notes.js';
import { bindShare } from './share_dialog.js';
import { bindArticles } from './articles.js';
import { bindSite } from './site_posts.js';
import { bindTopics } from './topics.js';
import { bindResults } from './results.js';
import { bindSettings } from './settings.js';
import { bindInbox } from './inbox.js';
import { bindSuggestions } from './suggestions.js';
import { bindChat, closeChat, openChat } from './chat.js';
import { bindCommandBox } from './command_box.js';
import { updateHealth } from './status.js';
import { connectPlatform, loadConnections, refreshPlatform, removePlatform } from './platforms.js';
import { openConnectDialog } from './connect_dialog.js';
import { bindIdeas, renderIdeasLegend } from './ideas.js';
import { bindIdeaForm, buildPlatformPicker, closeIdeaDialog, openIdeaDialog, setPlatformPicker, setSourceNote, setSourceTopic, topicDraft, useNote } from './idea_form.js';
import { refreshIdeaSurface, takeCreatedIdeaToReveal } from './ideas_state.js';
import { PAGES, startViews, switchView } from './views.js';
import { bindToday } from './today.js';
import { bindUndo, undoLast } from './undo.js';
import { bindWriting } from './writing.js';
import { isEditing } from './shared.js';
import { clearSchedulerHalt, closeSchedulerDetails, haltScheduler, loadScheduler, renderHalt, setSchedulerShowPaused } from './scheduler.js';
import { closeDraftDialog, loadContents, onDraftDialogClosed, saveDraftDialog } from './contents.js';
import { addBrand, loadBrands, openBrandDialog } from './brands.js';

// Initial update
buildPlatformPicker('create-platforms');
buildPlatformPicker('idea-edit-platforms');
buildPlatformPicker('share-platforms');
bindPageHelp();
bindAddText();
bindCategories();
bindKeys();
renderIdeasLegend();
bindIdeas();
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
bindResults();
bindSettings();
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

bindIdeaForm();
bindWriting();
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
    setSourceNote(null);
    openIdeaDialog({ full: true });
    content.focus();
    content.setSelectionRange('Your take: '.length, 'Your take: '.length);
    content.scrollTop = 0;
});
document.addEventListener('autonomedia:use-note', (event) => useNote(event.detail));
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
bindNotes();
bindArticles();
bindSite();
bindShare();
bindInbox();
bindSuggestions();
bindChat();
bindCommandBox();
installActivityTracking();
installHelp();
bindBrandInserter('content-input', 'create-brand', 'create-brands');
document.getElementById('close-idea-dialog')?.addEventListener('click', closeIdeaDialog);
document.getElementById('idea-dialog')?.addEventListener('close', () => {
    setSourceTopic(null);
    const ideaId = takeCreatedIdeaToReveal();
    if (ideaId) switchView('ideas', ideaId);
});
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
document.getElementById('contents-filter-btn').addEventListener('click', loadContents);
document.getElementById('contents-search').addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    loadContents();
});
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
// A card of "Needs you" opens All drafts on the drafts it is about.
const CARD_FILTERS = { unproven: 'needs_review', failed: 'failed' };
document.addEventListener('darkwire:open', async (event) => {
    const { view, platform, card, item } = event.detail;
    if (view === 'chat') {
        openChat();
        return;
    }
    if (CARD_FILTERS[card]) document.getElementById('contents-status').value = CARD_FILTERS[card];
    await switchView(view, item);
    if (platform) {
        document.querySelector(`.platform-card[data-platform="${platform}"]`)?.scrollIntoView({ block: 'start' });
    } else if (card === 'campaigns') {
        document.getElementById('campaign-offers-fold').open = true;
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
        if (closeChat()) return;
        if (location.hash.startsWith('#ideas/')) switchView('ideas');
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
    } else if (event.key === 'h') {
        if (document.getElementById('open-chat').hidden) return;
        event.preventDefault();
        openChat();
    } else if (event.key === '/') {
        const filter = document.querySelector('.view:not([hidden]) .filters');
        if (!filter) return;
        event.preventDefault();
        filter.querySelector('input[type="text"]')?.focus();
    } else if (event.key === 'j' || event.key === 'k') {
        if (document.getElementById('view-ideas').hidden) return;
        const rows = Array.from(document.querySelectorAll('#ideas-tbody [data-idea-role="open"]'));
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
    } else if (navigationKey(event)) {
        event.preventDefault();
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
bindCalendar();
bindHistory();
startViews();
