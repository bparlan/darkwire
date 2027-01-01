// frontend/static/keys.js
// Letters for the menu and the tabs: a letter opens a menu page, Shift and a
// letter a tab of the page that is open. Each is written on its button. The
// global key handler (app.js) asks here last, so a page's own keys come first.

const MENU = { today: 't', library: 'l', calendar: 'c', inbox: 'i', setup: 's' };
const TABS = {
    today: 'o', review: 'r', suggestions: 's',
    ideas: 'i', notes: 'n', articles: 'a', site: 's', contents: 'd', topics: 't', brands: 'b',
    week: 'w', scheduler: 's', history: 'h', results: 'r',
    platforms: 'p', audiences: 'a', categories: 'c', settings: 's',
};

// A Turkish keyboard has two letters i; both mean this one.
const letterOf = (key) => (key.length === 1 || key === 'i\u0307' ? key.replace(/[\u0130\u0131I]/, 'i').toLowerCase() : '');

function mark(button, letter, text) {
    const key = document.createElement('kbd');
    key.className = 'nav-key';
    key.textContent = text;
    key.setAttribute('aria-hidden', 'true');
    button.append(key);
    button.setAttribute('aria-keyshortcuts', letter);
}

export function bindKeys() {
    for (const button of document.querySelectorAll('.nav-item[data-open]')) {
        const letter = MENU[button.dataset.open];
        mark(button, letter, letter);
    }
    for (const button of document.querySelectorAll('.nav-item[data-view]')) {
        const letter = TABS[button.dataset.view];
        mark(button, `Shift+${letter.toUpperCase()}`, `\u21e7${letter.toUpperCase()}`);
    }
}

// Press the button a letter stands for; false when there is none.
export function navigationKey(event) {
    const letter = letterOf(event.key);
    if (!letter || event.repeat) return false;
    const button = event.shiftKey
        ? [...document.querySelectorAll('#page-tabs:not([hidden]) .nav-item[data-view]:not([hidden])')].find((tab) => TABS[tab.dataset.view] === letter)
        : [...document.querySelectorAll('.nav-item[data-open]')].find((item) => MENU[item.dataset.open] === letter);
    if (!button) return false;
    button.click();
    return true;
}
