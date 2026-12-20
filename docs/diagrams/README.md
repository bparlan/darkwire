# `docs/diagrams/`

Interactive diagrams made with the [Archify](https://github.com/tt-a1i/archify)
skill (installed globally for Claude Code, not vendored here). Each diagram is
a JSON source plus the self-contained HTML compiled from it; open the HTML in a
browser (pan, zoom, search, guided views, export).

| Diagram | Type | Source | Shows |
|---|---|---|---|
| [architecture.html](architecture.html) | architecture | `architecture.json` | front ends, the actions layer, storage, drafting, scheduler, publish, transports |
| [publish-flow.html](publish-flow.html) | workflow | `publish-flow.json` | idea to live post, with holds and failures |
| `system_snapshot.mmd` | Mermaid | itself | an older snapshot, kept as it is |

## Regenerating

Edit the JSON (never the HTML), then from the skill folder:

```bash
node bin/archify.mjs validate architecture <repo>/docs/diagrams/architecture.json --quality showcase --repo-root <repo> --json
node bin/archify.mjs deliver architecture <repo>/docs/diagrams/architecture.json <repo>/docs/diagrams/architecture.html --quality showcase --repo-root <repo> --json
```

The workflow uses `workflow` and needs no `--repo-root`. The architecture
source cites files (`sources`) and the commit it was checked at
(`meta.repository.revision`); update the revision when you regenerate.
