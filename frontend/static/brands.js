// frontend/static/brands.js
// Brands view: the Brand Ledger, handles, hashtags and variants.

import { platformIcon } from './icons.js';
import { brandUsageFor, loadBrandUsage, renderBrandUsage } from './brand_usage.js';
import { noticeAction, promptAction } from './ui.js';
import { PLATFORM_ORDER, brandHandleLabel, brandProfileUrl, formatAge, formatWhen } from './shared.js';
import { loadContents } from './contents.js';

// Brands: one handle per platform, resolved into every draft before it ships.
export let brandPlatformsCache = null;

export async function loadBrandPlatforms() {
    if (brandPlatformsCache) return brandPlatformsCache;
    try {
        const response = await fetch('/api/connections');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const rows = await response.json();
        brandPlatformsCache = rows
            .filter((row) => row.connectable !== false)
            .map((row) => row.platform)
            .sort((a, b) => PLATFORM_ORDER.indexOf(a) - PLATFORM_ORDER.indexOf(b));
    } catch (err) {
        brandPlatformsCache = [];
    }
    return brandPlatformsCache;
}

export function setBrandStatus(message, tone) {
    const status = document.getElementById('brand-status');
    status.textContent = message || '';
    status.className = tone === 'error' ? 'composer-note error' : 'muted';
    const dialogStatus = document.getElementById('brand-dialog-status');
    if (dialogStatus) {
        dialogStatus.textContent = tone === 'error' ? message || '' : '';
    }
}

// ``prefill`` is a key to start from (an untracked handle); a click passes an
// event instead, which starts empty.
export function openBrandDialog(prefill) {
    const dialog = document.getElementById('brand-dialog');
    if (!dialog) return;
    setBrandStatus('');
    const key = document.getElementById('brand-key');
    const name = document.getElementById('brand-name');
    const hashtag = document.getElementById('brand-hashtag');
    key.value = typeof prefill === 'string' ? prefill : '';
    name.value = '';
    hashtag.value = '';
    if (!dialog.open) dialog.showModal();
    key.focus();
    key.select();
}

export async function brandRequest(path, options) {
    const response = await fetch(path, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
    return data;
}

export async function addBrand() {
    const button = document.getElementById('brand-add-btn');
    if (button.disabled) return;
    const keyInput = document.getElementById('brand-key');
    const nameInput = document.getElementById('brand-name');
    const hashtagInput = document.getElementById('brand-hashtag');
    const key = keyInput.value.trim();
    const displayName = nameInput.value.trim();
    const hashtag = hashtagInput.value.trim();
    if (!key) {
        setBrandStatus('A key is required.', 'error');
        keyInput.focus();
        return;
    }
    button.disabled = true;
    try {
        await brandRequest('/api/brands', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                key,
                display_name: displayName || null,
                hashtag: hashtag || null,
            }),
        });
        keyInput.value = '';
        nameInput.value = '';
        hashtagInput.value = '';
        document.getElementById('brand-dialog')?.close();
        setBrandStatus(`Added ${key}.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`Add failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

export async function saveBrandHandle(key, platform, button) {
    const username = await promptAction({
        title: `Set ${platform} handle for ${key}`,
        message: 'The handle is stored on the brand ledger; stored drafts are not rewritten.',
        label: 'Username',
        value: button.dataset.current || '',
        confirmLabel: 'Save handle',
    });
    if (username === null) return;
    const trimmed = username.trim();
    if (!trimmed) {
        setBrandStatus('A handle cannot be empty.', 'error');
        return;
    }
    button.disabled = true;
    try {
        const profileUrl = (button.dataset.profileUrl || '').trim();
        const payload = { username: trimmed };
        if (profileUrl) payload.profile_url = profileUrl;
        await brandRequest(
            `/api/brands/${encodeURIComponent(key)}/handles/${encodeURIComponent(platform)}`,
            {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            },
        );
        setBrandStatus(`Saved ${key} on ${platform}.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`Handle save failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

export async function saveBrandHashtag(brand, button) {
    const value = await promptAction({
        title: `Set baseline hashtag for ${brand.key}`,
        message:
            'Used when a platform has no handle; clear it to derive from the display name. Stored drafts keep their text until re-rendered.',
        label: 'Baseline hashtag',
        value: brand.hashtag || '',
        confirmLabel: 'Save hashtag',
    });
    if (value === null) return;
    button.disabled = true;
    try {
        await brandRequest(`/api/brands/${encodeURIComponent(brand.key)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ hashtag: value.trim() }),
        });
        setBrandStatus(`Saved ${brand.key} baseline hashtag.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`Hashtag update failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

export async function brandAction(key, action, button) {
    button.disabled = true;
    try {
        await brandRequest(
            `/api/brands/${encodeURIComponent(key)}/${action}`,
            { method: 'POST' },
        );
        const label = action === 'recheck' ? 'Mark checked' : action;
        setBrandStatus(`${label} applied to ${key}.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`${action} failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

export async function rerenderDraft(draft, button) {
    button.disabled = true;
    try {
        await brandRequest(
            `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}/rerender`,
            { method: 'POST' },
        );
        await loadContents();
    } catch (err) {
        await noticeAction({ title: 'Re-render failed', message: err.message });
    } finally {
        button.disabled = false;
    }
}

export async function toggleVariants(draft, cell, button) {
    const open = cell.querySelector('.variant-list');
    if (open) {
        open.remove();
        button.textContent = 'Versions';
        return;
    }
    button.disabled = true;
    try {
        const rows = await brandRequest(
            `/api/contents/${encodeURIComponent(draft.idea_id)}/${encodeURIComponent(draft.platform)}/variants`,
        );
        const list = document.createElement('div');
        list.className = 'variant-list';
        for (const row of rows) {
            const line = document.createElement('div');
            line.className = 'attempt-note';
            const limit = row.limit == null ? 'no limit' : row.limit;
            line.textContent = `${row.spec_id} · ${row.created_at} · ${row.provider}/${row.model} · ${row.chars}/${limit} chars`;
            const body = document.createElement('div');
            body.className = 'draft-body';
            body.textContent = row.body;
            list.append(line, body);
        }
        cell.appendChild(list);
        button.textContent = 'Hide versions';
    } catch (err) {
        await noticeAction({ title: 'Versions failed', message: err.message });
    } finally {
        button.disabled = false;
    }
}

export async function renameBrand(brand, button) {
    const displayName = await promptAction({
        title: `Rename ${brand.key}`,
        message: 'The key and stored draft text stay unchanged.',
        label: 'Display name',
        value: brand.display_name,
        confirmLabel: 'Save name',
    });
    if (displayName == null) return;
    const trimmed = displayName.trim();
    if (!trimmed) {
        setBrandStatus('Display name must not be empty.', 'error');
        return;
    }
    button.disabled = true;
    try {
        await brandRequest(`/api/brands/${encodeURIComponent(brand.key)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ display_name: trimmed }),
        });
        setBrandStatus(`Renamed ${brand.key} to ${trimmed}.`);
        await loadBrands();
    } catch (err) {
        setBrandStatus(`Rename failed: ${err.message}`, 'error');
    } finally {
        button.disabled = false;
    }
}

export function buildBrandHead(platforms) {
    const head = document.getElementById('brand-head-row');
    head.innerHTML = '';
    const columns = [
        { label: 'Brand' },
        { label: '#', aria: 'Baseline hashtag', title: 'Baseline hashtag: used where a brand has no handle' },
        ...platforms.map((platform) => ({ label: platform, platform })),
        { label: 'Checked' },
        { label: 'Actions' },
    ];
    const widths = [
        '9%',
        '11%',
        ...platforms.map((platform) => (platform === 'facebook_pages' ? '11.5%' : '8.6%')),
        '7%',
        '17%',
    ];
    const table = head.closest('table');
    let colgroup = table.querySelector('colgroup');
    if (!colgroup) {
        colgroup = document.createElement('colgroup');
        table.prepend(colgroup);
    }
    colgroup.innerHTML = '';
    for (const width of widths) {
        const col = document.createElement('col');
        col.style.width = width;
        colgroup.appendChild(col);
    }
    for (const column of columns) {
        const th = document.createElement('th');
        th.scope = 'col';
        th.title = column.title || column.label;
        if (column.platform) {
            // Icon only; the name stays for screen readers and the tooltip.
            th.className = 'platform-col';
            th.setAttribute('aria-label', column.label);
            th.appendChild(platformIcon(column.platform));
        } else {
            if (column.aria) th.setAttribute('aria-label', column.aria);
            th.appendChild(document.createTextNode(column.label));
        }
        head.appendChild(th);
    }
}

export async function loadBrands() {
    const tbody = document.getElementById('brands-tbody');
    tbody.innerHTML = '';
    let platformCount = 0;
    try {
        const includeArchived = document.getElementById('brand-include-archived').checked;
        const platforms = await loadBrandPlatforms();
        platformCount = platforms.length;
        buildBrandHead(platforms);
        const [brands, coverage, usage] = await Promise.all([
            brandRequest(`/api/brands?include_archived=${includeArchived}`),
            brandRequest('/api/brands/coverage'),
            loadBrandUsage(),
        ]);
        renderBrandUsage(usage, { onChanged: loadBrands, onAddBrand: openBrandDialog });
        const gaps = coverage.filter((entry) => (entry.missing || []).length);
        const missing = gaps.reduce((total, entry) => total + entry.missing.length, 0);
        const handles = brands.reduce((total, brand) => total + Object.keys(brand.handles || {}).length, 0);
        document.getElementById('brand-summary').textContent = `${brands.length} brands · ${handles} handles${missing ? ` · ${missing} N/A` : ''}`;
        // The full gap list is the hover text; the panel below ranks the gaps
        // that matter (the handles your ideas use).
        const coverageText = !brands.length
            ? 'No active brands yet.'
            : gaps.length
                ? `${missing} platforms have no handle (N/A): those brands are never tagged there; their hashtag stands in.`
                : 'Every active brand has a handle on every connectable platform.';
        const coverageLine = document.getElementById('brand-coverage');
        coverageLine.textContent = coverageText;
        coverageLine.title = gaps.map((entry) => `${entry.key}: ${entry.missing.join(', ')}`).join('\n');
        if (!brands.length) {
            const row = document.createElement('tr');
            const cell = document.createElement('td');
            cell.colSpan = platforms.length + 4;
            cell.className = 'empty-state';
            const title = document.createElement('strong');
            title.textContent = 'No brands yet.';
            const copy = document.createElement('p');
            copy.className = 'muted';
            copy.textContent = 'Add a key, display name and optional baseline hashtag above, then set each platform handle. Drafts reference the brand with {{brand:key}}; unresolved tokens block publishing.';
            const action = document.createElement('button');
            action.type = 'button';
            action.textContent = 'Add the first brand';
            action.addEventListener('click', openBrandDialog);
            cell.append(title, copy, action);
            row.appendChild(cell);
            tbody.appendChild(row);
            return;
        }
        for (const brand of brands) {
            const row = document.createElement('tr');
            const brandCell = document.createElement('td');
            const name = document.createElement('div');
            name.textContent = brand.display_name;
            const token = document.createElement('code');
            token.className = 'muted-id';
            token.title = `{{brand:${brand.key}}}`;
            token.append('{{brand:', document.createElement('wbr'), `${brand.key}}}`);
            brandCell.append(name, token);
            const used = brandUsageFor(usage, brand.key);
            const usedIn = used ? used.ideas.length : 0;
            const typedIn = used ? used.typed_ideas.length : 0;
            const useLine = document.createElement('div');
            useLine.className = 'muted-id brand-use-line';
            useLine.textContent = usedIn || typedIn
                ? `in ${usedIn} idea${usedIn === 1 ? '' : 's'}${typedIn ? ` · typed in ${typedIn}` : ''}`
                : 'not used yet';
            if (typedIn) useLine.dataset.tone = 'warn';
            brandCell.appendChild(useLine);
            if (brand.archived_at) {
                const archived = document.createElement('span');
                archived.className = 'chip paused';
                archived.textContent = 'archived';
                brandCell.appendChild(archived);
            }

            const hashtagCell = document.createElement('td');
            hashtagCell.className = 'hashtag-cell';
            const hashtagText = document.createElement('span');
            hashtagText.className = 'hashtag-name';
            hashtagText.textContent = brand.hashtag || '—';
            hashtagText.title = brand.hashtag || '';
            if (!brand.hashtag) hashtagText.classList.add('muted');
            const hashtagButton = document.createElement('button');
            hashtagButton.type = 'button';
            hashtagButton.className = 'hashtag-edit';
            hashtagButton.textContent = 'Edit';
            hashtagButton.setAttribute(
                'aria-label',
                `Edit ${brand.key} baseline hashtag`,
            );
            hashtagButton.addEventListener('click', () => saveBrandHashtag(brand, hashtagButton));
            hashtagCell.append(hashtagText, hashtagButton);

            const handleCells = [];
            for (const platform of platforms) {
                const handle = (brand.handles || {})[platform];
                const cell = document.createElement('td');
                cell.className = 'handle-cell';
                const text = document.createElement('span');
                text.className = 'handle-name';
                const profileUrl = handle ? brandProfileUrl(platform, handle) : null;
                if (!handle) {
                    // No official account here: never tagged, the hashtag stands in.
                    text.textContent = 'N/A';
                    text.title = `${brand.display_name} has no ${platform} account; posts use ${brand.hashtag}`;
                    text.classList.add('muted');
                } else {
                    const label = brandHandleLabel(platform, handle);
                    text.title = label;
                    if (profileUrl) {
                        const link = document.createElement('a');
                        link.href = profileUrl;
                        link.target = '_blank';
                        link.rel = 'noopener noreferrer';
                        link.className = 'handle-link';
                        link.textContent = label;
                        link.setAttribute(
                            'aria-label',
                            `${brand.key} ${platform} profile: ${label}`,
                        );
                        text.appendChild(link);
                    } else {
                        text.textContent = label;
                    }
                }
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'handle-edit';
                button.textContent = handle ? 'Edit' : 'Set';
                button.dataset.current = handle ? handle.username : '';
                button.dataset.profileUrl = profileUrl || '';
                button.dataset.platform = platform;
                button.setAttribute(
                    'aria-label',
                    `${handle ? 'Edit' : 'Set'} ${brand.key} ${platform} handle`,
                );
                button.addEventListener('click', () => saveBrandHandle(brand.key, platform, button));
                cell.append(text, button);
                handleCells.push(cell);
            }

            const checkedCell = document.createElement('td');
            const chip = document.createElement('span');
            chip.className = `chip ${brand.stale ? 'stale' : 'fresh'}`;
            chip.textContent = brand.stale ? 'stale' : 'checked';
            const when = document.createElement('div');
            when.className = 'muted-id';
            when.textContent = formatAge(brand.checked_at);
            if (brand.checked_at) when.title = formatWhen(brand.checked_at);
            checkedCell.append(chip, when);

            const actionsCell = document.createElement('td');
            const actions = document.createElement('div');
            actions.className = 'row-actions brand-actions';
            const renameButton = document.createElement('button');
            renameButton.type = 'button';
            renameButton.textContent = 'Rename';
            renameButton.setAttribute('aria-label', `Rename ${brand.key}`);
            renameButton.addEventListener('click', () => renameBrand(brand, renameButton));
            actions.appendChild(renameButton);
            const recheckButton = document.createElement('button');
            recheckButton.type = 'button';
            recheckButton.textContent = 'Check';
            recheckButton.setAttribute('aria-label', `Mark ${brand.key} handles checked now`);
            recheckButton.addEventListener('click', () => brandAction(brand.key, 'recheck', recheckButton));
            actions.appendChild(recheckButton);
            const archiveAction = brand.archived_at ? 'unarchive' : 'archive';
            const archiveButton = document.createElement('button');
            archiveButton.type = 'button';
            archiveButton.textContent = brand.archived_at ? 'Unarchive' : 'Archive';
            archiveButton.setAttribute('aria-label', `${archiveButton.textContent} ${brand.key}`);
            archiveButton.addEventListener('click', () => brandAction(brand.key, archiveAction, archiveButton));
            actions.appendChild(archiveButton);
            actionsCell.appendChild(actions);

            row.append(brandCell, hashtagCell, ...handleCells, checkedCell, actionsCell);
            tbody.appendChild(row);
        }
    } catch (err) {
        const row = document.createElement('tr');
        const cell = document.createElement('td');
        cell.colSpan = platformCount + 4;
        cell.textContent = `Error: ${err.message}`;
        row.appendChild(cell);
        tbody.appendChild(row);
    }
}
