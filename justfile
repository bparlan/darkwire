# Convenience commands for the minimal system

default:
	@echo "Run 'just help' for available commands"

help:
	@echo "Available commands:"
	@echo "  just init-db     # Initialize database tables"
	@echo "  just create-idea TOPIC CONTENT "PLATFORMS"    # Create a new idea"
	@echo "  just approve ID PLATFORM    # Approve an idea for a platform"
	@echo "  just compose-one-shot ID "PLATFORMS"    # Type the draft into the composer, once"
	@echo "  just connect PLATFORM    # Open the platform so the operator can sign in"
	@echo "  just revoke PLATFORM     # Delete the profile and its session.json"
	@echo "  just health          # Probe each connected profile against the platform"
	@echo "  just start        # Dashboard + scheduler in one process (http://127.0.0.1:8000)"
	@echo "  just install-agent    # Start Autonomedia at login (macOS LaunchAgent)"
	@echo "  just uninstall-agent  # Stop it and remove the LaunchAgent"
	@echo "  just agent-status     # What launchd reports for the agent"
	@echo "  just run-scheduler   # Scheduler only, no dashboard; refused while 'start' runs"
	@echo "  just backup [list|create|restore FILE]   # Verified database backups"
	@echo "  just research [run|list|show ID]   # Hot topics: read public feeds now, or browse runs"
	@echo "  just test-e2e     # Run Playwright use-case E2E suite (self-contained)"
	@echo "  just test         # Unit + AI-contract tests (fast)"
	@echo "  just lint         # ruff check, no fixes"
	@echo "  just typecheck    # strict mypy"
	@echo "  just fmt          # ruff format in place (fmt-check: verify only)"
	@echo "  just skeleton     # regenerate docs/skeletons/ after moving code"
	@echo "  just verify       # Run the full local gate (static + collect + unit + integration + E2E)"
	@echo "  just mutate       # Mutation-test cross-module behavior (see [tool.mutmut])"

health:
	@uv run autonomedia-ideas health

init-db:
	@uv run autonomedia-ideas init-db

create-idea topic content platforms="mastodon":
	@uv run python -m autonomedia.run_manual create "{{topic}}" "{{content}}" {{platforms}}

approve id platform:
	@uv run python -m autonomedia.run_manual approve "{{id}}" "{{platform}}"

compose-one-shot id platforms:
	@uv run python -m autonomedia.run_manual compose "{{id}}" {{platforms}}

alias post-one-shot := compose-one-shot

connect platform:
	@uv run autonomedia-ideas connect {{platform}}

revoke platform:
	@uv run autonomedia-ideas revoke {{platform}}

# One process: dashboard and scheduler loop, one instance per database.
start:
	@uv run autonomedia

alias serve := start

# Try things: the real program, sample data, a pretend world. It cannot reach an
# account or the network. `just preview fresh` starts again, `just preview FILE`
# shows a copy of a backup.
preview data="":
	@uv run python -m scripts.preview {{data}}

run-scheduler:
	@uv run autonomedia-scheduler

# Database backups: verified copies in runtime/backups (also taken daily and
# before every migration). Restore refuses while the app runs.
backup action="list" path="":
	@uv run autonomedia-ideas backup {{action}} {{path}}

install-agent:
	@uv run python scripts/launch_agent.py install

uninstall-agent:
	@uv run python scripts/launch_agent.py uninstall

agent-status:
	@uv run python scripts/launch_agent.py status

test-e2e:
	@uv run playwright install chromium
	@uv run python -m pytest tests/e2e/use_cases -v
# Scope compliance gate: every changed path must be inside the declared scope.
# Parses `git status --porcelain -z`, so staged renames and untracked files are
# handled. No graph artifact is involved; declare directories you own.
graph-scope-check scope:
	@if [ -z "{{scope}}" ]; then echo 'Usage: just graph-scope-check file1.py,src/dir/'; exit 1; fi
	@uv run python scripts/checks/scope_gate.py --scope="{{scope}}"

# --- One command each: test, lint, typecheck, format ---------------------------
# Fast tests: unit + AI-contract tests (no browser, no network).
test:
	@uv run python -m pytest tests/unit tests/ai -q

# Lint without fixing (`ruff check` alone fixes, per pyproject `fix = true`).
lint:
	@uv run ruff check --no-fix src/ scripts/ tests/

# Strict mypy over the files listed in pyproject [tool.mypy].files.
typecheck:
	@uv run mypy

# Format in place.
fmt:
	@uv run ruff format src/ scripts/ tests/

# Fail if anything is not formatted (what `check` and CI run).
fmt-check:
	@uv run ruff format --check src/ scripts/ tests/

# Time the dashboard's hot read paths on a synthetic database (never the real one).
bench:
	@uv run python scripts/checks/bench_hot_paths.py

# Regenerate the code map agents read first (docs/skeletons/).
skeleton:
	@uv run python scripts/checks/skeleton.py

# Static checks: lint, format, typecheck, and a skeleton that matches the code.
check:
	@just lint
	@just fmt-check
	@just typecheck
	@uv run python scripts/checks/skeleton.py --check

# Static Validity Gate: verify test collection without execution
test-collect path:
	@uv run python -m pytest --collect-only -q {{path}}
test-file path:
	@uv run python -m pytest {{path}} -q

# Full foundation gate: static checks + test collection + scope check.
# `scope` is the comma-separated path allowlist; `paths` is what pytest collects.
gate scope paths="tests/":
	@just check
	@just test-collect "{{paths}}"
	@just graph-scope-check "{{scope}}"

# Full local gate: static checks, collection, unit, the 30-day simulation,
# integration, and E2E use cases.
# CI invokes this recipe, so the local and hosted gates cannot drift.
verify:
	@just check
	@just test-collect tests/
	@uv run python -m pytest tests/unit tests/ai -q
	@just test-sim
	@uv run python -m pytest tests/integration -q
	@just test-e2e

# The 30-day scheduler simulation (P5.3): caps, windows, fresh text, recurrence.
test-sim:
	@uv run python -m pytest tests/simulation -q

# Single-Test Mutation Oracle Pass (mutmut for pure Python)
mutate:
	@uv run mutmut run
	@uv run mutmut results

# Hot topics (Phase 7): `run` reads the enabled public feeds now; nothing is posted.
research action="list" run_id="":
	@uv run autonomedia-ideas research {{action}} {{run_id}}

# Build the server container and prove it is closed (needs Docker; no secret, no data).
container-check:
	@bash scripts/checks/container_check.sh
