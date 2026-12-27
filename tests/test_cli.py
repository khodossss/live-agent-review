from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from live_agent_review import plugin
from live_agent_review.cli import build_parser, main
from live_agent_review.store import Store


@pytest.mark.parametrize("command", ["hook", "install", "status", "uninstall", "usage"])
def test_parser_knows_command(command: str) -> None:
    assert build_parser().parse_args([command]).command == command


def test_review_requires_session() -> None:
    args = build_parser().parse_args(["review", "--session", "s-1"])
    assert args.session == "s-1"
    with pytest.raises(SystemExit):
        build_parser().parse_args(["review"])


def test_parser_knows_reviewers() -> None:
    assert build_parser().parse_args(["reviewers"]).command == "reviewers"
    assert build_parser().parse_args(["reviewers", "--init"]).init is True
    assert build_parser().parse_args(["reviewers"]).init is False


def agent(base: Path, filename: str, text: str) -> Path:
    folder = base / ".claude" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_home: Path) -> Path:
    root = tmp_path / "work"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MODEL", raising=False)
    return root


def test_reviewers_prints_the_built_in_one_and_the_help(
    work: Path, isolated_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["reviewers"]) == 0
    out = capsys.readouterr().out
    assert "default" in out and "built-in" in out
    assert "built-in default" in out  # the source of the model
    assert str(work / ".claude" / "agents") in out
    assert str(isolated_home / ".claude" / "agents") in out
    for word in (
        "live-agent-review.md",
        "live-agent-review-<name>",
        "name",
        "model",
        "skills",
        "live-agent-review.toml",
        "enabled",
        "rules",
        "paths",
        "min_severity",
        "[reviewers.",
        "--init",
        "read-only",
    ):
        assert word in out, word


def test_reviewers_prints_each_value_with_its_source(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = agent(
        work,
        "live-agent-review-sql.md",
        "---\nname: live-agent-review-sql\nmodel: opus\nskills: [a, b]\n"
        "tools: Write\ncolor: red\n---\nCheck the migrations.\n",
    )
    (work / "live-agent-review.toml").write_text(
        '[reviewers.live-agent-review-sql]\nrules = ["R2"]\npaths = ["**/*.sql"]\n'
        'min_severity = "high"\n',
        encoding="utf-8",
    )
    assert main(["reviewers"]) == 0
    out = capsys.readouterr().out
    assert "live-agent-review-sql" in out and str(path) in out
    assert "opus" in out and "agent file" in out
    assert "a, b" in out
    assert "21 characters" in out
    assert "R2" in out and "**/*.sql" in out and "high" in out
    assert "live-agent-review.toml" in out
    assert "tools" in out and "color" in out and "not applied" in out


def test_the_model_env_is_shown_as_the_source(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODEL", "haiku")
    assert main(["reviewers"]) == 0
    out = capsys.readouterr().out
    assert "haiku" in out and "env LIVE_AGENT_REVIEW_MODEL" in out


def test_a_misnamed_file_is_a_warning_on_stdout_and_code_zero(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = agent(work, "live-agent-review-odd.md", "---\nname: odd\n---\nx")
    assert main(["reviewers"]) == 0
    captured = capsys.readouterr()
    assert (
        f"{path}: looks like a reviewer file, but its name is 'odd' "
        "(must be live-agent-review or live-agent-review-<name>); not used"
    ) in captured.out + captured.err
    assert "default" in captured.out


@pytest.mark.parametrize("which", ["agent", "toml", "duplicate"])
def test_a_config_error_prints_the_help_the_error_on_stderr_and_code_one(
    work: Path, capsys: pytest.CaptureFixture[str], which: str
) -> None:
    if which == "agent":
        agent(
            work,
            "live-agent-review-x.md",
            "---\nname: live-agent-review-x\nskills: 'a b'\n---\n",
        )
    elif which == "toml":
        (work / "live-agent-review.toml").write_text("[reviewers.a\n", encoding="utf-8")
    else:
        agent(work, "live-agent-review-a.md", "---\nname: live-agent-review-d\n---\n")
        agent(work, "live-agent-review-b.md", "---\nname: live-agent-review-d\n---\n")
    assert main(["reviewers"]) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("live-agent-review reviewers: ")
    assert "--init" in captured.out and "live-agent-review.toml" in captured.out


def test_init_creates_the_sample_once(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = work / ".claude" / "agents" / "live-agent-review.md"
    assert main(["reviewers", "--init"]) == 0
    out = capsys.readouterr().out
    assert str(target) in out
    # the explanation is printed, not written into the file
    assert "replaces the built-in reviewer" in out
    assert "live-agent-review-<name>.md" in out and "adds" in out
    assert "skills" in out and "not applied" in out
    text = target.read_text(encoding="utf-8")
    assert text.startswith("---\nname: live-agent-review\n")
    assert "description:" in text and "Live Agent Review" in text
    assert "tools: Read, Grep, Glob" in text and "model:" not in text
    body = text.split("---\n", 2)[2]
    assert "skill" not in body.lower() and "Live Agent Review" not in body
    target.write_text("mine\n", encoding="utf-8")
    assert main(["reviewers", "--init"]) == 0
    out = capsys.readouterr().out
    assert "already" in out and str(target) in out
    assert target.read_text(encoding="utf-8") == "mine\n"


def test_the_sample_is_a_valid_reviewer(work: Path, isolated_home: Path) -> None:
    from live_agent_review import reviewers

    assert main(["reviewers", "--init"]) == 0
    (only,) = reviewers.load(work, isolated_home)
    assert only.name == "live-agent-review" and only.model is None
    assert only.instructions and "tools" in only.ignored


def installed_root(base: Path) -> Path:
    from live_agent_review.install import MARKER

    settings = base / ".claude" / "settings.local.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        json.dumps({"hooks": {"Stop": [{"hooks": [{"command": f"x {MARKER}"}]}]}}),
        encoding="utf-8",
    )
    return base


def test_the_root_is_the_nearest_install_above_the_current_directory(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed_root(work)
    sub = work / "sub" / "deeper"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    assert main(["reviewers"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == f"relay root: {work}"
    assert str(sub) in out.splitlines()[1] and "not the current directory" in out
    assert str(work / ".claude" / "agents") in out


def test_without_an_install_the_root_is_the_current_directory(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["reviewers"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == f"relay root: {work}"


def test_a_settings_file_without_our_hook_is_not_an_install(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = work / ".claude" / "settings.local.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"hooks": {}}', encoding="utf-8")
    sub = work / "sub"
    sub.mkdir()
    monkeypatch.chdir(sub)
    assert main(["reviewers"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == f"relay root: {sub}"


def test_init_from_a_subdirectory_writes_into_the_root(
    work: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed_root(work)
    sub = work / "sub"
    sub.mkdir()
    monkeypatch.chdir(sub)
    assert main(["reviewers", "--init"]) == 0
    assert (work / ".claude" / "agents" / "live-agent-review.md").is_file()
    assert not (sub / ".claude").exists()
    assert str(work / ".claude" / "agents" / "live-agent-review.md") in (
        capsys.readouterr().out
    )


def test_the_help_explains_rules_cost_skills_and_what_to_do(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from live_agent_review import triggers

    assert main(["reviewers"]) == 0
    out = capsys.readouterr().out
    assert "R1" in out and "R2" in out and "R3" in out and "R4" in out
    assert str(triggers.MIN_CHANGED_FILES) in out
    assert str(triggers.MIN_EDIT_EVENTS) in out
    assert str(triggers.FAILURE_STREAK) in out
    assert (
        "LIVE_AGENT_REVIEW_MAX_REVIEWS" in out
        and str(triggers.DEFAULT_MAX_REVIEWS) in out
    )
    assert "separate model call" in out
    assert "allowed-tools" in out and "permission_denials" in out
    assert "they are loaded" not in out
    root = work
    assert (
        f"To set a reviewer up: create or edit {root}/.claude/agents/"
        "live-agent-review-<name>.md (header name/model/skills, text = what to "
        f"check), optionally add a block to {root}/live-agent-review.toml, then run "
        "this command again and check it exits 0."
    ).replace("/", os.sep) in out.replace("/", os.sep)


@pytest.mark.parametrize("model", ["a b", "x&type,nul>PWNED.txt", "--help"])
def test_a_bad_model_env_is_an_error_with_code_one(
    work: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    model: str,
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODEL", model)
    assert main(["reviewers"]) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("live-agent-review reviewers: ")
    assert "LIVE_AGENT_REVIEW_MODEL" in captured.err and "--init" in captured.out


def test_the_help_gives_a_complete_sql_recipe_and_the_default_rule(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["reviewers"]) == 0
    out = capsys.readouterr().out
    assert "a reviewer that checks only SQL files for SQL injection" in out
    assert "live-agent-review-sql.md" in out
    assert (
        "name: live-agent-review-sql" in out
        and "model: sonnet (built-in default)" in out
    )
    assert "[reviewers.live-agent-review-sql]" in out
    assert 'paths = ["**/*.sql"]' in out
    # the key of a block is the name from the list above
    assert "name of the reviewer" in out
    assert "[reviewers.default] always means the main reviewer" in out
    assert "[reviewers.live-agent-review] is the same" in out and "not both" in out
    assert "[reviewers.default] enabled = false" in out
    assert "may ask the user to confirm" in out


def test_reviewers_says_to_whom_the_default_block_was_applied(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    agent(work, "live-agent-review.md", "---\nname: live-agent-review\n---\nx")
    (work / "live-agent-review.toml").write_text(
        '[reviewers.default]\npaths = ["**/*.sql"]\n', encoding="utf-8"
    )
    assert main(["reviewers"]) == 0
    out = capsys.readouterr().out
    assert "schedule from [reviewers.default], applied to live-agent-review" in out
    assert "paths = **/*.sql" in out


def test_both_blocks_are_a_config_error_for_the_command(
    work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    agent(work, "live-agent-review.md", "---\nname: live-agent-review\n---\nx")
    (work / "live-agent-review.toml").write_text(
        "[reviewers.default]\n[reviewers.live-agent-review]\n", encoding="utf-8"
    )
    assert main(["reviewers"]) == 1
    err = capsys.readouterr().err
    assert "[reviewers.default]" in err and "[reviewers.live-agent-review]" in err


def test_status_counts_a_recorded_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["status"]) == 0
    assert "no sessions recorded" in capsys.readouterr().out
    session = tmp_path / ".live-agent-review" / "sessions" / "s-1"
    session.mkdir(parents=True)
    (session / "events.jsonl").write_text("", encoding="utf-8")
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "s-1: events 0, reviews finished 0, failed 0, findings 0, shown 0" in out


def test_status_tells_good_reviews_from_failed_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CLAUDE", sys.executable)
    store = Store(tmp_path)
    done = {"model_called": True, "cost_usd": 0.25, "usage": {"input": 7}}
    for row in (
        {"review_id": "r1", "outcome": "ok", **done},
        {"review_id": "r2", "outcome": "ok", **done},
        {"review_id": "r2", "outcome": "failed", "reason": "timeout", **done},
        {"review_id": "r3", "outcome": "failed", "reason": "config", "detail": "why"},
        {"review_id": "r4", "outcome": "skipped", "reason": "cap"},
    ):
        store.append_review("s-1", row)
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "reviews finished 2, failed 1," in out
    assert "last failure: why" in out and "skipped at the limit" in out
    assert "recorded cost: calls 3," in out and "$0.75" in out
    assert "reviewer: Claude Code" in out and "warning" not in out
    # What it cannot see it does not claim.
    assert "The Claude Code plugin is not visible to this command" in out
    monkeypatch.delenv("LIVE_AGENT_REVIEW_CLAUDE")
    monkeypatch.setattr("shutil.which", lambda _: None)
    assert main(["status"]) == 0
    assert "no reviews will run: `claude` is not on PATH" in capsys.readouterr().out


def test_the_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--version"])
    assert caught.value.code == 0
    assert capsys.readouterr().out == f"live-agent-review {plugin.version()}\n"
