"""Answer suggestion cards: accept runs the card's one action; dismiss closes it.

Accepting goes through the action registry as the operator, so the action is
validated, permission-checked and recorded like any other. Nothing here posts,
approves or connects: the rules only propose ``settings`` and ``brands``
actions.
"""

from __future__ import annotations

from typing import Any

from autonomedia.actions.registry import ActionError
from autonomedia.core import events
from autonomedia.observe import store


def _open_card(card_id: int) -> dict[str, Any]:
    card = store.get_card(card_id)
    if card is None:
        raise ActionError("not_found", f"no suggestion {card_id}")
    if card["status"] != store.OPEN:
        raise ActionError(
            "conflict",
            f"suggestion {card_id} is already {card['status']}",
            "list open cards with suggestions.list",
        )
    return card


def accept(card_id: int) -> dict[str, Any]:
    """Claim the card, run its action, and keep it accepted if the action ran.

    The claim is the atomic ``open -> accepted`` update, taken before the
    action runs: a second confirm of the same card (two tabs, or the chat and
    the suggestions route) gets ``conflict`` instead of running it twice
    (audit v3.0 B3). If the action fails, the card is open again.

    Raises:
        ActionError: ``not_found`` for an unknown id, ``conflict`` for a card
            that is not open, or whatever the card's action raises (the card
            then stays open).
    """
    from autonomedia.actions import registry

    card = _open_card(card_id)
    closed = store.decide(card_id, store.ACCEPTED)
    if closed is None:  # claimed or decided by someone else in the meantime
        raise ActionError("conflict", f"suggestion {card_id} was already decided")
    # A chat proposal runs as ``chat`` (M30): the event log shows where the
    # change came from, and the chat origin's grants apply.
    origin = "chat" if card["rule"] == "chat" else "operator"
    try:
        result = registry.run(card["action"], card["input"], origin=origin)
    except BaseException:
        store.reopen(card_id)
        raise
    from autonomedia.observe import job  # local: job imports this module's peers

    # The accepted change may alter other cards (a new posting window, a new
    # brand handle): propose them again from the new state.
    job.refresh_cards()
    events.record(
        "suggestion.accepted",
        platform=card["platform"] or None,
        card=card["key"],
        action=card["action"],
        input=card["input"],
    )
    return {"card": closed, "result": result}


def dismiss(card_id: int) -> dict[str, Any]:
    """Close the card as dismissed; it stays closed until its input changes.

    Raises:
        ActionError: ``not_found`` or ``conflict`` as for :func:`accept`.
    """
    card = _open_card(card_id)
    closed = store.decide(card_id, store.DISMISSED)
    if closed is None:
        raise ActionError("conflict", f"suggestion {card_id} was already decided")
    events.record(
        "suggestion.dismissed",
        platform=card["platform"] or None,
        card=card["key"],
        action=card["action"],
    )
    return closed


__all__ = ["accept", "dismiss"]
