// frontend/static/composer_check.js
// Composer check: type a draft into a platform's post box, never submit.


// Composer check: type one stored draft into the real post box, never submit.
export function resetComposerPanel(platform) {
    document.getElementById('composer-check').hidden = false;
    document.getElementById('composer-platform').textContent = platform;
    document.getElementById('composer-draft').textContent = '\u2026';
    document.getElementById('composer-observed').textContent = '\u2026';
    const image = document.getElementById('composer-image');
    image.hidden = true;
    image.removeAttribute('src');
    return document.getElementById('composer-note');
}

export async function runComposerCheck(ideaId, platform, button) {
    const note = resetComposerPanel(platform);
    note.className = 'composer-note muted';
    note.textContent = `Typing the stored draft into ${platform}'s composer. Nothing is submitted.`;
    button.disabled = true;
    try {
        const response = await fetch(`/api/ideas/${encodeURIComponent(ideaId)}/compose`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ platform }),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        renderComposerCheck(result);
    } catch (err) {
        note.className = 'composer-note error';
        note.textContent = `Composer check failed: ${err.message}`;
    } finally {
        button.disabled = false;
    }
}

export function renderComposerCheck(result) {
    const note = document.getElementById('composer-note');
    const attempt = result.attempt;
    document.getElementById('composer-draft').textContent =
        result.draft ? result.draft.body : '(no draft recorded for this attempt)';
    document.getElementById('composer-observed').textContent =
        attempt && attempt.observed_text ? attempt.observed_text : '(nothing read back)';
    if (attempt && attempt.evidence_path) {
        const image = document.getElementById('composer-image');
        image.src = `${result.evidence_url}?t=${Date.now()}`;
        image.alt = `Screenshot of the ${result.platform} post box holding the draft`;
        image.hidden = false;
    }
    note.className = 'composer-note';
    if (!attempt || attempt.status !== 'composed') {
        note.classList.add('error');
        const reason = (attempt && attempt.error) || 'no attempt recorded';
        note.textContent = `Composer check failed on ${result.platform}: ${reason}`;
    } else if (attempt.text_matches) {
        note.classList.add('healthy');
        note.textContent = `${result.platform}'s post box holds the draft verbatim. Nothing was submitted.`;
    } else {
        note.classList.add('warning');
        note.textContent = `The ${result.platform} post box text differs from the draft; compare both panes.`;
    }
}
