// frontend/static/writer.js
//
// Fast writing (M48S4): a text appears letter by letter, line by line, as if
// typed very fast. All of it is in the page from the start, the rest only
// unseen, so lines never jump, a screen reader gets the whole text at once, and
// nothing waits for it. One frame moves one mark in the text, and only while it
// writes.

const LETTER_MS = 4;
export const WRITE_MS = 400; // the longest text takes no longer

const still = window.matchMedia('(prefers-reduced-motion: reduce)');
const texts = new WeakMap(); // node -> the text it shows or is writing
const frames = new WeakMap();

// Write `text` into `node`; the text already there is not written again.
export function write(node, text, atOnce = false) {
    if (texts.get(node) === text) return;
    texts.set(node, text);
    cancelAnimationFrame(frames.get(node));
    if (atOnce || still.matches) {
        node.textContent = text;
        return;
    }
    const seen = document.createTextNode('');
    const rest = document.createElement('span');
    rest.className = 'help-rest';
    rest.textContent = text;
    node.replaceChildren(seen, rest);
    const letters = [...text]; // whole letters, also emoji
    const lasts = Math.min(WRITE_MS, letters.length * LETTER_MS);
    let begun = null;
    const step = (now) => {
        begun ??= now;
        const part = (now - begun) / lasts;
        if (!(part < 1)) {
            node.textContent = text;
            return;
        }
        const count = Math.ceil(letters.length * part);
        seen.data = letters.slice(0, count).join('');
        rest.textContent = letters.slice(count).join('');
        frames.set(node, requestAnimationFrame(step));
    };
    frames.set(node, requestAnimationFrame(step));
}
