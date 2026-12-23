# `chat/`

The dashboard's chat panel (M30; plan
`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md` §3 Phase 5, AI policy
amendment "Proposals").

| Module | Holds |
|---|---|
| `converse.py` | `reply`: the catalog prompt, read rounds run by code, proposal checks, `ChatOff` / `ChatError` |

- The model sees the actions the `chat` origin may run (read, draft, suggest,
  settings) and the results of read actions it asks for; code runs those reads
  (at most `MAX_READ_ROUNDS`). It answers one JSON object; plain text is taken
  as an answer.
- Proposals are checked (known action, allowed class, not `suggestions.*`,
  not an operator-only setting, valid input through `registry.validate`) and stored as `suggestions` rows with `rule = 'chat'`;
  the rules never delete them and the Suggestions list leaves them out.
- Confirming runs the action through `observe.cards.accept` with origin
  `chat` (`action.run` and drafts record it). Approving drafts, connecting
  platforms, editing brands (`brands` class), answering other cards
  (`suggestions.*`) and operator-only settings (`SettingSpec.operator_only`:
  the publish gates and `confidence_*`) are never proposed; `settings.set`
  refuses those keys again when a chat card runs.
- Off whenever `freellmapi.enabled()` is false: `/api/chat` answers 503 and
  the Chat button stays hidden. The thread lives in the browser.
- `wording.py` says what each card changes, by name, from the input alone;
  the model's words appear only as its reason.
- Routes: `web/routers/chat.py`; drawer: `frontend/static/chat.js`.
