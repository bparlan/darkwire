"""M26: the agent guide stays in step with the action registry."""

from __future__ import annotations

from pathlib import Path

from autonomedia import actions
from autonomedia.cli.commands.actions import EXIT_CODES

ROOT = Path(__file__).resolve().parents[2]
GUIDE = (ROOT / "docs" / "AGENT_GUIDE.md").read_text(encoding="utf-8")
SKILL = (ROOT / "docs" / "agent" / "SKILL.md").read_text(encoding="utf-8")


def test_the_guide_names_every_action_with_its_class():
    for name, action in actions.ACTIONS.items():
        assert f"| `{name}` | {action.cls.value} |" in GUIDE, name


def test_the_guide_documents_every_error_code_and_exit_code():
    for code, exit_code in EXIT_CODES.items():
        assert f"| `{code}` | {exit_code} |" in GUIDE, code
    assert set(EXIT_CODES) == set(actions.ERROR_CODES)


def test_the_skill_file_has_frontmatter_and_the_agent_flag():
    assert SKILL.startswith("---\nname: darkwire\n")
    assert "--agent" in SKILL and "AGENT_GUIDE.md" in SKILL
