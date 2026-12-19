"""Find a just-published post on the account's own page, by its whole text.

Sites mark posts up differently and change often, so this does not rely on a
post container class. It finds the *smallest* element whose text holds every
part of the post's text (``post_texts``: the body split around its links,
which sites shorten), then walks up from it to the nearest link that matches
the platform's post-link pattern. Starting from the text (not from a link)
keeps a neighbouring post's link from being credited to this one.

Matching the whole text, not its opening words, keeps an older post that
opens the same way from being credited (audit A9). Where the post's box
shows a ``<time datetime>``, a post older than ``not_before`` (the click,
less ``POST_TIME_SKEW``) is skipped too.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

FIND_LINK_JS = r"""([needles, source, container, notBefore]) => {
  const rx = new RegExp(source);
  const norm = (s) => (s || '').replace(/\s+/g, ' ');
  const holds = (e) => {
    const text = norm(e.innerText);
    return needles.every((needle) => text.includes(needle));
  };
  const holders = [...document.querySelectorAll('div,span,p,article,li')]
    .filter(holds);
  const deepest = holders.filter((e) => ![...e.children].some(holds));
  // A post whose box shows its time and is older than the click is not ours.
  const older = (node) => {
    if (notBefore === null) return false;
    const times = [...node.querySelectorAll('time[datetime]')]
      .map((t) => Date.parse(t.getAttribute('datetime')))
      .filter((t) => !Number.isNaN(t));
    return times.length > 0 && Math.max(...times) < notBefore;
  };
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
      if (ids.size === 1) {
        if (older(node)) break;
        return hits[0];
      }
      // Links to two different posts: this level is the list, not the post.
      // A brand-new post may have no link yet; say so rather than borrow one.
      if (ids.size > 1) break;
      if (node === bound) break;
    }
  }
  return null;
}"""

# Marks the links of the post whose text holds every one of ``needles``: each
# link gets the level (steps up from the text) at which it first comes into
# scope, so the caller tries the nearest ones first. Climbing stops below a
# level that holds links to two different posts.
MARK_LINKS_JS = r"""([needles, source, levels]) => {
  const rx = new RegExp(source);
  const norm = (s) => (s || '').replace(/\s+/g, ' ');
  const holds = (e) => {
    const text = norm(e.innerText);
    return needles.every((needle) => text.includes(needle));
  };
  const start = [...document.querySelectorAll('div,span,p,article,li')]
    .filter(holds)
    .find((e) => ![...e.children].some(holds));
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


# Links in a body: sites shorten or rewrite them on display, so they are cut
# out of the text that must match.
LINK = re.compile(r"https?://\S+")

# How far a post's shown time may sit before the click and still be this post:
# the site's clock and ours disagree a little.
POST_TIME_SKEW = timedelta(minutes=1)


def post_texts(body: str) -> list[str]:
    """The post's whole text as the parts between its links, spaces collapsed.

    Every part must appear in the post's box for it to count as this post.
    """
    return [part for part in (" ".join(p.split()) for p in LINK.split(body)) if part]


def not_before_ms(not_before: datetime | None) -> float | None:
    """``not_before`` less ``POST_TIME_SKEW``, in epoch milliseconds for the page."""
    if not_before is None:
        return None
    return (not_before - POST_TIME_SKEW).timestamp() * 1000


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
    not_before: datetime | None = None,
) -> str | None:
    """Open ``url`` and return the href of the post whose text is ``body``.

    ``container`` is a CSS selector for one post's box, when the site has a
    dependable one: the search then never leaves it, so a post that has no
    link yet is reported as not found instead of borrowing a neighbour's.
    ``not_before`` is the click: a post whose box shows an earlier time is
    skipped.
    """
    needles = post_texts(body)
    if not needles:
        return None
    since = not_before_ms(not_before)
    for attempt in range(attempts):
        if attempt:
            await page.wait_for_timeout(wait_ms)
        try:
            await page.goto(url)
        except Exception:  # noqa: BLE001 - a slow load: try again
            continue
        await page.wait_for_timeout(settle_ms)
        try:
            href = await page.evaluate(
                FIND_LINK_JS, [needles, link_pattern, container, since]
            )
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

    Opens ``url``, scrolls until the post's whole text is on the page, then
    reads the post's links nearest-first, hovering any whose target is still
    a placeholder. Hovering moves the pointer only; nothing is clicked.
    """
    needles = post_texts(body)
    if not needles:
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
                    MARK_LINKS_JS, [needles, link_pattern, levels]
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
