from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from live_agent_review import cli, delivery, hook, install, plugin, review, triggers
from live_agent_review.models import Event, EventType
from live_agent_review.store import Store
from live_agent_review.turn_end import ATTENDED_ENV, WAIT_SECONDS

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = (".claude-plugin", "hooks", "scripts", "skills", "src")
HOOK = '. "${CLAUDE_PLUGIN_ROOT}/scripts/live-agent-review-hook.sh"'
START = '. "${CLAUDE_PLUGIN_ROOT}/scripts/session-start.sh"'

FAKE_REVIEWER = """\
import json, sys
sys.stdin.read()
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "structured_output": {"findings": []}}))
"""


def load(path: str) -> Any:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        capture_output=True,
        check=True,
    )
    return done.stdout.decode()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith(("CLAUDE", "LIVE_AGENT_REVIEW")):
            monkeypatch.delenv(name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A project in a path with spaces and letters outside of ASCII."""
    root = tmp_path / "my prøject тест"
    root.mkdir()
    git(root, "init", "-q")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "first")
    return root


def settings(directory: Path, command: str, name: str = "settings.local.json") -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = {"type": "command", "command": command}
    path.write_text(
        json.dumps({"hooks": {"Stop": [{"hooks": [handler]}]}}), encoding="utf-8"
    )
    return path


# -- the files of the plugin -------------------------------------------------


def test_the_versions_agree() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    assert load(".claude-plugin/plugin.json")["version"] == version
    assert plugin.version() == version
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    (own,) = (p for p in lock["package"] if p["name"] == "live-agent-review")
    assert own["version"] == version
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"\n## {version}\n" in changelog


def test_the_marketplace_offers_the_plugin_of_this_repository() -> None:
    market = load(".claude-plugin/marketplace.json")
    (entry,) = market["plugins"]
    assert entry["name"] == load(".claude-plugin/plugin.json")["name"]
    assert entry["source"] == "./"
    assert "version" not in entry  # plugin.json is the one place


def test_the_plugin_hooks_the_events_the_installer_hooks() -> None:
    hooks = load("hooks/hooks.json")["hooks"]
    assert set(hooks) == {*install.EVENTS, "SessionStart"}
    for name, groups in hooks.items():
        (group,) = groups
        (handler,) = group["hooks"]
        # For a shell the line in the middle; the rest is for PowerShell, below.
        lines = handler["command"].split("\n")
        if name == "Stop":  # the only hook that may wait for a review
            assert lines.pop(1) == f"lar_wait={WAIT_SECONDS}"
        assert lines[1] == (START if name == "SessionStart" else HOOK)
        assert "shell" not in handler and "args" not in handler
        assert handler["timeout"] == install.timeout_of(name)
        assert any(m in handler["command"] for m in delivery.HOOK_MARKERS) == (
            name != "SessionStart"
        )


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell runs it on Windows")
@pytest.mark.parametrize("name", [*install.EVENTS, "SessionStart"])
def test_without_git_bash_the_hooks_do_nothing_and_say_so(name: str) -> None:
    """Without Git Bash Claude Code gives the same command to PowerShell."""
    ((group,),) = ([g] for g in load("hooks/hooks.json")["hooks"][name])
    line = group["hooks"][0]["command"]
    line = line.replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix())
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", line],
        input=b"{}",
        capture_output=True,
        timeout=60,
    )
    assert (done.returncode, done.stderr) == (0, b"")
    if name == "SessionStart":
        assert "need Git Bash" in json.loads(done.stdout)["systemMessage"]
    else:
        assert done.stdout == b""


def test_no_skill_starts_by_itself() -> None:
    skills = sorted((ROOT / "skills").glob("*/SKILL.md"))
    assert [p.parent.name for p in skills] == ["configure", "review", "status", "usage"]
    for path in skills:
        header = path.read_text(encoding="utf-8").split("---")[1]
        assert "\ndisable-model-invocation: true\n" in header
        assert f"\nname: {path.parent.name}\n" in header


def test_the_shell_scripts_keep_unix_line_ends() -> None:
    for path in (ROOT / "scripts").glob("*.sh"):
        assert b"\r" not in path.read_bytes(), path.name
    assert "*.sh -text" in (ROOT / ".gitattributes").read_text(encoding="utf-8")


# -- where the plugin works --------------------------------------------------


def test_project_root_is_the_top_of_the_working_copy(
    repo: Path, tmp_path: Path
) -> None:
    nested = repo / "pkg" / "sub"
    nested.mkdir(parents=True)
    assert plugin.project_root(nested) == repo
    copy = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", str(copy))
    assert plugin.project_root(copy) == copy
    assert plugin.project_root(tmp_path) is None


@pytest.mark.parametrize("windows", [True, False])
def test_living_hooks_count_where_claude_reads_them(
    repo: Path,
    tmp_path: Path,
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    windows: bool,
) -> None:
    monkeypatch.setattr(plugin, "WINDOWS", windows)
    ours = f'"{Path(sys.executable).as_posix()}" -I -m live_agent_review.cli hook'
    nested = repo / "pkg"
    nested.mkdir()
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", str(linked))
    assert plugin.cli_hooks(repo, nested) is None
    local, shared = "settings.local.json", "settings.json"
    for directory, name, start, root, counts in (
        (repo, local, repo, repo, True),
        (repo, shared, repo, repo, True),
        (nested, local, nested, repo, True),
        # Started below the file or in a linked copy: it depends on the system.
        (repo, local, nested, repo, not windows),
        (repo, local, linked, linked, not windows),
        (repo, shared, nested, repo, False),
        (repo, shared, linked, linked, False),
    ):
        path = settings(directory / ".claude", ours, name)
        assert plugin.cli_hooks(root, start) == (path if counts else None)
        path.unlink()
    path = settings(isolated_home / ".claude", ours, "settings.json")
    assert plugin.cli_hooks(repo, repo) == path


def test_the_user_settings_follow_the_config_directory(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    command = "python -m live_agent_review.cli hook"
    path = settings(tmp_path / "config", command, "settings.json")
    assert plugin.cli_hooks(repo, repo) == path


@pytest.mark.parametrize(
    ("command", "counts"),
    [
        ("python -m live_agent_review.cli hook", True),
        ("python -m agent_relay.cli hook 2>/dev/null || true", True),
        ("'{repo}/gone/python' -I -m live_agent_review.cli hook", False),
        ("other-tool hook", False),
        ("other-tool 'unclosed live_agent_review.cli hook", True),
    ],
)
def test_only_living_hooks_of_ours_count(
    repo: Path, command: str, counts: bool
) -> None:
    settings(repo / ".claude", command.replace("{repo}", repo.as_posix()))
    assert (plugin.cli_hooks(repo, repo) is not None) == counts


def test_what_install_writes_makes_the_plugin_stand_down(repo: Path) -> None:
    out, err = io.StringIO(), io.StringIO()
    assert install.run(repo, out, err) == 0, err.getvalue()
    assert plugin.active_root(repo) is None
    assert install.uninstall(repo, out, err) == 0
    assert plugin.active_root(repo) == repo


def test_broken_settings_do_not_count(repo: Path) -> None:
    path = repo / ".claude" / "settings.json"
    path.parent.mkdir()
    for text in (
        "{ live_agent_review.cli hook",
        '["live_agent_review.cli hook"]',
        '{"hooks": {"Stop": "live_agent_review.cli hook"}}',
    ):
        path.write_text(text, encoding="utf-8")
        assert plugin.cli_hooks(repo, repo) is None


# -- the hook in plugin mode -------------------------------------------------


def call(payload: dict[str, Any]) -> str:
    out = io.StringIO()
    body = io.StringIO(json.dumps({"session_id": "s1", **payload}))
    assert hook.run(body, out, as_plugin=True) == 0
    return out.getvalue()


def test_the_plugin_records_at_the_top_and_keeps_it_out_of_git(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nested = repo / "pkg"
    nested.mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(nested))
    call({"hook_event_name": "UserPromptSubmit", "prompt": "go", "cwd": str(nested)})
    assert [e.type for e in Store(repo).events("s1")] == [EventType.PROMPT_SUBMITTED]
    assert not (nested / ".live-agent-review").exists()
    assert git(repo, "status", "--porcelain") == ""


def test_the_plugin_does_nothing_outside_of_git_or_beside_the_installer(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompt = {"hook_event_name": "UserPromptSubmit", "prompt": "go"}
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(plain))
    call(prompt)
    assert list(plain.iterdir()) == []
    settings(repo / ".claude", "python -m live_agent_review.cli hook")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    call(prompt)
    assert not (repo / ".live-agent-review").exists()


# -- what the user is told ---------------------------------------------------


def test_the_start_of_a_session_names_what_is_wrong_and_nothing_else(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def said(where: Path) -> str:
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(where))
        out = io.StringIO()
        assert plugin.session_start(out) == 0
        return str(json.loads(out.getvalue())["systemMessage"]) if out.tell() else ""

    monkeypatch.setenv("LIVE_AGENT_REVIEW_CLAUDE", sys.executable)
    assert "on in this project" in said(repo)
    (repo / ".live-agent-review").mkdir()  # as the first event leaves it
    assert said(repo) == ""
    monkeypatch.delenv("LIVE_AGENT_REVIEW_CLAUDE")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert "`claude` is not on PATH" in said(repo)
    assert said(tmp_path) == ""  # not a git repository: not our place to speak
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEWER_HARNESS", "other")
    assert "must be claude or codex" in said(repo)
    settings(repo / ".claude", "python -m live_agent_review.cli hook")
    assert "live-agent-review uninstall" in said(repo)


def test_status_of_the_plugin(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CLAUDE", sys.executable)
    nested = repo / "pkg"
    nested.mkdir()
    assert cli.main(["status", "--plugin", "--project", str(nested)]) == 0
    text = capsys.readouterr().out
    assert f"plugin: {plugin.version()}\n" in text
    assert "hooks: from the plugin\n" in text and "warning" not in text
    assert f"relay root: {repo}\n" in text
    settings(repo / ".claude", "python -m live_agent_review.cli hook")
    assert cli.main(["status", "--plugin", "--project", str(repo)]) == 0
    assert "the plugin stands down" in capsys.readouterr().out


def test_status_from_below_finds_the_sessions_the_plugin_recorded(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = Store(repo)
    store.append_event(
        Event("e1", "s1", EventType.PROMPT_SUBMITTED, time.time(), {"prompt": "go"})
    )
    nested = repo / "pkg"
    nested.mkdir()
    monkeypatch.chdir(nested)
    assert cli.main(["status"]) == 0
    assert "s1: events 1" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("row", "said"),
    [
        ({"outcome": "ok", "findings": 2, "reviewer": "sql"}, "sql: finished, find"),
        ({"outcome": "skipped", "reason": "empty"}, "review: skipped, nothing changed"),
        (
            {"outcome": "failed", "reason": "timeout"},
            "failed, the reviewer gave no answer in time",
        ),
        (None, "already running"),
    ],
)
def test_a_review_asked_for_says_how_it_ended(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    row: dict[str, Any] | None,
    said: str,
) -> None:
    store = Store(repo)

    def run(root: Path, session: str, review_id: str | None = None) -> int:
        assert root == repo
        if row is not None:
            store.append_review(session, {"source": "cli", **row})
        return 1 if row is None else 0

    monkeypatch.setattr(review, "run", run)
    argv = ["review", "--session", "s1", "--project", str(repo)]
    cli.main(argv)
    assert "nothing recorded" in capsys.readouterr().out
    store.append_event(
        Event("e1", "s1", EventType.PROMPT_SUBMITTED, time.time(), {"prompt": "go"})
    )
    cli.main(argv)
    assert said in capsys.readouterr().out


# -- the copy Claude Code runs, as processes ---------------------------------


def shell() -> str:
    """The shell Claude Code gives hooks: Git Bash on Windows, else `sh`."""
    if sys.platform == "win32":
        core = subprocess.run(
            ["git", "--exec-path"], capture_output=True, text=True, check=True
        ).stdout.strip()
        return str(Path(core).parents[2] / "bin" / "bash.exe")
    return "/bin/sh"


class Installed:
    """The plugin's files alone, copied as a marketplace install copies them."""

    def __init__(self, base: Path, project: Path) -> None:
        self.root = base / "plug ins" / "0.2.0"
        self.data = base / "plugin dåta"
        ignore = shutil.ignore_patterns("__pycache__")
        for name in BUNDLE:
            shutil.copytree(ROOT / name, self.root / name, ignore=ignore)
        self.project = project
        self.env = {
            **os.environ,
            "CLAUDE_PLUGIN_ROOT": self.root.as_posix(),
            "CLAUDE_PLUGIN_DATA": self.data.as_posix(),
            "CLAUDE_PROJECT_DIR": str(project),
            "LIVE_AGENT_REVIEW_PYTHON": sys.executable,
        }

    def run(self, command: str, **payload: Any) -> subprocess.CompletedProcess[bytes]:
        body = {"session_id": "s1", "cwd": str(self.project), **payload}
        return subprocess.run(
            [shell(), "-c", command],
            input=json.dumps(body).encode(),
            cwd=self.project,
            env=self.env,
            capture_output=True,
            check=False,
            timeout=60,
        )


@pytest.fixture
def installed(tmp_path: Path, repo: Path) -> Installed:
    return Installed(tmp_path, repo)


def test_the_installed_copy_records_and_reviews_by_itself(
    installed: Installed, tmp_path: Path, repo: Path
) -> None:
    script = tmp_path / "reviewer.py"
    script.write_text(FAKE_REVIEWER, encoding="utf-8")
    if sys.platform == "win32":
        reviewer = tmp_path / "claude.cmd"
        reviewer.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        reviewer = tmp_path / "claude"
        reviewer.write_text(f"#!{sys.executable}\n{FAKE_REVIEWER}", encoding="utf-8")
        reviewer.chmod(0o755)
    installed.env["LIVE_AGENT_REVIEW_CLAUDE"] = str(reviewer)
    # Files of the project must not be taken for modules of the hook.
    (repo / "uuid.py").write_text("raise RuntimeError\n", encoding="utf-8")

    done = installed.run(START, hook_event_name="SessionStart")
    assert (done.returncode, done.stderr) == (0, b"")
    assert b"Live Agent Review: on in this project" in done.stdout
    saved = (installed.data / "python").read_text(encoding="utf-8").strip()
    assert Path(saved).is_file()

    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    edit = {"file_path": str(repo / "a.py"), "old_string": "1", "new_string": "2"}
    for payload in (
        {"hook_event_name": "UserPromptSubmit", "prompt": "go"},
        {"hook_event_name": "PostToolUse", "tool_name": "Edit", "tool_input": edit},
        {"hook_event_name": "Stop"},
    ):
        done = installed.run(HOOK, **payload)
        assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    store = Store(repo)
    assert len(store.events("s1")) == 3
    deadline = time.time() + 60
    while not store.reviews("s1") and time.time() < deadline:
        time.sleep(0.2)
    (row,) = store.reviews("s1")
    assert (row["outcome"], row["trigger_rule"]) == ("ok", "R1")
    assert ".live-agent-review" not in git(repo, "status", "--porcelain")


def test_only_the_stop_hook_of_the_plugin_may_wait(
    installed: Installed, repo: Path
) -> None:
    installed.env[ATTENDED_ENV] = "0"
    payload = {"hook_event_name": "Stop", "prompt_id": "t1"}
    installed.run(HOOK, **payload)
    assert Store(repo).turn_ends("s1") == []  # nobody told it the limit
    command = load("hooks/hooks.json")["hooks"]["Stop"][0]["hooks"][0]["command"]
    done = installed.run(command, **payload)
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    (row,) = Store(repo).turn_ends("s1")
    assert (row["ended"], row["turn"]) == ("idle", "t1")


def test_without_python_the_user_is_told_once_and_the_hooks_stay_silent(
    installed: Installed, repo: Path
) -> None:
    installed.env["LIVE_AGENT_REVIEW_PYTHON"] = "/no/such/python"
    done = installed.run(START, hook_event_name="SessionStart")
    assert done.returncode == 0 and done.stderr == b""
    assert "Python 3.12 or newer" in json.loads(done.stdout)["systemMessage"]
    done = installed.run(HOOK, hook_event_name="UserPromptSubmit", prompt="go")
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert not (repo / ".live-agent-review").exists()


def test_an_interpreter_that_is_gone_is_looked_for_again(
    installed: Installed, repo: Path
) -> None:
    installed.data.mkdir()
    (installed.data / "python").write_text("/gone/python\n", encoding="utf-8")
    installed.run(HOOK, hook_event_name="UserPromptSubmit", prompt="go")
    assert len(Store(repo).events("s1")) == 1
    assert "gone" not in (installed.data / "python").read_text(encoding="utf-8")


def test_the_hooks_do_nothing_in_a_reviewer_session(
    installed: Installed, repo: Path
) -> None:
    installed.env["LIVE_AGENT_REVIEW_REVIEWER"] = "1"
    for command in (START, HOOK):
        done = installed.run(command, hook_event_name="Stop")
        assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert not installed.data.exists()
    assert not (repo / ".live-agent-review").exists()


def test_the_search_finds_an_interpreter_of_this_machine(installed: Installed) -> None:
    del installed.env["LIVE_AGENT_REVIEW_PYTHON"]
    done = installed.run(START, hook_event_name="SessionStart")
    assert done.returncode == 0
    saved = (installed.data / "python").read_text(encoding="utf-8").strip()
    assert Path(saved).is_file()


def test_the_command_line_of_the_skills(installed: Installed, repo: Path) -> None:
    script = '"${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh"'
    done = installed.run(f'sh {script} status --plugin --project "{repo.as_posix()}"')
    assert done.returncode == 0, done.stderr
    assert "no sessions recorded" in done.stdout.decode("utf-8")
    assert repo.name in done.stdout.decode("utf-8")


def test_the_bundled_source_wins_over_an_installed_package(
    installed: Installed, tmp_path: Path
) -> None:
    other = tmp_path / "other"
    (other / "live_agent_review").mkdir(parents=True)
    (other / "live_agent_review" / "__init__.py").write_text("raise RuntimeError\n")
    main = installed.root / "src" / "live_agent_review" / "__main__.py"
    done = subprocess.run(
        [sys.executable, str(main), "status", "--plugin"],
        env={**os.environ, "PYTHONPATH": str(other)},
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert f"plugin: {plugin.version()}".encode() in done.stdout


def test_the_review_process_starts_from_the_file(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[str]] = []

    def popen(argv: list[str], **_: Any) -> SimpleNamespace:
        seen.append(argv)
        return SimpleNamespace(pid=4321)

    monkeypatch.setattr(subprocess, "Popen", popen)
    assert triggers.spawn_review(repo, "s1", "r1") == 4321
    ((python, isolated, main, *rest),) = seen
    assert (python, isolated) == (sys.executable, "-I")
    assert Path(main).is_file() and Path(main).name == "__main__.py"
    assert rest == ["review", "--session", "s1", "--review-id", "r1"]
