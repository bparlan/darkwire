"""What a chat proposal changes, in plain words (code writes them, not the model).

:func:`describe` turns an action and its input into a title, the details and the
ideas it touches, by their names. Each wording takes the inputs it covers out of
the payload; whatever is left is listed under its own name, so a card never
hides a part of the change it asks the operator to confirm.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from autonomedia.actions import registry
from autonomedia.actions.registry import ActionError
from autonomedia.core.config import registry as settings_registry
from autonomedia.core.config.platforms import PLATFORM_META
from autonomedia.core.idea_kind import KINDS, ONE_SHOT

#: Characters of an idea's first words shown beside its topic.
FIRST_WORDS_CHARS = 70
HOURS_PER_DAY = 24
NOBODY = "an idea that no longer exists"

Payload = dict[str, Any]
#: A title, and the lines under it.
Words = tuple[str, list[str]]


def _platform(name: str) -> str:
    spec = PLATFORM_META.get(name)
    return spec.label if spec else name


def _platform_list(names: list[str]) -> str:
    return ", ".join(_platform(name) for name in names) or "none"


def _days(days: float) -> str:
    return "every day" if days == 1 else f"every {days:g} days"


def _rhythm(kind: str | None, days: float | None) -> str:
    if kind == ONE_SHOT:
        return (
            f"Post once ({days:g} days between repeats, unused)"
            if days
            else "Post once"
        )
    if kind not in (None, *KINDS):
        return f"Unknown rhythm {kind}"
    return f"Repeat {_days(days)}" if days else "Repeat"


def _used(kind: str, days: float) -> float | None:
    """Stored days between repeats, or ``None`` where they mean nothing."""
    return None if kind == ONE_SHOT else days


def _category(key: str) -> str:
    from autonomedia.core.database import get_category

    found = get_category(key)
    return str(found["label"]) if found else f"{key} (no such category)"


def _first_words(text: Any) -> str:
    words = " ".join(str(text or "").split())
    if len(words) <= FIRST_WORDS_CHARS:
        return words
    return words[:FIRST_WORDS_CHARS].rstrip() + "…"


def _ideas(idea_ids: list[str]) -> list[dict[str, str]]:
    """Each idea's topic and first words, in the order given."""
    from autonomedia.core.database import get_idea

    named = []
    for idea_id in dict.fromkeys(idea_ids):
        idea = get_idea(idea_id)
        if idea is None:
            named.append({"name": NOBODY, "words": idea_id})
            continue
        words = _first_words(idea["base_content"])
        named.append({"name": str(idea["topic"]), "words": words})
    return named


def _whose(ideas: list[dict[str, str]]) -> str:
    return ideas[0]["name"] if len(ideas) == 1 else f"{len(ideas)} ideas"


# --- one wording per action --------------------------------------------------------
def _change(left: Payload, ideas: list[dict[str, str]]) -> Words:
    changes: list[str] = []
    paused, archived = left.pop("paused", None), left.pop("archived", None)
    if paused is not None:
        changes.append("Pause" if paused else "Resume")
    if archived is not None:
        changes.append("Archive" if archived else "Bring back from the archive")
    if category := left.pop("category", None):
        changes.append(f"Move to the category {_category(category)}")
    kind, days = left.pop("kind", None), left.pop("every_days", None)
    if kind or days is not None:
        changes.append(_rhythm(kind, days))
    if left.pop("follow_category", False):
        changes.append("Repeat as the category does")
    if add := left.pop("add_platforms", None):
        changes.append(f"Add {_platform_list(add)}")
    if remove := left.pop("remove_platforms", None):
        changes.append(
            f"Remove {_platform_list(remove)} (approvals there are withdrawn)"
        )
    if len(changes) == 1:
        return f"{changes[0]}: {_whose(ideas)}", []
    return f"Change {_whose(ideas)}", changes or ["Nothing would change"]


def _create(left: Payload, _: list[dict[str, str]]) -> Words:
    kind, hours = left.pop("kind"), left.pop("cooldown_hours")
    category, lifetime = left.pop("category", None), left.pop("lifetime_days", None)
    default = _defaults("ideas.create")
    untouched = (kind, hours, lifetime) == (
        default["kind"],
        default["cooldown_hours"],
        None,
    )
    lines = [f"Platforms: {_platform_list(left.pop('platforms'))}"]
    if category:
        lines.append(f"Category: {_category(category)}")
    if category and untouched:
        lines.append("Repeat as the category does")
    else:
        days = None if hours == default["cooldown_hours"] else hours / HOURS_PER_DAY
        lines.append(_rhythm(kind, days if kind == ONE_SHOT else hours / HOURS_PER_DAY))
    if lifetime:
        lines.append(f"Stop {lifetime:g} days after the first post")
    lines.append(f"Text: {left.pop('content')}")
    return f"New idea: {left.pop('topic')}", lines


def _defaults(name: str) -> Payload:
    return {param.name: param.default for param in registry.ACTIONS[name].params}


def _generate(_: Payload, ideas: list[dict[str, str]]) -> Words:
    return f"Write the missing drafts: {_whose(ideas)}", []


def _draft(left: Payload) -> tuple[str, list[str]]:
    """Which draft, by its idea and platform, and its first words."""
    from autonomedia.core.database import get_content

    content_id = left.pop("content_id")
    draft = get_content(content_id)
    if draft is None:
        return f"a draft that no longer exists ({content_id})", []
    (idea,) = _ideas([str(draft["idea_id"])])
    words = _first_words(draft["body"])
    return f"{idea['name']} on {_platform(draft['platform'])}", [f"Text: {words}"]


def _set_time(left: Payload, _: list[dict[str, str]]) -> Words:
    which, lines = _draft(left)
    return f"Post at a set time: {which}", [f"Time: {left.pop('at')}", *lines]


def _clear_time(left: Payload, _: list[dict[str, str]]) -> Words:
    which, lines = _draft(left)
    return f"Remove the set time: {which}", ["It posts by its rhythm again", *lines]


def _campaigns(ids: list[str]) -> dict[str, str]:
    """The campaign's name for each of the ideas that has one, in their order."""
    from autonomedia.core.database import campaign_ideas

    rows = {row["id"]: row for row in campaign_ideas()}
    return {
        idea_id: str(rows[idea_id]["campaign_name"])
        for idea_id in ids
        if idea_id in rows and rows[idea_id]["campaign_id"]
    }


def _join(left: Payload, ideas: list[dict[str, str]]) -> Words:
    name = str(left.pop("name", None) or "").strip()
    present = _campaigns(left.pop("_ids"))
    if present:  # they join the campaign the first member already has
        lines = [f"The name “{name}” is not used"] if name else []
        joined = next(iter(present.values()))
        return f"Put into the campaign {joined}: {_whose(ideas)}", lines
    name = name or (ideas[0]["name"] if ideas else "")
    return f"Make one campaign: {name}", ["Their texts take turns"]


def _leave(left: Payload, ideas: list[dict[str, str]]) -> Words:
    names = list(dict.fromkeys(_campaigns(left.pop("_ids")).values()))
    title = f"Take out of {'its' if len(ideas) == 1 else 'their'} campaign"
    lines = [f"Campaign: {', '.join(names)}"] if names else ["In no campaign now"]
    return f"{title}: {_whose(ideas)}", lines


def _set_category(left: Payload, _: list[dict[str, str]]) -> Words:
    from autonomedia.core.database import get_category

    key = left.pop("key")
    now = get_category(key)
    lines: list[str] = []
    kind, days = left.pop("kind", None), left.pop("every_days", None)
    if kind or days is not None:
        if now:  # what is not given stays: days alone do not make it repeat
            days_now = (now["cooldown_hours"] or 0) / HOURS_PER_DAY
            before = _rhythm(now["kind"], _used(now["kind"], days_now))
            kind = kind or now["kind"]
            after = _rhythm(kind, _used(kind, days_now) if days is None else days)
            lines.append(f"{after} (now: {before.lower()})")
        else:
            lines.append(_rhythm(kind, days))
    if (platforms := left.pop("platforms", None)) is not None:
        line = f"New ideas start with {_platform_list(platforms)}"
        lines.append(
            f"{line} (now: {_platform_list(now['platforms'])})" if now else line
        )
    if (disclose := left.pop("disclose", None)) is not None:
        lines.append("Posts carry #ad" if disclose else "Posts carry no #ad")
    if now and (kind or days is not None):
        count = now["following"]
        ideas = "1 idea follows" if count == 1 else f"{count} ideas follow"
        lines.append(f"{ideas} this category")
    return f"Change the category {_category(key)}", lines


def _attach(left: Payload, ideas: list[dict[str, str]]) -> Words:
    left.pop("data_base64", None)  # the image itself is not readable text
    filename = left.pop("filename", None)
    lines = [f"File: {filename}"] if filename else []
    return f"Attach an image: {_whose(ideas)}", lines


def _detach(_: Payload, ideas: list[dict[str, str]]) -> Words:
    return f"Remove the image: {_whose(ideas)}", ["Drafts already written keep it"]


def _set_alt(left: Payload, _: list[dict[str, str]]) -> Words:
    from autonomedia.core.database import get_ideas_by_status

    media_id = left.pop("media_id")
    topics = [
        str(idea["topic"])
        for idea in get_ideas_by_status(limit=None)
        if idea.get("media_id") == media_id
    ]
    where = ", ".join(topics) or "an image no idea uses now"
    return f"Save the image's alt text: {where}", [f"Text: {left.pop('alt_text')}"]


def _observe(left: Payload, _: list[dict[str, str]]) -> Words:
    platform = left.pop("platform", None)
    where = _platform(platform) if platform else "every platform that can be read"
    return "Read your own posts of the last 90 days", [f"Platforms: {where}"]


def _value(spec: settings_registry.SettingSpec, value: Any) -> str:
    """A setting's value as the Settings page would say it."""
    value = settings_registry.to_json(spec, value)
    if isinstance(value, bool):
        return "on" if value else "off"
    labels = dict(spec.choice_labels)
    if isinstance(value, list):
        return ", ".join(labels.get(v) or _platform(str(v)) for v in value) or "none"
    if isinstance(value, dict):
        pairs = (f"{_platform(name)}: {item}" for name, item in value.items())
        return ", ".join(pairs) or "none"
    if value is None or value == "":
        return "empty"
    text = labels.get(str(value), str(value))
    return f"{text} {spec.unit}".strip()


def _set_setting(left: Payload, _: list[dict[str, str]]) -> Words:
    key, raw = left.pop("key"), left.pop("value")
    spec = settings_registry.SPECS.get(key)
    if spec is None:
        return f"Change a setting that does not exist: {key}", [f"New: {raw}"]
    now = settings_registry.get(key)
    try:
        parsed: Any = json.loads(raw)
    except ValueError:
        parsed = raw
    try:
        new = settings_registry.validate({key: parsed})[key]
    except settings_registry.SettingsError:
        title = f"Change the setting {spec.label}"
        return title, [f"New: {raw} (not a valid value)", f"Now: {_value(spec, now)}"]
    if isinstance(new, dict) and isinstance(now, dict):  # only what differs
        names = [n for n in {**now, **new} if now.get(n) != new.get(n)]
        lines = [
            f"{_platform(n)}: {_shown(new.get(n))} (now: {_shown(now.get(n))})"
            for n in names
        ]
        return f"Change the setting {spec.label}", lines or ["Nothing would change"]
    lines = [f"New: {_value(spec, new)}", f"Now: {_value(spec, now)}"]
    return f"Change the setting {spec.label}", lines


def _shown(value: Any) -> str:
    return "none" if value is None or value == "" else str(value)


def _set_hint(left: Payload, _: list[dict[str, str]]) -> Words:
    platform = left.pop("platform")
    note = " ".join(left.pop("note").split())
    now = (settings_registry.get("rewrite_hints") or {}).get(platform)
    return (
        f"Change the rewrite note for {_platform(platform)}",
        [f"New: {_shown(note)}", f"Now: {_shown(now)}"],
    )


def _share(left: Payload, _ideas: list[dict[str, str]]) -> Words:
    lines = []
    if left.pop("description", True):
        lines.append("With the site's description")
    if passage := left.pop("passage", ""):
        lines.append(f"With this passage: {passage}")
    if question := left.pop("question", ""):
        lines.append(f"With this question: {question}")
    platforms = left.pop("platforms", None)
    where = _platform_list(platforms) if platforms else "as for Own work"
    lines.append(f"Platforms: {where}")
    return f"Share your site's post {left.pop('name')}", lines


def _read_site(left: Payload, _ideas: list[dict[str, str]]) -> Words:
    lines = (
        ["Use the list also when most known posts are missing from it"]
        if left.pop("accept_fewer", False)
        else []
    )
    return "Read your website's list of posts", lines


WORDINGS: Mapping[str, Callable[[Payload, list[dict[str, str]]], Words]] = {
    "campaigns.join": _join,
    "campaigns.leave": _leave,
    "categories.set": _set_category,
    "drafts.clear_time": _clear_time,
    "drafts.generate": _generate,
    "drafts.set_time": _set_time,
    "ideas.change": _change,
    "ideas.create": _create,
    "media.attach": _attach,
    "media.detach": _detach,
    "media.set_alt": _set_alt,
    "observe.run": _observe,
    "posts.refresh": _read_site,
    "posts.share": _share,
    "settings.set": _set_setting,
    "settings.set_hint": _set_hint,
}


def describe(action: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """The proposal as ``{"title", "lines", "ideas": [{"name", "words"}]}``.

    Names are looked up when it is called, so a card shows today's names.
    """
    known = registry.ACTIONS.get(action)
    try:
        left = registry.validate(action, dict(payload))
    except ActionError:  # an older card whose action has changed since
        known, left = None, dict(payload)
    wording = WORDINGS.get(action) if known else None
    ideas: list[dict[str, str]] = []
    lines: list[str] = []
    if wording is None:
        title = known.summary if known else action
    else:
        ids = left.pop("idea_ids", None)
        if ids is None:
            ids = [left.pop("idea_id")] if "idea_id" in left else []
        ideas = _ideas(ids)
        if action.startswith("campaigns."):
            left["_ids"] = ids
        title, lines = wording(left, ideas)
    lines += [f"{name.replace('_', ' ')}: {value}" for name, value in left.items()]
    return {"title": title, "lines": lines, "ideas": ideas}


def with_words(card: dict[str, Any]) -> dict[str, Any]:
    """The stored card plus ``says``: :func:`describe` of its change."""
    return {**card, "says": describe(card["action"], card["input"])}


__all__ = ["WORDINGS", "describe", "with_words"]
