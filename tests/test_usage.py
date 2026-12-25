from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from live_agent_review import usage
from live_agent_review.cli import main
from live_agent_review.store import Store


def row(**values: Any) -> dict[str, Any]:
    tokens = {"input": 1000, "cache_write": 20, "cache_read": 3, "output": 4}
    return {
        "model_called": True,
        "trigger_rule": "R2",
        "reviewer": "default",
        "cost_usd": 0.05,
        "usage": tokens,
        **values,
    }


def test_claude_tokens_are_summed_over_the_models() -> None:
    model = {
        "inputTokens": 1,
        "cacheCreationInputTokens": 2,
        "cacheReadInputTokens": 3,
        "outputTokens": 4,
    }
    got = usage.from_claude({"modelUsage": {"a": model, "b": model}})
    assert got == {"input": 2, "cache_write": 4, "cache_read": 6, "output": 8}
    unknown_answers: list[dict[str, Any]] = [{}, {"modelUsage": {}}, {"modelUsage": 3}]
    for unknown in unknown_answers:
        assert usage.from_claude(unknown) is None


def test_codex_cached_tokens_are_not_counted_twice() -> None:
    event = {
        "type": "turn.completed",
        "usage": {"input_tokens": 10, "cached_input_tokens": 6, "output_tokens": 2},
    }
    got = usage.from_codex("noise\n[1]\n" + json.dumps(event) + "\n")
    assert got == {"input": 4, "cache_write": 0, "cache_read": 6, "output": 2}
    assert usage.from_codex("noise") is None


def test_unknown_is_named_and_skipped_calls_are_left_out() -> None:
    rows = [row(), row(usage=None, cost_usd=None), row(model_called=False)]
    (line,) = usage.report([("s1", rows)], details=False)
    assert "calls 2," in line and "input 1,000" in line and "$0.05" in line
    assert "tokens unknown for 1; price unknown for 1" in line


def test_a_session_without_calls_and_the_total() -> None:
    lines = usage.report([("s1", []), ("s2", [row()])], details=False)
    assert lines[0] == "s1: calls 0"
    assert lines[-1].startswith("total: calls 1,")


def test_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MODE", raising=False)
    assert main(["usage"]) == 0
    assert "no sessions recorded" in capsys.readouterr().out
    store = Store(tmp_path)
    store.append_review("abc-1", row())
    store.append_review("abc-1", row(trigger_rule="R3"))
    assert main(["usage", "--session", "abc"]) == 0
    out = capsys.readouterr().out
    assert "mode: balanced" in out and "abc-1: calls 2" in out
    assert "  R2: calls 1" in out and "  default: calls 2" in out
    assert main(["usage", "--session", "zzz"]) == 1
