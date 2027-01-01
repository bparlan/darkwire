# telegram/

The operator's own bot: what they send it becomes a private note (M45).

| File | Holds |
|---|---|
| `client.py` | the few Bot API calls; the token never leaves it, not even in an error |
| `messages.py` | reads one message: its words, whose they are, whether it goes on; no I/O |
| `inbox.py` | messages into notes, the answers and buttons |
| `desk.py` | what the bot brings up by itself: the question, alerts, a text to approve |
| `bot.py` | connecting one account, and the reading loop |

- ownwire asks for messages (long polling). There is no webhook and no public address.
- One owner, in a private chat. Anyone else is ignored and nothing of theirs is stored.
- `inbox.py` can only touch notes. `desk.py` may decide on a draft the way Review does and answer a question; nothing here publishes
  or changes a setting (`tests/unit/test_telegram.py` checks the imports).
- No log, event or answer holds a word of a note.
