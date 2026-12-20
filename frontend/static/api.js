// frontend/static/api.js
//
// The one way the dashboard talks to /api. `request` returns the raw
// Response; `getJSON` and `sendJSON` parse the body and throw an ApiError
// carrying the server's `detail` (or `HTTP <status>`) when the answer is not
// ok. Observers registered with `onRequest` see every request (the activity
// bar labels the non-GET ones, and shows a failed one's detail), so nothing
// patches `window.fetch`.

const observers = new Set();

export class ApiError extends Error {
    constructor(message, status, data) {
        super(message);
        this.name = 'ApiError';
        this.status = status;
        this.data = data;
    }
}

// `observer({ method, url })` runs when a request starts; it may return
// `done(ok, detail)`, called once the request ends. Returns an unsubscribe.
export function onRequest(observer) {
    observers.add(observer);
    return () => observers.delete(observer);
}

function started(method, url) {
    const finishers = [];
    for (const observer of observers) {
        try {
            const done = observer({ method, url });
            if (typeof done === 'function') finishers.push(done);
        } catch (_err) {
            // An observer never breaks the request it watches.
        }
    }
    return (ok, detail) => {
        for (const done of finishers) {
            try {
                done(ok, detail);
            } catch (_err) {
                // Same as above.
            }
        }
    };
}

// `body` is sent as JSON when given; `headers` adds to (or overrides) ours.
export async function request(url, { method = 'GET', body, headers } = {}) {
    const verb = method.toUpperCase();
    const init = { method: verb, headers: { ...(headers || {}) } };
    if (body !== undefined) {
        init.headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(body);
    }
    const finish = started(verb, String(url));
    try {
        const response = await fetch(url, init);
        if (response.ok) {
            finish(true, `HTTP ${response.status}`);
        } else {
            // A clone, so the caller can still read the body.
            finish(false, errorMessage(response, await readJSON(response.clone())));
        }
        return response;
    } catch (err) {
        finish(false, err.message || 'network error');
        throw err;
    }
}

// The parsed body, or `{}` when there is none (or it is not JSON).
export async function readJSON(response) {
    return response.json().catch(() => ({}));
}

// FastAPI's validation detail is a list of `{loc, msg}`; `loc` starts with
// where the value was (body, query, path), which the operator does not need.
const DETAIL_LOCATIONS = new Set(['body', 'query', 'path']);

function formatDetailItem(item) {
    if (!item || typeof item !== 'object') return String(item ?? '');
    const loc = Array.isArray(item.loc)
        ? item.loc.filter((part, index) => index > 0 || !DETAIL_LOCATIONS.has(part))
        : [];
    const msg = item.msg ? String(item.msg) : '';
    return loc.length ? `${loc.join('.')}: ${msg}` : msg;
}

// The message a failed answer shows: the server's detail (a text, or a
// validation list as `loc: msg; ...`), else the status.
export function errorMessage(response, data) {
    const detail = data?.detail;
    if (typeof detail === 'string' && detail) return detail;
    if (Array.isArray(detail)) {
        const lines = detail.map(formatDetailItem).filter(Boolean);
        if (lines.length) return lines.join('; ');
    }
    // An action error: {code, message, hint} (the connect routes, M28).
    if (detail && typeof detail === 'object' && typeof detail.message === 'string') {
        return detail.hint ? `${detail.message} (${detail.hint})` : detail.message;
    }
    return `HTTP ${response.status}`;
}

export async function fetchJSON(url, options) {
    const response = await request(url, options);
    const data = await readJSON(response);
    if (!response.ok) throw new ApiError(errorMessage(response, data), response.status, data);
    return data;
}

export function getJSON(url) {
    return fetchJSON(url);
}

// POST/PUT/PATCH/DELETE; `body` is optional (no body, no Content-Type).
export function sendJSON(method, url, body) {
    return fetchJSON(url, { method, body });
}
