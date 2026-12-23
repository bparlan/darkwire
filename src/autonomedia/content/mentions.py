"""Only official accounts are tagged: the Brand Ledger is the only source of ``@``.

A draft may mention an account on a platform only when that exact handle is
stored in the ledger for that platform. Everything else is rewritten before
the draft is stored, whoever wrote it (the operator, an import or the model):

* a mention that names a brand becomes that brand's handle on this platform,
  or, when the brand has none here, its hashtag (its display name if the
  hashtag is already in the post), the same fallback as a ``{{brand:key}}``;
* a mention no brand matches loses its ``@`` and stays as a plain word.

An archived brand is no longer in use: none of its handles is official, so a
mention of it gets its hashtag, as for a brand without a handle here (audit
v2.0 D9). It still names its brand, so an old ``@handle`` is recognised and
not mistaken for a stranger.

The imported ``Mentions`` field is folded in the same way
(:func:`ledger_mentions`): each entry is looked up in the ledger per
platform, so ``@BariaDAO`` becomes the X handle on X and ``#BariaDAO``
elsewhere, never a guessed account.

:func:`stray_mentions` finds what the guard would change; the review check
and the publish preflight refuse a stored draft that still has any.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from autonomedia.content.brand_usage import MENTION, _aliases
from autonomedia.content.brands import BRAND_TOKEN
from autonomedia.core.database import list_brands


def _bare(handle: str) -> str:
    return handle.strip().lstrip("@").casefold()


class Ledger:
    """One read of the ledger: official handles per platform, brand aliases."""

    def __init__(self, brands: list[dict[str, Any]] | None = None) -> None:
        self.brands = (
            brands if brands is not None else list_brands(include_archived=True)
        )
        self.by_key = {brand["key"].casefold(): brand for brand in self.brands}
        active = [brand for brand in self.brands if not brand.get("archived_at")]
        archived = [brand for brand in self.brands if brand.get("archived_at")]
        # An active brand wins an alias an archived one also claims.
        self.aliases = {**_aliases(archived), **_aliases(active)}

    def handle(self, key: str, platform: str) -> str | None:
        """Return the brand's stored handle on ``platform``, or ``None``.

        An archived brand has no official handle anywhere.

        Raises:
            KeyError: No brand in the ledger has the key ``key``.
        """
        brand = self.by_key[key.casefold()]
        if brand.get("archived_at"):
            return None
        entry = (brand.get("handles") or {}).get(platform)
        username = entry.get("username") if isinstance(entry, dict) else entry
        return str(username) if username else None

    def official(self, platform: str) -> set[str]:
        """Every active brand's handle on ``platform``, casefolded, without ``@``."""
        return {
            _bare(handle)
            for key in self.by_key
            if (handle := self.handle(key, platform))
        }

    def brand_for(self, mention: str) -> str | None:
        """Return the key of the brand a typed mention names, or ``None``.

        The full ``user@instance`` is tried first, then the user part alone.
        """
        bare = mention.strip().lstrip("@")
        return self.aliases.get(bare.casefold()) or self.aliases.get(
            bare.split("@", 1)[0].casefold()
        )

    def hashtag(self, key: str) -> str:
        """Return the brand's hashtag, else ``#`` plus its display name unspaced.

        Raises:
            KeyError: No brand in the ledger has the key ``key``.
        """
        brand = self.by_key[key.casefold()]
        return str(brand.get("hashtag") or f"#{brand['display_name']}".replace(" ", ""))


def _mention_text(handle: str) -> str:
    """A stored handle as it is typed in a post (``@`` only if stored with one)."""
    return handle.strip()


def ledger_mentions(
    mentions: list[str], platform: str, ledger: Ledger | None = None
) -> tuple[list[str], list[str]]:
    """Fold an idea's ``Mentions`` field into the ledger for one platform.

    Returns ``(handles to mention, hashtags to add)``: a brand with a handle
    here is mentioned by that handle, one without by its hashtag, and an
    entry no brand matches is dropped (it is not an official account).
    """
    ledger = ledger or Ledger()
    handles: list[str] = []
    tags: list[str] = []
    for raw in mentions:
        key = ledger.brand_for(str(raw))
        if key is None:
            continue
        handle = ledger.handle(key, platform)
        if handle:
            if _mention_text(handle) not in handles:
                handles.append(_mention_text(handle))
        elif ledger.hashtag(key) not in tags:
            tags.append(ledger.hashtag(key))
    return handles, tags


def stray_mentions(body: str, platform: str, ledger: Ledger | None = None) -> list[str]:
    """Mentions in ``body`` that are not an official handle on ``platform``."""
    ledger = ledger or Ledger()
    official = ledger.official(platform)
    found: list[str] = []
    for match in MENTION.finditer(body or ""):
        text = match.group(0)
        if _bare(text) not in official and text not in found:
            found.append(text)
    return found


def guard_mentions(
    body: str, platform: str, ledger: Ledger | None = None
) -> tuple[str, list[dict[str, str]]]:
    """Rewrite every non-official mention; return the body and what changed."""
    ledger = ledger or Ledger()
    official = ledger.official(platform)
    changes: list[dict[str, str]] = []
    result = body or ""
    for match in reversed(list(MENTION.finditer(result))):
        text = match.group(0)
        if _bare(text) in official:
            continue
        key = ledger.brand_for(text)
        if key is None:
            replacement = text.lstrip("@")
        elif handle := ledger.handle(key, platform):
            replacement = _mention_text(handle)
        else:
            tag = ledger.hashtag(key)
            present = tag.casefold() in result.casefold()
            replacement = (
                ledger.by_key[key.casefold()]["display_name"] if present else tag
            )
        result = result[: match.start()] + replacement + result[match.end() :]
        changes.append({"mention": text, "replacement": replacement})
    changes.reverse()
    return result, changes


def _accounts(text: str, ledger: Ledger) -> dict[str, str]:
    """Who ``text`` tags: the brand's key, else the bare name, to how it is typed."""
    found = {
        match.group(1).strip().casefold(): match.group(0)
        for match in BRAND_TOKEN.finditer(text)
    }
    for match in MENTION.finditer(text):
        typed = match.group(0)
        found.setdefault((ledger.brand_for(typed) or _bare(typed)).casefold(), typed)
    return found


def unnamed_tags(text: str, named: Iterable[str], ledger: Ledger) -> list[str]:
    """Accounts ``text`` tags that none of the ``named`` texts does.

    A brand counts as named by its token, its name or any of its handles. An
    official handle is refused too: the model once signed a post with the
    operator's own.
    """
    known = {who for words in named for who in _accounts(words, ledger)}
    return [typed for who, typed in _accounts(text, ledger).items() if who not in known]


# Drafts that went out, or can never go out, are history: not redrafted.
_SETTLED_STATES = frozenset({"published", "used", "archived"})


def stray_drafts() -> list[dict[str, Any]]:
    """Every live, unpublished draft that tags an account not in the ledger."""
    from autonomedia.core.database import list_contents
    from autonomedia.lifecycle import with_states

    ledger = Ledger()
    found = []
    for row in with_states(list_contents(latest_only=True, limit=None)):
        if row["state"] in _SETTLED_STATES:
            continue
        strays = stray_mentions(row["body"], row["platform"], ledger)
        if strays:
            found.append(
                {
                    "id": row["id"],
                    "idea_id": row["idea_id"],
                    "platform": row["platform"],
                    "state": row["state"],
                    "strays": strays,
                }
            )
    return found


__all__ = [
    "Ledger",
    "guard_mentions",
    "ledger_mentions",
    "stray_drafts",
    "stray_mentions",
    "unnamed_tags",
]
