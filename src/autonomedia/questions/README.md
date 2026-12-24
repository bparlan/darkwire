# `questions/`

One question a day on Today (M41S2; `docs/specs/M41S2.md`). Its answer is a note.

| Module | Holds |
|---|---|
| `triggers.py` | pure rules: which question fits, and whether one is due now |
| `templates.py` | the words, in English and Turkish, and the language of a note |
| `job.py` | reads the facts; the worker job `question` asks; `current` and `later` |

- Storage: `core/database/questions.py`. Every action is `private`: operator only.
- No model call. Events and logs hold ids, never the words.
