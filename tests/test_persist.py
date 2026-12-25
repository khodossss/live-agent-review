from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from live_agent_review import persist
from live_agent_review.cli import main


def test_only_the_cache_of_uv_is_temporary() -> None:
    assert persist.temporary(r"C:\\Users\\u\\uv\\cache\\archive-v0\\CHTV4pagYNED")
    assert persist.temporary("/home/u/.cache/uv/archive-v0/CHTV4pagYNED")
    assert not persist.temporary("/home/u/.local/share/uv/tools/live-agent-review")
    assert not persist.temporary("/home/u/.local/pipx/venvs/live-agent-review")
    assert not persist.temporary(sys.prefix)


def test_requirement_names_the_same_package() -> None:
    assert persist.requirement("0.2.0", None) == "live-agent-review==0.2.0"
    git = {
        "url": "https://github.com/o/r",
        "vcs_info": {"vcs": "git", "commit_id": "abc"},
    }
    assert (
        persist.requirement("0.2.0", json.dumps(git))
        == "live-agent-review @ git+https://github.com/o/r@abc"
    )
    wheel = {"url": "file:///w.whl", "archive_info": {}}
    assert (
        persist.requirement("0.2.0", json.dumps(wheel))
        == "live-agent-review @ file:///w.whl"
    )


def test_install_from_the_cache_hands_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def run(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=str(tmp_path) + "\n")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(persist, "temporary", lambda _prefix: True)
    monkeypatch.setenv("UV", "uv")
    monkeypatch.chdir(tmp_path)
    assert main(["install", "--harness", "codex"]) == 0
    assert calls[0][:3] == ["uv", "tool", "install"]
    assert Path(calls[-1][0]).parent == tmp_path
    assert calls[-1][1:] == ["install", "--harness", "codex"]
    assert list(tmp_path.iterdir()) == []  # nothing written by the temporary one


def test_a_failed_tool_install_is_said_aloud(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(argv: list[str], **_: Any) -> None:
        raise subprocess.CalledProcessError(2, argv)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("UV", "uv")
    err = io.StringIO()
    assert persist.install(["install"], io.StringIO(), err) == 1
    assert "nothing was written" in err.getvalue()
