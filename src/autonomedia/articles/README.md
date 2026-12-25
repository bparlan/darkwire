# `articles/`

Texts for the operator's website (M43; `docs/specs/M43S1.md`). Nothing here publishes.

| Module | Holds |
|---|---|
| `fields.py` | pure: the fields, their form and limits, an address name from a title |
| `file.py` | pure: an article as a Markdown file with the site's header, and back |
| `write.py` | start, save, import; what an agent may see |

- Storage: `core/database/articles.py`; the newest version is the article.
- The header reader knows text, quoted text and lists only, and refuses the rest with its line.
- An agent sees an article it created, or one the operator opened to agents.
