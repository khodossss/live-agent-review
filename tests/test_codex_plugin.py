"""The Codex plugin: its files agree with the package and with the Claude Code
plugin, and its hooks work only where they should. How Codex itself runs them is a
matter of a live session."""

from __future__ import annotations

import codecs
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from live_agent_review import cli, codex, codex_provider, install, plugin, triggers
from live_agent_review.store import Store

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugins" / "codex"
KNOWN = {"transcript": "not-written-yet.jsonl", "turn": "turn"}
INSTALLED = f"python -I -m {install.MARKER} --codex"


@pytest.fixture(autouse=True)
def session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A Codex session: no variables of ours, `codex` not on PATH but running."""
    for name in list(os.environ):
        if name.startswith(("CLAUDE", "LIVE_AGENT_REVIEW")):
            monkeypatch.delenv(name)
    # Set first, so that what the hook itself puts there is undone after the test.
    for name in (codex.HARNESS_ENV, codex.BINARY_ENV):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.setattr(triggers, "maybe_start_review", lambda *_: None)
    monkeypatch.setattr(codex, "parent_codex", lambda: sys.executable)
    monkeypatch.setattr(codex, "parent_command_line", lambda: "codex")
    monkeypatch.setattr("shutil.which", lambda _: None)


@pytest.fixture
def unchosen(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


@pytest.fixture
def repo(unchosen: Path) -> Path:
    """A project the user turned the plugin on for."""
    codex.choose(unchosen, True)
    return unchosen


def call(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    cwd: Path,
    event: str = "UserPromptSubmit",
    mark: bytes = b"",
) -> Any:
    """Run the command `hooks.json` holds for this event, without `uvx`."""
    payload = {
        "hook_event_name": event,
        "session_id": "sid",
        "turn_id": "turn",
        "cwd": str(cwd),
        "prompt": "do it",
        "transcript_path": "not-written-yet.jsonl",
    }
    data = io.BytesIO(mark + json.dumps(payload).encode())
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(data))
    ours = re.search(r"live_agent_review ([a-z-]+(?: --[a-z]+)*)", command(event))
    assert ours and cli.main(ours[1].split()) == 0
    done = capsys.readouterr()
    assert not done.err
    return json.loads(done.out) if done.out else None


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def command(event: str) -> str:
    hooks = load(PLUGIN / "hooks" / "hooks.json")["hooks"]
    ((handler,),) = (group["hooks"] for group in hooks[event])
    return str(handler["command"])


def hooks_file(home: Path, line: str) -> Path:
    home.mkdir(exist_ok=True)
    path = home / "hooks.json"
    handler = {"type": "command", "command": line}
    path.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [handler]}]}}))
    return path


def test_files_agree() -> None:
    manifest = load(PLUGIN / "plugin.json")
    market = load(REPO / ".agents" / "plugins" / "marketplace.json")
    (entry,) = market["plugins"]
    assert entry["name"] == manifest["name"]
    assert (REPO / entry["source"]["path"]).resolve() == PLUGIN
    named = manifest["extensions"]["com.openai"]["hooks"]
    hooks = load(PLUGIN / named)["hooks"]
    assert set(hooks) == {"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"}
    # The version the user trusted is the version that runs.
    run = f"--from live-agent-review=={plugin.version()} python -I -m"
    for name, ((group,),) in ((n, (g,)) for n, g in hooks.items()):
        (handler,) = group["hooks"]
        for line in (handler["command"], handler["commandWindows"]):
            # Only the start of a session may wait for the network.
            assert line.count("uvx --offline") == 1
            assert line.count("uvx") - line.count("uvx --version") == (
                2 if name == "SessionStart" else 1
            )
            assert line.count(f"{run} live_agent_review ") == (
                2 if name == "SessionStart" else 1
            )
            # A plugin's own hooks must not look like those of `install`.
            assert install.MARKER not in line
            assert ("--wait 120;" in line) == (name == "Stop")
        if name != "SessionStart":
            assert handler["timeout"] == install.timeout_of(name)


def test_both_plugins_are_one_product() -> None:
    ours = load(PLUGIN / "plugin.json")
    claude = load(REPO / ".claude-plugin" / "plugin.json")
    same = "name version author homepage repository license keywords".split()
    assert {k: ours[k] for k in same} == {k: claude[k] for k in same}
    assert ours["description"] == claude["description"].replace("Claude", "Codex")
    markets = (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json")
    assert len({load(REPO / path)["name"] for path in markets}) == 1


def test_records_at_the_top_and_keeps_the_store_out_of_commits(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = repo / "src"
    folder.mkdir()
    # Codex started from a Claude Code session of another project.
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo.parent))
    said = call(monkeypatch, capsys, folder, "SessionStart")["systemMessage"]
    assert "on in this project" in said and "Codex run" in said
    assert call(monkeypatch, capsys, folder) is None
    # Once per project: the next session starts in silence.
    assert call(monkeypatch, capsys, folder, "SessionStart") is None
    assert len(Store(repo).events("sid")) == 1
    seen = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, capture_output=True, check=True
    )
    assert seen.stdout == b""
    assert os.environ[codex.HARNESS_ENV] == "codex"
    assert os.environ[codex.BINARY_ENV] == sys.executable


def test_outside_git_nothing_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    for event in ("SessionStart", "UserPromptSubmit"):
        assert call(monkeypatch, capsys, folder, event) is None
    assert not list(folder.iterdir())


@pytest.mark.parametrize("place", ["project", "user"])
def test_stands_down_for_installed_hooks(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    place: str,
) -> None:
    home = repo / ".codex" if place == "project" else tmp_path / "codex-home"
    path = hooks_file(home, INSTALLED)
    message = call(monkeypatch, capsys, repo, "SessionStart")
    assert str(path) in message["systemMessage"]
    assert "the plugin stands down" in message["systemMessage"]
    assert call(monkeypatch, capsys, repo) is None
    assert not (repo / ".live-agent-review").exists()


def test_what_install_writes_makes_the_plugin_stand_down(repo: Path) -> None:
    assert install.run(repo, io.StringIO(), io.StringIO(), codex=True) == 0
    path = repo / ".codex" / "hooks.json"
    assert plugin.cli_hooks(repo, repo, codex=True) == path
    # The environment of that install is gone: its hooks do nothing any more.
    text = path.read_text(encoding="utf-8")
    name = Path(sys.executable).name
    path.write_text(text.replace(name, f"gone-{name}"), encoding="utf-8")
    assert plugin.cli_hooks(repo, repo, codex=True) is None


def test_a_powershell_command_names_its_interpreter(tmp_path: Path) -> None:
    program = tmp_path / "it's here" / "python.exe"
    line = "& '" + str(program).replace("'", "''") + f"' -I -m {install.MARKER}"
    assert not plugin._alive(line)
    program.parent.mkdir()
    program.touch()
    assert plugin._alive(line)


def test_sees_hooks_of_the_main_checkout(repo: Path) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    commit = ["git", *who, "commit", "-q", "--allow-empty", "-m", "start"]
    subprocess.run(commit, cwd=repo, check=True)
    linked = repo.parent / "linked"
    add = ["git", "worktree", "add", "-q", str(linked)]
    subprocess.run(add, cwd=repo, check=True)
    assert plugin.cli_hooks(linked, linked, codex=True) is None
    (repo / ".codex").mkdir()
    (repo / ".codex" / "config.toml").write_text(
        '[hooks.state."x"]\ntrusted_hash = "y"\n'
        f"[[hooks.Stop]]\n[[hooks.Stop.hooks]]\ncommand = '{INSTALLED}'\n"
    )
    found = plugin.cli_hooks(linked, linked, codex=True)
    assert found is not None and found.samefile(repo / ".codex" / "config.toml")


def test_reviewer_choices(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(codex, "parent_codex", lambda: None)
    message = call(monkeypatch, capsys, repo, "SessionStart")
    assert codex.BINARY_ENV in message["systemMessage"]
    monkeypatch.setenv(codex.HARNESS_ENV, "claude")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CLAUDE", sys.executable)
    message = call(monkeypatch, capsys, repo, "SessionStart")
    assert "read-only Claude Code run" in message["systemMessage"]
    assert os.environ[codex.HARNESS_ENV] == "claude"


def test_silent_in_a_review_and_on_bad_input(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for words in (["session-start", "--codex"], ["hook", "--codex", "--plugin"]):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"not json")))
        assert cli.main(words) == 0
        assert capsys.readouterr() == ("", "")
    hooks_file(repo / ".codex", INSTALLED)  # would be worth a message
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEWER", "1")
    assert call(monkeypatch, capsys, repo, "SessionStart") is None
    assert call(monkeypatch, capsys, repo) is None
    assert not (repo / ".live-agent-review").exists()


def test_a_byte_order_mark_before_the_input_changes_nothing(
    unchosen: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plain = call(monkeypatch, capsys, unchosen, "SessionStart")
    marked = call(monkeypatch, capsys, unchosen, "SessionStart", codecs.BOM_UTF8)
    assert plain and marked == plain


def test_ancestors_are_real_programs() -> None:
    name = "_ancestors_windows" if sys.platform == "win32" else "_ancestors_posix"
    found = list(getattr(codex, name)())
    assert found and found[0][0] == os.getppid() and Path(found[0][1]).is_file()


# -- which projects --------------------------------------------------------------


def test_nothing_happens_in_a_project_the_user_did_not_choose(
    unchosen: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    said = call(monkeypatch, capsys, unchosen, "SessionStart")["systemMessage"]
    assert "off until you choose" in said and " enable`" in said
    for event in ("UserPromptSubmit", "PostToolUse", "Stop"):
        assert call(monkeypatch, capsys, unchosen, event) is None
    assert [p.name for p in unchosen.iterdir()] == [".git"]
    # A project cannot choose itself, whatever it brings along.
    (unchosen / ".live-agent-review" / "sessions").mkdir(parents=True)
    (unchosen / "live-agent-review.json").write_text('{"all_projects": true}')
    assert plugin.active_root(unchosen, codex=True) is None


def test_enable_and_disable(
    unchosen: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    other = tmp_path / "other"
    folder = unchosen / "src"
    folder.mkdir()
    (other / ".git").mkdir(parents=True)

    def on(where: Path) -> bool:
        return plugin.active_root(where, codex=True) is not None

    def run(*words: str) -> str:
        assert cli.main(words) == 0
        return capsys.readouterr().out

    said = run("enable", "--project", str(folder))
    assert "Codex, provider openai" in said and "extra model call" in said
    assert on(folder) and not on(other)
    assert "codex plugin: on here" in run("status", "--project", str(unchosen))
    # The question is answered: other projects hear nothing more about it.
    assert call(monkeypatch, capsys, other, "SessionStart") is None
    run("disable", "--project", str(unchosen))
    assert not on(unchosen)
    run("enable", "--all-projects")
    assert on(unchosen) and on(other)
    run("disable", "--project", str(other))
    assert on(unchosen) and not on(other)
    run("disable", "--all-projects")
    assert not on(unchosen) and not on(other)


def test_no_choice_is_lost_when_several_are_made_at_once(tmp_path: Path) -> None:
    """In processes of their own, as the terminals of a user are."""
    names = [str(tmp_path / f"p{i}") for i in range(8)]
    for name in names[:4]:
        codex.choose(Path(name), True)
    code = (
        "import sys; from pathlib import Path; from live_agent_review import codex\n"
        "sys.stdin.readline()\n"
        "codex.choose(Path(sys.argv[1]), sys.argv[2] == 'on')"
    )
    running = [
        subprocess.Popen(
            [sys.executable, "-c", code, name, "off" if i < 4 else "on"],
            stdin=subprocess.PIPE,
        )
        for i, name in enumerate(names)
    ]
    for process in running:
        assert process.stdin
        process.stdin.write(b"\n")
        process.stdin.close()
    assert [process.wait(60) for process in running] == [0] * 8
    scope = codex.read_scope()
    assert scope and sorted(scope["on"]) == sorted(
        map(codex._key, map(Path, names[4:]))
    )


def test_a_choice_that_cannot_be_written_is_an_error(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(codex, "LOCK_SECONDS", 0.2)
    with codex._scope_lock(codex._scope_file()):
        assert cli.main(["disable", "--project", str(repo)]) == 1
    assert capsys.readouterr().err
    assert cli.main(["disable", "--project", str(repo)]) == 0
    assert not codex.enabled_in(repo)


def test_enable_needs_a_git_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["enable", "--project", str(tmp_path)]) == 1
    assert "not in a git repository" in capsys.readouterr().err
    assert not (tmp_path / "codex-home").exists()


def test_a_linked_worktree_follows_its_project(repo: Path) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    commit = ["git", *who, "commit", "-q", "--allow-empty", "-m", "start"]
    subprocess.run(commit, cwd=repo, check=True)
    linked = repo.parent / "linked"
    add = ["git", "worktree", "add", "-q", str(linked)]
    subprocess.run(add, cwd=repo, check=True)
    assert plugin.active_root(linked, codex=True) == linked
    plugin.choose_codex(linked, False)
    assert plugin.active_root(repo, codex=True) is None


def test_a_damaged_choice_means_off_and_is_kept(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = codex._scope_file()
    path.write_text('{"all_projects": true}')
    assert plugin.active_root(repo, codex=True) is None
    message = call(monkeypatch, capsys, repo, "SessionStart")["systemMessage"]
    assert "damaged" in message
    assert cli.main(["enable", "--project", str(repo)]) == 1
    assert path.read_text() == '{"all_projects": true}'


# -- the provider ----------------------------------------------------------------


def test_an_uncertain_provider_is_said_at_the_start(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    line = "codex -c openai_base_url=http://x.test"
    monkeypatch.setattr(codex, "parent_command_line", lambda: line)
    message = call(monkeypatch, capsys, repo, "SessionStart")["systemMessage"]
    assert "no reviews will run" in message
    assert codex_provider.PROVIDER_ENV in message
    # Again at the first prompt, which may be the first the plugin sees; then not.
    assert call(monkeypatch, capsys, repo) == {"systemMessage": message}
    assert call(monkeypatch, capsys, repo) is None
    kept = codex_provider.recall(Store(repo).session_dir("sid"))
    assert kept == {**KNOWN, "overrides": ["openai_base_url"]}


def test_turned_on_in_the_middle_of_a_turn(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = Store(repo).session_dir("sid")
    line = "codex -c model_provider=beta"
    monkeypatch.setattr(codex, "parent_command_line", lambda: line)
    # Left by an earlier turn, before the plugin was turned off.
    codex_provider.remember(folder, {"turn": "old"})
    call(monkeypatch, capsys, repo, "PostToolUse")
    kept = codex_provider.recall(folder)
    assert kept == {**KNOWN, "providers": ["beta"]}
    monkeypatch.setattr(codex, "parent_command_line", lambda: pytest.fail("again"))
    call(monkeypatch, capsys, repo, "Stop")


@pytest.mark.parametrize(
    ("chain", "found"),
    [
        (["powershell.exe", "uvx.exe", "codex.exe"], 2),
        (["sh", "codex-x86_64-unknown-linux-musl"], 1),
        (["cmd.exe", "codex-x86_64-pc-windows-msvc.exe", "codex.exe"], 1),
        (["python3.12", "-zsh", "codex-0.180.0"], 2),
        # A renamed Codex inside of another one: not that one's command line.
        (["sh", "my-codex", "bash", "codex"], None),
        (["sh", "codex-command-runner.exe", "codex.exe"], None),
        (["sh", "node"], None),
    ],
)
def test_which_program_is_the_codex_of_the_hook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    chain: list[str],
    found: int | None,
) -> None:
    paths = [tmp_path / name for name in chain]
    for path in paths:
        path.touch()
    rows = [(i, str(path)) for i, path in enumerate(paths)]
    for name in ("_ancestors_windows", "_ancestors_posix"):
        monkeypatch.setattr(codex, name, lambda: iter(rows))
    assert codex._parent() == (None if found is None else rows[found])


# -- a package that cannot be started ----------------------------------------------

FAKE_UVX = """\
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
plan = os.environ["FAKE_PLAN"].split(",")
answer = plan[0 if "--offline" in sys.argv else 1]
if answer != "ok":
    sys.stderr.write("error: Failed to fetch: 407 Proxy Authentication Required")
    sys.exit(int(answer))
data = json.load(sys.stdin)
if data["say"]:
    print(json.dumps(data["say"]))
"""


def run_hook(
    tmp_path: Path, event: str, plan: str | None, say: Any = None
) -> tuple[int, Any, list[str]]:
    """The hook's command as Codex runs it, with a `uvx` that follows `plan`: the
    answer without the network, then the one with it. None: there is no `uvx`."""
    folder = tmp_path / "bin"
    folder.mkdir(exist_ok=True)
    log = tmp_path / "uvx.log"
    log.unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("UV_")}
    if plan is not None:
        script = folder / "fake.py"
        script.write_text(FAKE_UVX)
        if sys.platform == "win32":
            (folder / "uvx.cmd").write_text(f'@"{sys.executable}" "{script}" %*\n')
        else:
            program = folder / "uvx"
            program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
            program.chmod(0o755)
        env.update(FAKE_PLAN=plan, FAKE_LOG=str(log))
    hooks = load(PLUGIN / "hooks" / "hooks.json")["hooks"]
    handler = hooks[event][0]["hooks"][0]
    if sys.platform == "win32":
        root = os.environ["SystemRoot"]
        shell = rf"{root}\System32\WindowsPowerShell\v1.0\powershell.exe"
        # What Codex appends, see command_runner.rs of its hooks.
        end = "\nif ($?) { exit 0 }\nif ($LASTEXITCODE) { exit $LASTEXITCODE }\nexit 1"
        argv = [shell, "-NoProfile", "-Command", handler["commandWindows"] + end]
        env["PATH"] = os.pathsep.join([str(folder), rf"{root}\System32"])
    else:
        argv = ["/bin/sh", "-c", handler["command"]]
        env["PATH"] = os.pathsep.join([str(folder), "/usr/bin", "/bin"])
    data = json.dumps({"say": say}).encode()
    done = subprocess.run(argv, input=data, capture_output=True, env=env, timeout=60)
    calls = log.read_text().splitlines() if log.exists() else []
    out = done.stdout.decode()
    return done.returncode, json.loads(out) if out.strip() else None, calls


@pytest.mark.parametrize("event", ["UserPromptSubmit", "PostToolUse", "Stop"])
@pytest.mark.parametrize("plan", ["2,2", None])
def test_a_package_that_does_not_start_never_reaches_the_agent(
    tmp_path: Path, event: str, plan: str | None
) -> None:
    code, said, calls = run_hook(tmp_path, event, plan)
    # Codex reads 2 as "block" and the text of stderr as an instruction.
    assert code == 0
    assert len(calls) == (1 if plan else 0)
    assert all("--offline" in line for line in calls)
    if event == "UserPromptSubmit":
        assert (
            set(said) == {"systemMessage"} and "not reviewed" in said["systemMessage"]
        )
    else:
        assert said is None


@pytest.mark.parametrize(("plan", "calls"), [("2,2", 2), (None, 0)])
def test_the_start_of_a_session_says_that_there_is_no_reviewer(
    tmp_path: Path, plan: str | None, calls: int
) -> None:
    code, said, seen = run_hook(tmp_path, "SessionStart", plan)
    assert code == 0 and len(seen) == calls
    assert set(said) == {"systemMessage"} and "no reviews" in said["systemMessage"]


def test_the_package_is_fetched_only_when_it_is_not_there(tmp_path: Path) -> None:
    note = {"systemMessage": "hello"}
    code, said, calls = run_hook(tmp_path, "SessionStart", "ok,2", note)
    assert (code, said, len(calls)) == (0, note, 1)
    code, said, calls = run_hook(tmp_path, "SessionStart", "2,ok", note)
    assert (code, said, len(calls)) == (0, note, 2)


def test_what_the_reviewer_says_still_arrives(tmp_path: Path) -> None:
    block = {"decision": "block", "reason": "a finding"}
    assert run_hook(tmp_path, "Stop", "ok,2", block)[:2] == (0, block)


@pytest.mark.skipif(sys.platform != "win32", reason="a matter of PowerShell")
def test_a_missing_uvx_is_not_looked_for_in_every_module() -> None:
    """That search takes seconds for each hook, in every project."""
    for groups in load(PLUGIN / "hooks" / "hooks.json")["hooks"].values():
        line = groups[0]["hooks"][0]["commandWindows"]
        assert line.startswith("$PSModuleAutoLoadingPreference = 'None'; ")
