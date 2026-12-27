"""Reviewers: agent files of Claude Code plus a schedule.

Read by the review process (`review`) and by `live-agent-review reviewers` (`cli`)
only. The hook never imports this module: its start-up time must not depend on
a config file or on `tomllib`.

A reviewer is an agent file in `<repo_root>/.claude/agents/` (source `project`)
or `<home>/.claude/agents/` (source `user`; `home` is a parameter, `Path.home()`
by default). A file counts only when its `name` is `live-agent-review` (it replaces
the built-in reviewer, named `default`) or starts with `live-agent-review-` (it adds
one); with no `name` field the name is the file name without `.md`. Candidates
are the files `live-agent-review*.md`; one whose name fits neither is not a
reviewer and not an error: `scan` returns a warning for it, which only
`live-agent-review reviewers` shows. Two files of one directory with one name, a name
that does not match `NAME_PATTERN` or the store's file-name check (it ends up in
the name of a saved request and in the journal), an unreadable or non-UTF-8
file, a bad skill name and a body over `MAX_INSTRUCTIONS_CHARS` are a
`ConfigError` naming the file. One name in both directories: the project file
wins. Order: the built-in reviewer or its replacement first, then by name.

The file is parsed here, tolerantly and without a dependency. The header is
between the first line `---` and the next line `---`; no header (or one that
never closes) makes the whole text the body. Only `name`, `model` and `skills`
are read (`skills` as a block list, a comma string or `[a, "b"]`); every other
key, with its nested lines, is skipped and its name kept in `ignored`, for
printing. `model: inherit` or an empty one is no model. The relay never applies
`tools`, `permissionMode`, `hooks`, `mcpServers` and the like: a reviewer only
reads (see `review`).

The schedule is the optional `live-agent-review.toml` of the store root: the key
`mode` (how often reviews run, see `triggers`; checked here too) and two tables.
`triggers` holds `test_commands`, a list of at most 50 non-empty command strings
that R3 also takes for a test run (read by the hook through `triggers`, checked
here too: a wrong table is a `ConfigError` with `[triggers]` in its text). The
table `reviewers` has a block `[reviewers.<agent name>]` per reviewer (`default` for
the built-in one): `enabled` (bool), `rules` (a non-empty list of R1-R4, no
repeats), `paths` (a list of non-empty globs) and `min_severity` (a `Severity`
value). Any other key, a value of a wrong type (`bool` is not a number and a
number is not a `bool`), a block for a reviewer that was not found, a TOML syntax
error: `ConfigError`. No file: every reviewer on, all rules, no `paths`, `info`.

How `paths` is read: a glob is `fnmatch.fnmatchcase` (case-sensitive on every
OS) against the path of a file of the window, relative to its own working copy
with `/` separators (a file outside any repository: its absolute posix path); `*`
also passes `/`; a glob that starts with `**/` also matches with the rest alone,
so `**/*.sql` takes `a.sql` as well as `db/a.sql`. A reviewer with `paths` is
selected only when some file of the window matches.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import os
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from live_agent_review import triggers
from live_agent_review.models import Severity
from live_agent_review.store import _check_session_id

CONFIG_FILE = "live-agent-review.toml"
MODEL_ENV = "LIVE_AGENT_REVIEW_MODEL"
DEFAULT_MODEL = "sonnet"
BUILT_IN = "default"
REPLACEMENT = "live-agent-review"
PREFIX = "live-agent-review-"
MAX_INSTRUCTIONS_CHARS = 20_000
RULE_NAMES = ("R1", "R2", "R3", "R4")
NAME_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
HARNESS_ENV = "LIVE_AGENT_REVIEW_REVIEWER_HARNESS"
# `/` and `@`: the names of gateways (`vendor/model`).
MODEL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,127}")
# Short names only Claude Code knows, and full names of Claude models.
CLAUDE_ALIAS = re.compile(
    r"(?:sonnet|opus|haiku|fable|opusplan|best|default)(?:\[\w+\])?", re.IGNORECASE
)
CLAUDE_MODEL = re.compile(r"(?:.*[./])?claude-.+", re.IGNORECASE)
OPENAI_MODEL = re.compile(r"(?:openai/)?(?:gpt-|chatgpt-|codex-|o\d).*", re.IGNORECASE)
SKILL_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_KEYS = frozenset({"enabled", "rules", "paths", "min_severity"})
_KEY_LINE = re.compile(r"([A-Za-z_][A-Za-z0-9_-]*)[ \t]*:(.*)")
_SEVERITY_ORDER = {severity: n for n, severity in enumerate(Severity)}


class ConfigError(Exception):
    """A reviewer file or the schedule is wrong; the message names the file."""


@dataclass(frozen=True)
class Reviewer:
    name: str
    # The agent file; None for the built-in reviewer.
    path: Path | None = None
    source: str = "built-in"  # built-in | project | user
    model: str | None = None
    skills: tuple[str, ...] = ()
    instructions: str = ""
    # Keys of the file that the relay does not apply, for printing.
    ignored: tuple[str, ...] = ()
    enabled: bool = True
    rules: tuple[str, ...] = RULE_NAMES
    paths: tuple[str, ...] = ()
    min_severity: Severity = Severity.INFO
    schedule_source: str = "default"  # default | live-agent-review.toml
    # The block the schedule came from, when it is not named like the reviewer
    # (`default` for the main reviewer); None without a block.
    schedule_block: str | None = None


def severity_rank(severity: Severity) -> int:
    return _SEVERITY_ORDER[severity]


# -- the agent file ----------------------------------------------------------


def _unquote(value: str) -> str:
    value = value.strip()
    if value[:1] in ("'", '"'):
        end = value.find(value[0], 1)
        # A closing quote that is followed by nothing or by a comment.
        rest = value[end + 1 :].strip() if end > 0 else "x"
        if rest == "" or rest.startswith("#"):
            return value[1:end].strip()
        return value
    # An unquoted scalar ends at a comment.
    return re.split(r"\s+#", value, maxsplit=1)[0].strip()


def _split_list(value: str) -> list[str]:
    value = value.strip()
    if value.startswith("["):
        # `[a, b] # comment`: cut after the bracket that closes the list.
        value = value[1 : value.index("]")] if "]" in value else value[1:]
    return [item for item in (_unquote(part) for part in value.split(",")) if item]


def _trim_blank(lines: list[str]) -> str:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return "\n".join(lines[start:end])


def _fields(lines: list[str]) -> tuple[dict[str, tuple[str, list[str]]], list[str]]:
    """The keys of the header: key -> (the text after the colon, the nested lines
    that follow), and the keys in order. Nothing is checked here."""
    fields: dict[str, tuple[str, list[str]]] = {}
    order: list[str] = []
    current: str | None = None
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        found = None if line[0] in " \t-" else _KEY_LINE.fullmatch(line)
        if found:
            current = found.group(1)
            if current not in fields:
                order.append(current)
            fields[current] = (found.group(2), [])
        elif current is not None:
            fields[current][1].append(line.strip())
    return fields, order


def _skills(inline: str, nested: list[str]) -> list[str]:
    text = inline.strip()
    if not text:
        return [_unquote(n[1:]) for n in nested if n.startswith("-") and n[1:].strip()]
    if text.startswith("[") and "]" not in text:
        # A flow list over several lines: gather up to the closing bracket.
        for line in nested:
            text += " " + line
            if "]" in line:
                break
    return _split_list(text)


def _check_model(model: str, where: str) -> str:
    if MODEL_PATTERN.fullmatch(model) is None:
        raise ConfigError(
            f"{where}: model {model!r} is not a plain model name "
            f"(letters, digits and . _ : / @ [ ] -, up to 128, starting with a "
            "letter or a digit)"
        )
    return model


def check_env() -> None:
    """`LIVE_AGENT_REVIEW_MODEL`, if set, must be a plain model name: it goes into the
    arguments of `claude`, which on Windows may be a `.cmd` run through cmd.exe.
    `LIVE_AGENT_REVIEW_MODE`, if set, must name a mode."""
    mode = os.environ.get(triggers.MODE_ENV)
    if mode:
        try:
            triggers.check_mode(mode)
        except ValueError as exc:
            raise ConfigError(f"{triggers.MODE_ENV}: {exc}") from exc
    value = os.environ.get(MODEL_ENV)
    if value:
        _check_model(value, MODEL_ENV)


def _split_file(text: str) -> tuple[list[str] | None, list[str]]:
    lines = text.lstrip("\ufeff").splitlines()
    if lines and lines[0].strip() == "---":
        for end in range(1, len(lines)):
            if lines[end].strip() == "---":
                return lines[1:end], lines[end + 1 :]
    return None, lines


def _fits(name: str) -> bool:
    return name == REPLACEMENT or (name.startswith(PREFIX) and len(name) > len(PREFIX))


def _check_name(name: str, path: Path) -> None:
    try:
        if NAME_PATTERN.fullmatch(name) is None:
            raise ValueError(name)
        _check_session_id(name)
    except ValueError as exc:
        raise ConfigError(
            f"{path}: the name {name!r} is not usable (1-64 letters, digits, "
            "'_' or '-'; it goes into file names)"
        ) from exc


def _read_reviewer(path: Path, warnings: list[str], source: str) -> Reviewer | None:
    """The reviewer in `path`, or None (with a warning) when its name is foreign.
    The name is judged first: nothing else of a foreign file is checked."""
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: cannot be read as UTF-8 ({exc})") from exc
    header, body_lines = _split_file(text)
    fields, order = _fields(header) if header is not None else ({}, [])
    named = _unquote(fields["name"][0]) if "name" in fields else ""
    name = named or path.name[: -len(".md")]
    if not _fits(name):
        warnings.append(
            f"{path}: looks like a reviewer file, but its name is {name!r} "
            f"(must be {REPLACEMENT} or {PREFIX}<name>); not used"
        )
        return None
    _check_name(name, path)
    model = _unquote(fields["model"][0]) if "model" in fields else ""
    skills = _skills(*fields["skills"]) if "skills" in fields else []
    for skill in skills:
        if SKILL_PATTERN.fullmatch(skill) is None:
            raise ConfigError(f"{path}: skills: {skill!r} is not a skill name")
    body = _trim_blank(body_lines)
    if len(body) > MAX_INSTRUCTIONS_CHARS:
        raise ConfigError(
            f"{path}: the text is {len(body)} characters, "
            f"more than {MAX_INSTRUCTIONS_CHARS}"
        )
    return Reviewer(
        name=name,
        path=path,
        source=source,
        model=None if model in ("", "inherit") else _check_model(model, str(path)),
        skills=tuple(skills),
        instructions=body,
        ignored=tuple(k for k in order if k not in ("name", "model", "skills")),
    )


def _scan_directory(
    folder: Path, source: str, warnings: list[str]
) -> dict[str, Reviewer]:
    try:
        entries = sorted(
            p
            for p in folder.iterdir()
            if p.name.startswith(REPLACEMENT) and p.name.endswith(".md")
        )
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ConfigError(f"{folder}: cannot be listed ({exc})") from exc
    found: dict[str, Reviewer] = {}
    for path in entries:
        if not path.is_file():
            continue
        reviewer = _read_reviewer(path, warnings, source)
        if reviewer is None:
            continue
        if reviewer.name in found:
            raise ConfigError(
                f"{path}: the name {reviewer.name!r} is also the name of "
                f"{found[reviewer.name].path}; one directory, one name"
            )
        found[reviewer.name] = reviewer
    return found


def scan(repo_root: Path, home: Path | None = None) -> tuple[list[Reviewer], list[str]]:
    """(the reviewers found, warnings about files that look like reviewers but are
    not). Raises `ConfigError`. The schedule is not applied."""
    base = Path.home() if home is None else home
    warnings: list[str] = []
    project = _scan_directory(repo_root / ".claude" / "agents", "project", warnings)
    user = _scan_directory(base / ".claude" / "agents", "user", warnings)
    merged = {**user, **project}
    first = [merged.pop(REPLACEMENT)] if REPLACEMENT in merged else [Reviewer(BUILT_IN)]
    return first + [merged[name] for name in sorted(merged)], warnings


def find(repo_root: Path, home: Path | None = None) -> list[Reviewer]:
    return scan(repo_root, home)[0]


# -- the schedule ------------------------------------------------------------


def _fail(block: str, key: str, problem: str) -> ConfigError:
    where = f"[reviewers.{block}]" if block else "top level"
    return ConfigError(f"{CONFIG_FILE}: {where}, {key}: {problem}")


def _string_list(block: str, key: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise _fail(block, key, "must be a list of strings")
    return tuple(value)


def _apply_block(reviewer: Reviewer, table: Any) -> Reviewer:
    name = reviewer.name
    if not isinstance(table, dict):
        raise _fail(name, "table", "must be a table")
    unknown = sorted(set(table) - _KEYS)
    if unknown:
        raise _fail(
            name, unknown[0], f"unknown key (known: {', '.join(sorted(_KEYS))})"
        )
    values: dict[str, Any] = {"schedule_source": CONFIG_FILE}
    if "enabled" in table:
        if type(table["enabled"]) is not bool:
            raise _fail(name, "enabled", "must be true or false")
        values["enabled"] = table["enabled"]
    if "rules" in table:
        rules = _string_list(name, "rules", table["rules"])
        bad = [r for r in rules if r not in RULE_NAMES]
        if bad:
            raise _fail(
                name, "rules", f"{bad[0]!r} is not one of {', '.join(RULE_NAMES)}"
            )
        if not rules:
            raise _fail(name, "rules", "must not be empty")
        if len(set(rules)) != len(rules):
            raise _fail(name, "rules", "has a repeated value")
        values["rules"] = rules
    if "paths" in table:
        paths = _string_list(name, "paths", table["paths"])
        if not all(p.strip() for p in paths):
            raise _fail(name, "paths", "globs must not be empty")
        values["paths"] = paths
    if "min_severity" in table:
        level = table["min_severity"]
        known = [s.value for s in Severity]
        if not isinstance(level, str) or level not in known:
            raise _fail(name, "min_severity", f"must be one of {', '.join(known)}")
        values["min_severity"] = Severity(level)
    return dataclasses.replace(reviewer, **values)


def _schedule(repo_root: Path, found: list[Reviewer]) -> list[Reviewer]:
    path = repo_root / CONFIG_FILE
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return found
    except OSError as exc:
        raise ConfigError(f"{CONFIG_FILE}: cannot be read ({exc})") from exc
    try:
        data = tomllib.loads(raw.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{CONFIG_FILE}: not UTF-8 ({exc})") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{CONFIG_FILE}: not valid TOML ({exc})") from exc
    extra = sorted(set(data) - {"mode", "reviewers", "triggers"})
    if extra:
        raise _fail(
            "",
            extra[0],
            "unknown key (known: 'mode' and the tables 'reviewers' and 'triggers')",
        )
    if "mode" in data:
        try:
            triggers.check_mode(data["mode"])
        except ValueError as exc:
            raise ConfigError(f"{CONFIG_FILE}: mode: {exc}") from exc
    if "triggers" in data:
        try:
            triggers.parse_triggers_table(data["triggers"])
        except ValueError as exc:
            raise ConfigError(f"{CONFIG_FILE}: [triggers], {exc}") from exc
    tables = data.get("reviewers", {})
    if not isinstance(tables, dict):
        raise _fail("", "reviewers", "must be a table of reviewers")
    names = [r.name for r in found]
    main = found[0].name  # the built-in reviewer or its replacement
    blocks = dict(tables)
    applied: dict[str, str] = {}
    if BUILT_IN in blocks and main != BUILT_IN:
        if main in blocks:
            raise _fail(
                BUILT_IN,
                "block",
                f"[reviewers.{BUILT_IN}] and [reviewers.{main}] both set the main "
                f"reviewer ({main}); give only one of them",
            )
        blocks[main] = blocks.pop(BUILT_IN)
        applied[main] = BUILT_IN
    missing = [name for name in blocks if name not in names]
    if missing:
        raise _fail(
            missing[0],
            "block",
            f"no such reviewer; found: {', '.join(names)}",
        )
    return [
        dataclasses.replace(
            _apply_block(r, blocks[r.name]), schedule_block=applied.get(r.name)
        )
        if r.name in blocks
        else r
        for r in found
    ]


def load_with_warnings(
    repo_root: Path, home: Path | None = None
) -> tuple[list[Reviewer], list[str]]:
    """The reviewers of this working copy with their schedule, and the warnings
    of `scan`. Raises `ConfigError`."""
    found, warnings = scan(repo_root, home)
    return _schedule(repo_root, found), warnings


def load(repo_root: Path, home: Path | None = None) -> list[Reviewer]:
    return load_with_warnings(repo_root, home)[0]


# -- choice and model --------------------------------------------------------


def _matches(path: str, glob: str) -> bool:
    if fnmatch.fnmatchcase(path, glob):
        return True
    return glob.startswith("**/") and fnmatch.fnmatchcase(path, glob[3:])


def select(
    reviewers: Sequence[Reviewer], rule: str, files: Sequence[str]
) -> list[Reviewer]:
    """The enabled reviewers that fit the trigger `rule` (`cli`: any rule) and
    whose `paths`, if any, match a file of the window (see the module docstring)."""
    chosen: list[Reviewer] = []
    for reviewer in reviewers:
        if not reviewer.enabled:
            continue
        if rule != "cli" and rule not in reviewer.rules:
            continue
        if reviewer.paths and not any(
            _matches(path, glob) for path in files for glob in reviewer.paths
        ):
            continue
        chosen.append(reviewer)
    return chosen


@dataclass(frozen=True)
class ModelChoice:
    # None: no `--model`, Codex takes its own default.
    model: str | None
    # Why the model of the agent file is not used, if it is not.
    note: str | None = None

    def shown(self) -> str:
        return self.model or "codex-default"


def _foreign(model: str, harness: str, custom: bool) -> bool:
    """Whether `model` belongs to the other provider. A custom endpoint may serve
    any full name, but never the short names of Claude Code."""
    if harness == "codex":
        if CLAUDE_ALIAS.fullmatch(model):
            return True
        return not custom and CLAUDE_MODEL.fullmatch(model) is not None
    return not custom and OPENAI_MODEL.fullmatch(model) is not None


def choose_model(
    reviewer: Reviewer,
    harness: str | None = None,
    *,
    custom: bool = False,
    fallback: str | None = None,
) -> ModelChoice:
    """The environment, then the agent file, then `fallback`, then the default.

    An agent file is written for Claude Code and may serve both clients, so a model
    of the other provider in it is left out, with a note. `LIVE_AGENT_REVIEW_MODEL`
    is meant for this reviewer: there the same mistake is a `ConfigError`. `custom`:
    the reviewer's endpoint is not the provider's own."""
    harness = harness or os.environ.get(HARNESS_ENV) or "claude"
    if harness != "codex":
        custom = custom or bool(os.environ.get("ANTHROPIC_BASE_URL"))
    title = "Codex" if harness == "codex" else "Claude Code"
    named = os.environ.get(MODEL_ENV)
    if named:
        if not custom and _foreign(named, harness, custom):
            raise ConfigError(
                f"{MODEL_ENV}={named} is not a model of {title}, which reviews here. "
                f"Name one of its models, unset it, or change {HARNESS_ENV}"
            )
        return ModelChoice(named)
    note = None
    if reviewer.model:
        if not _foreign(reviewer.model, harness, custom):
            return ModelChoice(reviewer.model)
        note = f"`model: {reviewer.model}` is not a model of {title} and is not used"
    if harness != "codex":
        return ModelChoice(fallback or DEFAULT_MODEL, note)
    if custom and not fallback:
        raise ConfigError(
            f"{note + '; ' if note else ''}no model is known for the reviewer's "
            f"provider: name one in {MODEL_ENV}"
        )
    return ModelChoice(fallback if custom else None, note)


def effective_model(reviewer: Reviewer) -> str:
    """The model of the reviewer with the provider's own endpoint, for printing."""
    return choose_model(reviewer).shown()


def model_source(reviewer: Reviewer) -> str:
    if os.environ.get(MODEL_ENV):
        return f"env {MODEL_ENV}"
    used = reviewer.model and choose_model(reviewer).model == reviewer.model
    return "agent file" if used else "built-in default"


def model_notes(reviewer: Reviewer) -> list[str]:
    """What the model of the agent file means to the client that does not know it."""
    if not reviewer.model:
        return []
    return [
        f"with {title} as the reviewer, `model: {reviewer.model}` is not used"
        for harness, title in (("claude", "Claude Code"), ("codex", "Codex"))
        if _foreign(reviewer.model, harness, False)
    ]


# -- what `live-agent-review reviewers` prints -------------------------------------

SAMPLE = """\
---
name: live-agent-review
description: >-
  Serves Live Agent Review: checks the work of the working agent as it goes.
  No need to call it as a subagent.
tools: Read, Grep, Glob
---
- Check that every change has a test that fails without it.
- Flag anything that touches authentication or payments.
"""

SAMPLE_NOTES = [
    "This file replaces the built-in reviewer; a file "
    f"{PREFIX}<name>.md adds one more reviewer instead.",
    "The text under the header is added to the review request. Only name, model, "
    "skills and that text are used; tools and the other fields are not applied "
    "(a reviewer only reads).",
    "Without `model` the file works with both reviewers, Claude Code and Codex. A "
    "model you add there is used only by the one it belongs to.",
    "To give it skills add `skills: [my-skill]` to the header. A skill that needs a "
    "shell or `allowed-tools` will not load (the reviewer only reads); the refusal "
    "shows in `permission_denials` of its row in reviews.jsonl.",
]


def init_sample(base: Path) -> tuple[Path, bool]:
    """Put `SAMPLE` into `<base>/.claude/agents/live-agent-review.md` unless the file
    is there. (the path, whether it was created)."""
    path = base / ".claude" / "agents" / "live-agent-review.md"
    if path.exists():
        return path, False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(SAMPLE)
    return path, True


def describe(found: Sequence[Reviewer]) -> list[str]:
    lines: list[str] = []
    for reviewer in found:
        lines += [
            f"{reviewer.name}:",
            f"  file: {reviewer.path or 'built-in'}"
            + (f" ({reviewer.source})" if reviewer.path else ""),
            f"  model: {effective_model(reviewer)} ({model_source(reviewer)})",
            *(f"  note: {note}" for note in model_notes(reviewer)),
            f"  skills: {', '.join(reviewer.skills) or '(none)'}",
            "  text: "
            + (
                f"{len(reviewer.instructions)} characters"
                if reviewer.instructions
                else "none"
            ),
            (
                f"  schedule from [reviewers.{reviewer.schedule_block}], applied "
                f"to {reviewer.name}: "
                if reviewer.schedule_block
                else f"  schedule ({reviewer.schedule_source}): "
            )
            + f"enabled = {str(reviewer.enabled).lower()}, "
            f"rules = {', '.join(reviewer.rules)}, "
            f"paths = {', '.join(reviewer.paths) or '(any file)'}, "
            f"min_severity = {reviewer.min_severity.value}",
        ]
        if reviewer.ignored:
            lines.append(
                f"  fields of the file not applied by the relay: "
                f"{', '.join(reviewer.ignored)}"
            )
    return lines


def help_text(repo_root: Path, home: Path | None = None) -> list[str]:
    base = Path.home() if home is None else home
    project = repo_root / ".claude" / "agents"
    user = base / ".claude" / "agents"
    return [
        "",
        "How reviewers are set up",
        "  A reviewer is an ordinary Claude Code agent file. Looked for, in this "
        "order (the first holder of a name wins):",
        f"    {project}",
        f"    {user}",
        f"  {REPLACEMENT}.md replaces the built-in reviewer; "
        f"{PREFIX}<name>.md adds one. The agent's `name` field decides (it must "
        f"be {REPLACEMENT} or {PREFIX}<name>); with no `name` the file name "
        "without .md is the name.",
        "  Read from the file: name, model, skills (a list, a comma string or "
        "[a, b]) and the text under the header (added to the review request). "
        "Every other field (tools, permissionMode, hooks, mcpServers, ...) is "
        "not applied: a reviewer is always read-only.",
        "  Skills are loaded by the reviewer with the Skill tool before the "
        "review. A skill that needs a shell or `allowed-tools` will not load "
        "(the reviewer only reads); the refusal shows in `permission_denials` "
        "of its row in reviews.jsonl.",
        f"  Model: env {MODEL_ENV}, else `model` of the file, else "
        f"{DEFAULT_MODEL} (Codex: its default model). A plain model name only. A "
        "model of the other provider in the file is not used.",
        f"  {CONFIG_FILE} (optional, in {repo_root}) only schedules them:",
        f"    [reviewers.{PREFIX}sql]  # the name of the reviewer, as listed above",
        "    enabled = true                # false: never runs",
        '    rules = ["R2", "R4"]          # triggers it runs on (below; default: all)',
        '    paths = ["**/*.sql"]          # runs only if the window touched such '
        "files",
        '    min_severity = "warning"      # info | warning | high | critical; '
        "findings below it are dropped",
        "  Any other key, or a block for a name that was not found, is an error.",
        f"  [reviewers.{BUILT_IN}] always means the main reviewer: the built-in "
        f"one, or {REPLACEMENT} when that agent is there. [reviewers.{REPLACEMENT}] "
        "is the same reviewer; give one of the two, not both.",
        f"  To turn the main reviewer off: [reviewers.{BUILT_IN}] enabled = false.",
        "  How often reviews run: `mode` at the top of the file, or env "
        f"{triggers.MODE_ENV} above it (default: {triggers.DEFAULT_MODE}):",
        *(
            f"    {m.name:<9} {m.changed_files}+ files or {m.edit_events}+ edits, "
            f"triggers {', '.join(m.rules)}, at most {m.max_reviews} calls per turn"
            for m in triggers.MODES.values()
        ),
        "  Triggers (`rules`), numbers of the default mode:",
        "    R1  end of a turn that came after a code change",
        f"    R2  volume: {triggers.MIN_CHANGED_FILES}+ different files changed, or "
        f"{triggers.MIN_EDIT_EVENTS}+ edits",
        "    R3  a test run after a code change",
        f"    R4  a series of {triggers.FAILURE_STREAK} failed tool calls in a row",
        "  Each chosen reviewer is a separate model call and counts against the "
        f"limit {triggers.MAX_REVIEWS_ENV} (default "
        f"{triggers.DEFAULT_MAX_REVIEWS} calls per turn, or that of the mode; a turn "
        "begins with a prompt).",
        "  `live-agent-review reviewers --init` puts a sample "
        f"{REPLACEMENT}.md into .claude/agents/ of the relay root (it never "
        "overwrites).",
        '  Example, "a reviewer that checks only SQL files for SQL injection":',
        f"    {repo_root}/.claude/agents/{PREFIX}sql.md:",
        "      ---",
        f"      name: {PREFIX}sql",
        "      ---",
        "      Check SQL for injection: queries built by string concatenation "
        "or formatting of user input.",
        f"    {repo_root}/{CONFIG_FILE}:",
        f"      [reviewers.{PREFIX}sql]",
        '      paths = ["**/*.sql"]',
        "  Writing into .claude/agents/ and live-agent-review.toml may ask the user to "
        "confirm in Claude Code.",
        "  To set a reviewer up: create or edit "
        f"{repo_root}/.claude/agents/{PREFIX}<name>.md (header "
        "name/model/skills, text = what to check), optionally add a block to "
        f"{repo_root}/{CONFIG_FILE}, then run this command again and check it "
        "exits 0.",
    ]
