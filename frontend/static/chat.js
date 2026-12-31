// frontend/static/chat.js
//
// Chat (M30), a drawer beside any page since M39S2. The thread lives in this page (sessionStorage); the
// server answers from read actions and stores any change the model proposes
// as a card. A proposal runs only when you press Confirm, as origin `chat`.
// There is no Chat while AI is off.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { refreshIdeaSurface } from './ideas_state.js';
import { loadConnections } from './platforms.js';
import { refreshRail } from './rail.js';
import { noticeAction } from './ui.js';
import { refreshView } from './views.js';

const STORE_KEY = 'darkwire.chat.thread';
const MAX_MESSAGES = 20;

let enabled = false;
let asked = null; // the question whether Chat is on, once
let returnTo = null; // what had the focus before the drawer opened

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
}

function thread() {
    try {
        const saved = JSON.parse(sessionStorage.getItem(STORE_KEY) || '[]');
        return Array.isArray(saved) ? saved : [];
    } catch {
        return [];
    }
}

function saveThread(messages) {
    sessionStorage.setItem(STORE_KEY, JSON.stringify(messages.slice(-MAX_MESSAGES)));
}

function say(text, tone) {
    const status = document.getElementById('chat-status');
    status.textContent = text;
    status.dataset.tone = tone || 'muted';
}

function renderThread() {
    const messages = thread();
    const list = document.getElementById('chat-thread');
    list.replaceChildren(...messages.map((message) => {
        const turn = el('li', message.content, `chat-turn chat-turn--${message.role}`);
        turn.dataset.role = message.role;
        return turn;
    }));
    document.getElementById('chat-about').hidden = messages.length > 0;
    document.getElementById('chat-scroll').scrollTop = list.scrollHeight;
}

// What a confirmed proposal may have changed is on screen beside the drawer.
async function refreshPage() {
    refreshRail();
    await Promise.all([refreshIdeaSurface(), loadConnections(), refreshView()]);
}

// The card says what changes in the server's words (`says`), never the model's;
// the model's reason is marked as such.
function proposalItem(card) {
    const says = card.says;
    const item = el('li', null, 'suggestion');
    item.dataset.cardId = String(card.id);
    item.append(el('h3', says.title, 'suggestion-title'));
    if (says.lines.length) {
        const lines = el('ul', null, 'proposal-lines');
        lines.append(...says.lines.map((line) => el('li', line)));
        item.append(lines);
    }
    if (says.ideas.length) {
        const ideas = el('ul', null, 'proposal-ideas');
        ideas.append(...says.ideas.map((idea) => {
            const row = el('li');
            row.append(el('strong', idea.name), el('span', idea.words, 'muted'));
            return row;
        }));
        item.append(ideas);
    }
    if (card.detail) item.append(el('p', `Chat's reason: ${card.detail}`, 'muted'));
    const actions = el('div', null, 'inbox-actions');
    for (const [label, verb, primary] of [['Confirm', 'confirm', true], ['Dismiss', 'dismiss', false]]) {
        const button = helped(el('button', label, primary ? 'primary' : ''), `chat.${verb}`);
        button.type = 'button';
        button.addEventListener('click', async () => {
            button.disabled = true;
            try {
                await sendJSON('POST', `/api/chat/proposals/${card.id}/${verb}`, {});
                say(verb === 'confirm' ? `Done. ${says.title}.` : 'Dismissed.', 'ok');
                await loadProposals();
                if (verb === 'confirm') await refreshPage();
            } catch (err) {
                button.disabled = false;
                say(err.message, 'error');
            }
        });
        actions.append(button);
    }
    const technical = el('details', null, 'proposal-technical');
    technical.append(helped(el('summary', 'Technical details'), 'chat.technical'), el('p', `${card.action} ${JSON.stringify(card.input)}`, 'suggestion-change'));
    item.append(actions, technical);
    return item;
}

async function loadProposals() {
    const data = await getJSON('/api/chat/proposals');
    const cards = data.proposals || [];
    document.getElementById('chat-proposals').replaceChildren(...cards.map(proposalItem));
    document.getElementById('chat-waiting').hidden = !cards.length;
}

async function loadChat() {
    renderThread();
    try {
        await loadProposals();
    } catch (err) {
        say(err.message, 'error');
    }
}

async function askIfEnabled() {
    try {
        enabled = Boolean((await getJSON('/api/chat/status')).enabled);
    } catch {
        enabled = false;
    }
    document.getElementById('open-chat').hidden = !enabled;
}

export const chatEnabled = () => enabled;
const isOpen = () => !document.getElementById('chat-drawer').hidden;

function setOpen(open) {
    document.getElementById('chat-drawer').hidden = !open;
    document.body.classList.toggle('chat-open', open);
    if (open && document.body.classList.contains('nav-open')) {
        document.getElementById('nav-toggle').click(); // the phone's menu covers the drawer
    }
    document.getElementById('open-chat').setAttribute('aria-expanded', String(open));
}

// Open the drawer; `question` is put into its field, not sent.
export async function openChat(question = '') {
    await asked;
    if (!enabled) {
        await noticeAction({ title: 'Chat is off', message: 'It needs a language model, and AI is switched off.' });
        return;
    }
    if (!isOpen()) {
        returnTo = document.activeElement;
        setOpen(true);
        loadChat();
    }
    const input = document.getElementById('chat-input');
    if (question) input.value = question;
    input.focus();
}

// False when it was not open, so Escape can mean something else.
export function closeChat() {
    if (!isOpen()) return false;
    setOpen(false);
    if (returnTo?.isConnected) returnTo.focus();
    returnTo = null;
    return true;
}

export function bindChat() {
    asked = askIfEnabled();
    document.getElementById('open-chat').addEventListener('click', () => {
        if (!closeChat()) openChat();
    });
    document.getElementById('chat-close').addEventListener('click', closeChat);
    const form = document.getElementById('chat-form');
    const input = document.getElementById('chat-input');
    const send = document.getElementById('chat-send');
    input.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
        event.preventDefault();
        if (!event.repeat && !send.disabled) form.requestSubmit();
    });
    form?.addEventListener('submit', async (event) => {
        event.preventDefault();
        const question = input.value.trim();
        if (!question) return;
        const messages = [...thread(), { role: 'user', content: question }];
        saveThread(messages);
        renderThread();
        input.value = '';
        send.disabled = true;
        const started = Date.now();
        const thinking = () => say(`Thinking… ${Math.round((Date.now() - started) / 1000)} s`, 'muted');
        thinking();
        const clock = setInterval(thinking, 1000);
        try {
            const reply = await sendJSON('POST', '/api/chat', { messages: messages.slice(-MAX_MESSAGES) });
            clearInterval(clock);
            saveThread([...messages, { role: 'assistant', content: reply.answer }]);
            renderThread();
            const notes = [];
            if (reply.reads?.length) notes.push(`Read: ${reply.reads.join(', ')}`);
            if (reply.proposals?.length) notes.push(`${reply.proposals.length} proposal(s) to confirm`);
            if (reply.dropped?.length) notes.push(`${reply.dropped.length} proposal(s) dropped: ${reply.dropped.map((d) => d.reason).join('; ')}`);
            say(notes.join(' · '), 'muted');
            await loadProposals();
        } catch (err) {
            clearInterval(clock);
            say(err.message, 'error');
        } finally {
            send.disabled = false;
        }
    });
    document.getElementById('chat-clear')?.addEventListener('click', () => {
        saveThread([]);
        renderThread();
        say('', 'muted');
    });
}
