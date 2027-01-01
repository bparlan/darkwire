// frontend/static/theme.js
// The colour theme (Settings > Theme). A plain script in the page's head: the
// theme of the last visit is there before the first line is drawn. The left
// panel's data then says which one is saved on the server (rail.js).

(function () {
    const KEY = 'ownwire-theme';
    const DEFAULT = 'ownwire-black';

    function apply(theme) {
        const name = theme || DEFAULT;
        if (name === DEFAULT) delete document.documentElement.dataset.theme;
        else document.documentElement.dataset.theme = name;
        document.documentElement.style.colorScheme = name === 'monokai-pro-light' ? 'light' : 'dark';
    }

    window.ownwireTheme = {
        set(theme) {
            apply(theme);
            try {
                localStorage.setItem(KEY, theme);
            } catch (err) { /* private window: the server's answer sets it each time */ }
        },
    };
    try {
        apply(localStorage.getItem(KEY));
    } catch (err) {
        apply(DEFAULT);
    }
}());
