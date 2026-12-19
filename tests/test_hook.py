from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from live_agent_review import cli, hook
from live_agent_review.store import Store


def call(
    payload: object, monkeypatch: pytest.MonkeyPatch, **env: str
) -> tuple[int, str]:
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv(hook.REVIEWER_ENV, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    out = io.StringIO()
    code = hook.run(io.StringIO(raw), out)
    return code, out.getvalue()


def sessions(root: Path) -> list[Path]:
    base = root / ".live-agent-review" / "sessions"
    return list(base.rglob("*")) if base.exists() else []


EVENTS: list[dict[str, Any]] = [
    {"hook_event_name": "UserPromptSubmit", "prompt": "hi"},
    {"hook_event_name": "PostToolUse", "tool_name": "Read", "tool_input": {}},
    {"hook_event_name": "PostToolUseFailure", "tool_name": "Bash", "error": "x"},
    {"hook_event_name": "Stop", "last_assistant_message": "done"},
]


def test_each_event_becomes_a_journal_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for payload in EVENTS:
        code, out = call(
            {"session_id": "s1", **payload},
            monkeypatch,
            CLAUDE_PROJECT_DIR=str(tmp_path),
        )
        assert (code, out) == (0, "")
    stored = Store(tmp_path).events("s1")
    assert [e.type.value for e in stored] == [
        "prompt.submitted",
        "tool.completed",
        "tool.failed",
        "turn.finished",
    ]


def test_reviewer_session_records_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, out = call(
        {"session_id": "s1", **EVENTS[0]},
        monkeypatch,
        CLAUDE_PROJECT_DIR=str(tmp_path),
        LIVE_AGENT_REVIEW_REVIEWER="1",
    )
    assert (code, out) == (0, "")
    assert not (tmp_path / ".live-agent-review").exists()


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "not json",
        "[1, 2]",
        '{"hook_event_name": "Stop"}',
        '{"hook_event_name": "PreToolUse", "session_id": "s"}',
        '{"hook_event_name": "Stop", "session_id": "../x"}',
    ],
)
def test_bad_input_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    code, out = call(bad, monkeypatch, CLAUDE_PROJECT_DIR=str(tmp_path))
    assert (code, out) == (0, "")
    assert sessions(tmp_path) == []


def test_error_log_has_type_and_redacted_message_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = {"hook_event_name": "Stop", "session_id": "../x", "prompt": "SECRETBODY"}
    call(bad, monkeypatch, CLAUDE_PROJECT_DIR=str(tmp_path))
    log = (tmp_path / ".live-agent-review" / "hook-errors.log").read_text("utf-8")
    assert "ValueError" in log and "Stop" in log
    assert "SECRETBODY" not in log
    assert log.count("\n") == 1


def test_error_log_message_is_redacted_and_limited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    call(
        "{ API_TOKEN=abc123 " + "z" * 2000,
        monkeypatch,
        CLAUDE_PROJECT_DIR=str(tmp_path),
    )
    log = (tmp_path / ".live-agent-review" / "hook-errors.log").read_text("utf-8")
    assert "abc123" not in log
    assert len(log) < 700


def test_unavailable_store_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".live-agent-review").write_text("i am a file")
    code, out = call(
        {"session_id": "s1", **EVENTS[0]},
        monkeypatch,
        CLAUDE_PROJECT_DIR=str(tmp_path),
    )
    assert (code, out) == (0, "")


def test_cwd_from_input_is_used_without_project_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, out = call(
        {"session_id": "s1", "cwd": str(tmp_path), **EVENTS[0]}, monkeypatch
    )
    assert (code, out) == (0, "")
    assert len(Store(tmp_path).events("s1")) == 1


def test_root_is_found_upwards_from_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").mkdir()
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    call({"session_id": "s1", "cwd": str(sub), **EVENTS[0]}, monkeypatch)
    assert len(Store(tmp_path).events("s1")) == 1
    assert not (sub / ".live-agent-review").exists()


def test_git_file_marks_the_root_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").write_text("gitdir: elsewhere")
    sub = tmp_path / "x"
    sub.mkdir()
    call({"session_id": "s1", "cwd": str(sub), **EVENTS[0]}, monkeypatch)
    assert len(Store(tmp_path).events("s1")) == 1


def test_no_git_above_uses_cwd_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sub = tmp_path / "plain"
    sub.mkdir()
    # Assumes no ".git" between tmp_path and the filesystem root.
    call({"session_id": "s1", "cwd": str(sub), **EVENTS[0]}, monkeypatch)
    assert (sub / ".live-agent-review" / "sessions" / "s1" / "events.jsonl").is_file()


def test_project_dir_wins_over_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    call(
        {"session_id": "s1", "cwd": str(other), **EVENTS[0]},
        monkeypatch,
        CLAUDE_PROJECT_DIR=str(tmp_path),
    )
    assert len(Store(tmp_path).events("s1")) == 1
    assert not (other / ".live-agent-review").exists()


def test_cli_hook_returns_zero_on_bad_input(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("garbage"))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    assert cli.main(["hook"]) == 0
    assert capsys.readouterr().out == ""


def test_cli_hook_returns_zero_when_run_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_: object) -> int:
        raise RuntimeError("x")

    monkeypatch.setattr(hook, "run", boom)
    assert cli.main(["hook"]) == 0


def _git(cwd: Path, *args: str) -> None:
    import subprocess

    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "wc"
    root.mkdir()
    _git(root, "init", "-q")
    (root / ".gitignore").write_text(".live-agent-review/\n", encoding="utf-8")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def test_a_shell_call_that_wrote_a_file_carries_changed_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    base = {"session_id": "s1", "cwd": str(root)}
    call({**base, "hook_event_name": "UserPromptSubmit", "prompt": "go"}, monkeypatch)
    (root / "made.py").write_text("y = 1\n", encoding="utf-8")
    call(
        {
            **base,
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "echo y > made.py"},
            "duration_ms": 50,
        },
        monkeypatch,
    )
    events = Store(root).events("s1")
    shell = events[-1]
    assert shell.data["changed_files"] == [str(root / "made.py")]
    assert "changed_files_cut" not in shell.data
    assert "worktree_error" not in shell.data


def test_a_read_call_takes_no_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    base = {"session_id": "s1", "cwd": str(root)}
    call({**base, "hook_event_name": "UserPromptSubmit", "prompt": "go"}, monkeypatch)
    state = root / ".live-agent-review" / "sessions" / "s1" / "worktree.json"
    before = state.read_bytes()
    (root / "made.py").write_text("y = 1\n", encoding="utf-8")
    call(
        {
            **base,
            "hook_event_name": "PostToolUse",
            "tool_name": "Read",
            "tool_input": {"file_path": "a.py"},
        },
        monkeypatch,
    )
    last = Store(root).events("s1")[-1]
    assert "changed_files" not in last.data
    assert state.read_bytes() == before


def test_an_edit_by_tool_is_not_reported_by_the_next_shell_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    base = {"session_id": "s1", "cwd": str(root)}
    call({**base, "hook_event_name": "UserPromptSubmit", "prompt": "go"}, monkeypatch)
    (root / "a.py").write_text("x = 2\n", encoding="utf-8")
    call(
        {
            **base,
            "hook_event_name": "PostToolUse",
            "tool_name": "Edit",
            "tool_input": {"file_path": "a.py"},  # relative: from cwd
        },
        monkeypatch,
    )
    call(
        {
            **base,
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
            "duration_ms": 5,
        },
        monkeypatch,
    )
    assert "changed_files" not in Store(root).events("s1")[-1].data


def test_a_snapshot_that_raises_still_writes_the_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from live_agent_review import worktree

    root = _repo(tmp_path)

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(worktree, "observe", boom)
    call(
        {
            "session_id": "s1",
            "cwd": str(root),
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        },
        monkeypatch,
    )
    last = Store(root).events("s1")[-1]
    assert last.data["worktree_error"] == "error:RuntimeError"


SHELL_CALL: dict[str, Any] = {
    "session_id": "s1",
    "hook_event_name": "PostToolUse",
    "tool_name": "Bash",
    "tool_input": {"command": "echo MARK_SLOW_7f3 > made.py"},
    "duration_ms": 5,
}


def test_a_slow_call_leaves_one_line_without_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    monkeypatch.setattr(hook, "SLOW_HOOK_SECONDS", 0.0)
    code, out = call({**SHELL_CALL, "cwd": str(root)}, monkeypatch)
    assert (code, out) == (0, "")
    log = (root / ".live-agent-review" / hook.SLOW_LOG).read_text("utf-8")
    lines = log.splitlines()
    assert len(lines) == 1
    parts = lines[0].split(" ")
    assert parts[1:3] == ["PostToolUse", "Bash"]
    assert parts[3].startswith("total=") and parts[3].endswith("s")
    assert parts[4].startswith("snapshot=") and parts[4].endswith("s")
    assert float(parts[3][6:-1]) >= float(parts[4][9:-1]) > 0
    assert "MARK_SLOW" not in log and "made.py" not in log
    assert len(Store(root).events("s1")) == 1


def test_a_fast_call_leaves_no_slow_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    monkeypatch.setattr(hook, "SLOW_HOOK_SECONDS", 60.0)
    call({**SHELL_CALL, "cwd": str(root)}, monkeypatch)
    assert not (root / ".live-agent-review" / hook.SLOW_LOG).exists()


def test_a_slow_call_without_a_snapshot_names_no_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hook, "SLOW_HOOK_SECONDS", 0.0)
    call(
        {"session_id": "s1", "hook_event_name": "Stop", "last_assistant_message": "x"},
        monkeypatch,
        CLAUDE_PROJECT_DIR=str(tmp_path),
    )
    line = (tmp_path / ".live-agent-review" / hook.SLOW_LOG).read_text("utf-8")
    assert line.split(" ")[1:3] == ["Stop", "-"]
    assert " snapshot=0.000s" in line


def test_a_failed_slow_log_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    monkeypatch.setattr(hook, "SLOW_HOOK_SECONDS", 0.0)
    (root / ".live-agent-review").mkdir(exist_ok=True)
    (root / ".live-agent-review" / hook.SLOW_LOG).mkdir()  # cannot be appended to
    code, out = call({**SHELL_CALL, "cwd": str(root)}, monkeypatch)
    assert (code, out) == (0, "")
    assert len(Store(root).events("s1")) == 1


def test_a_shell_call_that_writes_into_a_named_linked_copy_is_seen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    _git(root, "worktree", "add", "-q", "-b", "wt", "../wt")
    copy = (tmp_path / "wt").resolve()
    base = {"session_id": "s1", "cwd": str(root)}
    call({**base, "hook_event_name": "UserPromptSubmit", "prompt": "go"}, monkeypatch)
    (copy / "made.py").write_text("y = 1\n", encoding="utf-8")
    call(
        {
            **base,
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": f"cd {copy.as_posix()} && echo y > made.py"},
        },
        monkeypatch,
    )
    assert Store(root).events("s1")[-1].data["changed_files"] == [str(copy / "made.py")]


def test_a_non_string_command_names_no_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    _git(root, "worktree", "add", "-q", "-b", "wt", "../wt")
    base = {"session_id": "s1", "cwd": str(root)}
    call({**base, "hook_event_name": "UserPromptSubmit", "prompt": "go"}, monkeypatch)
    (tmp_path / "wt" / "made.py").write_text("y = 1\n", encoding="utf-8")
    call(
        {
            **base,
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": ["../wt"]},
        },
        monkeypatch,
    )
    last = Store(root).events("s1")[-1]
    assert "changed_files" not in last.data and "worktree_error" not in last.data


def test_a_snapshot_budget_spent_on_the_first_copy_is_a_worktree_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    import time

    from live_agent_review import worktree

    root = _repo(tmp_path)
    _git(root, "worktree", "add", "-q", "-b", "wt", "../wt")
    base = {"session_id": "s1", "cwd": str(root)}
    call({**base, "hook_event_name": "UserPromptSubmit", "prompt": "go"}, monkeypatch)
    (root / "mine.py").write_text("1\n", encoding="utf-8")
    (tmp_path / "wt" / "theirs.py").write_text("1\n", encoding="utf-8")
    monkeypatch.setattr(worktree, "SNAPSHOT_BUDGET_SECONDS", 0.3)
    real = subprocess.run

    def slow(*args: object, **kwargs: object) -> object:
        time.sleep(0.4)
        return real(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", slow)
    call(
        {
            **base,
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "ls ../wt"},
        },
        monkeypatch,
    )
    last = Store(root).events("s1")[-1]
    assert last.data["worktree_error"] == "timeout"
    assert last.data["changed_files"] == [str(root / "mine.py")]


def test_a_damaged_worktree_entry_is_a_worktree_error_on_the_shell_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    _git(root, "worktree", "add", "-q", "-b", "wt", "../wt")
    base = {"session_id": "s1", "cwd": str(root)}
    call({**base, "hook_event_name": "UserPromptSubmit", "prompt": "go"}, monkeypatch)
    entry = root.resolve() / ".git" / "worktrees" / "wt" / "gitdir"
    entry.write_bytes(b"\xff\xfe\x80")
    call(
        {
            **base,
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        },
        monkeypatch,
    )
    last = Store(root).events("s1")[-1]
    assert "wt" in last.data["worktree_error"]
