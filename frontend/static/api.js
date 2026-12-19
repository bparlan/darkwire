// frontend/static/api.js
//
// The one way the dashboard talks to /api. `request` returns the raw
// Response; `getJSON` and `sendJSON` parse the body and throw an ApiError
// carrying the server's `detail` (or `HTTP <status>`) when the answer is not
// ok. Observers registered with `onRequest` see every request (the activity
// bar labels the non-GET ones), so nothing patches `window.fetch`.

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
        finish(response.ok, `HTTP ${response.status}`);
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

// The message a failed answer shows: the server's text detail, else the status.
export function errorMessage(response, data) {
    const detail = data?.detail;
    return typeof detail === 'string' && detail ? detail : `HTTP ${response.status}`;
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
