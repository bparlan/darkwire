"""Find a just-published post on the account's own page, by its opening words.

Sites mark posts up differently and change often, so this does not rely on a
post container class. It finds the *smallest* element whose text holds the
post's opening words, then walks up from it to the nearest link that matches
the platform's post-link pattern. Starting from the text (not from a link)
keeps a neighbouring post's link from being credited to this one.
"""

from __future__ import annotations

import re
from typing import Any

FIND_LINK_JS = r"""([needle, source, container]) => {
  const rx = new RegExp(source);
  const norm = (s) => (s || '').replace(/\s+/g, ' ');
  const holders = [...document.querySelectorAll('div,span,p,article,li')]
    .filter((e) => norm(e.innerText).includes(needle));
  const deepest = holders.filter(
    (e) => ![...e.children].some((c) => norm(c.innerText).includes(needle)),
  );
  for (const start of deepest) {
    // The post's own box, when the site marks one: never look past it.
    const bound = container ? start.closest(container) : null;
    if (container && !bound) continue;
    let node = start;
    for (let depth = 0; depth < 16 && node; depth += 1, node = node.parentElement) {
      const hits = [...node.querySelectorAll('a[href]')]
        .map((a) => a.getAttribute('href'))
        .filter((href) => rx.test(href));
      const ids = new Set(hits.map((href) => href.match(rx)[0]));
      if (ids.size === 1) return hits[0];
      // Links to two different posts: this level is the list, not the post.
      // A brand-new post may have no link yet; say so rather than borrow one.
      if (ids.size > 1) break;
      if (node === bound) break;
    }
  }
  return null;
}"""

# Marks the links of the post that starts with ``needle``: each link gets the
# level (steps up from the text) at which it first comes into scope, so the
# caller tries the nearest ones first. Climbing stops below a level that holds
# links to two different posts.
MARK_LINKS_JS = r"""([needle, source, levels]) => {
  const rx = new RegExp(source);
  const norm = (s) => (s || '').replace(/\s+/g, ' ');
  const start = [...document.querySelectorAll('div,span,p,article,li')]
    .filter((e) => norm(e.innerText).includes(needle))
    .find((e) => ![...e.children].some((c) => norm(c.innerText).includes(needle)));
  if (!start) return 0;
  document.querySelectorAll('a[data-am-level]')
    .forEach((a) => a.removeAttribute('data-am-level'));
  let node = start;
  let marked = 0;
  for (let depth = 0; depth < levels && node; depth += 1, node = node.parentElement) {
    const ids = new Set(
      [...node.querySelectorAll('a[href]')]
        .map((a) => (a.getAttribute('href') || '').match(rx))
        .filter(Boolean)
        .map((m) => m[0]),
    );
    if (ids.size > 1) break;
    for (const a of node.querySelectorAll('a:not([data-am-level])')) {
      a.setAttribute('data-am-level', String(depth));
      marked += 1;
    }
  }
  return marked;
}"""

# A link whose real target is filled in only on hover (Facebook's timestamp).
PLACEHOLDER_HREF = re.compile(r"^(?:$|[?#])")


def opening_words(body: str, length: int = 60) -> str:
    """The post's first words, before any link (sites shorten displayed URLs)."""
    return " ".join(body.split("http", 1)[0].split())[:length].strip()


async def find_post_link(
    page: Any,
    url: str,
    body: str,
    link_pattern: str,
    *,
    attempts: int = 6,
    wait_ms: int = 2_500,
    settle_ms: int = 2_500,
    container: str | None = None,
) -> str | None:
    """Open ``url`` and return the href of the post that starts like ``body``.

    ``container`` is a CSS selector for one post's box, when the site has a
    dependable one: the search then never leaves it, so a post that has no
    link yet is reported as not found instead of borrowing a neighbour's.
    """
    needle = opening_words(body)
    if not needle:
        return None
    for attempt in range(attempts):
        if attempt:
            await page.wait_for_timeout(wait_ms)
        try:
            await page.goto(url)
        except Exception:  # noqa: BLE001 - a slow load: try again
            continue
        await page.wait_for_timeout(settle_ms)
        try:
            href = await page.evaluate(FIND_LINK_JS, [needle, link_pattern, container])
        except Exception:  # noqa: BLE001 - mid-navigation: try again
            continue
        if href:
            return str(href)
    return None


async def find_post_link_hovering(
    page: Any,
    url: str,
    body: str,
    link_pattern: str,
    *,
    attempts: int = 4,
    scrolls: int = 8,
    levels: int = 14,
    settle_ms: int = 3_000,
    hover_ms: int = 400,
) -> str | None:
    """Like ``find_post_link``, for sites that fill a post's link in on hover.

    Opens ``url``, scrolls until the post's opening words are on the page,
    then reads the post's links nearest-first, hovering any whose target is
    still a placeholder. Hovering moves the pointer only; nothing is clicked.
    """
    needle = opening_words(body)
    if not needle:
        return None
    rx = re.compile(link_pattern)
    for _attempt in range(attempts):
        try:
            await page.goto(url)
        except Exception:  # noqa: BLE001 - a slow load: try again
            continue
        await page.wait_for_timeout(settle_ms)
        marked = 0
        for _scroll in range(scrolls):
            try:
                marked = await page.evaluate(
                    MARK_LINKS_JS, [needle, link_pattern, levels]
                )
            except Exception:  # noqa: BLE001 - mid-navigation: look again
                marked = 0
            if marked:
                break
            await page.mouse.wheel(0, 1_500)
            await page.wait_for_timeout(1_500)
        if not marked:
            continue
        href = await _read_marked_links(page, rx, levels, hover_ms)
        if href:
            return href
    return None


async def _read_marked_links(
    page: Any, rx: re.Pattern[str], levels: int, hover_ms: int
) -> str | None:
    for level in range(levels):
        links = page.locator(f"a[data-am-level='{level}']")
        for index in range(await links.count()):
            link = links.nth(index)
            href = await link.get_attribute("href") or ""
            if not rx.search(href) and PLACEHOLDER_HREF.match(href):
                try:
                    await link.hover(timeout=3_000)
                    await page.wait_for_timeout(hover_ms)
                except Exception:  # noqa: BLE001 - hidden or covered: skip it
                    continue
                href = await link.get_attribute("href") or ""
            if rx.search(href):
                return href
    return None


def absolute(base: str, href: str) -> str:
    """``href`` as is when it starts with http(s)://, else joined onto ``base``."""
    if re.match(r"^https?://", href):
        return href
    return base.rstrip("/") + "/" + href.lstrip("/")
