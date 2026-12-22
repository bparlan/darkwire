// frontend/static/connect_dialog.js
// Connect a platform without pasting a key (M28S1): one dialog drives
// /api/connect/start and /api/connect/finish. Wallet steps sign in the
// browser wallet when there is one (window.ethereum), else show the text to
// sign and take the signature; Mastodon opens the authorize page and takes
// the code; Bluesky finishes on its own callback page while this dialog waits
// for the flow to finish. A wallet with several Lens accounts gets a list to
// pick from. Everything is built with createElement and textContent.

import { getJSON, sendJSON } from './api.js';

// How often the dialog asks whether a flow finished on its callback page.
const FLOW_POLL_MS = 2000;

const TITLES = {
    lens: 'Connect Lens',
    farcaster: 'Connect Farcaster',
    mastodon: 'Connect Mastodon',
    threads: 'Connect Threads',
    bluesky: 'Connect Bluesky',
    nostr: 'Connect Nostr',
};

let dialog = null;

function el(tag, props = {}, children = []) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
        if (key === 'className') node.className = value;
        else if (key === 'text') node.textContent = value;
        else node.setAttribute(key, value);
    }
    node.append(...children);
    return node;
}

// `example` stays visible below the input: a placeholder goes as you type.
function field(id, labelText, placeholder, example = '') {
    const input = el('input', { type: 'text', id, placeholder, autocomplete: 'off' });
    const children = [el('label', { for: id, text: labelText }), input];
    if (example) {
        input.setAttribute('aria-describedby', `${id}-example`);
        children.push(el('p', { className: 'muted field-example', id: `${id}-example`, text: `Example: ${example}` }));
    }
    return { input, row: el('div', { className: 'form-group' }, children) };
}

function ensureDialog() {
    if (dialog) return dialog;
    dialog = el('dialog', { id: 'connect-dialog', className: 'app-dialog', 'aria-labelledby': 'connect-dialog-title' });
    document.body.appendChild(dialog);
    return dialog;
}

function render(title, body, buttons) {
    const box = ensureDialog();
    const close = el('button', { type: 'button', text: 'Close' });
    close.addEventListener('click', () => box.close());
    box.replaceChildren(
        el('h3', { id: 'connect-dialog-title', text: title }),
        ...body,
        el('div', { className: 'dialog-actions' }, [...buttons, close]),
    );
    if (!box.open) box.showModal();
}

function note(text, className = 'muted') {
    return el('p', { className, text });
}

// A link only for an http(s) address, as safeLink elsewhere: a platform's
// answer (Neynar's approval_url, an authorize page) never becomes a
// javascript: or data: href. Anything else shows as plain text.
function safeLink(url, text, props = {}) {
    if (!/^https?:\/\//i.test(url || '')) return el('span', { text: url || text });
    return el('a', { ...props, href: url, text });
}

function wallet() {
    return typeof window !== 'undefined' ? window.ethereum : undefined;
}

async function walletAddress() {
    const accounts = await wallet().request({ method: 'eth_requestAccounts' });
    return accounts && accounts[0];
}

function errorText(err) {
    return err && err.message ? err.message : String(err);
}

async function finish(platform, flowId, payload) {
    showResult(platform, await sendJSON('POST', '/api/connect/finish', { flow_id: flowId, ...payload }));
}

function showResult(platform, result) {
    const body = [note(result.detail || 'Connected.', 'success')];
    if (result.approval_url) {
        if (result.qr_svg) {
            const img = el('img', { alt: 'QR code: open in the Farcaster app', className: 'connect-qr' });
            img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(result.qr_svg)}`;
            body.push(img);
        }
        body.push(note('Scan with your phone, or open the link on it, and approve in the Farcaster app.'));
        const link = safeLink(result.approval_url, result.approval_url);
        body.push(el('p', {}, [link]));
    }
    render(TITLES[platform], body, []);
    document.dispatchEvent(new CustomEvent('darkwire:connected', { detail: { platform } }));
}

function signStep(platform, step) {
    const isTyped = step.step === 'sign_typed_data';
    const shown = isTyped ? JSON.stringify(step.typed_data, null, 2) : step.message;
    const text = el('textarea', { readonly: 'readonly', rows: isTyped ? '10' : '6', className: 'connect-sign-text' });
    text.value = shown;
    const sig = field('connect-signature', 'Signature (only if you signed elsewhere)', '0x...');
    const status = note('');
    const buttons = [];
    if (wallet()) {
        const signNow = el('button', { type: 'button', className: 'primary', text: 'Sign in browser wallet' });
        signNow.addEventListener('click', async () => {
            signNow.disabled = true;
            status.textContent = 'Waiting for your wallet...';
            try {
                const signature = isTyped
                    ? await wallet().request({ method: 'eth_signTypedData_v4', params: [step.address, JSON.stringify(step.typed_data)] })
                    : await wallet().request({ method: 'personal_sign', params: [step.message, step.address] });
                await finish(platform, step.flow_id, { signature });
            } catch (err) {
                status.textContent = errorText(err);
                signNow.disabled = false;
            }
        });
        buttons.push(signNow);
    }
    const submit = el('button', { type: 'button', text: 'Use pasted signature' });
    submit.addEventListener('click', async () => {
        const signature = sig.input.value.trim();
        if (!signature) { status.textContent = 'Paste the signature first.'; return; }
        submit.disabled = true;
        try {
            await finish(platform, step.flow_id, { signature });
        } catch (err) {
            status.textContent = errorText(err);
            submit.disabled = false;
        }
    });
    buttons.push(submit);
    render(TITLES[platform], [
        note(step.note || ''),
        note(`Sign as ${step.address}${step.account ? ` for ${step.account}` : ''}.`),
        text,
        sig.row,
        status,
    ], buttons);
}

function qrImage(svg, alt) {
    const img = el('img', { alt, className: 'connect-qr' });
    img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
    return img;
}

// Nostr: the dialog waits while the signer app approves (Darkwire listens).
async function waitForSigner(platform, step, status, button) {
    if (button) button.disabled = true;
    status.textContent = 'Waiting for your signer app (up to two minutes)...';
    try {
        await finish(platform, step.flow_id, {});
    } catch (err) {
        status.textContent = errorText(err);
        if (button) button.disabled = false;
    }
}

function approveStep(platform, step) {
    const status = note('');
    const go = el('button', { type: 'button', className: 'primary', text: 'Finish' });
    go.addEventListener('click', () => waitForSigner(platform, step, status, go));
    render(TITLES[platform], [note(step.note || ''), status], [go]);
}

function scanStep(platform, step) {
    const status = note('');
    const uri = el('textarea', { readonly: 'readonly', rows: '3', className: 'connect-sign-text' });
    uri.value = step.uri;
    render(TITLES[platform], [
        note(step.note || ''),
        qrImage(step.qr_svg, 'QR code: scan with your Nostr signer app'),
        uri,
        status,
    ], []);
    waitForSigner(platform, step, status, null);
}

// The platform sends the browser back to Darkwire, which finishes the flow
// there: wait for that, for as long as this step is on screen.
async function waitForFlow(platform, step, status) {
    while (dialog.open && status.isConnected) {
        await new Promise((resolve) => { setTimeout(resolve, FLOW_POLL_MS); });
        if (!dialog.open || !status.isConnected) return;
        let flow;
        try {
            flow = await getJSON(`/api/connect/flow/${encodeURIComponent(step.flow_id)}`);
        } catch (_err) {
            continue; // the app may be restarting; ask again
        }
        if (!dialog.open || !status.isConnected) return;
        if (flow.state === 'finished') {
            showResult(platform, { detail: flow.detail });
            return;
        }
        if (flow.state === 'expired') {
            status.textContent = 'This request expired. Close this and connect again.';
            return;
        }
        if (flow.detail) status.textContent = `Not connected: ${flow.detail}`;
    }
}

function urlStep(platform, step) {
    const link = safeLink(step.url, 'Open the authorize page', { target: '_blank', rel: 'noopener noreferrer' });
    const code = field('connect-code', step.redirects ? 'Whole address of the page that did not load' : 'Code shown after you authorize (or the whole address)', '');
    const status = note('');
    const submit = el('button', { type: 'button', className: step.redirects ? '' : 'primary', text: step.redirects ? 'Use this address' : 'Connect' });
    submit.addEventListener('click', async () => {
        const value = code.input.value.trim();
        if (!value) { status.textContent = 'Paste the code first.'; return; }
        submit.disabled = true;
        try {
            await finish(platform, step.flow_id, { code: value });
        } catch (err) {
            status.textContent = errorText(err);
            submit.disabled = false;
        }
    });
    if (step.redirects) {
        status.textContent = 'Waiting for you to approve on the page...';
        render(TITLES[platform], [
            note(step.note || ''),
            el('p', {}, [link]),
            status,
            el('details', {}, [el('summary', { text: 'The page did not come back to Darkwire?' }), code.row, submit]),
        ], []);
        waitForFlow(platform, step, status);
        return;
    }
    render(TITLES[platform], [note(step.note || ''), el('p', {}, [link]), code.row, status], [submit]);
}

// Lens: one wallet, several accounts; the choice starts the sign-in.
function accountStep(platform, method, step) {
    const status = note('');
    const next = el('button', { type: 'button', className: 'primary', text: 'Continue' });
    const options = step.accounts.map((account, index) => {
        const radio = el('input', { type: 'radio', name: 'connect-account', value: account.address });
        radio.checked = index === 0;
        const role = account.owned ? 'owned by this wallet' : 'managed by this wallet';
        return el('label', { className: 'connect-account' }, [radio, el('span', { text: `${account.handle || account.address} (${role})` })]);
    });
    const list = el('fieldset', { className: 'connect-accounts' }, [
        el('legend', { text: 'Which account should Darkwire post to?' }),
        ...options,
    ]);
    next.addEventListener('click', async () => {
        const account = list.querySelector('input:checked').value;
        next.disabled = true;
        status.textContent = 'Asking the platform...';
        try {
            showStep(platform, method, await sendJSON('POST', '/api/connect/start', { platform, method, address: step.address, account }));
        } catch (err) {
            status.textContent = errorText(err);
            next.disabled = false;
        }
    });
    render(TITLES[platform], [list, status], [next]);
}

function showStep(platform, method, step) {
    if (step.step === 'open_url') urlStep(platform, step);
    else if (step.step === 'approve_in_app') approveStep(platform, step);
    else if (step.step === 'scan_qr') scanStep(platform, step);
    else if (step.step === 'choose_account') accountStep(platform, method, step);
    else signStep(platform, step);
}

function firstStep(platform) {
    const inputs = {
        lens: field('connect-input', 'Wallet address that owns or manages your Lens account', '0x...', '0x followed by 40 letters and digits (only the address)'),
        farcaster: field('connect-input', 'FID of the account that signs (yours)', '12345', '12345 (a number, not your @name)'),
        mastodon: field('connect-input', 'Your Mastodon handle or server', '@you@mastodon.social', '@you@mastodon.social, https://mastodon.social/@you or mastodon.social'),
        threads: field('connect-input', 'Redirect address registered in your Meta app (empty: THREADS_REDIRECT_URI)', 'https://', 'https://example.com/callback'),
        bluesky: field('connect-input', 'Your Bluesky handle', 'you.bsky.social', 'you.bsky.social'),
        nostr: field('connect-input', 'bunker:// address from your signer app (or show a QR code instead)', 'bunker://...'),
    };
    const key = { lens: 'address', farcaster: 'fid', mastodon: 'instance', threads: 'redirect_uri', bluesky: 'handle', nostr: 'bunker' }[platform];
    const method = { lens: 'wallet', farcaster: 'wallet', mastodon: 'oauth', threads: 'oauth', bluesky: 'oauth', nostr: 'bunker' }[platform];
    const optional = platform === 'threads';
    const input = inputs[platform];
    const status = note('');
    const buttons = [];
    if (platform === 'nostr') {
        const qr = el('button', { type: 'button', text: 'Show a QR code instead' });
        qr.addEventListener('click', async () => {
            qr.disabled = true;
            try {
                const step = await sendJSON('POST', '/api/connect/start', { platform, method: 'nostrconnect' });
                scanStep(platform, step);
            } catch (err) {
                status.textContent = errorText(err);
                qr.disabled = false;
            }
        });
        buttons.push(qr);
    }
    if (platform === 'lens' && wallet()) {
        const fromWallet = el('button', { type: 'button', text: 'Use browser wallet' });
        fromWallet.addEventListener('click', async () => {
            try { input.input.value = (await walletAddress()) || ''; } catch (err) { status.textContent = errorText(err); }
        });
        buttons.push(fromWallet);
    }
    const next = el('button', { type: 'button', className: 'primary', text: 'Continue' });
    next.addEventListener('click', async () => {
        const value = input.input.value.trim();
        if (!value && !optional) { status.textContent = 'Fill this in first.'; return; }
        next.disabled = true;
        status.textContent = 'Asking the platform...';
        try {
            const payload = { platform, method };
            if (value) payload[key] = value;
            const step = await sendJSON('POST', '/api/connect/start', payload);
            showStep(platform, method, step);
        } catch (err) {
            status.textContent = errorText(err);
            next.disabled = false;
        }
    });
    buttons.push(next);
    const intro = {
        lens: 'No recovery phrase: you sign Lens\'s sign-in message in your wallet.',
        farcaster: 'No recovery phrase: you sign the signer request in your wallet, then approve it in the Farcaster app.',
        mastodon: 'No token to paste: you authorize Darkwire on your server and paste the code it shows.',
        threads: 'No token to paste: you allow Darkwire in Meta\'s page, then paste the code from the address it opens. THREADS_APP_ID and THREADS_APP_SECRET must be in .env.',
        bluesky: 'No app password: you approve Darkwire on Bluesky\'s own page, and it sends you back to this app.',
        nostr: 'Your key stays in your signer app (nsec.app, Amber, ...): Darkwire asks it to sign each post.',
    }[platform];
    render(TITLES[platform], [note(intro), input.row, status], buttons);
    input.input.focus();
}

export function openConnectDialog(platform) {
    if (!(platform in TITLES)) return;
    firstStep(platform);
}
