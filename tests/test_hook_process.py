from __future__ import annotations

import codecs
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from live_agent_review.install import hook_argv
from live_agent_review.store import Store

SHADOW = """\
from pathlib import Path

Path(__file__).with_name("MARK-{name}").write_text("ran")
raise RuntimeError("shadowed {name} was imported")
"""


@pytest.mark.parametrize("mark", [b"", codecs.BOM_UTF8])
def test_hook_runs_as_process_and_ignores_repo_modules(
    tmp_path: Path, mark: bytes
) -> None:
    for name in ("uuid", "argparse"):
        (tmp_path / f"{name}.py").write_text(SHADOW.format(name=name), encoding="utf-8")
    prompt = "Привет, 日本語 — проверка"
    payload = {
        "hook_event_name": "UserPromptSubmit",
        "session_id": "proc-1",
        "prompt": prompt,
        "cwd": str(tmp_path),
    }
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)}
    for key in (
        "PYTHONUTF8",
        "PYTHONIOENCODING",
        "PYTHONPATH",
        "LIVE_AGENT_REVIEW_REVIEWER",
    ):
        env.pop(key, None)
    done = subprocess.run(
        hook_argv(),
        input=mark + json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        cwd=tmp_path,
        env=env,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0
    assert done.stdout == b"" and done.stderr == b""
    assert [p.name for p in tmp_path.glob("MARK-*")] == []
    (event,) = Store(tmp_path).events("proc-1")
    assert event.data["prompt"] == prompt


def test_the_hook_path_imports_neither_the_reviewers_nor_tomllib(
    tmp_path: Path,
) -> None:
    code = (
        "import sys, live_agent_review.hook, live_agent_review.triggers;"
        "import live_agent_review.store;"
        "bad = [m for m in ('live_agent_review.reviewers', 'tomllib')"
        " if m in sys.modules];"
        "print(','.join(bad)); sys.exit(1 if bad else 0)"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stdout + done.stderr


# The hook with room for git: its budget of one second is spent on a busy computer. The
# command of the hooks as it is installed runs in the first test of this file.
PATIENT = """\
from live_agent_review import cli, worktree
worktree.SNAPSHOT_BUDGET_SECONDS = 30.0
raise SystemExit(cli.main(["hook"]))
"""


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def test_a_shell_call_in_a_linked_copy_is_seen_by_the_hook_process(
    tmp_path: Path,
) -> None:
    root = tmp_path / "main"
    root.mkdir()
    _git(root, "init", "-q")
    (root / ".gitignore").write_text(".live-agent-review/\n", encoding="utf-8")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    _git(root, "worktree", "add", "-q", "-b", "task", "../task")
    task = (tmp_path / "task").resolve()
    (task / "f.txt").write_text("x", encoding="utf-8")  # the call's write
    payload = {
        "hook_event_name": "PostToolUse",
        "session_id": "proc-2",
        "tool_name": "Bash",
        "tool_input": {"command": f"cd {task.as_posix()} && printf x > f.txt"},
        "tool_response": {"stdout": ""},
        # The call's own time: without it a write older than a second when the hook
        # starts is not the call's, and a busy computer starts the hook later.
        "duration_ms": 60_000,
        "cwd": str(root),
    }
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(root)}
    for key in (
        "PYTHONUTF8",
        "PYTHONIOENCODING",
        "PYTHONPATH",
        "LIVE_AGENT_REVIEW_REVIEWER",
    ):
        env.pop(key, None)
    done = subprocess.run(
        [sys.executable, "-I", "-c", PATIENT],
        input=json.dumps(payload).encode("utf-8"),
        cwd=root,
        env=env,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0
    assert done.stdout == b"" and done.stderr == b""
    (event,) = Store(root).events("proc-2")
    assert event.data["changed_files"] == [str(task / "f.txt")]
