# `articles/`

Texts for the operator's website (M43; `docs/specs/M43S1.md`, `M43S2.md`, `M43S3.md`). Only `publish.py` sends anything.

| Module | Holds |
|---|---|
| `fields.py` | pure: the fields, their form and limits, an address name from a title |
| `file.py` | pure: an article as a Markdown file with the site's header, and back |
| `write.py` | start, save, import; what an agent may see |
| `checks.py` | pure: what is needed before the approval, and what to look at |
| `publish.py` | the steps to the website through GitHub, stop, take back; a worker job |
| `approval.py` | the check of a stored article, approve, the rehearsal's file |

- Storage: `core/database/articles.py`; the newest version is the article.
- The header reader knows text, quoted text and lists only, and refuses the rest with its line.
- An agent sees an article it created, or one the operator opened to agents.
