"""Observe, ask, evolve (M29): read the operator's own posts, propose cards.

``store`` keeps observed posts and suggestion cards; ``rules`` turns history
into cards (pure, no AI); ``job`` reads a platform and refreshes the cards
(the weekly ``observe`` worker job); ``cards`` accepts or dismisses one.
"""
