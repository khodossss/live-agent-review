"""When a review is worth a model call, and starting it. Plain code, no LLM.

`due_rule(events)` looks at the events after the last review's boundary and
names the first rule that fires (`review_due` is its yes/no form):

- R1 end of a turn: a `turn.finished` that comes after at least one code change
  of the window. A code change is a `tool.completed` of Edit, Write or
  NotebookEdit, or a shell call (completed or failed) after which the snapshot
  of the working copy (`worktree`) found changed files (`changed_files`, or
  `changed_files_cut` when the list was cut). A turn without a change has
  nothing to judge, only noise. A failed Edit alone does not open a
  review at turn end;
- R2 volume: at least `MIN_CHANGED_FILES` different files changed, or at least
  `MIN_EDIT_EVENTS` change events. An ordinary step is a module and its test,
  two files; with a file threshold alone, focused work would not be reviewed
  until the turn ends and review would degrade into after-the-fact. Both
  numbers are hypotheses for the measurement. Files are the edited paths
  and the `changed_files` of shell calls, as a set;
- R3 tests: a Bash/PowerShell call (completed or failed) whose command
  looks like a test run, in or after the first code change of the window (a
  shell call that writes a file and runs the tests is both). Fresh test results
  are the worker's own evidence about what it did. Recognised: `pytest`, `jest`,
  `vitest`, `tox`, `nox`, `unittest`, `tools/gate.py`, `go|cargo|dotnet|mvn|
  gradle|make test`, matched anywhere in the (redacted) text, so `pip install
  pytest` also matches: accepted; package-manager scripts, read by words and not
  by a pattern (`_package_script_test`): in a segment of the command (split at
  `; & |` and a newline) the first script after `npm|pnpm|yarn|bun`, past flags
  (`--filter web`, `-w web`, `--prefix web`), `workspace <name>`, `workspaces`,
  `foreach`, `run` and `run-script`, counts when its name has `test`, `gate` or
  `check` in it and does not start with a lint or format word (`npm run
  test:e2e`, `pnpm -r test`, `pnpm run typecheck` yes; `lint:check`,
  `format:check` no); and the user's own list, `[triggers] test_commands` of
  `live-agent-review.toml` (`parse_triggers_table`): each entry is words that must
  stand in a row in some segment, exactly and case-sensitively. The list adds to
  the built-in recognition. It is read lazily and only by `load_test_commands`
  (`tomllib` is imported inside it, the hook stays free of it): `due_rule` asks
  for it, through a callable, once, and only when R1 and R2 did not fire, a
  shell call stands after the first change and the built-in recognition took
  none of the shell calls. A missing or broken file gives no list, silently;
  `live-agent-review reviewers` and the review show the error;
- R4 failure streak: the last `FAILURE_STREAK` tool-call events are all
  `tool.failed`: three is the smallest series that is not one retry.

Prompts alone never open a review; neither does an empty window. R1-R3 judge
finished work; R2-R4 can fire in the middle of a turn, and the review request
says so (the rule goes into the lock and the `reviews.jsonl` row).

`maybe_start_review` is what the hook calls after storing an event: it decides
and, if a review is due and nobody holds the window, takes the lock and starts
`live-agent-review review` as a detached process it never waits for. Per call: a live
`review.lock` ends it before the journal is read; a turn that already had
`max_reviews()` model calls gets no review (a ceiling on cost when the work
loops; `LIVE_AGENT_REVIEW_MAX_REVIEWS`, default 20; only rows with `model_called`
count, one per reviewer call). A turn begins with a prompt: a review belongs to
the turn of its trigger event, the harness's `prompt_id` (`turn_of`; without
one, the last prompt in the window or the turn of the review before it); the
lock and every row carry it as `turn`. A loop stays inside a turn (a held stop
and delivery go on without a prompt), so the ceiling per turn bounds it, and a
session of many turns is not silenced after its first long one.
The review process checks the ceiling again before each of its calls (see
`review`).

The decision is taken at two points, with one code path (`maybe_start_review`):
the hook after it stored an event, and the review process after it wrote its
rows and removed its lock (`start_review_after`). Without the second,
what the worker wrote while a review held the lock would never be reviewed: the
hook saw the live lock and left, and nobody was left to ask again. The order
closes the race: the hook stores the event and then reads the lock; the review
removes the lock and then reads the journal, so at least one of the two sees the
event; the lock is taken by an exclusive create (`acquire_review_lock`), so
exactly one starts the review. The lock's `source` is `hook`, `after_review` or
`cli`. A finding of such a review is not delivered by the process itself: it
waits for the nearest delivery boundary (see `delivery`). The chain is finite:
each review moves the boundary to its `upto`, and the reviewer session writes no
events to the worker's journal (`REVIEWER_ENV`, the hook does nothing in it).

A review whose schedule leaves no reviewer for its rule or files is recorded
(`skipped`, `no_reviewer`) and reads nothing, so it does not move the boundary:
the next review gets those changes too. The same holds for a review that could
not read the changes (`failed`, `no_diff`). The rules do not act on the same events
twice (`judged_to`), or every later event would start another skip; only the end
of a turn looks back over the whole window (`_rule`). So a reviewer that runs on
R1 alone gets the work of the turn although R2 or R3 fired earlier in it. With
several reviewers the window is one for all: a review that any of them did moves
it for the others as well.

The decision judges the newest `TRIGGER_MAX_LINES` events after the boundary
(an approximation, see `Store.events_tail`); the review itself gets the whole
window.

Edits made through a shell (`sed -i`, a heredoc, `npm i`, a formatter, `git
apply`) are seen through `worktree`: the hook runs one `git status` after a
shell call and at a user request (a second git call only when HEAD moved), never
touches the index and gives it one second. Not seen, named: files outside the
working copy of `cwd`, a write to another copy without `cd`, a change that gave
the file back its previous state within one call. The boundary of a window is an
event id; a reviewer that never ends is cut off by the timeout, and its lock is
reclaimed when abandoned (see `store`).

Process start (`spawn_review`) flags: Windows `CREATE_NEW_PROCESS_GROUP |
CREATE_NO_WINDOW`, POSIX a new session. No `DETACHED_PROCESS`: with it the venv
launcher (`.venv\\Scripts\\python.exe`) has no console, `CREATE_NO_WINDOW` does
not apply, and Windows gives the real interpreter it starts a new visible
console window, one per review. The
environment variable `LIVE_AGENT_REVIEW_SPAWN_FLAGS` (an integer) replaces the
Windows flags, and on POSIX switches the new session off when it is `0`; it
exists only so a probe can remove the flags one at a time.

Modes (`MODES`) set how often the reviewer is called: the volume of R2, which
rules open a review, the ceiling per turn. `balanced` is the behaviour without
a mode. The mode is `LIVE_AGENT_REVIEW_MODE`, else the top-level `mode` of
`live-agent-review.toml`, else `balanced`; `LIVE_AGENT_REVIEW_MAX_REVIEWS` stands
above the ceiling of any mode. On the hook's path a wrong mode reads as
`balanced`, silently (`load_mode`); the review and `live-agent-review reviewers`
report it (`check_mode`). `tomllib` is imported only when the file has the word
`mode` in it.

Imports stay light: this module is on the hook's path; `subprocess` is
imported only when a process is started.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from live_agent_review.models import REVIEWER_ENV, Event, EventType
from live_agent_review.store import (
    START_GRACE_SECONDS,
    Store,
    boundary_of,
    judged_to,
)

CODE_EDIT_TOOLS = frozenset({"Edit", "Write", "NotebookEdit"})
SHELL_TOOLS = frozenset({"Bash", "PowerShell", "apply_patch"})
# Hypothesis, see R2: one module and its test make two files.
MIN_CHANGED_FILES = 3
# Hypothesis, see R2: many edits to few files is still volume of work.
MIN_EDIT_EVENTS = 6
# See R4: the smallest run that is not a single retry.
FAILURE_STREAK = 3
# The decision reads at most this many of the newest events, with or without a
# boundary: the hook has a time budget and the cost must not grow with the
# session. R1, R3 and R4 look at the newest events anyway; R2 on a cut window
# only undercounts, so a review opens a little later, never wrongly. The window
# of a review is not cut: it reads everything after the boundary through
# `Store.events`.
TRIGGER_MAX_LINES = 500
MAX_REVIEWS_ENV = "LIVE_AGENT_REVIEW_MAX_REVIEWS"
# Each review is a model call; twenty per turn bounds the cost of a long one.
DEFAULT_MAX_REVIEWS = 20
MODE_ENV = "LIVE_AGENT_REVIEW_MODE"
DEFAULT_MODE = "balanced"


@dataclass(frozen=True)
class Mode:
    """How often the reviewer is called."""

    name: str
    changed_files: int
    edit_events: int
    rules: tuple[str, ...]
    max_reviews: int


# The numbers come from replaying the journals of 26 recorded Claude Code
# sessions through `due_rule`: 246 reviews under `balanced` (248 were made for
# real), 95 under `economy`, 313 under `thorough`. The ceiling alone does not
# save anything there: no session made more than 14 calls.
MODES = {
    mode.name: mode
    for mode in (
        Mode("economy", 6, 12, ("R1", "R2", "R4"), 5),
        Mode(
            DEFAULT_MODE,
            MIN_CHANGED_FILES,
            MIN_EDIT_EVENTS,
            ("R1", "R2", "R3", "R4"),
            DEFAULT_MAX_REVIEWS,
        ),
        Mode("thorough", 2, 3, ("R1", "R2", "R3", "R4"), 40),
    )
}
BALANCED = MODES[DEFAULT_MODE]
SPAWN_FLAGS_ENV = "LIVE_AGENT_REVIEW_SPAWN_FLAGS"

_TEST_COMMAND = re.compile(
    r"(?<![\w.-])(?:pytest|py\.test|jest|vitest|tox|nox)(?![\w-])"
    r"|\b(?:go|cargo|dotnet|mvn|gradlew?|make)\s+test\b"
    r"|\bunittest\b"
    r"|tools[/\\]gate\.py",
    re.IGNORECASE,
)


def _shell_changed(event: Event) -> bool:
    if (
        event.type not in (EventType.TOOL_COMPLETED, EventType.TOOL_FAILED)
        or event.data.get("tool") not in SHELL_TOOLS
    ):
        return False
    files = event.data.get("changed_files")
    cut = event.data.get("changed_files_cut")
    return (isinstance(files, list) and bool(files)) or (
        isinstance(cut, int) and not isinstance(cut, bool) and cut > 0
    )


def is_code_change(event: Event) -> bool:
    return (
        event.type is EventType.TOOL_COMPLETED
        and event.data.get("tool") in CODE_EDIT_TOOLS
    ) or _shell_changed(event)


def edited_path(event: Event) -> str | None:
    tool_input = event.data.get("input")
    if not isinstance(tool_input, dict):
        return None
    for key in ("file_path", "notebook_path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def changed_paths(event: Event) -> list[str]:
    """Paths a code-change event names: the edited file, or the files a shell
    call changed (as recorded; none when only a count was kept)."""
    if event.data.get("tool") in SHELL_TOOLS:
        files = event.data.get("changed_files")
        if isinstance(files, list):
            return [f for f in files if isinstance(f, str) and f]
        return []
    path = edited_path(event)
    return [path] if path else []


_SEGMENT_SPLIT = re.compile(r"[;&|\n]")
_MANAGERS = frozenset({"npm", "pnpm", "yarn", "bun"})
_VALUE_FLAGS = frozenset(
    {"--filter", "-F", "--workspace", "-w", "--prefix", "-C", "--dir", "--cwd"}
)
_SKIPPED_WORDS = frozenset({"workspaces", "foreach", "run", "run-script"})
_SCRIPT_NAME = re.compile(r"[\w:.-]*(?:test|gate|check)[\w:.-]*", re.IGNORECASE)
_NOT_TEST_SCRIPT = frozenset(
    {"lint", "eslint", "stylelint", "format", "fmt", "prettier", "style"}
)
_EXECUTABLE_SUFFIXES = (".cmd", ".exe", ".ps1")
TRIGGERS_KEYS = ("test_commands",)
MAX_TEST_COMMANDS = 50
MAX_TEST_COMMAND_CHARS = 200


def _segments(command: str) -> list[list[str]]:
    """Words of each segment of a command, quotes `'"` taken off their ends."""
    return [
        [w.strip("'\"") for w in segment.split()]
        for segment in _SEGMENT_SPLIT.split(command)
    ]


def _manager(word: str) -> bool:
    name = re.split(r"[/\\]", word)[-1].lower()
    for suffix in _EXECUTABLE_SUFFIXES:
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name in _MANAGERS


def _test_script(name: str) -> bool:
    if _SCRIPT_NAME.fullmatch(name) is None:
        return False
    return re.split(r"[:.-]", name, maxsplit=1)[0].lower() not in _NOT_TEST_SCRIPT


def _package_script_test(command: str) -> bool:
    """Whether a segment runs a test-like script of a package manager. One pass
    over the words: the work grows with the length of the command, no pattern
    backtracks."""
    for words in _segments(command):
        i = 0
        while i < len(words):
            if not _manager(words[i]):
                i += 1
                continue
            i += 1
            while i < len(words):
                word = words[i]
                i += 1
                if word.startswith("-"):
                    if word in _VALUE_FLAGS:
                        i += 1
                elif word == "workspace":
                    i += 1
                elif word not in _SKIPPED_WORDS:
                    if _test_script(word):
                        return True
                    break
    return False


def _custom_test(command: str, test_commands: Sequence[str]) -> bool:
    entries = [tuple(entry.split()) for entry in test_commands if entry.split()]
    for words in _segments(command):
        for entry in entries:
            size = len(entry)
            if any(
                tuple(words[i : i + size]) == entry
                for i in range(len(words) - size + 1)
            ):
                return True
    return False


def parse_triggers_table(table: object) -> tuple[str, ...]:
    """The `test_commands` of the `[triggers]` table of `live-agent-review.toml`.
    Raises `ValueError` saying what is wrong."""
    if not isinstance(table, dict):
        raise ValueError("must be a table")
    unknown = sorted(set(table) - set(TRIGGERS_KEYS))
    if unknown:
        raise ValueError(
            f"{unknown[0]}: unknown key (known: {', '.join(TRIGGERS_KEYS)})"
        )
    if "test_commands" not in table:
        return ()
    value = table["test_commands"]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("test_commands: must be a list of strings")
    if len(value) > MAX_TEST_COMMANDS:
        raise ValueError(f"test_commands: more than {MAX_TEST_COMMANDS} entries")
    for entry in value:
        if not entry.strip():
            raise ValueError("test_commands: an entry must not be empty")
        if len(entry) > MAX_TEST_COMMAND_CHARS:
            raise ValueError(
                f"test_commands: an entry is longer than "
                f"{MAX_TEST_COMMAND_CHARS} characters"
            )
    return tuple(value)


def load_test_commands(repo_root: Path) -> tuple[str, ...]:
    """The user's test commands from `<repo_root>/live-agent-review.toml`; `()` for
    any problem (no file, unreadable, not UTF-8, bad TOML, bad table): the
    error is for the review and `live-agent-review reviewers` to show. `tomllib` is
    imported here so that the hook does not pay for it."""
    path = repo_root / "live-agent-review.toml"
    try:
        raw = path.read_bytes()
    except OSError:
        return ()
    try:
        import tomllib

        data = tomllib.loads(raw.decode("utf-8-sig"))
        return parse_triggers_table(data.get("triggers", {}))
    except (ValueError, UnicodeDecodeError):  # TOMLDecodeError is a ValueError
        return ()


def check_mode(value: object) -> Mode:
    """The mode named `value`; `ValueError` saying what is wrong."""
    mode = MODES.get(value) if isinstance(value, str) else None
    if mode is None:
        raise ValueError(f"unknown mode {value!r} (known: {', '.join(MODES)})")
    return mode


def load_mode(repo_root: Path) -> Mode:
    """The mode in effect, `BALANCED` for any problem (see the module docstring)."""
    try:
        name = os.environ.get(MODE_ENV)
        if name:
            return check_mode(name)
        raw = (repo_root / "live-agent-review.toml").read_bytes()
        if b"mode" not in raw:
            return BALANCED
        import tomllib

        data = tomllib.loads(raw.decode("utf-8-sig"))
        return check_mode(data.get("mode", DEFAULT_MODE))
    except (OSError, ValueError):  # TOMLDecodeError, UnicodeDecodeError included
        return BALANCED


def _shell_command(event: Event) -> str | None:
    if (
        event.type not in (EventType.TOOL_COMPLETED, EventType.TOOL_FAILED)
        or event.data.get("tool") not in SHELL_TOOLS
    ):
        return None
    tool_input = event.data.get("input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return command if isinstance(command, str) else None


def _builtin_test(command: str) -> bool:
    return _TEST_COMMAND.search(command) is not None or _package_script_test(command)


def _is_test_run(event: Event, test_commands: Sequence[str] = ()) -> bool:
    command = _shell_command(event)
    return command is not None and (
        _builtin_test(command) or _custom_test(command, test_commands)
    )


def due_rule(
    events: Sequence[Event],
    test_commands: Callable[[], Sequence[str]] | None = None,
    mode: Mode = BALANCED,
) -> str | None:
    """`"R1"`..`"R4"` for the first rule of `mode` that fires on these events,
    else None.
    `test_commands` gives the user's list for R3; see the module docstring for
    when it is called (at most once)."""
    changes = [e for e in events if is_code_change(e)]
    first_change = next((i for i, e in enumerate(events) if is_code_change(e)), None)
    # The turn end must come after a change: a question-turn's end does not move
    # the boundary, and the next turn's first edit is mid-turn, not an end.
    if first_change is not None and any(
        e.type is EventType.TURN_FINISHED for e in events[first_change + 1 :]
    ):
        return "R1"
    files: set[str] = set()
    for change in changes:
        files.update(changed_paths(change) or [change.id])
    if len(files) >= mode.changed_files or len(changes) >= mode.edit_events:
        return "R2"
    if (
        "R3" in mode.rules
        and first_change is not None
        and _r3(events[first_change:], test_commands)
    ):
        return "R3"
    calls = [
        e for e in events if e.type in (EventType.TOOL_COMPLETED, EventType.TOOL_FAILED)
    ]
    tail = calls[-FAILURE_STREAK:]
    if len(tail) == FAILURE_STREAK and all(
        e.type is EventType.TOOL_FAILED for e in tail
    ):
        return "R4"
    return None


def _rule(
    events: Sequence[Event],
    seen: str | None,
    test_commands: Callable[[], Sequence[str]],
    mode: Mode,
) -> str | None:
    """The rule due on the window `events`, of which the ones up to the event
    `seen` already started a review that no reviewer took."""
    at = next((i + 1 for i, e in enumerate(events) if e.id == seen), 0)
    changed = False
    for i, event in enumerate(events):
        changed = changed or is_code_change(event)
        if changed and i >= at and event.type is EventType.TURN_FINISHED:
            return "R1"
    return due_rule(events[at:], test_commands, mode)


def _r3(
    events: Sequence[Event],
    test_commands: Callable[[], Sequence[str]] | None,
) -> bool:
    unrecognised: list[str] = []
    for event in events:
        command = _shell_command(event)
        if command is None:
            continue
        if _builtin_test(command):
            return True
        unrecognised.append(command)
    if not unrecognised or test_commands is None:
        return False
    listed = test_commands()
    return any(_custom_test(command, listed) for command in unrecognised)


def review_due(events_since_last_review: Sequence[Event]) -> bool:
    return due_rule(events_since_last_review) is not None


def counts_against_cap(row: dict[str, Any]) -> bool:
    """Whether a `reviews.jsonl` row used a model call (it is what the cap
    bounds): the review process marks `model_called` just before it starts the
    reviewer and takes the mark back only if the program did not start. So a call
    whose result is not known (timeout, error, the review process died) counts.
    Every review that never got there has no such mark."""
    return row.get("model_called") is True


def turn_of(
    trigger: Event, events: Sequence[Event], rows: Sequence[dict[str, Any]]
) -> str | None:
    """The turn a review triggered by `trigger` belongs to: the harness's
    `prompt_id` of that event (every hook event carries the id of the
    prompt that began its turn), exact however far back the prompt lies.

    An event without it (a harness that does not send it) falls back to the
    journal: the event id of the last prompt in `events` (the newest events, up
    to now); without one, the turn of the review that set the boundary
    (`lock_lost` rows are skipped, as in `boundary_of`); with neither, None. On
    that fallback a prompt farther back than `events` reach, with no review
    since, is not seen and the turn of the last review is taken: the count is
    then too high, and the rest of that turn may get no review."""
    prompt_id = trigger.data.get("prompt_id")
    if isinstance(prompt_id, str) and prompt_id:
        return prompt_id
    for event in reversed(events):
        if event.type is EventType.PROMPT_SUBMITTED:
            return event.id
    for row in reversed(rows):
        if row.get("lock_lost") is not True:
            turn = row.get("turn")
            return turn if isinstance(turn, str) else None
    return None


def calls_in_turn(rows: Sequence[dict[str, Any]], turn: str | None) -> int:
    """Model calls of `rows` that count against the cap of `turn`. A row
    written before rows carried a turn counts against every turn: a session
    that began under the session cap stays under it."""
    return sum(
        1 for row in rows if counts_against_cap(row) and row.get("turn", turn) == turn
    )


def max_reviews(mode: Mode = BALANCED) -> int:
    raw = os.environ.get(MAX_REVIEWS_ENV)
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    return mode.max_reviews


def _spawn_kwargs() -> dict[str, Any]:
    override = os.environ.get(SPAWN_FLAGS_ENV)
    if sys.platform == "win32":
        new_group, no_window = 0x200, 0x08000000
        flags = new_group | no_window
        return {"creationflags": flags if override is None else int(override)}
    new_session = True if override is None else int(override) != 0
    return {"start_new_session": new_session}


def spawn_review(repo_root: Path, session_id: str, review_id: str) -> int | None:
    """Start the review process detached, never wait for it. Its pid."""
    import subprocess

    env = {k: v for k, v in os.environ.items() if k != REVIEWER_ENV}
    argv = [
        sys.executable,
        "-I",
        # As a file: the plugin's copy of the package is installed nowhere.
        str(Path(__file__).with_name("__main__.py")),
        "review",
        "--session",
        session_id,
        "--review-id",
        review_id,
    ]
    process = subprocess.Popen(
        argv,
        cwd=repo_root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        shell=False,
        **_spawn_kwargs(),
    )
    return process.pid


def maybe_start_review(
    store: Store, session_id: str, trigger: Event, *, source: str = "hook"
) -> None:
    """Start a review of the session if one is due and none is running.

    `trigger` is the event the hook just stored (or, from the end of a review,
    the last event of the journal); `source` goes into the lock and from it into
    the `reviews.jsonl` row. Errors are not caught: in the hook they go to
    `hook-errors.log` under its single guard, at the end of a review to
    `review-errors.log`.
    """
    lock = store.read_review_lock(session_id)
    if lock is not None:
        if not store.lock_is_stale(session_id, lock):
            return
        if not store.reclaim_stale_lock(session_id):
            return
    rows = store.reviews(session_id)
    boundary = boundary_of(rows)
    events = store.events_tail(session_id, boundary, TRIGGER_MAX_LINES)
    turn = turn_of(trigger, events, rows)
    mode = load_mode(store.repo_root)
    if calls_in_turn(rows, turn) >= max_reviews(mode):
        return
    rule = _rule(
        events, judged_to(rows), lambda: load_test_commands(store.repo_root), mode
    )
    if rule is None:
        return
    review_id = uuid.uuid4().hex
    locked_ts = time.time()
    taken = store.acquire_review_lock(
        session_id,
        {
            "review_id": review_id,
            "trigger_event_id": trigger.id,
            "trigger_ts": trigger.ts,
            "trigger_rule": rule,
            "boundary": boundary,
            "upto": trigger.id,
            "locked_ts": locked_ts,
            "source": source,
            "deadline": locked_ts + START_GRACE_SECONDS,
            "starter": os.getpid(),
            "turn": turn,
        },
    )
    if not taken:
        return
    try:
        pid = spawn_review(store.repo_root, session_id, review_id)
    except BaseException:
        store.release_review_lock(session_id, review_id)
        raise
    if pid is not None:
        # Without the note the review may be taken for one that never started;
        # what else this hook has to do is not lost for that.
        with contextlib.suppress(OSError):
            store.note_start(session_id, review_id, pid)


def start_review_after(store: Store, session_id: str) -> None:
    """The decision at the end of a review: the same decision as the
    hook's, judged on the last event of the journal, with `source="after_review"`.
    An empty journal: nothing. The caller has already removed its own lock."""
    last = store.events_tail(session_id, None, 1)
    if last:
        maybe_start_review(store, session_id, last[-1], source="after_review")
