// frontend/static/chat.js
//
// The Chat view (M30). The thread lives in this page (sessionStorage); the
// server answers from read actions and stores any change the model proposes
// as a card. A proposal runs only when you press Confirm, as origin `chat`.
// The view stays hidden while AI is off.

import { getJSON, sendJSON } from './api.js';

const STORE_KEY = 'darkwire.chat.thread';
const MAX_MESSAGES = 20;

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
    document.getElementById('chat-thread').replaceChildren(...thread().map((message) => {
        const turn = el('li', message.content, `chat-turn chat-turn--${message.role}`);
        turn.dataset.role = message.role;
        return turn;
    }));
}

function proposalItem(card) {
    const item = el('li', null, 'suggestion');
    item.dataset.cardId = String(card.id);
    item.append(el('h3', card.title, 'suggestion-title'));
    if (card.detail) item.append(el('p', card.detail, 'muted'));
    item.append(el('p', `${card.action} ${JSON.stringify(card.input)}`, 'suggestion-change'));
    const actions = el('div', null, 'inbox-actions');
    for (const [label, verb, primary] of [['Confirm', 'confirm', true], ['Dismiss', 'dismiss', false]]) {
        const button = el('button', label, primary ? 'primary' : '');
        button.type = 'button';
        button.addEventListener('click', async () => {
            button.disabled = true;
            try {
                await sendJSON('POST', `/api/chat/proposals/${card.id}/${verb}`, {});
                say(verb === 'confirm' ? `Done: ${card.action}.` : 'Dismissed.', 'ok');
                await loadProposals();
            } catch (err) {
                button.disabled = false;
                say(err.message, 'error');
            }
        });
        actions.append(button);
    }
    item.append(actions);
    return item;
}

async function loadProposals() {
    const data = await getJSON('/api/chat/proposals');
    const cards = data.proposals || [];
    document.getElementById('chat-proposals').replaceChildren(
        ...(cards.length ? cards.map(proposalItem) : [el('li', 'Nothing waiting.', 'muted')]),
    );
}

export async function loadChat() {
    renderThread();
    try {
        await loadProposals();
    } catch (err) {
        say(err.message, 'error');
    }
}

async function showWhenEnabled() {
    try {
        const status = await getJSON('/api/chat/status');
        document.getElementById('nav-chat').toggleAttribute('data-off', !status.enabled);
    } catch {
        document.getElementById('nav-chat').setAttribute('data-off', '');
    }
}

export function bindChat() {
    showWhenEnabled();
    const form = document.getElementById('chat-form');
    const input = document.getElementById('chat-input');
    const send = document.getElementById('chat-send');
    form?.addEventListener('submit', async (event) => {
        event.preventDefault();
        const question = input.value.trim();
        if (!question) return;
        const messages = [...thread(), { role: 'user', content: question }];
        saveThread(messages);
        renderThread();
        input.value = '';
        send.disabled = true;
        say('Thinking…', 'muted');
        try {
            const reply = await sendJSON('POST', '/api/chat', { messages: messages.slice(-MAX_MESSAGES) });
            saveThread([...messages, { role: 'assistant', content: reply.answer }]);
            renderThread();
            const notes = [];
            if (reply.reads?.length) notes.push(`Read: ${reply.reads.join(', ')}`);
            if (reply.proposals?.length) notes.push(`${reply.proposals.length} proposal(s) to confirm below`);
            if (reply.dropped?.length) notes.push(`${reply.dropped.length} proposal(s) dropped: ${reply.dropped.map((d) => d.reason).join('; ')}`);
            say(notes.join(' · '), 'muted');
            await loadProposals();
        } catch (err) {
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
