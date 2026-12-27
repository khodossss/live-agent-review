"""Codex hook contracts and privacy checks."""

import io
import json
from pathlib import Path
from typing import Any

import pytest

from live_agent_review import hook, install, triggers
from live_agent_review.store import Store


def test_codex_install(tmp_path: Path) -> None:
    target = tmp_path / ".codex/hooks.json"
    target.parent.mkdir()
    existing = {"hooks": [{"type": "command", "command": "other"}]}
    target.write_text(json.dumps({"hooks": {"Stop": [existing]}}))
    for _ in range(2):
        assert install.run(tmp_path, io.StringIO(), io.StringIO(), codex=True) == 0
    groups = json.loads(target.read_text(encoding="utf8"))["hooks"]
    assert set(groups) == {"Stop", "PostToolUse", "UserPromptSubmit"}
    assert len(groups["Stop"]) == 2 and groups["Stop"][0] == existing
    assert groups["Stop"][1]["hooks"][0]["command"].endswith("hook --codex --wait 120")
    assert groups["Stop"][1]["hooks"][0]["timeout"] == 140


@pytest.mark.parametrize("tool", ["apply_patch", "Bash", "mcp__test__read"])
def test_codex_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.setattr(triggers, "maybe_start_review", lambda *_: None)
    payload: dict[str, Any] = dict(
        hook_event_name="PostToolUse",
        session_id="sid",
        turn_id="turn",
        cwd=str(tmp_path),
        tool_name=tool,
        tool_input={"command": "echo ok", "patch": "private", "content": "private"},
        tool_response="private",
    )
    out = io.StringIO()
    assert hook.run(io.StringIO(json.dumps(payload)), out, codex=True) == 0
    (event,) = Store(tmp_path).events("sid")
    assert event.data["prompt_id"] == "turn"
    assert "private" not in str(event.data)
    assert not out.getvalue()
