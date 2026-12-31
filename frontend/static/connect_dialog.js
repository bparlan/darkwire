// frontend/static/connect_dialog.js
// Connect a platform without pasting a key (M28S1): one dialog drives
// /api/connect/start and /api/connect/finish. Wallet steps sign in the
// browser wallets it finds, else say there is none and how to sign elsewhere; Mastodon opens the authorize page and takes
// the code; Bluesky finishes on its own callback page while this dialog waits
// for the flow to finish. A wallet with several Lens accounts gets a list to
// pick from. Everything is built with createElement and textContent.

import { helped } from './help.js';
import { getJSON, sendJSON } from './api.js';
import { canUse, useConnection } from './use_connection.js';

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
    const input = helped(el('input', { type: 'text', id, placeholder, autocomplete: 'off' }), 'connect.field');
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
    const close = helped(el('button', { type: 'button', text: 'Close' }), 'any.close');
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
    return helped(el('a', { ...props, href: url, text }), 'connect.link');
}

// Wallet extensions announce themselves (EIP-6963), so two installed wallets
// both show; one that only sets window.ethereum still counts.
const announcedWallets = new Map();
window.addEventListener('eip6963:announceProvider', (event) => {
    const { info, provider } = event.detail || {};
    if (info && provider) announcedWallets.set(info.uuid, { name: String(info.name || 'wallet'), provider });
});

function wallets() {
    window.dispatchEvent(new Event('eip6963:requestProvider'));
    if (announcedWallets.size) return [...announcedWallets.values()];
    return window.ethereum ? [{ name: 'browser wallet', provider: window.ethereum }] : [];
}

async function walletAccounts(provider) {
    return (await provider.request({ method: 'eth_requestAccounts' })) || [];
}

// EIP-1193 codes: 4001 the user declined; -32002 a request is already open.
function walletErrorText(err) {
    if (err && err.code === 4001) return 'You declined in the wallet. Press the button to try again.';
    if (err && err.code === -32002) return 'Your wallet already has a request open: click its icon in the browser toolbar.';
    return errorText(err);
}

function utf8Hex(text) {
    const bytes = new TextEncoder().encode(text);
    return `0x${Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')}`;
}

// A wallet refuses to sign for a page it is not connected to, so connect
// first; that is also when a different selected account shows.
async function signWith(provider, step) {
    const accounts = await walletAccounts(provider);
    if (!accounts.some((account) => account.toLowerCase() === step.address.toLowerCase())) {
        throw new Error(`This wallet offered ${accounts.join(', ') || 'no account'}, not ${step.address}. Switch to that account in the wallet, allow it for this page, and press again.`);
    }
    return step.step === 'sign_typed_data'
        ? provider.request({ method: 'eth_signTypedData_v4', params: [step.address, JSON.stringify(step.typed_data)] })
        : provider.request({ method: 'personal_sign', params: [utf8Hex(step.message), step.address] });
}

function errorText(err) {
    return err && err.message ? err.message : String(err);
}

async function finish(platform, flowId, payload) {
    showResult(platform, await sendJSON('POST', '/api/connect/finish', { flow_id: flowId, ...payload }));
}

function showResult(platform, result) {
    const body = [note(result.detail || 'Connected.', result.can_post === false ? 'error' : 'success')];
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
    const offer = el('div');
    render(TITLES[platform], [...body, offer], []);
    if (result.connected !== false && result.can_post !== false) offerToUse(platform, offer);
    document.dispatchEvent(new CustomEvent('darkwire:connected', { detail: { platform } }));
}

// Connected is not yet in use: say so, with the button that changes it.
async function offerToUse(platform, box) {
    try {
        const row = (await getJSON('/api/connections')).find((item) => item.platform === platform);
        if (row && canUse(row)) box.append(useConnection(row, () => document.dispatchEvent(new CustomEvent('darkwire:connected', { detail: { platform } }))));
    } catch {
        box.append(note('Connected, but not switched on. The platform\'s card has the switch.'));
    }
}

function numbered(items) {
    return el('ol', { className: 'connect-guide' }, items.map((parts) => el('li', {}, parts)));
}

function external(url, text) {
    return safeLink(url, text, { target: '_blank', rel: 'noopener noreferrer' });
}

// No wallet extension here: say so, and where the signature can come from.
function noWalletGuide(platform, isTyped) {
    const name = TITLES[platform].replace('Connect ', '');
    const guide = [
        note('This browser has no wallet extension, so no wallet will ask you to sign.', 'error'),
        el('p', {}, ['Is your wallet an extension in another browser (MetaMask, Rabby, ...)? Open ', el('code', { text: window.location.origin }), ` in that browser, go to Platforms, and press Connect ${name} there. A sign button appears.`]),
    ];
    if (isTyped) {
        guide.push(note('Is your wallet only on your phone? Install a wallet extension that can use the same account, then open this page in that browser.'));
        return guide;
    }
    guide.push(
        el('p', { text: 'Is your wallet only on your phone? Sign on a page that can reach it:' }),
        numbered([
            ['Press Copy message below.'],
            ['Open ', external('https://etherscan.io/verifiedSignatures', 'Etherscan\'s signature page'), ', press Sign Message and connect your phone wallet (WalletConnect).'],
            ['Paste the message unchanged, sign it, and approve in the phone wallet.'],
            ['Copy the value called Signature Hash, then press Close, not Publish. Paste it below and press Use pasted signature. Finish within 10 minutes.'],
        ]),
    );
    return guide;
}

function signStep(platform, step) {
    const isTyped = step.step === 'sign_typed_data';
    const shown = isTyped ? JSON.stringify(step.typed_data, null, 2) : step.message;
    const text = helped(el('textarea', { readonly: 'readonly', rows: isTyped ? '10' : '6', className: 'connect-sign-text', 'aria-label': 'Text to sign' }), 'connect.message');
    text.value = shown;
    const sig = field('connect-signature', 'Signature (only if you signed elsewhere)', '0x...');
    const status = el('p', { className: 'muted', role: 'status' });
    const found = wallets();
    const signButtons = found.map(({ name, provider }) => {
        const signNow = helped(el('button', { type: 'button', className: 'primary', text: `Sign in ${name}` }), 'connect.sign');
        signNow.addEventListener('click', async () => {
            signButtons.forEach((button) => { button.disabled = true; });
            status.textContent = 'Waiting for your wallet: approve the connection, then the signature. No popup? Click the wallet\'s icon in the browser toolbar.';
            try {
                const signature = await signWith(provider, step);
                status.textContent = 'Checking the signature...';
                await finish(platform, step.flow_id, { signature });
            } catch (err) {
                status.textContent = walletErrorText(err);
                signButtons.forEach((button) => { button.disabled = false; });
            }
        });
        return signNow;
    });
    const copy = helped(el('button', { type: 'button', text: 'Copy message' }), 'connect.copy');
    copy.addEventListener('click', async () => {
        try {
            await navigator.clipboard.writeText(shown);
            status.textContent = 'Message copied.';
        } catch (_err) {
            text.select();
            status.textContent = 'Could not copy: the message is selected, copy it yourself.';
        }
    });
    const submit = helped(el('button', { type: 'button', text: 'Use pasted signature' }), 'connect.finish');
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
    const guide = found.length
        ? [note('Press the sign button. Your wallet first asks to connect to this page, then to sign.')]
        : noWalletGuide(platform, isTyped);
    render(TITLES[platform], [
        note(step.note || ''),
        note(`Sign as ${step.address}${step.account ? ` for ${step.account}` : ''}.`),
        ...guide,
        text,
        sig.row,
        status,
    ], [...signButtons, copy, submit]);
}

function qrImage(svg, alt) {
    const img = el('img', { alt, className: 'connect-qr' });
    img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
    return img;
}

// Nostr: the dialog waits while the signer app approves (ownwire listens).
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
    const go = helped(el('button', { type: 'button', className: 'primary', text: 'Finish' }), 'connect.finish');
    go.addEventListener('click', () => waitForSigner(platform, step, status, go));
    render(TITLES[platform], [note(step.note || ''), status], [go]);
}

function scanStep(platform, step) {
    const status = note('');
    const uri = helped(el('textarea', { readonly: 'readonly', rows: '3', className: 'connect-sign-text' }), 'connect.address');
    uri.value = step.uri;
    render(TITLES[platform], [
        note(step.note || ''),
        qrImage(step.qr_svg, 'QR code: scan with your Nostr signer app'),
        uri,
        status,
    ], []);
    waitForSigner(platform, step, status, null);
}

// The platform sends the browser back to ownwire, which finishes the flow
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
    const submit = helped(el('button', { type: 'button', className: step.redirects ? '' : 'primary', text: step.redirects ? 'Use this address' : 'Connect' }), 'connect.finish');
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
            el('details', {}, [helped(el('summary', { text: 'The page did not come back to ownwire?' }), 'connect.stuck'), code.row, submit]),
        ], []);
        waitForFlow(platform, step, status);
        return;
    }
    render(TITLES[platform], [note(step.note || ''), el('p', {}, [link]), code.row, status], [submit]);
}

// Lens: one wallet, several accounts; the choice starts the sign-in.
function accountStep(platform, method, step) {
    const status = note('');
    const next = helped(el('button', { type: 'button', className: 'primary', text: 'Continue' }), 'connect.next');
    const options = step.accounts.map((account, index) => {
        const radio = helped(el('input', { type: 'radio', name: 'connect-account', value: account.address }), 'connect.account');
        radio.checked = index === 0;
        const role = account.owned ? 'owned by this wallet' : 'managed by this wallet';
        return el('label', { className: 'connect-account' }, [radio, el('span', { text: `${account.handle || account.address} (${role})` })]);
    });
    const list = el('fieldset', { className: 'connect-accounts' }, [
        el('legend', { text: 'Which account should ownwire post to?' }),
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

// Threads needs a Meta app of your own; the settings live in .env.
function threadsGuide() {
    const env = helped(el('textarea', { readonly: 'readonly', rows: '3', className: 'connect-sign-text', 'aria-label': 'Lines for .env' }), 'connect.env');
    env.value = 'THREADS_APP_ID=\nTHREADS_APP_SECRET=\nTHREADS_REDIRECT_URI=';
    return el('details', { className: 'connect-setup' }, [
        helped(el('summary', { text: 'Set up your Meta app (once)' }), 'connect.meta'),
        numbered([
            ['Open ', external('https://developers.facebook.com/apps/creation/', 'Meta: create an app'), ' and sign in with Facebook. Enter a name and email, choose the use case "Access the Threads API", choose not to connect a business portfolio, and finish.'],
            ['In the app: Use cases, Customize (Threads), and add the permissions threads_content_publish, threads_manage_insights and threads_read_replies. threads_basic is already there.'],
            ['On the same use case, open Settings. Copy the Threads app ID and the Threads app secret (not the Meta app ID at the top of the page). If they are not there, look in App settings, Basic.'],
            ['There, add a redirect callback URL: an https page you control, such as your own website. It needs no code: Meta only opens it with ?code=... at the end. If Meta also asks for deauthorize and deletion URLs, the same address will do. Save.'],
            ['Open App roles, Roles, Add People, Threads Tester, and enter your Threads username. Then accept the invitation in ', external('https://www.threads.com/settings/account', 'Threads account settings'), ', under Website permissions. The app can stay unpublished.'],
            ['Put the three values in the .env file in the ownwire folder, restart ownwire, and press Connect Threads again:', env],
        ]),
        el('p', {}, ['Meta\'s own guide: ', external('https://developers.facebook.com/docs/development/create-an-app/threads-use-case', 'Threads use case'), '.']),
    ]);
}

// Open the setup guide when the settings it produces are not there yet.
async function showUnset(platform, guide, status) {
    let answer;
    try {
        answer = await getJSON('/api/connect/status');
    } catch (_err) {
        return; // Continue reports the same gap
    }
    const rows = answer.platforms || [];
    const row = rows.find((item) => item.platform === platform);
    if (!row || !row.unset || !row.unset.length || !status.isConnected) return;
    guide.open = true;
    status.textContent = `Not in .env yet: ${row.unset.join(', ')}. Follow the steps above first.`;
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
        const qr = helped(el('button', { type: 'button', text: 'Show a QR code instead' }), 'connect.qr');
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
    if (platform === 'lens') {
        for (const { name, provider } of wallets()) {
            const fromWallet = helped(el('button', { type: 'button', text: `Use ${name}` }), 'connect.wallet');
            fromWallet.addEventListener('click', async () => {
                try { input.input.value = (await walletAccounts(provider))[0] || ''; } catch (err) { status.textContent = walletErrorText(err); }
            });
            buttons.push(fromWallet);
        }
    }
    const next = helped(el('button', { type: 'button', className: 'primary', text: 'Continue' }), 'connect.next');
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
        mastodon: 'No token to paste: you authorize ownwire on your server and paste the code it shows.',
        threads: 'No token to paste: you allow ownwire in Meta\'s page, then paste the address it opens. Meta requires your own (free) developer app for this.',
        bluesky: 'No app password: you approve ownwire on Bluesky\'s own page, and it sends you back to this app.',
        nostr: 'Your key stays in your signer app (nsec.app, Amber, ...): ownwire asks it to sign each post.',
    }[platform];
    const guide = platform === 'threads' ? threadsGuide() : null;
    render(TITLES[platform], [note(intro), ...(guide ? [guide] : []), input.row, status], buttons);
    input.input.focus();
    if (guide) showUnset(platform, guide, status);
}

export function openConnectDialog(platform) {
    if (!(platform in TITLES)) return;
    firstStep(platform);
}
