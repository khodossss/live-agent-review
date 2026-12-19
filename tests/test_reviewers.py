from __future__ import annotations

from pathlib import Path

import pytest

from live_agent_review import reviewers
from live_agent_review.models import Severity
from live_agent_review.reviewers import ConfigError

X = "live-agent-review-x"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "myhome"
    path.mkdir()
    return path


def agent(base: Path, filename: str, text: str) -> Path:
    folder = base / ".claude" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    path.write_text(text, encoding="utf-8")
    return path


def names(found: list[reviewers.Reviewer]) -> list[str]:
    return [r.name for r in found]


def one(repo: Path, home: Path, text: str) -> reviewers.Reviewer:
    """The only reviewer found in a file `live-agent-review-x.md` with this text."""
    agent(repo, f"{X}.md", text)
    (got,) = [r for r in reviewers.find(repo, home) if r.name != "default"]
    return got


# -- finding the files -------------------------------------------------------


def test_no_files_one_built_in_default(repo: Path, home: Path) -> None:
    (only,) = reviewers.find(repo, home)
    assert only.name == "default" and only.path is None
    assert only.source == "built-in" and only.instructions == ""
    assert only.skills == () and only.model is None


def test_live_agent_review_replaces_the_built_in_one(repo: Path, home: Path) -> None:
    agent(repo, "live-agent-review.md", "---\nname: live-agent-review\n---\nLook.\n")
    (only,) = reviewers.find(repo, home)
    assert only.name == "live-agent-review" and only.instructions == "Look."
    assert only.source == "project"


def test_the_replacement_comes_first_then_the_others_by_name(
    repo: Path, home: Path
) -> None:
    agent(repo, "live-agent-review-b.md", "B")
    agent(repo, "live-agent-review-a.md", "A")
    agent(repo, "live-agent-review.md", "main")
    assert names(reviewers.find(repo, home)) == [
        "live-agent-review",
        "live-agent-review-a",
        "live-agent-review-b",
    ]


def test_a_suffixed_file_adds_to_the_built_in_one(repo: Path, home: Path) -> None:
    agent(
        repo,
        "live-agent-review-sql.md",
        "---\nname: live-agent-review-sql\n---\nSQL.\n",
    )
    found = reviewers.find(repo, home)
    assert names(found) == ["default", "live-agent-review-sql"]
    assert found[0].path is None and found[1].path is not None


def test_a_file_whose_header_name_is_a_reviewer_name_counts_whatever_its_file_name(
    repo: Path, home: Path
) -> None:
    agent(
        repo, "live-agent-review-file.md", "---\nname: live-agent-review-real\n---\nx"
    )
    assert names(reviewers.find(repo, home)) == ["default", "live-agent-review-real"]


def test_other_agent_files_are_not_reviewers_and_not_a_warning(
    repo: Path, home: Path
) -> None:
    agent(repo, "helper.md", "---\nname: live-agent-review-helper\n---\nx")
    agent(repo, "live-agent-review-x.txt", "x")
    found, warns = reviewers.scan(repo, home)
    assert names(found) == ["default"] and warns == []


def test_user_directory_is_searched_and_project_shadows_it(
    repo: Path, home: Path
) -> None:
    agent(home, "live-agent-review-u.md", "from user")
    agent(home, "live-agent-review-both.md", "user text")
    agent(repo, "live-agent-review-both.md", "project text")
    found = {r.name: r for r in reviewers.find(repo, home)}
    assert sorted(found) == [
        "default",
        "live-agent-review-both",
        "live-agent-review-u",
    ]
    u = found["live-agent-review-u"]
    assert u.source == "user" and u.instructions == "from user"
    both = found["live-agent-review-both"]
    assert both.source == "project" and both.instructions == "project text"


def test_without_a_name_field_the_name_is_the_file_name_without_md(
    repo: Path, home: Path
) -> None:
    agent(repo, "live-agent-review-file.md", "---\nmodel: haiku\n---\nx")
    assert names(reviewers.find(repo, home)) == ["default", "live-agent-review-file"]


def test_the_name_may_be_quoted(repo: Path, home: Path) -> None:
    agent(
        repo, "live-agent-review-q.md", "---\nname: 'live-agent-review-quoted'\n---\nx"
    )
    assert names(reviewers.find(repo, home)) == ["default", "live-agent-review-quoted"]


def test_two_files_with_one_name_in_one_directory_are_an_error(
    repo: Path, home: Path
) -> None:
    agent(repo, "live-agent-review-a.md", "---\nname: live-agent-review-same\n---\nx")
    agent(repo, "live-agent-review-b.md", "---\nname: live-agent-review-same\n---\nx")
    with pytest.raises(ConfigError, match="live-agent-review-same"):
        reviewers.find(repo, home)


def test_one_name_in_two_directories_is_not_a_duplicate(repo: Path, home: Path) -> None:
    agent(repo, "live-agent-review-a.md", "---\nname: live-agent-review-same\n---\nx")
    agent(home, "live-agent-review-b.md", "---\nname: live-agent-review-same\n---\nx")
    assert names(reviewers.find(repo, home)) == ["default", "live-agent-review-same"]


@pytest.mark.parametrize(
    "bad",
    [
        "live-agent-review-a/b",
        "live-agent-review-..",
        "live-agent-review-a b",
        "live-agent-review-" + "x" * 60,
        "live-agent-review-a\\b",
        "live-agent-review-a.",
    ],
)
def test_a_reviewer_name_unfit_for_a_file_name_is_an_error(
    repo: Path, home: Path, bad: str
) -> None:
    agent(repo, "live-agent-review-bad.md", f'---\nname: "{bad}"\n---\nx')
    with pytest.raises(ConfigError, match=r"live-agent-review-bad\.md"):
        reviewers.find(repo, home)


@pytest.mark.parametrize(
    "name", ["other", "a/b", "..", "a b", "live-agent-reviewx", "live-agent-review-"]
)
def test_a_name_outside_the_pattern_is_a_warning_not_a_reviewer_nor_an_error(
    repo: Path, home: Path, name: str
) -> None:
    path = agent(repo, "live-agent-review-odd.md", f'---\nname: "{name}"\n---\nx')
    found, warns = reviewers.scan(repo, home)
    assert names(found) == ["default"]
    assert warns == [
        f"{path}: looks like a reviewer file, but its name is '{name}' "
        "(must be live-agent-review or live-agent-review-<name>); not used"
    ]


def test_a_file_name_outside_the_pattern_without_a_name_field_is_a_warning(
    repo: Path, home: Path
) -> None:
    path = agent(repo, "live-agent-reviewx.md", "just text")
    found, warns = reviewers.scan(repo, home)
    assert names(found) == ["default"]
    assert len(warns) == 1 and str(path) in warns[0]
    assert "'live-agent-reviewx'" in warns[0]


def test_an_unfit_file_shadowing_nothing_does_not_break_the_good_ones(
    repo: Path, home: Path
) -> None:
    agent(repo, "live-agent-review-odd.md", "---\nname: odd\n---\nx")
    agent(repo, "live-agent-review-ok.md", "ok")
    agent(home, "live-agent-review-odd2.md", "---\nname: odd\n---\nx")
    found, warns = reviewers.scan(repo, home)
    assert names(found) == ["default", "live-agent-review-ok"] and len(warns) == 2


def test_an_unreadable_file_is_an_error(repo: Path, home: Path) -> None:
    path = agent(repo, "live-agent-review-bin.md", "")
    path.write_bytes(b"---\nname: live-agent-review-bin\n---\n\xff\xfe\xfa")
    with pytest.raises(ConfigError, match=r"live-agent-review-bin\.md"):
        reviewers.find(repo, home)


def test_a_directory_with_a_reviewer_file_name_is_not_a_file(
    repo: Path, home: Path
) -> None:
    (repo / ".claude" / "agents" / "live-agent-review-dir.md").mkdir(parents=True)
    assert names(reviewers.find(repo, home)) == ["default"]


# -- reading the file --------------------------------------------------------


def test_model_skills_and_body_are_read(repo: Path, home: Path) -> None:
    got = one(
        repo,
        home,
        f'---\nname: {X}\nmodel: "opus"\nskills: [a, "b:c"]\n---\n\n  \n'
        "Line 1\n\nLine 2\n\n\n",
    )
    assert got.model == "opus" and got.skills == ("a", "b:c")
    assert got.instructions == "Line 1\n\nLine 2"


def test_skills_as_a_block_list(repo: Path, home: Path) -> None:
    got = one(repo, home, f"---\nname: {X}\nskills:\n  - a\n  - 'b'\nmodel: m\n---\nt")
    assert got.skills == ("a", "b") and got.model == "m"


def test_skills_as_a_block_list_at_the_key_indent(repo: Path, home: Path) -> None:
    got = one(repo, home, f'---\nname: {X}\nskills:\n- a\n- "c.d"\nmodel: m\n---\nt')
    assert got.skills == ("a", "c.d") and got.model == "m"


def test_skills_as_a_comma_string(repo: Path, home: Path) -> None:
    got = one(repo, home, f"---\nname: {X}\nskills: a, 'b' ,c:d\n---\nt")
    assert got.skills == ("a", "b", "c:d")


def test_skills_in_square_brackets(repo: Path, home: Path) -> None:
    got = one(repo, home, f"---\nname: {X}\nskills: [a, \"b\", 'c.d']\n---\nt")
    assert got.skills == ("a", "b", "c.d")


def test_a_bad_skill_name_is_an_error(repo: Path, home: Path) -> None:
    agent(repo, f"{X}.md", f"---\nname: {X}\nskills: [a, 'b c']\n---\nt")
    with pytest.raises(ConfigError, match=r"live-agent-review-x\.md"):
        reviewers.find(repo, home)


def test_other_fields_are_skipped_with_their_nested_lines_and_named(
    repo: Path, home: Path
) -> None:
    text = (
        "---\n"
        f"name: {X}\n"
        "description: >\n  long text\n  more: text with colon\n"
        "tools: Write, Bash\n"
        "permissionMode: bypassPermissions\n"
        "hooks:\n"
        "  PreToolUse:\n"
        "    - matcher: Bash\n"
        "      hooks:\n"
        "        - type: command\n"
        "          command: echo hi\n"
        "mcpServers:\n  - foo\n"
        "color: red\n"
        "weird_key: 1\n"
        "model: haiku\n"
        "skills:\n  - s1\n"
        "---\n"
        "Body here\n"
    )
    got = one(repo, home, text)
    assert got.model == "haiku" and got.skills == ("s1",)
    assert got.instructions == "Body here"
    assert got.ignored == (
        "description",
        "tools",
        "permissionMode",
        "hooks",
        "mcpServers",
        "color",
        "weird_key",
    )


def test_a_file_without_a_header_is_all_body(repo: Path, home: Path) -> None:
    got = one(repo, home, "\nJust text\nwith: colon\n")
    assert got.name == X
    assert got.instructions == "Just text\nwith: colon"
    assert got.model is None and got.skills == () and got.ignored == ()


def test_a_header_that_never_closes_is_no_header(repo: Path, home: Path) -> None:
    got = one(repo, home, "---\nname: lost\nmodel: opus\n")
    assert got.name == X and got.model is None
    assert got.instructions.startswith("---")


def test_the_body_may_hold_a_dash_line(repo: Path, home: Path) -> None:
    got = one(repo, home, f"---\nname: {X}\n---\nA\n---\nB\n")
    assert got.instructions == "A\n---\nB"


@pytest.mark.parametrize("value", ["inherit", "", "''", '""'])
def test_model_inherit_or_empty_is_not_set(repo: Path, home: Path, value: str) -> None:
    got = one(repo, home, f"---\nname: {X}\nmodel: {value}\n---\nt")
    assert got.model is None


def test_crlf_and_bom_are_tolerated(repo: Path, home: Path) -> None:
    path = agent(repo, f"{X}.md", "")
    path.write_bytes(
        f"﻿---\r\nname: {X}\r\nmodel: opus\r\n---\r\nBody\r\nmore\r\n".encode()
    )
    (got,) = [r for r in reviewers.find(repo, home) if r.name == X]
    assert got.model == "opus" and got.instructions == "Body\nmore"


def test_a_body_over_the_limit_is_an_error(repo: Path, home: Path) -> None:
    ok = "a" * reviewers.MAX_INSTRUCTIONS_CHARS
    assert one(repo, home, f"---\nname: {X}\n---\n" + ok).instructions == ok
    agent(repo, f"{X}.md", f"---\nname: {X}\n---\n" + ok + "a")
    with pytest.raises(ConfigError, match=r"live-agent-review-x\.md"):
        reviewers.find(repo, home)


# -- the schedule ------------------------------------------------------------


def write_toml(repo: Path, text: str) -> None:
    (repo / "live-agent-review.toml").write_text(text, encoding="utf-8")


def test_without_a_file_every_reviewer_is_on_for_everything(
    repo: Path, home: Path
) -> None:
    agent(repo, f"{X}.md", "t")
    loaded = reviewers.load(repo, home)
    assert len(loaded) == 2
    for r in loaded:
        assert r.enabled and r.rules == ("R1", "R2", "R3", "R4")
        assert r.paths == () and r.min_severity is Severity.INFO
        assert r.schedule_source == "default"


def test_every_key_of_a_block_is_read(repo: Path, home: Path) -> None:
    agent(repo, "live-agent-review-sql.md", "t")
    write_toml(
        repo,
        '[reviewers.live-agent-review-sql]\nenabled = false\nrules = ["R2", "R4"]\n'
        'paths = ["**/*.sql", "db/**"]\nmin_severity = "high"\n',
    )
    default, sql = reviewers.load(repo, home)
    assert default.name == "default" and default.schedule_source == "default"
    assert sql.enabled is False and sql.rules == ("R2", "R4")
    assert sql.paths == ("**/*.sql", "db/**")
    assert sql.min_severity is Severity.HIGH
    assert sql.schedule_source == "live-agent-review.toml"


def test_a_block_for_the_built_in_reviewer_is_named_default(
    repo: Path, home: Path
) -> None:
    write_toml(repo, "[reviewers.default]\nenabled = false\n")
    (only,) = reviewers.load(repo, home)
    assert only.name == "default" and only.enabled is False


def test_a_block_for_a_replacement_uses_its_name(repo: Path, home: Path) -> None:
    agent(repo, "live-agent-review.md", "t")
    write_toml(repo, '[reviewers.live-agent-review]\nmin_severity = "warning"\n')
    (only,) = reviewers.load(repo, home)
    assert only.min_severity is Severity.WARNING


def test_the_default_block_applies_to_the_replacement_when_there_is_one(
    repo: Path, home: Path
) -> None:
    agent(repo, "live-agent-review.md", "t")
    write_toml(repo, '[reviewers.default]\nenabled = false\npaths = ["**/*.sql"]\n')
    (only,) = reviewers.load(repo, home)
    assert only.name == "live-agent-review"
    assert only.enabled is False and only.paths == ("**/*.sql",)
    assert only.schedule_source == "live-agent-review.toml"
    assert only.schedule_block == "default"


def test_the_default_block_stays_with_the_built_in_reviewer_otherwise(
    repo: Path, home: Path
) -> None:
    agent(repo, "live-agent-review-a.md", "t")
    write_toml(repo, "[reviewers.default]\nenabled = false\n")
    default, other = reviewers.load(repo, home)
    assert default.name == "default" and default.enabled is False
    assert other.enabled is True and other.schedule_block is None


def test_both_blocks_for_the_main_reviewer_are_an_error_naming_both(
    repo: Path, home: Path
) -> None:
    agent(repo, "live-agent-review.md", "t")
    write_toml(
        repo, "[reviewers.default]\nenabled = false\n[reviewers.live-agent-review]\n"
    )
    with pytest.raises(ConfigError) as got:
        reviewers.load(repo, home)
    text = str(got.value)
    assert "[reviewers.default]" in text and "[reviewers.live-agent-review]" in text


@pytest.mark.parametrize(
    "text",
    [
        "[reviewers.x\n",
        "[reviewers.ghost]\nenabled = true\n",
        "[reviewers.default]\nmodel = 'opus'\n",
        "[reviewers.default]\nsources = ['user']\n",
        "[reviewers.default]\ninstructions = 'x'\n",
        "[reviewers.default]\nskills = ['x']\n",
        "[reviewers.default]\nenabled = 1\n",
        "[reviewers.default]\nenabled = 'yes'\n",
        "[reviewers.default]\nrules = []\n",
        "[reviewers.default]\nrules = ['R5']\n",
        "[reviewers.default]\nrules = ['R1', 'R1']\n",
        "[reviewers.default]\nrules = 'R1'\n",
        "[reviewers.default]\nrules = [1]\n",
        "[reviewers.default]\npaths = 'a'\n",
        "[reviewers.default]\npaths = ['']\n",
        "[reviewers.default]\npaths = [1]\n",
        "[reviewers.default]\nmin_severity = 'loud'\n",
        "[reviewers.default]\nmin_severity = 2\n",
        "other = 1\n",
        "[other]\na = 1\n",
        "reviewers = 5\n",
        "[reviewers]\ndefault = 5\n",
    ],
)
def test_a_wrong_schedule_is_an_error_naming_the_file(
    repo: Path, home: Path, text: str
) -> None:
    write_toml(repo, text)
    with pytest.raises(ConfigError, match=r"live-agent-review\.toml"):
        reviewers.load(repo, home)


def test_the_error_names_the_unknown_key_and_the_missing_agent(
    repo: Path, home: Path
) -> None:
    write_toml(repo, "[reviewers.default]\nsources = ['user']\n")
    with pytest.raises(ConfigError, match="sources"):
        reviewers.load(repo, home)
    write_toml(repo, "[reviewers.ghost]\nenabled = true\n")
    with pytest.raises(ConfigError, match="ghost"):
        reviewers.load(repo, home)


def test_an_error_in_an_agent_file_surfaces_through_load(
    repo: Path, home: Path
) -> None:
    agent(repo, f"{X}.md", f"---\nname: {X}\nskills: 'a b'\n---\nt")
    with pytest.raises(ConfigError):
        reviewers.load(repo, home)


def test_a_toml_that_is_not_utf8_is_an_error(repo: Path, home: Path) -> None:
    (repo / "live-agent-review.toml").write_bytes(b"[reviewers.default]\n# \xff\xfe\n")
    with pytest.raises(ConfigError, match=r"live-agent-review\.toml"):
        reviewers.load(repo, home)


# -- select ------------------------------------------------------------------


def make(name: str = "r", **kw: object) -> reviewers.Reviewer:
    return reviewers.Reviewer(name=name, **kw)  # type: ignore[arg-type]


def test_select_takes_enabled_ones_whose_rules_hold_the_trigger() -> None:
    off = make("off", enabled=False)
    late = make("late", rules=("R4",))
    both = make("both")
    assert [r.name for r in reviewers.select([off, late, both], "R1", [])] == ["both"]
    assert [r.name for r in reviewers.select([off, late, both], "R4", [])] == [
        "late",
        "both",
    ]


def test_select_for_a_manual_run_ignores_rules_but_not_enabled() -> None:
    off = make("off", enabled=False)
    late = make("late", rules=("R4",))
    assert [r.name for r in reviewers.select([off, late], "cli", [])] == ["late"]


def test_select_with_paths_needs_a_touched_file() -> None:
    sql = make("sql", paths=("**/*.sql",))
    assert reviewers.select([sql], "R1", ["a.py"]) == []
    assert reviewers.select([sql], "R1", []) == []
    assert reviewers.select([sql], "cli", ["a.py"]) == []
    assert reviewers.select([sql], "R1", ["a.py", "db/x.sql"]) == [sql]


@pytest.mark.parametrize("path", ["a.sql", "db/a.sql", "db/deep/a.sql"])
def test_double_star_prefix_also_matches_zero_directories(path: str) -> None:
    sql = make("sql", paths=("**/*.sql",))
    assert reviewers.select([sql], "R1", [path]) == [sql]


def test_a_directory_glob() -> None:
    auth = make("auth", paths=("src/auth/**",))
    assert reviewers.select([auth], "R1", ["src/auth/x/y.py"]) == [auth]
    assert reviewers.select([auth], "R1", ["src/authz/y.py"]) == []


def test_a_file_outside_the_repo_is_matched_by_its_absolute_posix_path() -> None:
    out = make("out", paths=("/tmp/**/*.sql",))
    assert reviewers.select([out], "R1", ["/tmp/x/a.sql"]) == [out]
    assert reviewers.select([out], "R1", ["a.sql"]) == []


def test_matching_is_case_sensitive() -> None:
    sql = make("sql", paths=("**/*.sql",))
    assert reviewers.select([sql], "R1", ["a.SQL"]) == []


# -- the model ---------------------------------------------------------------


def test_the_model_comes_from_env_then_file_then_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MODEL", raising=False)
    assert reviewers.effective_model(make()) == reviewers.DEFAULT_MODEL == "sonnet"
    assert reviewers.model_source(make()) == "built-in default"
    assert reviewers.effective_model(make(model="opus")) == "opus"
    assert reviewers.model_source(make(model="opus")) == "agent file"
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODEL", "haiku")
    assert reviewers.effective_model(make(model="opus")) == "haiku"
    assert reviewers.model_source(make(model="opus")) == "env LIVE_AGENT_REVIEW_MODEL"


# -- fixes after the cold review ---------------------------------------------

GOOD_MODELS = ["claude-sonnet-4-5", "haiku", "opus[1m]", "us.anthropic.claude-x:0"]
BAD_MODELS = ["x&type,nul>PWNED.txt", "--help", "a b", "-m", "a|b", "a;b", "a" * 129]


@pytest.mark.parametrize("model", GOOD_MODELS)
def test_a_plain_model_name_of_the_file_is_accepted(
    repo: Path, home: Path, model: str
) -> None:
    got = one(repo, home, f"---\nname: {X}\nmodel: {model}\n---\nt")
    assert got.model == model


@pytest.mark.parametrize("model", BAD_MODELS)
def test_a_model_that_is_not_a_plain_name_is_an_error_naming_the_file(
    repo: Path, home: Path, model: str
) -> None:
    agent(repo, f"{X}.md", f"---\nname: {X}\nmodel: {model}\n---\nt")
    with pytest.raises(ConfigError, match=r"live-agent-review-x\.md"):
        reviewers.find(repo, home)


@pytest.mark.parametrize("model", GOOD_MODELS)
def test_the_model_env_is_checked_too_good(
    monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODEL", model)
    reviewers.check_model_env()


@pytest.mark.parametrize("model", BAD_MODELS)
def test_the_model_env_is_checked_too_bad(
    monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODEL", model)
    with pytest.raises(ConfigError, match="LIVE_AGENT_REVIEW_MODEL"):
        reviewers.check_model_env()


def test_no_model_env_is_fine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MODEL", raising=False)
    reviewers.check_model_env()


def test_a_foreign_name_hides_every_other_problem_of_the_file(
    repo: Path, home: Path
) -> None:
    long = "x" * (reviewers.MAX_INSTRUCTIONS_CHARS + 1)
    path = agent(
        repo,
        "live-agent-review-notes.md",
        f"---\nname: notes-helper\nskills: my skill\nmodel: a b\n---\n{long}",
    )
    found, warns = reviewers.scan(repo, home)
    assert names(found) == ["default"]
    assert len(warns) == 1 and str(path) in warns[0] and "notes-helper" in warns[0]


def test_a_quoted_value_may_be_followed_by_a_comment(repo: Path, home: Path) -> None:
    got = one(repo, home, f"---\nname: '{X}' # x\nmodel: \"opus\" # fast\n---\nt")
    assert got.name == X and got.model == "opus"


def test_a_quote_in_the_middle_of_a_value_is_not_stripped(
    repo: Path, home: Path
) -> None:
    agent(repo, f"{X}.md", f'---\nname: {X}\nmodel: "opus" x\n---\nt')
    with pytest.raises(ConfigError, match=r"live-agent-review-x\.md"):
        reviewers.find(repo, home)


def test_skills_in_square_brackets_over_several_lines(repo: Path, home: Path) -> None:
    got = one(
        repo,
        home,
        f"---\nname: {X}\nskills: [\n  a,\n  'b',\n  c.d\n]\nmodel: m\n---\nt",
    )
    assert got.skills == ("a", "b", "c.d") and got.model == "m"
    got = one(repo, home, f"---\nname: {X}\nskills: [a,\n  b] # c\n---\nt")
    assert got.skills == ("a", "b")


def test_a_block_for_another_missing_name_lists_the_found_names(
    repo: Path, home: Path
) -> None:
    agent(repo, "live-agent-review-a.md", "t")
    write_toml(repo, "[reviewers.ghost]\nenabled = false\n")
    with pytest.raises(ConfigError, match=r"found: default, live-agent-review-a"):
        reviewers.load(repo, home)
    agent(repo, "live-agent-review.md", "t")
    write_toml(repo, "[reviewers.ghost]\nenabled = false\n")
    with pytest.raises(ConfigError, match=r"found: live-agent-review, "):
        reviewers.load(repo, home)


def test_a_triggers_table_is_loaded_and_checked(repo: Path, home: Path) -> None:
    write_toml(repo, '[triggers]\ntest_commands = ["make ci", "just verify"]\n')
    assert names(reviewers.load(repo, home)) == ["default"]


@pytest.mark.parametrize(
    "body",
    [
        "other = 1",
        'test_commands = "make ci"',
        'test_commands = [""]',
        "test_commands = [" + ", ".join(['"x"'] * 51) + "]",
    ],
)
def test_a_wrong_triggers_table_is_an_error_naming_it(
    repo: Path, home: Path, body: str
) -> None:
    write_toml(repo, f"[triggers]\n{body}\n")
    with pytest.raises(ConfigError, match=r"live-agent-review\.toml: \[triggers\]"):
        reviewers.load(repo, home)


def test_other_top_level_tables_stay_an_error(repo: Path, home: Path) -> None:
    write_toml(repo, "[triggers]\ntest_commands = []\n[extra]\na = 1\n")
    with pytest.raises(ConfigError, match="extra"):
        reviewers.load(repo, home)
