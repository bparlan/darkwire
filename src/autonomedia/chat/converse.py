"""The chat panel's conversation: answers from reads, changes as proposals (M30).

The model sees the action catalog and the results of the read actions it asks
for; code runs those reads. A change comes back as a proposal card naming one
typed action and its input; code checks it and stores it, and it runs only
when the operator confirms it (``observe.cards.accept``, origin ``chat``).
The model never executes anything (AI policy: Proposals, 2026-12-20).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from autonomedia.actions import registry
from autonomedia.actions.registry import ActionError, Permission

logger = logging.getLogger("autonomedia.chat")

#: Thread limits from the browser.
MAX_MESSAGES = 20
MAX_MESSAGE_CHARS = 4000
#: Rounds of reads before the model must answer, and per round.
MAX_READ_ROUNDS = 2
MAX_READS_PER_ROUND = 4
#: One read result's characters shown to the model.
MAX_RESULT_CHARS = 6000
#: Proposals kept from one reply.
MAX_PROPOSALS = 5
#: Gateway call: length (a reasoning model thinks inside it), temperature,
#: timeout, and tries: another try may reach another model.
REPLY_MAX_TOKENS = 2000
REPLY_TEMPERATURE = 0.2
REPLY_TIMEOUT_SECONDS = 25.0
REPLY_TRIES = 2
#: All the model calls of one answer together.
ANSWER_SECONDS = 90.0
ORIGIN = "chat"
#: Actions that answer other cards; chat never proposes them (audit v3.0 C4).
CARD_ACTIONS = ("suggestions.",)
ROLES = ("user", "assistant")

_JSON_OBJECT = re.compile(r"\{.*\}", re.DOTALL)


class ChatOff(RuntimeError):
    """AI is off (or not configured): the chat panel does nothing."""


class ChatError(RuntimeError):
    """The gateway failed; the operator sees a generic message."""


def enabled() -> bool:
    """Whether the chat panel works: the same switch as model rewrites."""
    from autonomedia.ai import freellmapi

    return freellmapi.enabled()


def catalog() -> list[dict[str, Any]]:
    """Every action the ``chat`` origin may run, as the model sees it."""
    granted = registry.ORIGINS[ORIGIN]
    return [
        {
            "name": action.name,
            "class": action.cls.value,
            "summary": action.summary,
            "params": [param.describe() for param in action.params],
        }
        for action in sorted(registry.ACTIONS.values(), key=lambda a: a.name)
        if action.cls in granted
    ]


def system_prompt() -> str:
    """Who the model is talking for, the rules, the catalog and the reply format."""
    return (
        "You are the assistant inside Darkwire, the operator's personal social "
        "publishing tool. Ideas become one draft per platform; the operator "
        "approves drafts and the scheduler publishes at most one approved draft "
        "per tick.\n\n"
        "Rules:\n"
        "- Answer only from the results of read actions you asked for in this "
        "conversation. If you need data, ask for reads first.\n"
        "- You cannot change anything. To change something, propose actions; "
        "the operator confirms each one. Never say a change was made.\n"
        "- Approving drafts, connecting platforms, answering suggestion cards, "
        "editing brands, the publishing switches and the auto-approve settings "
        "are not yours to propose.\n"
        "- Be brief and concrete; name numbers and dates from the results.\n\n"
        "Reply with one JSON object and nothing else:\n"
        '{"reads": [{"action": "<read action>", "input": {}}], '
        '"answer": "<text for the operator>", '
        '"proposals": [{"action": "<action>", "input": {}, "why": "<one line>"}]}\n'
        "Put reads first and leave answer empty when you still need data; ask for "
        "all you need at once; you "
        f"get the results and answer next. At most {MAX_READS_PER_ROUND} reads "
        f"per turn and {MAX_PROPOSALS} proposals.\n\n"
        f"Actions:\n{json.dumps(catalog(), separators=(',', ':'))}"
    )


def check_thread(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The browser's thread, checked: roles, lengths, count, a user turn last.

    Raises:
        ActionError: ``invalid`` for a thread that breaks a limit.
    """
    if not messages:
        raise ActionError("invalid", "ask something first")
    if len(messages) > MAX_MESSAGES:
        messages = messages[-MAX_MESSAGES:]
    thread: list[dict[str, str]] = []
    for message in messages:
        role = str(message.get("role") or "")
        content = str(message.get("content") or "")
        if role not in ROLES:
            raise ActionError("invalid", f"unknown role {role!r}")
        if len(content) > MAX_MESSAGE_CHARS:
            raise ActionError(
                "invalid", f"a message is over {MAX_MESSAGE_CHARS} characters"
            )
        thread.append({"role": role, "content": content})
    if thread[-1]["role"] != "user":
        raise ActionError("invalid", "the last message must be the operator's")
    return thread


def parse(text: str) -> dict[str, Any]:
    """The model's JSON reply; plain text becomes an answer without proposals."""
    match = _JSON_OBJECT.search(text)
    if match:
        try:
            value = json.loads(match.group(0))
        except ValueError:
            value = None
        if isinstance(value, dict):
            return value
    return {"answer": text.strip(), "reads": [], "proposals": []}


def _input(entry: dict[str, Any]) -> dict[str, Any]:
    value = entry.get("input")
    return {str(k): v for k, v in value.items()} if isinstance(value, dict) else {}


def _entries(value: Any) -> list[dict[str, Any]]:
    return (
        [item for item in value if isinstance(item, dict)]
        if isinstance(value, list)
        else []
    )


def _run_reads(requests: list[dict[str, Any]]) -> tuple[list[str], str]:
    """Run the read actions asked for; return their names and the results text."""
    names: list[str] = []
    blocks: list[str] = []
    for request in requests[:MAX_READS_PER_ROUND]:
        name = str(request.get("action") or "")
        payload = _input(request)
        action = registry.ACTIONS.get(name)
        if action is None or action.cls is not Permission.READ:
            blocks.append(f"{name}: not a read action; ignored.")
            continue
        try:
            result = registry.run(name, payload, origin=ORIGIN)
            text = json.dumps(result, default=str)
        except ActionError as exc:
            text = json.dumps({"error": exc.as_dict()})
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + " …(cut)"
        names.append(name)
        blocks.append(f"{name} {json.dumps(payload)}:\n{text}")
    return names, "Read results:\n\n" + "\n\n".join(blocks)


def check_proposal(entry: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A proposal's action and input, validated without running it.

    Raises:
        ActionError: unknown action, a read, a class ``chat`` may not run, a
            ``suggestions.*`` action, an operator-only setting, or input that
            fails the registry's validation.
    """
    name = str(entry.get("action") or "")
    payload = _input(entry)
    action = registry.ACTIONS.get(name)
    if action is None:
        raise ActionError("invalid", f"no action named {name!r}")
    if action.cls is Permission.READ:
        raise ActionError("invalid", f"{name} only reads; nothing to confirm")
    if action.cls not in registry.ORIGINS[ORIGIN]:
        raise ActionError(
            "refused", f"{name} needs {action.cls.value}, which chat may not propose"
        )
    if name.startswith(CARD_ACTIONS):
        # Confirming "accept card 7" would run card 7's action unseen (audit
        # v3.0 C4): the operator answers cards on their own.
        raise ActionError("refused", f"{name} answers another card; chat may not")
    coerced = registry.validate(name, payload)
    if name == "settings.set":
        from autonomedia.actions.catalog import refuse_operator_only
        from autonomedia.core import origin as work_origin

        with work_origin.acting_as(ORIGIN):
            refuse_operator_only(str(coerced.get("key") or ""))
    return name, payload


def _proposals(
    entries: list[dict[str, Any]], question: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from autonomedia.chat import wording
    from autonomedia.observe import store

    cards: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for entry in entries[:MAX_PROPOSALS]:
        try:
            name, payload = check_proposal(entry)
        except ActionError as exc:
            dropped.append({"action": entry.get("action"), "reason": exc.message})
            continue
        why = " ".join(str(entry.get("why") or "").split())[:300]
        title = wording.describe(name, payload)["title"]
        card = store.add_chat_proposal(
            name, payload, title=title, why=why, question=question
        )
        cards.append(wording.with_words(card))
    for entry in entries[MAX_PROPOSALS:]:
        dropped.append({"action": entry.get("action"), "reason": "too many proposals"})
    return cards, dropped


async def _ask_model(system: str, transcript: str) -> str:
    """One whole reply; a failed, cut-off or thinking-aloud one is asked again."""
    from autonomedia.ai import freellmapi

    for left in reversed(range(REPLY_TRIES)):
        try:
            return await freellmapi.complete(
                system,
                transcript,
                max_tokens=REPLY_MAX_TOKENS,
                temperature=REPLY_TEMPERATURE,
                timeout_seconds=REPLY_TIMEOUT_SECONDS,
                max_retries=0,
                whole=True,
            )
        except Exception as exc:
            logger.warning(
                "chat gateway failed", extra={"error": type(exc).__name__, "left": left}
            )
            if not left:
                raise ChatError("the model did not answer") from exc
    raise ChatError("the model did not answer")


async def _converse(system: str, transcript: str) -> tuple[dict[str, Any], list[str]]:
    """Rounds of reads until the model answers: its reply, and the reads run."""
    reads_run: list[str] = []
    for left in reversed(range(MAX_READ_ROUNDS + 1)):
        text = await _ask_model(system, transcript)
        parsed = parse(text)
        requests = _entries(parsed.get("reads"))
        if not requests or not left:
            break
        names, results = await asyncio.to_thread(_run_reads, requests)
        reads_run.extend(names)
        last = "" if left > 1 else " There are no more reads."
        transcript += f"\n\nassistant: {text}\n\nuser: {results}\nNow answer.{last}"
    return parsed, reads_run


async def reply(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Answer the thread's last question; store any valid proposals.

    Returns:
        ``{"answer", "proposals": [card], "dropped": [{"action", "reason"}],
        "reads": [action names run]}``.

    Raises:
        ChatOff: AI is off.
        ChatError: the gateway failed, or took over ``ANSWER_SECONDS``.
        ActionError: ``invalid`` for a thread that breaks a limit.
    """
    if not enabled():
        raise ChatOff("AI is off: turn on model rewrites to use the chat")
    thread = check_thread(messages)
    question = thread[-1]["content"]
    system = system_prompt()
    transcript = "\n\n".join(f"{m['role']}: {m['content']}" for m in thread)
    try:
        async with asyncio.timeout(ANSWER_SECONDS):
            parsed, reads_run = await _converse(system, transcript)
    except TimeoutError as exc:
        logger.warning("chat answer took too long")
        raise ChatError("the model took too long") from exc
    cards, dropped = await asyncio.to_thread(
        _proposals, _entries(parsed.get("proposals")), question
    )
    answer = str(parsed.get("answer") or "").strip()
    if not answer:
        answer = "I could not find an answer in the data I read."
    return {
        "answer": answer,
        "proposals": cards,
        "dropped": dropped,
        "reads": reads_run,
    }


__all__ = [
    "MAX_MESSAGES",
    "MAX_PROPOSALS",
    "MAX_READ_ROUNDS",
    "ChatError",
    "ChatOff",
    "catalog",
    "check_proposal",
    "check_thread",
    "enabled",
    "parse",
    "reply",
    "system_prompt",
]
