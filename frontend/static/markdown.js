// frontend/static/markdown.js
//
// A preview of an article's Markdown (M43S1). It builds elements and sets their
// text; no text ever becomes HTML, so nothing in an article can run here. No
// picture is loaded: its place and description are shown. Close to how the site
// shows a post, not the same: tables stay plain text.

const DEPTH_MAX = 6; // lists in lists, bold in links
const SAFE_LINK = /^(https?:\/\/|mailto:)/i;
const FENCE = /^ {0,3}(`{3,}|~{3,})/;
const HEADING = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/;
const QUOTE = /^ {0,3}>\s?/;
const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const ADDRESS = /^https?:\/\/[^\s<>]+/;
const PAIRS = [['**', 'strong'], ['__', 'strong'], ['~~', 'del'], ['*', 'em'], ['_', 'em']];

function el(tag, text) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    return node;
}

// `[text](address "title")` or `![text](address)` at `from`, or null.
function linkAt(text, from) {
    const close = text.indexOf('](', from);
    if (close < 0 || text.slice(from, close).includes('\n\n')) return null;
    let open = 1;
    for (let at = close + 2; at < text.length; at += 1) {
        if (text[at] === '\n') return null;
        if (text[at] === '(') open += 1;
        else if (text[at] === ')') open -= 1;
        if (open === 0) {
            const address = text.slice(close + 2, at).trim().split(/\s+"/)[0];
            return { label: text.slice(from, close), address, end: at + 1 };
        }
    }
    return null;
}

function link(label, address, depth) {
    const node = el(SAFE_LINK.test(address) ? 'a' : 'span');
    if (node.tagName === 'A') {
        node.href = address;
        node.target = '_blank';
        node.rel = 'noopener noreferrer';
    } else {
        node.className = 'md-link'; // an address on the site itself, or an unusable one
    }
    node.title = address;
    inline(node, label, depth + 1);
    return node;
}

// Add `text` to `into`: links, code, bold and italics as elements.
function inline(into, text, depth = 0) {
    let plain = '';
    const flush = () => {
        const lines = plain.split('\n');
        lines.forEach((line, index) => {
            if (index) into.append(el('br')); // the site keeps line breaks
            if (line) into.append(line);
        });
        plain = '';
    };
    const add = (node) => {
        flush();
        into.append(node);
    };
    let at = 0;
    while (at < text.length) {
        const char = text[at];
        const rest = text.slice(at, at + 2);
        if (char === '\\' && /[\\`*_{}[\]()#+.!~>-]/.test(text[at + 1] || '')) {
            plain += text[at + 1];
            at += 2;
            continue;
        }
        if (depth < DEPTH_MAX) {
            if (char === '`') {
                const end = text.indexOf('`', at + 1);
                if (end > at + 1) {
                    add(el('code', text.slice(at + 1, end)));
                    at = end + 1;
                    continue;
                }
            }
            if (rest === '![' || char === '[') {
                const image = rest === '![';
                const found = linkAt(text, at + (image ? 2 : 1));
                if (found) {
                    if (image) {
                        const picture = el('span', `Picture: ${found.label || 'no description'}`);
                        picture.className = 'md-picture';
                        picture.title = found.address;
                        add(picture);
                    } else {
                        add(link(found.label, found.address, depth));
                    }
                    at = found.end;
                    continue;
                }
            }
            const pair = PAIRS.find(([mark]) => text.startsWith(mark, at));
            const inWord = /[\p{L}\p{N}]/u.test(text[at - 1] || '');
            if (pair && !(char === '_' && inWord) && /\S/.test(text[at + pair[0].length] || ' ')) {
                const [mark, tag] = pair;
                const start = at + mark.length;
                let end = text.indexOf(mark, start + 1);
                // The inner end of "*a **b***" belongs to the bold part.
                while (end > 0 && mark.length === 1 && text[end + 1] === mark) end = text.indexOf(mark, end + 2);
                if (end > 0 && /\S/.test(text[end - 1]) && !text.slice(start, end).includes('\n\n')) {
                    const node = el(tag);
                    inline(node, text.slice(start, end), depth + 1);
                    add(node);
                    at = end + mark.length;
                    continue;
                }
            }
            if (char === 'h' && depth === 0) {
                const found = ADDRESS.exec(text.slice(at, at + 2000));
                if (found) {
                    const address = found[0].replace(/[.,;:!?)\]]+$/, '');
                    const node = el('a', address);
                    node.href = address;
                    node.target = '_blank';
                    node.rel = 'noopener noreferrer';
                    add(node);
                    at += address.length;
                    continue;
                }
            }
        }
        plain += char;
        at += 1;
    }
    flush();
}

const isBlank = (line) => !line.trim();
const startsBlock = (line) => FENCE.test(line) || HEADING.test(line) || RULE.test(line)
    || QUOTE.test(line) || ITEM.test(line);

// The lines of one list from `from`: its items, and where it ends.
function listAt(lines, from) {
    const [, indent, mark] = ITEM.exec(lines[from]);
    const numbered = /\d/.test(mark);
    const items = [];
    let at = from;
    while (at < lines.length) {
        const found = ITEM.exec(lines[at]);
        if (found && found[1].length <= indent.length && !RULE.test(lines[at])) {
            if (/\d/.test(found[2]) !== numbered) break;
            items.push([found[3]]);
        } else if (isBlank(lines[at])) {
            const next = lines[at + 1] || '';
            const goesOn = /^\s{2,}\S/.test(next) || (ITEM.test(next) && !RULE.test(next));
            if (!goesOn) break;
            items.at(-1).push('');
        } else if (!/^\s/.test(lines[at]) && (startsBlock(lines[at]) || isBlank(lines[at - 1]))) {
            break;
        } else {
            items.at(-1).push(lines[at].replace(/^\s{1,4}/, ''));
        }
        at += 1;
    }
    return { numbered, start: parseInt(mark, 10), items, end: at };
}

function blocks(into, lines, top, depth) {
    let at = 0;
    while (at < lines.length) {
        const line = lines[at];
        if (isBlank(line)) {
            at += 1;
            continue;
        }
        const fence = FENCE.exec(line);
        if (fence) {
            let end = at + 1;
            while (end < lines.length && !lines[end].trim().startsWith(fence[1])) end += 1;
            const pre = el('pre');
            pre.append(el('code', lines.slice(at + 1, end).join('\n')));
            into.append(pre);
            at = end + 1;
            continue;
        }
        const heading = HEADING.exec(line);
        if (heading) {
            // The page has h2, the title of the preview h3.
            const node = el(`h${Math.min(heading[1].length - top + 4, 6)}`);
            inline(node, heading[2]);
            into.append(node);
            at += 1;
            continue;
        }
        if (RULE.test(line)) {
            into.append(el('hr'));
            at += 1;
            continue;
        }
        if (depth < DEPTH_MAX && QUOTE.test(line)) {
            let end = at;
            while (end < lines.length && !isBlank(lines[end])) end += 1;
            const quote = el('blockquote');
            blocks(quote, lines.slice(at, end).map((text) => text.replace(QUOTE, '')), top, depth + 1);
            into.append(quote);
            at = end;
            continue;
        }
        if (depth < DEPTH_MAX && ITEM.test(line)) {
            const found = listAt(lines, at);
            const list = el(found.numbered ? 'ol' : 'ul');
            if (found.numbered) list.start = found.start;
            for (const content of found.items) {
                const item = el('li');
                if (content.length === 1) inline(item, content[0]);
                else blocks(item, content, top, depth + 1);
                list.append(item);
            }
            into.append(list);
            at = found.end;
            continue;
        }
        let end = at + 1;
        while (end < lines.length && !isBlank(lines[end]) && !startsBlock(lines[end])) end += 1;
        const paragraph = el('p');
        inline(paragraph, lines.slice(at, end).join('\n').trim());
        into.append(paragraph);
        at = end;
    }
}

// Show `markdown` in `into`, in place of what is there.
export function showMarkdown(into, markdown) {
    const lines = markdown.replace(/\r\n?/g, '\n').split('\n');
    let fenced = false;
    const levels = [];
    for (const line of lines) {
        if (FENCE.test(line)) fenced = !fenced;
        const heading = fenced ? null : HEADING.exec(line);
        if (heading) levels.push(heading[1].length);
    }
    const made = document.createDocumentFragment();
    blocks(made, lines, Math.min(...levels, 6), 0);
    into.replaceChildren(made);
}
