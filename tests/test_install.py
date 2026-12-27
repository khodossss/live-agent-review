from __future__ import annotations

import io
import json
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from live_agent_review import cli, install
from live_agent_review.turn_end import STOP_TIMEOUT_SECONDS

EVENTS = ["UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop"]
MARK = "live_agent_review.cli hook"
EXCLUDES = ["/.live-agent-review/", "/.claude/settings.local.json"]


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    return root


def run_install(root: Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = install.run(root, out, err)
    return code, out.getvalue(), err.getvalue()


def settings_path(root: Path) -> Path:
    return root / ".claude" / "settings.local.json"


def load(root: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(settings_path(root).read_text("utf-8"))
    return data


def exclude_lines(root: Path) -> list[str]:
    rel = git(root, "rev-parse", "--git-path", "info/exclude")
    path = Path(rel) if Path(rel).is_absolute() else root / rel
    return path.read_text("utf-8").splitlines()


def test_clean_repo(repo: Path) -> None:
    code, out, _ = run_install(repo)
    assert code == 0
    data = load(repo)
    assert list(data["hooks"]) == EVENTS
    for name in EVENTS:
        (group,) = data["hooks"][name]
        assert "matcher" not in group
        (handler,) = group["hooks"]
        assert handler["type"] == "command"
        # Only the end of a turn may wait for a review, and is told how long.
        assert handler["timeout"] == (140 if name == "Stop" else 10)
        assert (" hook --wait 120 " in handler["command"]) is (name == "Stop")
        assert " -I -m live_agent_review.cli hook" in handler["command"]
        assert handler["command"].endswith(" 2>/dev/null || true")
        assert "\\" not in handler["command"]
        assert MARK in handler["command"]
        assert name in out
    assert settings_path(repo).read_bytes().endswith(b"}\n")


def test_command_is_built_from_hook_argv(repo: Path) -> None:
    run_install(repo)
    command = load(repo)["hooks"]["Stop"][0]["hooks"][0]["command"]
    argv = install.hook_argv()
    assert argv[1:] == ["-I", "-m", "live_agent_review.cli", "hook"]
    assert command == install.hook_command("Stop")
    assert shlex.split(command) == [
        argv[0].replace("\\", "/"),
        *argv[1:],
        "--wait",
        "120",
        "2>/dev/null",
        "||",
        "true",
    ]


def test_install_prints_interpreter_and_warning(repo: Path) -> None:
    _, out, _ = run_install(repo)
    assert sys.executable.replace("\\", "/") in out
    assert "install again" in out


def test_old_command_without_isolation_is_updated(repo: Path) -> None:
    old = "/py -m live_agent_review.cli hook"
    group = {"hooks": [{"type": "command", "command": old, "timeout": 5}]}
    settings_path(repo).parent.mkdir()
    settings_path(repo).write_text(json.dumps({"hooks": {"Stop": [group]}}), "utf-8")
    run_install(repo)
    stop = load(repo)["hooks"]["Stop"]
    assert len(stop) == 1
    assert stop[0]["hooks"][0]["command"] == install.hook_command("Stop")


def test_foreign_entries_are_kept(repo: Path) -> None:
    foreign_stop = {"hooks": [{"type": "command", "command": "echo mine"}]}
    foreign_pre = {"matcher": "Bash", "hooks": [{"type": "command", "command": "x"}]}
    original: dict[str, Any] = {
        "permissions": {"allow": ["Bash(ls)"]},
        "env": {"A": "я"},
        "hooks": {
            "Stop": [foreign_stop],
            "PreToolUse": [foreign_pre],
            "PostToolUse": [{"hooks": [{"type": "command", "command": "y"}]}],
        },
    }
    settings_path(repo).parent.mkdir()
    settings_path(repo).write_text(json.dumps(original), encoding="utf-8")
    assert run_install(repo)[0] == 0
    data = load(repo)
    assert data["permissions"] == original["permissions"]
    assert data["env"] == original["env"]
    assert data["hooks"]["PreToolUse"] == [foreign_pre]
    assert data["hooks"]["Stop"][0] == foreign_stop
    assert MARK in data["hooks"]["Stop"][1]["hooks"][0]["command"]
    assert data["hooks"]["PostToolUse"][0] == original["hooks"]["PostToolUse"][0]
    assert len(data["hooks"]["PostToolUse"]) == 2
    assert list(data) == ["permissions", "env", "hooks"]


def test_second_run_changes_nothing(repo: Path) -> None:
    run_install(repo)
    first = settings_path(repo).read_bytes()
    mtime = settings_path(repo).stat().st_mtime_ns
    code, out, _ = run_install(repo)
    assert code == 0
    assert settings_path(repo).read_bytes() == first
    assert settings_path(repo).stat().st_mtime_ns == mtime
    assert all(len(g) == 1 for g in load(repo)["hooks"].values())
    assert "unchanged" in out


def test_stale_command_is_updated_in_place(repo: Path) -> None:
    stale = {
        "hooks": [
            {
                "type": "command",
                "command": "/old/py -m live_agent_review.cli hook",
                "timeout": 60,
            }
        ]
    }
    settings_path(repo).parent.mkdir()
    settings_path(repo).write_text(json.dumps({"hooks": {"Stop": [stale]}}), "utf-8")
    run_install(repo)
    stop = load(repo)["hooks"]["Stop"]
    assert len(stop) == 1
    assert stop[0]["hooks"][0]["command"] != "/old/py -m live_agent_review.cli hook"
    assert stop[0]["hooks"][0]["timeout"] == STOP_TIMEOUT_SECONDS == 140


@pytest.mark.parametrize(
    "content",
    ['{"hooks": ', '{"hooks": []}', '{"hooks": {"Stop": {}}}', "[]"],
)
def test_bad_settings_are_not_touched(repo: Path, content: str) -> None:
    settings_path(repo).parent.mkdir()
    settings_path(repo).write_text(content, encoding="utf-8")
    before = settings_path(repo).read_bytes()
    code, _, err = run_install(repo)
    assert code == 1 and err.strip()
    assert settings_path(repo).read_bytes() == before
    assert (
        not (repo / ".git" / "info" / "exclude")
        .read_text("utf-8")
        .count("/.live-agent-review/")
    )


def test_shared_settings_are_never_touched(repo: Path) -> None:
    shared = repo / ".claude" / "settings.json"
    shared.parent.mkdir()
    shared.write_text('{"hooks": {"Stop": []}}', encoding="utf-8")
    before = shared.read_bytes()
    run_install(repo)
    assert shared.read_bytes() == before


def test_exclude_lines_are_added_once(repo: Path) -> None:
    run_install(repo)
    run_install(repo)
    lines = exclude_lines(repo)
    for line in EXCLUDES:
        assert lines.count(line) == 1


def test_tracked_gitignore_is_untouched(repo: Path) -> None:
    (repo / ".gitignore").write_text("x\n", encoding="utf-8")
    run_install(repo)
    assert (repo / ".gitignore").read_text("utf-8") == "x\n"


def test_no_git_still_installs(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    code, out, _ = run_install(plain)
    assert code == 0
    assert list(load(plain)["hooks"]) == EVENTS
    assert "git" in out


def test_linked_worktree(repo: Path, tmp_path: Path) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", str(linked), "-b", "feature")
    assert (linked / ".git").is_file()
    assert run_install(linked)[0] == 0
    assert run_install(linked)[0] == 0
    assert list(load(linked)["hooks"]) == EVENTS
    assert not settings_path(repo).exists()
    shared = (repo / ".git" / "info" / "exclude").read_text("utf-8").splitlines()
    for line in EXCLUDES:
        assert shared.count(line) == 1
    assert not (linked / ".git" / "info").exists()


def test_tracked_settings_are_refused(repo: Path) -> None:
    path = settings_path(repo)
    path.parent.mkdir()
    path.write_text('{"permissions": {}}\n', encoding="utf-8")
    git(repo, "add", "-f", ".claude/settings.local.json")
    before = path.read_bytes()
    code, out, err = run_install(repo)
    assert code == 1 and "tracked" in err
    assert path.read_bytes() == before
    assert "/.live-agent-review/" not in (repo / ".git" / "info" / "exclude").read_text(
        "utf-8"
    )
    assert out == ""


def test_cli_install_runs_in_cwd(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(repo)
    assert cli.main(["install"]) == 0
    assert list(load(repo)["hooks"]) == EVENTS
    assert "settings.local.json" in capsys.readouterr().out


def test_install_debug_sets_and_plain_install_clears_the_mark(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mark = repo / ".live-agent-review" / "debug"
    monkeypatch.chdir(repo)
    assert cli.main(["install", "--debug"]) == 0
    assert mark.is_file()
    assert "debug: on" in capsys.readouterr().out.splitlines()
    assert cli.main(["install", "--debug"]) == 0  # idempotent
    assert mark.is_file()
    capsys.readouterr()
    assert cli.main(["install"]) == 0
    assert not mark.exists()
    assert "debug: off" in capsys.readouterr().out.splitlines()
    assert cli.main(["install"]) == 0  # off stays off
    assert not mark.exists()
    assert "debug: off" in capsys.readouterr().out.splitlines()


def test_exclude_is_updated_even_if_output_cannot_encode(repo: Path) -> None:
    deep = repo / "проект"
    deep.mkdir()
    git(deep, "init", "-q")
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="ascii", errors="strict")
    err = io.StringIO()
    code = install.run(deep, out, err)
    out.flush()
    assert code == 0, err.getvalue()
    assert list(load(deep)["hooks"]) == EVENTS
    for line in EXCLUDES:
        assert exclude_lines(deep).count(line) == 1


def test_isolated_import_check_passes_in_this_environment() -> None:
    install.check_hook_importable()


def test_failed_import_check_writes_nothing(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse() -> None:
        raise install.InstallError("cannot import live_agent_review with -I")

    monkeypatch.setattr(install, "check_hook_importable", refuse)
    exclude = repo / ".git" / "info" / "exclude"
    before = exclude.read_bytes() if exclude.exists() else b""
    code, out, err = run_install(repo)
    assert code == 1 and "live_agent_review" in err and out == ""
    assert not settings_path(repo).exists()
    assert (exclude.read_bytes() if exclude.exists() else b"") == before


def test_debug_is_refused_when_the_store_is_not_excluded(repo: Path) -> None:
    mark = repo / ".live-agent-review" / "debug"
    mark.parent.mkdir()
    mark.touch()
    exclude = repo / ".git" / "info" / "exclude"
    exclude.unlink(missing_ok=True)
    exclude.mkdir(parents=True)  # unreadable as a file: the list is not written
    out, err = io.StringIO(), io.StringIO()
    code = install.run(repo, out, err, debug=True)
    assert code == 1 and "debug" in err.getvalue()
    assert not mark.exists()
    assert "debug: on" not in out.getvalue()


def test_debug_is_refused_outside_git(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    out, err = io.StringIO(), io.StringIO()
    assert install.run(plain, out, err, debug=True) == 1
    assert not (plain / ".live-agent-review" / "debug").exists()


def test_install_prints_the_reviewers_hint_after_debug(repo: Path) -> None:
    code, out, _err = run_install(repo)
    assert code == 0
    lines = out.splitlines()
    command = f"{sys.executable.replace(chr(92), '/')} -m live_agent_review.cli"
    hint = f"reviewers: run {command} reviewers to see or set them up"
    assert hint in lines
    assert "-I" not in hint.split()
    assert (
        lines.index(hint)
        == next(i for i, line in enumerate(lines) if line.startswith("debug:")) + 1
    )


def test_the_hint_quotes_an_interpreter_path_with_a_space() -> None:
    assert install.reviewers_hint("C:/Program Files/Py 3/python.exe") == (
        'reviewers: run & "C:/Program Files/Py 3/python.exe" -m live_agent_review.cli '
        "reviewers to see or set them up"
    )
    assert install.reviewers_hint("C:/py/python.exe") == (
        "reviewers: run C:/py/python.exe -m live_agent_review.cli reviewers to see or "
        "set them up"
    )


@pytest.mark.parametrize("module", ["agent_relay", "live_" + "reviewer"])
def test_merge_takes_over_a_hook_installed_under_an_earlier_name(module: str) -> None:
    from live_agent_review.install import EVENTS, _merge

    old = {"type": "command", "command": f"py -m {module}.cli hook", "timeout": 1}
    settings = {"hooks": {name: [{"hooks": [dict(old)]}] for name in EVENTS}}
    _merge(settings, lambda _event: "py -m live_agent_review.cli hook")
    for name in EVENTS:
        handlers = [h for g in settings["hooks"][name] for h in g["hooks"]]
        assert [h["command"] for h in handlers] == ["py -m live_agent_review.cli hook"]


def run_uninstall(root: Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = install.uninstall(root, out, err)
    return code, out.getvalue(), err.getvalue()


def test_uninstall_gives_back_the_settings_of_the_user(repo: Path) -> None:
    original: dict[str, Any] = {
        "permissions": {"allow": ["Bash(ls)"]},
        "env": {"A": "я"},
        "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}],
            "PreToolUse": [{"matcher": "Bash", "hooks": []}],
            "SessionStart": [],
        },
    }
    settings_path(repo).parent.mkdir()
    settings_path(repo).write_text(json.dumps(original), encoding="utf-8")
    assert run_install(repo)[0] == 0
    assert run_uninstall(repo)[0] == 0
    assert load(repo) == original
    assert list(load(repo)["hooks"]) == ["Stop", "PreToolUse", "SessionStart"]


def test_uninstall_keeps_a_handler_the_user_put_beside_ours(repo: Path) -> None:
    run_install(repo)
    data = load(repo)
    mine = {"type": "command", "command": "echo mine"}
    data["hooks"]["Stop"][0]["hooks"].append(mine)
    settings_path(repo).write_text(json.dumps(data), encoding="utf-8")
    assert run_uninstall(repo)[0] == 0
    assert load(repo) == {"hooks": {"Stop": [{"hooks": [mine]}]}}


def test_uninstall_removes_the_files_only_we_filled(repo: Path) -> None:
    install.run(repo, io.StringIO(), io.StringIO(), debug=True)
    install.run(repo, io.StringIO(), io.StringIO(), codex=True)
    journal = repo / ".live-agent-review" / "sessions" / "s"
    journal.mkdir(parents=True)
    code, out, _ = run_uninstall(repo)
    assert code == 0 and "restart" in out
    assert not (repo / ".claude").exists() and not (repo / ".codex").exists()
    assert journal.is_dir()  # what was recorded is the user's to delete


def test_uninstall_without_hooks_changes_nothing(repo: Path) -> None:
    code, out, _ = run_uninstall(repo)
    assert code == 0 and "no hooks" in out
    settings_path(repo).parent.mkdir()
    settings_path(repo).write_bytes(b'{"env":{}}')
    assert run_uninstall(repo)[0] == 0
    assert settings_path(repo).read_bytes() == b'{"env":{}}'


def test_uninstall_does_not_touch_broken_settings(repo: Path) -> None:
    settings_path(repo).parent.mkdir()
    settings_path(repo).write_bytes(b"{ live_agent_review.cli hook")
    code, _, err = run_uninstall(repo)
    assert code == 1 and "not valid JSON" in err
    assert settings_path(repo).read_bytes() == b"{ live_agent_review.cli hook"


def test_cli_uninstall_runs_in_cwd(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_install(repo)
    monkeypatch.chdir(repo)
    assert cli.main(["uninstall"]) == 0
    assert not settings_path(repo).exists()
