"""One review run: build the request, ask the reviewer, store its findings.

`run(repo_root, session_id, review_id)` is the detached process the hook starts
(`live-agent-review review --session S --review-id R`); `review_id=None` is a manual
run from the CLI, which takes the lock itself (`source="cli"`) and reviews up to
the last event of the journal.

After its rows are written and its lock is removed, a process that was started
with a `review_id` decides about the next review itself
(`triggers.start_review_after`: the same rules and cap as the hook's;
if one is due it takes the lock and starts the next process detached). Without
this, what the worker wrote while this review held the lock would stay without a
review: the hook saw the live lock and left. The lock is removed first (up to
three tries when a reader holds the file; if it is still ours, nothing is
decided), and an error of the decision goes to `review-errors.log` and changes
neither the exit code nor anything else. A manual run decides nothing. The row of
such a next review has `source: "after_review"`. Its findings are not delivered
by the process: they wait for the nearest delivery boundary.

The reviewer is a separate read-only agent
session, in the MVP headless Claude Code (`claude -p`) with `REVIEWER_ENV` set,
read-only tools, no hooks, no git status snapshot in its context
(`NO_GIT_STATUS_ENV`) and a JSON schema for its answer. It may return no
findings. A reviewer failure is recorded and never reaches the worker.

Which reviewers run is set by agent files and a schedule (module
`reviewers`; no files: the built-in `default` alone). The window, the diff, the
fingerprints and `copies` are built once. Then the reviewers are looked for and
the schedule read (an error there ends the review as `failed`/`config`, detail
in `review-errors.log`, no model is called), those that fit the trigger rule and
the touched files are chosen (none: `skipped`/`no_reviewer`), the lock gets room
for them, and the chosen run one after another in this process under this one
lock, each as its own call with its own request. A call never stops the next: a
failed one is recorded and the rest go on, except that once the process deadline
has passed the rest are `failed`/`timeout` without a call. Before every call the
cap of `triggers.max_reviews()` model calls of the lock's turn
(`triggers.calls_in_turn`) is checked again: reached, the call
is `skipped`/`cap` and nothing is started. A reviewer adds to the request (its
text right after the general rules, then a line naming its skills) and picks the
model; it adds `Skill` to the tools, and `disableSkillShellExecution` to the
settings, only when it names skills. Nothing else of its
file reaches the arguments (no `--agent`, no `--setting-sources`; `tools` and
`permissionMode` of the file are never passed): with neither text nor skills the
request and the arguments are those of a bare review. Findings below the
reviewer's `min_severity` are dropped and counted (`below_threshold`).

The window is the events after the last review's boundary up to the lock's
`upto` (inclusive); later events wait for the next review. The task goal is all
the prompts of the session. The request carries goal, window events, the diff,
the list of readable files and the findings already reported, read again before
each call: a later reviewer of one review is told what the earlier ones stored
and does not repeat it (a single reviewer's request is the same as before). It
goes to the reviewer's stdin. In normal mode it is not stored anywhere: only what a
measurement needs to restore the picture is (see the `reviews.jsonl` row
below). Debug mode (the store's `debug` mark, `live-agent-review install --debug`;
read here only, never by the hook) keeps each request before its model is
started: `sessions/<session_id>/requests/<review_id>.<reviewer>.txt`, in the store
that git excludes from commits. The copy is masked more than what is sent
(`redact.redact` over the whole request) and says so in its head, with the kinds and
numbers of what was masked only there (`debug_copy`). A failed save is logged and
does not stop the review.

What of the request is masked: prompts, commands and errors by `redact.redact` when
they were recorded, findings when they were stored, the diff by `redact.redact_diff`
as it is built (`_copy_diff`). As they are go the names of files and the text of the
reviewer's own file. What a Claude Code reviewer opens itself is not masked by
anyone; it is only kept from files with a secret name (`SETTINGS`). A Codex reviewer
has no shell and no sub-agents; Codex itself leaves it a few tools, such as opening an
image file.

The diff is built here, not by the reviewer (it has no shell). Its files are
those of the window's code changes: edits by tool and the files the snapshots of
the working copy found after shell calls (`changed_files`, see `worktree`).
Files that git ignores (`git check-ignore`, one call per working copy) are in
neither the diff, the fingerprints nor the lists. Generated files (lockfiles,
`GENERATED_FILES`) do not go into the diff: after the code of their copy comes a
`Generated files` block with one line each, `+added -deleted lines` (or
`binary`), so they do not push out the code; they stay in the fingerprints and
the readable list. Paths in events
are absolute and the work often goes on in a linked working copy
(`.worktrees/<branch>`) inside the repo the session was started in, so the
files of the window are grouped by their own working copy
(`git rev-parse --show-toplevel`) and diffed in each separately. Base of the
diff: the last commit made before the first event of the window
(`git rev-list -1 --before=<whole seconds of ts, minus one> HEAD`; git dates have
one-second resolution and `--before` includes its bound, so a commit made in the
same second as the first event must not become the base: an extra commit in the
diff is harmless, a lost one is not), working tree against it, so what the
worker committed in mid-session and what it did not are both seen. No commit
before the window: the files go in whole, as new. Untracked files go in whole.
The index of the worker's repo is never changed (`GIT_OPTIONAL_LOCKS=0`, no
`git add`). A file outside any repo goes into the request by path only. Secret
files (`capture.is_secret_file`) are in neither the diff, the fingerprints nor
the readable list. Unverified case, named: a branch switch or a rebase inside
the window, where the base commit may not describe the window's start.

A file that cannot be read (held by another program, in a working copy git cannot
open) does not hold up the others: the review goes on without it, names it in the
request by path only and in its row (`unread`), and the next review takes it again
while it exists, until one that read it came about (`store.put_off`). Its diff then
has the base of the window it changed in (`since`), so a commit in between does not
hide it. If no change could be read, the review fails with
`no_diff` and the window waits. Git that does not start or does not end in time
says nothing about one file, so it always fails the review.

Cost guards: no claude call if the diff is empty, unless the rule is R4 and the
window is not empty (outcome `skipped`, reason `empty`; an R4 review is about the
process, so it goes with the events and a "no diff" note), at most
`MAX_DIFF_CHARS` of diff and `MAX_EVENTS_CHARS` of events, the timeout
(`LIVE_AGENT_REVIEW_REVIEW_TIMEOUT`, default 300 s) is a deadline of the whole process,
`locked_ts + timeout`: each git call gets the smaller of `GIT_TIMEOUT_SECONDS`
and what is left, a claude call the smaller of the timeout and what is left
(the process tree is killed when it runs out), and nothing starts with nothing
left (`failed`, `timeout`). The deadline is written into the lock
(`Store.extend_review_lock`) so that the lock is not taken for abandoned
meanwhile: `locked_ts + timeout` as soon as the process has found its lock,
replacing the starter's short start deadline before any git work, and
`locked_ts + timeout * n` once `n` reviewers are chosen. If it cannot be
written, the process keeps to the earlier of its own deadline and the one the
lock still carries, and stops at once if the lock is no longer its own: a live
review never outlives its lock's deadline.

Fingerprints (`models.file_fingerprint`) of the window's files are taken when
the request is built, not when the answer comes. A finding about a file gets
that fingerprint as `revision`. A file that was not in the window is
fingerprinted when the finding is stored: the reviewer read it during its call,
and only a change after that makes the finding stale. If the file is newer than
the process start, the reviewer may have read either state; the finding says so
(`Finding.changed_during_review`) and delivery tells the worker to check, since
to drop it would lose a defect that is still there. `revision=None` (no readable
file) on a finding about code means "cannot vouch": stale.

With the fingerprints, the hashes of the lines of the same files
(`models.line_hashes`) are kept in the store (`Store.save_line_hashes`, one
file per review; a failed save is logged and leaves delivery to the whole-file
judgement); those of a file outside the window under the finding's id. The
reviewer's `lines` name places in the file it read; they are kept on the finding
(`Finding.lines`) only when they mean the same place in the hashed state: the
file has not changed since, or only below the place and its margin
(`_same_down_to`). Else the lines are dropped and delivery judges the whole
file. Lines that are not a list of integers are dropped, not the finding.

`reviews.jsonl` row (one per reviewer call, appended when the call ends; a
review that made no call writes one row with `reviewer: null`: `skipped` with
`empty`, `no_repo` or `no_reviewer`, `failed` with `config` or `no_diff`, or
another failure of the shared part; the lock is removed once, after the last row,
if it is still ours; `"lock_lost": true` when it was no longer ours when the row
was written):
review_id, source, trigger_event_id, trigger_ts, trigger_rule, boundary, upto,
locked_ts, turn (the harness `prompt_id` of the review's turn, or the event id
of its prompt, or None; see `triggers.turn_of`) (all shared by the rows of
one review, with `fingerprints`, `copies` and `diff_cut`), reviewer (the
reviewer's name or None), process_started,
findings_ready (None unless the findings were stored), finished, events_during
(events journalled after `upto` until then), outcome (`ok`|`failed`|`skipped`),
detail (of a `config` or `no_diff` failure and of a failed `claude`, in words,
masked), reason (None, `empty` (nothing changed), `no_repo` (only files outside a
git repository), `no_diff` (none of the changes could be read, see `DiffError`),
`no_reviewer`, `cap`, `config`, `no_claude`/`no_codex` (the program did not start),
`temp_dir`, `timeout`, `exit_code`, `io_error`,
`invalid_output`, `error:<type>`), call (what became of the reviewer's process:
None, `not_started`, `started`, `finished`, `killed` at the timeout), model_called
(True for every call but one that is `not_started`: the request may have been sent,
and that is what `triggers.counts_against_cap` counts, so an unknown result is
never a free retry; the lock carries the same mark for a process that dies,
`Store.mark_call`), cleanup_error (the type, when the temporary directory of a
Codex call could not be removed; it changes nothing else), provider (of a Codex
reviewer), model_note (why the model of the agent file is not used), findings
(accepted), below_threshold (dropped by `min_severity`), rejected, fingerprints
(absolute path -> fingerprint or None; taken once, when the request is built),
copies (one element per working copy of the window, in the order of the diff:
`top` its absolute path, `base` the base commit of its diff or None, `head` its
HEAD when the request was built or None, both of the window, not of a file taken
again; an empty list when there are none: with
the files of each copy (the keys of `fingerprints`) it rebuilds the diff the
reviewers saw, except uncommitted changes and the cut at `MAX_DIFF_CHARS`),
unread (the changed files that could not be read: `file`, `why` and `since`, the time
of the first event of the window it changed in; None when the review ended before it
looked), diff_cut (True when the diff was cut at
`MAX_DIFF_CHARS`; a new file read in part always runs past that mark, so it is the
only cut), request_saved (True when debug mode kept this call's request), binary,
model, exit_code, permission_denials, cost_usd, usage
(tokens of the call, see `usage`; None when not known), and
`subtype`/`stderr_tail` when they explain a failure. No request text, no diff.
Each stored finding carries the review's `review_id`, the time it was stored
(`Finding.ts`) and the name of the reviewer (`Finding.reviewer`). The process
exit code is 1 if any row of the review is `failed`, else 0.

Public entry for measurement, the same pieces the relay uses:
`goal_text`, `events_text`, `build_request`, `working_copy_diff` (the diff of
one working copy, ignored and generated files handled as here), `reviewer_argv`
(the one place the arguments are built) and `call_reviewer` (one call, no
store touched, findings returned raw but masked, with what a row records of
the call).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from live_agent_review import (
    codex_provider,
    notices,
    redact,
    reviewers,
    triggers,
    usage,
)
from live_agent_review.capture import SECRET_FILE_PATTERNS, is_secret_file
from live_agent_review.codex_provider import Route
from live_agent_review.delivery import PLACE_MARGIN
from live_agent_review.models import (
    REVIEWER_ENV,
    Category,
    Event,
    EventType,
    Finding,
    Severity,
    clean_lines,
    file_snapshot,
    line_hashes,
)
from live_agent_review.reviewers import ModelChoice, Reviewer
from live_agent_review.store import (
    STORE_DIR,
    Store,
    append_bytes,
    boundary_of,
    put_off,
    review_timeout,
)

MAX_DIFF_CHARS = 200_000
# Enough for a long window of compact events; the newest are kept.
MAX_EVENTS_CHARS = 60_000
MAX_GOAL_CHARS = 30_000
PROMPT_CHARS = 4_000
# Reported findings the reviewer is told not to repeat.
RECENT_FINDINGS = 20
STDERR_TAIL_CHARS = 500
ERROR_TEXT_CHARS = 200
GIT_TIMEOUT_SECONDS = 60
# Machine-written files: their lines say nothing a reviewer can judge, and a
# few thousand of them would take the room of the code in the diff.
GENERATED_FILES = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lockb",
        "bun.lock",
        "poetry.lock",
        "uv.lock",
        "Pipfile.lock",
        "Cargo.lock",
        "Gemfile.lock",
        "composer.lock",
        "go.sum",
        "packages.lock.json",
        "flake.lock",
        "pubspec.lock",
        "mix.lock",
    }
)
CLAUDE_ENV = "LIVE_AGENT_REVIEW_CLAUDE"
# Set to 1 in the reviewer's environment, over the user's own value: Claude Code
# then leaves out of the session's context the git status snapshot it takes at
# start (and its commit and PR instructions). That snapshot is the working copy
# at the review, not at the start of the worker's session, and a reviewer took
# files the worker had just made for files that were there before.
NO_GIT_STATUS_ENV = "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS"
# What is left out of the diff by its name is not to be opened by the reviewer
# either, anywhere on the disk (`//`). Claude Code applies such rules to Grep and Glob
# too, as far as it can.
_NO_SECRET_FILES = {"deny": [f"Read(//**/{name})" for name in SECRET_FILE_PATTERNS]}
SETTINGS = json.dumps({"disableAllHooks": True, "permissions": _NO_SECRET_FILES})
# With skills: their `!` command lines would need a shell the reviewer must not have.
SKILL_SETTINGS = json.dumps(
    {
        "disableAllHooks": True,
        "disableSkillShellExecution": True,
        "permissions": _NO_SECRET_FILES,
    }
)
ERROR_LOG = "review-errors.log"

FINDINGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "enum": [s.value for s in Severity]},
                    "category": {"type": "string", "enum": [c.value for c in Category]},
                    "message": {"type": "string"},
                    "evidence": {"type": "string"},
                    "evidence_event_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "file": {"type": ["string", "null"]},
                    # Nullable, not optional: Codex structured output wants
                    # every property listed under "required".
                    "lines": {
                        "type": ["array", "null"],
                        "items": {"type": "integer"},
                    },
                },
                "required": [
                    "severity",
                    "category",
                    "message",
                    "evidence",
                    "evidence_event_ids",
                    "file",
                    "lines",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["findings"],
    "additionalProperties": False,
}

RULES = """\
You are a code reviewer working next to a coding agent (the worker) while it is \
still working. You can only read: Read, Grep and Glob. You have no shell and \
cannot change anything. Answer only with the JSON the schema asks for.

Rules:
- Judge what was done, not what the worker has not had time to do yet.
- Every finding needs evidence: ids of journal events, a requirement of the \
task goal, or a fact in a file that anyone can check. No evidence, no finding.
- A finding about code names the file, as a path (absolute, or relative to the \
working copy named in the diff), only the path: no line number in it. Use null \
for a finding about the process.
- lines: the line numbers in that file that the finding is about, as the file \
is now: one number for one line, the first and the last for a range. Give them \
for every finding about code that points at a place in the file; the worker \
may still edit other parts of the file, and a finding with lines stays valid \
while its place is untouched. null only when no place applies (the file as a \
whole, or a process finding).
- severity: info (a remark), warning (likely problem), high (will break or \
miss the task), critical (data loss, security, or the task is contradicted).
- category: code (about files) or process (about how the worker proceeds).
- Never quote secret values; name the file and line instead. [redacted:...] in the \
request stands for a value hidden from you, the file holds the real one: do not \
report the mark itself. A secret written into code is worth a finding.
- Do not repeat what is listed under 'Already reported'.
- Nothing worth saying: return an empty list. That is a good answer.
- Write messages in the language of the user's requests."""

MID_TURN = """\
The worker has NOT finished: this review was opened in the middle of its work \
(rule {rule}). Remark only on what would stay wrong however the current step \
ends. Do not report what is missing yet or half done."""


class _ReviewFailedError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _NotStartedError(_ReviewFailedError):
    """The reviewer's program never ran, so no request left this machine. Any other
    failure of a call leaves that open, and the call counts against the cap."""


class DiffError(_ReviewFailedError):
    """The changes could not be read. An empty diff must mean that nothing
    changed, so a git call that broke is never taken for an empty answer."""

    def __init__(self, detail: str) -> None:
        super().__init__("no_diff")
        self.detail = notices.brief(detail)

    def __str__(self) -> str:
        return self.detail


class _RefusedError(DiffError):
    """Git answered, and refused; or one file could not be opened. The cause may be
    one path or one working copy and may last: the others are read without it. A git
    that does not start or does not end says nothing about a path."""


class _Deadline:
    """The end of the whole review process: `locked_ts` plus the timeout. The
    lock counts as abandoned only after this plus `STALE_GRACE_SECONDS`, so a
    live review that keeps to the deadline is never taken for dead."""

    def __init__(self, at: float) -> None:
        self.at = at

    def remaining(self) -> float:
        """Seconds left; `timeout` is raised when none are."""
        left = self.at - time.time()
        if left <= 0:
            raise _ReviewFailedError("timeout")
        return left


# -- git ---------------------------------------------------------------------


def _git(
    args: list[str],
    cwd: Path,
    deadline: _Deadline,
    *,
    stdin: str | None = None,
    ok_codes: tuple[int, ...] = (0,),
    literal: bool = True,
) -> str:
    """What git printed; `DiffError` when it did not start or did not end in time,
    `_RefusedError` when it ended with a code outside `ok_codes`."""
    name = f"git {args[0]}"
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    try:
        done = subprocess.run(
            [
                "git",
                # `check-ignore` refuses the magic switch; its names are paths
                *(["--literal-pathspecs"] if literal else []),
                "-c",
                "core.quotepath=off",
                *args,
            ],
            cwd=cwd,
            env=env,
            input=None if stdin is None else stdin.encode("utf-8"),
            stdin=None if stdin is not None else subprocess.DEVNULL,
            capture_output=True,
            timeout=min(GIT_TIMEOUT_SECONDS, deadline.remaining()),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise DiffError(f"{name} did not end in time") from None
    except (OSError, subprocess.SubprocessError) as exc:
        raise DiffError(f"{name} did not start: {exc}") from None
    if done.returncode not in ok_codes:
        said = done.stderr.decode("utf-8", errors="replace")
        raise _RefusedError(f"{name} ended with code {done.returncode}: {said}")
    return done.stdout.decode("utf-8", errors="replace")


def _copy_root(
    path: Path, cache: dict[Path, Path | None], deadline: _Deadline
) -> Path | None:
    """The working copy (git toplevel) holding `path`, or None. Git ends with the
    same code where there is no working copy and where it cannot read one (a copy
    of another owner, for example), so a `.git` above asks for a second look."""
    directory = path.parent
    while not directory.is_dir() and directory != directory.parent:
        directory = directory.parent
    if directory not in cache:
        try:
            top = _git(["rev-parse", "--show-toplevel"], directory, deadline).strip()
        except DiffError:
            if _should_be_a_copy(directory, deadline):
                raise
            top = ""
        cache[directory] = Path(top).resolve() if top else None
    return cache[directory]


def _should_be_a_copy(directory: Path, deadline: _Deadline) -> bool:
    """Whether a failed look for the working copy of `directory` is a failure: not
    without a `.git` above, and not inside a git directory or a bare repository."""
    if not any((d / ".git").exists() for d in (directory, *directory.parents)):
        return False
    try:
        inside = _git(["rev-parse", "--is-inside-work-tree"], directory, deadline)
    except DiffError:
        return True
    return inside.strip() != "false"


def _new_file_diff(path: Path, rel: str, budget: int) -> str:
    """The file as an added one. `budget` counts characters and UTF-8 spends at
    most 4 bytes on one, so a file over the budget always yields more than
    `budget` characters: the cut is then made, and marked, by `_clip`."""
    try:
        with path.open("rb") as handle:
            data = handle.read(4 * budget + 1)
    except FileNotFoundError:  # deleted since it was listed
        return ""
    except OSError as exc:
        raise _RefusedError(f"{rel} cannot be read: {exc}") from None
    head = f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n"
    if b"\0" in data[:8000]:
        return head + f"Binary file {rel} (new)\n"
    lines = data.decode("utf-8", errors="replace").splitlines()
    body = "".join(f"+{line}\n" for line in lines)
    return head + f"--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{len(lines)} @@\n" + body


# Windows refuses a command line over 32 767 characters, and git is given the
# paths as arguments: they go in batches of at most this many characters.
ARGV_PATH_CHARS = 8000


def _batches(rels: list[str]) -> list[list[str]]:
    """`rels` in order, split so that each batch is at most `ARGV_PATH_CHARS`
    characters (a longer single path is a batch of its own)."""
    batches: list[list[str]] = []
    size = 0
    for rel in rels:
        if not batches or size + len(rel) + 1 > ARGV_PATH_CHARS:
            batches.append([])
            size = 0
        batches[-1].append(rel)
        size += len(rel) + 1
    return batches


# So many paths refused, and the rest of the list is not looked at one by one: git is
# started about twice for each, and a working copy that is broken refuses them all.
MAX_REFUSALS = 32


def _apart[T](
    ask: Callable[[list[str]], T], rels: list[str], unread: dict[str, str]
) -> list[T]:
    """The answers of `ask` for `rels`, all at once if it can be. Git refuses a whole
    list for one path, so a refused list is halved until the paths that it cannot
    read stand alone. Those go into `unread` with the reason."""
    if not rels:
        return []
    try:
        return [ask(rels)]
    except _RefusedError as refusal:
        if len(rels) == 1 or len(unread) >= MAX_REFUSALS:
            unread.update(dict.fromkeys(rels, refusal.detail))
            return []
    half = len(rels) // 2
    return _apart(ask, rels[:half], unread) + _apart(ask, rels[half:], unread)


def _copy_diff(
    top: Path,
    files: list[Path],
    first_ts: float,
    budget: int,
    deadline: _Deadline,
    unread: dict[Path, str],
) -> tuple[str, str | None, str | None]:
    """(the diff of `files` in the working copy `top`, its base commit or None, its
    HEAD or None before the first commit). A file that cannot be read goes into
    `unread` with the reason; `_RefusedError` when the copy itself cannot be.
    Recognised secrets are masked here, the one place code enters a request."""
    refused: dict[str, str] = {}
    all_rels = [file.relative_to(top).as_posix() for file in files]
    rels = [r for r in all_rels if r.rsplit("/", 1)[-1] not in GENERATED_FILES]
    generated = [r for r in all_rels if r not in rels]
    # Code 1 with `-q`: there is no commit yet.
    head = _git(
        ["rev-parse", "--verify", "-q", "HEAD"], top, deadline, ok_codes=(0, 1)
    ).strip()
    before = f"--before={int(first_ts) - 1}"
    base = _git(["rev-list", "-1", before, "HEAD"], top, deadline) if head else ""
    base = base.strip()
    parts: list[str] = []
    new_files = list(rels)
    if base and rels:
        known = set(rels)
        new_files = []
        options = ["--no-color", "--no-ext-diff", "--no-textconv"]

        def look(batch: list[str]) -> tuple[str, str]:
            return (
                _git(["diff", *options, base, "--", *batch], top, deadline),
                _git(
                    ["ls-files", "--others", "--exclude-standard", "--", *batch],
                    top,
                    deadline,
                ),
            )

        for batch in _batches(rels):
            for diff, listed in _apart(look, batch, refused):
                parts.append(diff)
                new_files += [line for line in listed.splitlines() if line in known]
    for rel in new_files:
        try:
            if (top / rel).is_file():
                parts.append(_new_file_diff(top / rel, rel, budget))
        except _RefusedError as refusal:
            refused[rel] = refusal.detail
        except OSError as exc:  # not even its directory may be looked into
            refused[rel] = notices.brief(f"{rel} cannot be read: {exc}")
    block = _generated_block(top, generated, base, deadline, refused)
    unread.update({top / rel: why for rel, why in refused.items()})
    return redact.redact_diff("".join(parts)) + block, base or None, head or None


def _line_count(path: Path) -> int | None:
    """Lines of a file, None for a binary or unreadable one."""
    count = 0
    last = b""
    try:
        with path.open("rb") as handle:
            first = True
            while chunk := handle.read(1 << 16):
                if first and b"\0" in chunk[:8000]:
                    return None
                first = False
                count += chunk.count(b"\n")
                last = chunk[-1:]
    except OSError:
        return None
    return count + (1 if last not in (b"", b"\n") else 0)


def _generated_block(
    top: Path,
    rels: list[str],
    base: str | None,
    deadline: _Deadline,
    refused: dict[str, str],
) -> str:
    """One line per generated file: `+A -D lines`, from `git diff --numstat`
    for a file known at the base, else the lines of the file as new. `refused` gets
    the files git cannot read."""
    if not rels:
        return ""
    stats: dict[str, str] = {}
    if base:
        numbers = ["diff", "--numstat", base, "--"]

        def count_lines(batch: list[str]) -> str:
            return _git([*numbers, *batch], top, deadline)

        numstat = "".join(
            text
            for batch in _batches(rels)
            for text in _apart(count_lines, batch, refused)
        )
        for line in numstat.splitlines():
            added, _, rest = line.partition("\t")
            deleted, _, name = rest.partition("\t")
            if name in rels:
                stats[name] = "binary" if added == "-" else f"+{added} -{deleted} lines"
    lines = []
    for rel in rels:
        if rel in refused:
            continue
        text = stats.get(rel)
        if text is None and (top / rel).is_file():
            count = _line_count(top / rel)
            text = "binary" if count is None else f"+{count} -0 lines"
        if text is not None:
            lines.append(f"- {rel}: {text}\n")
    if not lines:
        return ""
    return "### Generated files (content left out; Read them if needed)\n" + "".join(
        lines
    )


# -- request -----------------------------------------------------------------


def _clip(text: str, limit: int, what: str) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[... {what} cut: {len(text) - limit} more characters]\n"


def goal_text(events: list[Event]) -> str:
    """The task goal section: every prompt of `events`, oldest first, each cut at
    `PROMPT_CHARS`, the whole at `MAX_GOAL_CHARS`."""
    prompts = [
        str(e.data["prompt"])[:PROMPT_CHARS]
        for e in events
        if e.type is EventType.PROMPT_SUBMITTED and e.data.get("prompt")
    ]
    if not prompts:
        return "(no user requests in the journal)"
    text = "\n\n".join(f"[{n}] {p}" for n, p in enumerate(prompts, 1))
    return _clip(text, MAX_GOAL_CHARS, "requests")


def events_text(window: list[Event]) -> str:
    """The window section: one compact JSON per event, the newest kept within
    `MAX_EVENTS_CHARS` and the earlier ones counted as omitted."""
    lines = [
        json.dumps(
            {"id": e.id, "type": e.type.value, "ts": e.ts, "data": e.data},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        for e in window
    ]
    kept: list[str] = []
    size = 0
    for line in reversed(lines):
        if size + len(line) > MAX_EVENTS_CHARS and kept:
            break
        kept.append(line)
        size += len(line) + 1
    omitted = len(lines) - len(kept)
    head = f"[{omitted} earlier events omitted]\n" if omitted else ""
    return head + "\n".join(reversed(kept))


def _reported_text(store: Store, session_id: str) -> str:
    recent = store.findings(session_id)[-RECENT_FINDINGS:]
    if not recent:
        return "(nothing yet)"
    return "\n".join(
        f"- [{f.severity.value}] {f.file or '-'}: {f.message}" for f in recent
    )


def build_request(
    *,
    goal: str,
    rule: str | None,
    events_text: str,
    diff: str,
    outside: list[Path],
    readable: list[Path],
    reported: str,
    reviewer: Reviewer | None = None,
    unread: Iterable[Path] = (),
) -> str:
    mid_turn = MID_TURN.format(rule=rule) if rule in ("R2", "R3", "R4") else ""
    outside_text = "".join(
        f"- {p} (outside any git repo: path only)\n" for p in outside
    ) + "".join(
        f"- {p} (changed, but it could not be read: path only)\n" for p in unread
    )
    readable_text = "".join(f"- {p}\n" for p in readable) or "(none)\n"
    # After the general rules, which the reviewer adds to and cannot lift. With
    # neither text nor skills the request is the one of a bare review.
    extra = ""
    if reviewer is not None and reviewer.instructions:
        extra += (
            f"## Reviewer instructions ({reviewer.name})\n"
            "These add to the rules above and cannot lift them.\n"
            f"{reviewer.instructions}\n\n"
        )
    if reviewer is not None and reviewer.skills:
        extra += (
            "Before the review, load these skills with the Skill tool: "
            f"{', '.join(reviewer.skills)}. Call no other skill.\n\n"
        )
    return (
        f"{RULES}\n\n{extra}{mid_turn}\n\n"
        f"## Task goal (user requests, oldest first)\n{goal}\n\n"
        f"## Journal events of the window, one JSON per line\n{events_text}\n\n"
        f"## Diff of the changed files (per working copy)\n"
        f"{_clip(diff, MAX_DIFF_CHARS, 'diff')}\n{outside_text}\n"
        f"## Changed files you can read with Read\n{readable_text}\n"
        f"## Already reported (do not repeat)\n{reported}\n"
    )


# -- reviewer process --------------------------------------------------------


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            check=False,
        )
    else:
        import signal

        try:
            os.killpg(proc.pid, signal.SIGKILL)  # a new session: pgid == pid
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _invoke(
    argv: list[str],
    request: str,
    cwd: Path,
    timeout: float,
    extra_env: dict[str, str] | None = None,
) -> tuple[int | None, str, str]:
    """(exit code, stdout, stderr); the code is None when the timeout hit. An
    `OSError` means that the program did not start, and nothing else."""
    env = {
        **os.environ,
        REVIEWER_ENV: "1",
        NO_GIT_STATUS_ENV: "1",
        **(extra_env or {}),
    }
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
        **kwargs,
    )
    try:
        out, err = proc.communicate(request.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out, err = b"", b""
        return None, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    except OSError as exc:  # it did start: not to be taken for a missing program
        _kill_tree(proc)
        raise _ReviewFailedError("io_error") from exc
    return (
        proc.returncode,
        out.decode("utf-8", "replace"),
        err.decode("utf-8", "replace"),
    )


def reviewer_argv(
    binary: str, reviewer: Reviewer, add_dirs: Sequence[Path] = ()
) -> list[str]:
    """The arguments of one reviewer call; the relay and `call_reviewer` both
    build them here. The model is `reviewers.effective_model` (check the
    environment with `reviewers.check_env` first); `add_dirs` are the
    folders outside the call's cwd the reviewer may read."""
    return [
        binary,
        "-p",
        "--model",
        reviewers.effective_model(reviewer),
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(FINDINGS_SCHEMA),
        "--tools",
        "Read,Grep,Glob,Skill" if reviewer.skills else "Read,Grep,Glob",
        "--strict-mcp-config",
        # One value per flag: the option is variadic and would eat the next one.
        *(arg for folder in add_dirs for arg in ("--add-dir", str(folder))),
        "--permission-mode",
        "dontAsk",
        "--settings",
        SKILL_SETTINGS if reviewer.skills else SETTINGS,
    ]


def _harness() -> str:
    name = os.environ.get(reviewers.HARNESS_ENV, "claude")
    if name not in ("claude", "codex"):
        raise reviewers.ConfigError(f"{reviewers.HARNESS_ENV} must be claude or codex")
    return name


def reviewer_route(
    worker: dict[str, Any] | None = None,
    *,
    starting: bool = False,
    session: Path | None = None,
) -> Route | None:
    """Where a Codex reviewer sends its requests (`codex_provider`); None for
    Claude Code, which reads its own settings. `session`: the folder of the
    worker's session, whose address must still hold. Raises `ConfigError`."""
    if _harness() != "codex":
        return None
    if worker is not None and session is not None:
        return codex_provider.resolve_session(session, worker, starting=starting)
    return codex_provider.resolve(worker, starting=starting)


def _worker(store: Store, session_id: str) -> dict[str, Any] | None:
    """What the hook left about the Codex of this session; None for another worker.
    A Codex session without it is `{}`, about which nothing is certain."""
    worker = codex_provider.recall(store.session_dir(session_id))
    if worker is None and any(
        event.data.get("outcome_unknown") for event in store.events(session_id)
    ):
        return {}
    return worker


def choose_model(reviewer: Reviewer, route: Route | None) -> ModelChoice:
    if route is None:
        return reviewers.choose_model(reviewer)
    return reviewers.choose_model(
        reviewer, "codex", custom=route.custom, fallback=route.model
    )


def _binary() -> str | None:
    name = _harness()
    key = "LIVE_AGENT_REVIEW_CODEX" if name == "codex" else CLAUDE_ENV
    return os.environ.get(key) or shutil.which(name)


def missing_reviewer(
    worker: dict[str, Any] | None = None,
    repo_root: Path | None = None,
    *,
    starting: bool = False,
) -> str | None:
    """Why no review can run here, or None. Raises `ConfigError`. `worker` and
    `starting` as for `codex_provider.resolve`; the models are checked with a
    `repo_root`."""
    name = _harness()
    if _binary() is None:
        key = "LIVE_AGENT_REVIEW_CODEX" if name == "codex" else CLAUDE_ENV
        return f"`{name}` is not on PATH (or set {key} to its path)"
    route = reviewer_route(worker, starting=starting)
    if repo_root is not None:
        _check_reviewers(repo_root, route)
    return None


def _check_reviewers(repo_root: Path, route: Route | None) -> list[Reviewer]:
    """The reviewers of the project; raises `ConfigError` if one that is on has no
    model it could run with."""
    reviewers.check_env()
    found = reviewers.load(repo_root)
    for reviewer in found:
        if reviewer.enabled:
            choose_model(reviewer, route)
    return found


def _start(
    argv: list[str],
    request: str,
    cwd: Path,
    timeout: float,
    info: dict[str, Any],
    env: dict[str, str] | None = None,
) -> tuple[int | None, str, str]:
    """`_invoke`, with what became of the process in `info["call"]`."""
    info["call"] = "started"
    try:
        # Without `env` as the measurements call it.
        result = (
            _invoke(argv, request, cwd, timeout, env)
            if env
            else _invoke(argv, request, cwd, timeout)
        )
    except OSError as exc:
        info["call"] = "not_started"
        # A configured path that does not exist or is not a program.
        raise _NotStartedError("no_" + _harness()) from exc
    info["call"] = "killed" if result[0] is None else "finished"
    return result


def _remove(directory: Path, info: dict[str, Any]) -> None:
    """Delete the call's temporary directory. On Windows a process killed a moment
    ago still holds it, so it is tried for two seconds. A failure is noted and
    never replaces the result of the call."""
    for attempt in range(10):
        try:
            shutil.rmtree(directory)
            info.pop("cleanup_error", None)
            return
        except OSError as exc:
            info["cleanup_error"] = type(exc).__name__
            if attempt < 9:
                time.sleep(0.2)


def _ask(
    binary: str,
    reviewer: Reviewer,
    add_dirs: Sequence[Path],
    request: str,
    cwd: Path,
    timeout: float,
    info: dict[str, Any],
    route: Route | None = None,
) -> list[Any]:
    """One reviewer call. Codex reviews the supplied diff without loading the
    user's or the project's configuration; `route` carries over the provider."""
    name = _harness()
    info["harness"] = name
    if name == "claude":
        argv = reviewer_argv(binary, reviewer, add_dirs)
        result = _start(argv, request, cwd, timeout, info)
        return _read_answer(*result, info)
    route = route or codex_provider.resolve()
    info["provider"] = route.describe()
    model = choose_model(reviewer, route).model
    directory: Path | None = None
    try:
        try:
            directory = Path(tempfile.mkdtemp(prefix="relay-review-"))
            schema = directory / "schema.json"
            schema.write_text(json.dumps(FINDINGS_SCHEMA), encoding="utf-8")
        except OSError as exc:
            info["call"] = "not_started"
            raise _NotStartedError("temp_dir") from exc
        answer = directory / "answer.json"
        argv = [
            str(Path(binary).resolve()) if Path(binary).is_file() else binary,
            "exec",
            "--json",  # events on stdout: the last one names the tokens
            "--ignore-user-config",
            "--disable",
            "hooks",
            "--disable",
            "apps",
            "--disable",
            "shell_tool",
            # Their calls and tokens are in neither the cap nor `usage`.
            "--disable",
            "multi_agent",
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-c",
            'approval_policy="never"',
            *route.args,
            "--output-schema",
            str(schema),
            "-o",
            str(answer),
        ]
        if model:
            argv.extend(["--model", model])
        code, out, _ = _start(
            [*argv, "-"], request, directory, timeout, info, route.env
        )
        info["exit_code"] = code
        info["usage"] = usage.from_codex(out)
        if code is None:
            raise _ReviewFailedError("timeout")
        if code:
            # Codex stderr can echo the prompt and tool responses.
            raise _ReviewFailedError("exit_code")
        try:
            data = json.loads(answer.read_bytes())
        except (OSError, ValueError):
            raise _ReviewFailedError("invalid_output") from None
        items = data.get("findings") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise _ReviewFailedError("invalid_output")
        return items
    finally:
        if directory is not None:
            _remove(directory, info)


def _error_text(out: str) -> str | None:
    """What a failed `claude -p` says about itself, such as a missing login."""
    try:
        answer = json.loads(out)
    except ValueError:
        return None
    text = answer.get("result") if isinstance(answer, dict) else None
    if not isinstance(text, str) or not text.strip() or not answer.get("is_error"):
        return None
    return notices.brief(text)[:ERROR_TEXT_CHARS]


def _read_answer(
    code: int | None, out: str, err: str, into: dict[str, Any]
) -> list[Any]:
    """The findings list of a finished call. Fills `exit_code`, `stderr_tail`,
    `subtype`, `permission_denials`, `cost_usd` and `usage` of `into` as far as the
    answer goes (a useless answer was paid for too); raises
    `_ReviewFailedError` (`timeout`, `exit_code`, `invalid_output`)."""
    into["exit_code"] = code
    if code is None:
        raise _ReviewFailedError("timeout")
    if code != 0:
        into["stderr_tail"] = redact.redact(err)[-STDERR_TAIL_CHARS:]
        into["detail"] = _error_text(out)
        raise _ReviewFailedError("exit_code")
    try:
        parsed = json.loads(out)
    except ValueError:
        raise _ReviewFailedError("invalid_output") from None
    if not isinstance(parsed, dict):
        raise _ReviewFailedError("invalid_output")
    into["subtype"] = parsed.get("subtype")
    into["usage"] = usage.from_claude(parsed)
    cost = parsed.get("total_cost_usd")
    if isinstance(cost, int | float) and not isinstance(cost, bool):
        into["cost_usd"] = cost
    structured = parsed.get("structured_output")
    items = structured.get("findings") if isinstance(structured, dict) else None
    if parsed.get("is_error") or not isinstance(items, list):
        raise _ReviewFailedError("invalid_output")
    denials = parsed.get("permission_denials")
    into["permission_denials"] = len(denials) if isinstance(denials, list) else 0
    return items


@dataclass(frozen=True)
class ReviewerCall:
    """What one `call_reviewer` gave: `reason` is None when the reviewer answered,
    else the `reviews.jsonl` reason (`config`, `no_claude`, `timeout`,
    `exit_code`, `invalid_output` and so on). `findings` are as the reviewer
    returned them, not checked against a window (paths, event ids, severity
    threshold), with every string masked by `redact`."""

    reason: str | None
    findings: list[dict[str, Any]]
    model: str | None
    exit_code: int | None
    subtype: str | None
    permission_denials: int | None
    cost_usd: float | None
    stderr_tail: str | None


def _masked(value: Any) -> Any:
    if isinstance(value, str):
        return redact.redact(value)
    if isinstance(value, list):
        return [_masked(v) for v in value]
    if isinstance(value, dict):
        return {k: _masked(v) for k, v in value.items()}
    return value


def call_reviewer(
    request: str,
    reviewer: Reviewer,
    *,
    cwd: Path,
    add_dirs: Sequence[Path] = (),
    timeout: float | None = None,
    binary: str | None = None,
) -> ReviewerCall:
    """One reviewer call outside the relay, for measurement: the
    arguments of `reviewer_argv`, the request on stdin, `REVIEWER_ENV` set, the
    process tree killed at `timeout` (default `store.review_timeout()`). It
    touches no store: no lock, no row, no cap, no finding stored. Reviewers are
    loaded as the relay does, `reviewers.load(repo_root)` (the built-in
    `default` when there are no agent files), and picked with `reviewers.select`
    or by name; the request is built with `build_request` from `goal_text`,
    `events_text` and the diff. `binary` defaults to `LIVE_AGENT_REVIEW_CLAUDE`, then
    `claude` on PATH."""
    info: dict[str, Any] = {}
    model: str | None = None
    items: list[Any] = []
    reason: str | None = None
    try:
        _harness()
        reviewers.check_env()
        route = reviewer_route()
        model = choose_model(reviewer, route).shown()
        if not reviewers.MODEL_PATTERN.fullmatch(model):
            raise reviewers.ConfigError(f"model {model!r} is not a model name")
        found = binary or _binary()
        if not found:
            raise _ReviewFailedError("no_" + _harness())
        left = review_timeout() if timeout is None else timeout
        items = _ask(found, reviewer, add_dirs, request, cwd, left, info, route)
    except reviewers.ConfigError:
        reason = "config"
    except _ReviewFailedError as failure:
        reason = failure.reason
    return ReviewerCall(
        reason=reason,
        findings=[_masked(i) for i in items if isinstance(i, dict)]
        if reason is None
        else [],
        model=model,
        exit_code=info.get("exit_code"),
        subtype=info.get("subtype"),
        permission_denials=info.get("permission_denials"),
        cost_usd=info.get("cost_usd"),
        stderr_tail=info.get("stderr_tail"),
    )


# -- findings ----------------------------------------------------------------


_LINE_SUFFIX = re.compile(r":\d+(?:[:-]\d+)?$")


def _in(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _resolve_named(name: str, repo_root: Path, copies: list[Path]) -> Path | None:
    """The absolute path a reviewer named, if it is under the store root or a
    working copy of the window; else None. A relative name is relative to a
    working copy (the diff names them): the copies are tried in order and the
    store root last, since a linked copy lies inside it and holds the same names."""
    raw = Path(name)
    options = (
        [raw] if raw.is_absolute() else [*(c / raw for c in copies), repo_root / raw]
    )
    existing = next((o for o in options if o.exists()), None)
    if existing is None:
        # The model may name a line ("calc.py:12", "calc.py:12:4", "calc.py:12-20")
        # although the request asks for a bare path. A name that exists as it is
        # is never cut; a drive letter ("C:") is not a run of digits at the end.
        bare = _LINE_SUFFIX.sub("", name)
        if bare and bare != name:
            return _resolve_named(bare, repo_root, copies)
    chosen = existing or options[0]
    resolved = chosen.resolve()
    if _in(resolved, repo_root) or any(_in(resolved, c) for c in copies):
        return resolved
    return None


def _same_down_to(path: Path, reviewed: list[str], last: int) -> bool:
    """Whether the file still begins with the reviewed lines up to `last` and
    its margin, so that the line numbers up to `last` name the same lines in
    both states."""
    now = line_hashes(path)
    if now is None or now == reviewed:
        return now is not None
    end = last + PLACE_MARGIN
    return last <= len(reviewed) and now[:end] == reviewed[:end]


def _make_finding(
    raw: Any,
    session_id: str,
    repo_root: Path,
    copies: list[Path],
    fingerprints: dict[str, str | None],
    hashed: dict[str, list[str]],
    kept: dict[str, dict[str, list[str]]],
    process_started: float,
    known_ids: set[str],
    row: dict[str, Any],
    stored_at: float,
    reviewer: str,
) -> Finding:
    """The finding of one answer item; the line hashes of a file outside the
    window go into `kept` under the finding's id."""
    if not isinstance(raw, dict):
        raise TypeError("finding is not an object")
    message, evidence, name = raw["message"], raw["evidence"], raw.get("file")
    if not isinstance(message, str) or not isinstance(evidence, str):
        raise TypeError("message and evidence must be strings")
    ids = raw.get("evidence_event_ids") or []
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise TypeError("evidence_event_ids must be a list of strings")
    known = [i for i in ids if i in known_ids]
    row["unknown_evidence_ids"] += len(ids) - len(known)
    if name is not None and not isinstance(name, str):
        raise TypeError("file must be a string or null")
    file: str | None = None
    revision: str | None = None
    finding_id = uuid.uuid4().hex
    changed_meanwhile = False
    lines = clean_lines(raw.get("lines"))
    resolved = _resolve_named(name, repo_root, copies) if name else None
    if resolved is None:
        lines = None
    else:
        file = (
            resolved.relative_to(repo_root).as_posix()
            if _in(resolved, repo_root)
            else str(resolved)
        )
        key = str(resolved)
        if key in fingerprints:
            revision = fingerprints[key]
            # The reviewer read the file during its call: its lines describe
            # the hashed state only while the file is the same down to them.
            if lines is not None and (
                key not in hashed or not _same_down_to(resolved, hashed[key], lines[-1])
            ):
                lines = None
        else:
            revision, now = file_snapshot(resolved)
            if revision is not None and now is not None:
                kept[finding_id] = {key: now}
                changed_meanwhile = resolved.stat().st_mtime > process_started
    return Finding(
        id=finding_id,
        session_id=session_id,
        severity=Severity(raw["severity"]),
        category=Category(raw["category"]),
        # The reviewer may have read a secret file and quoted it.
        message=redact.redact(message),
        evidence=redact.redact(evidence),
        evidence_event_ids=tuple(known),
        file=file,
        revision=revision,
        lines=lines if revision is not None else None,
        review_id=str(row["review_id"]),
        ts=stored_at,
        reviewer=reviewer,
        changed_during_review=changed_meanwhile,
    )


# -- the run -----------------------------------------------------------------


def _log_error(repo_root: Path, prefix: str, detail: str = "") -> None:
    """One line of `review-errors.log`: `prefix` (the relay's own review or session
    id, written as it is, so that the line matches a `reviews.jsonl` row), then
    `detail` (an exception or a message of any origin, masked by `redact`)."""
    try:
        log = repo_root / STORE_DIR / ERROR_LOG
        log.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        line = f"{stamp} {prefix}: {redact.redact(detail)[:500]}"
        append_bytes(log, f"{line}\n".encode())
    except Exception:
        return


def _window(
    store: Store, session_id: str, boundary: str | None, upto: str
) -> tuple[list[Event], list[Event]]:
    """(events of the session up to `upto`, the part after `boundary`)."""
    everything = store.events(session_id)
    ids = [e.id for e in everything]
    if upto not in ids:
        raise _ReviewFailedError("error:UnknownEventError")
    end = ids.index(upto) + 1
    start = 0
    if boundary is not None:
        if boundary not in ids:
            raise _ReviewFailedError("error:UnknownEventError")
        start = ids.index(boundary) + 1
    return everything[:end], everything[start:end]


def _changed(window: list[Event], repo_root: Path) -> list[Path]:
    """The files changed in the window, each once, in the order of the events."""
    seen: dict[Path, None] = {}
    for event in window:
        if not triggers.is_code_change(event):
            continue
        for name in triggers.changed_paths(event):
            if is_secret_file(Path(name).name):
                continue
            path = Path(name)
            seen[(path if path.is_absolute() else repo_root / path).resolve()] = None
    return list(seen)


def _gather(
    files: list[Path], deadline: _Deadline, unread: dict[Path, str]
) -> tuple[dict[Path, list[Path]], list[Path]]:
    """`files` grouped by working copy; the rest by path. What git cannot place or
    judge goes into `unread`."""
    cache: dict[Path, Path | None] = {}
    copies: dict[Path, list[Path]] = {}
    outside: list[Path] = []
    broken: dict[Path, str] = {}
    for path in files:
        if path.parent not in broken:
            try:
                top = _copy_root(path, cache, deadline)
            except _RefusedError as refusal:
                broken[path.parent] = refusal.detail
        if path.parent in broken:
            unread[path] = broken[path.parent]
            continue
        if top is None or not _in(path, top):
            outside.append(path)
        else:
            copies.setdefault(top, []).append(path)
    for top in list(copies):
        kept = _not_ignored(top, copies[top], deadline, unread)
        if kept:
            copies[top] = kept
        else:
            del copies[top]
    return copies, outside


def _not_ignored(
    top: Path, files: list[Path], deadline: _Deadline, unread: dict[Path, str]
) -> list[Path]:
    """`files` without those git ignores (`check-ignore` does not name a tracked
    file; exit code 1 is "none ignored"). A file git cannot judge goes into `unread`:
    an ignored file must not be sent."""
    rels = [f.relative_to(top).as_posix() for f in files]
    refused: dict[str, str] = {}

    def judge(some: list[str]) -> str:
        return _git(
            ["check-ignore", "-z", "--stdin"],
            top,
            deadline,
            stdin="".join(f"{r}\0" for r in some),
            ok_codes=(0, 1),
            literal=False,
        )

    ignored = set("".join(_apart(judge, rels, refused)).split("\0"))
    unread.update({top / rel: why for rel, why in refused.items()})
    return [
        f
        for f, r in zip(files, rels, strict=True)
        if r not in ignored and r not in refused
    ]


def working_copy_diff(
    top: Path, files: list[Path], first_ts: float, *, timeout: float = 300.0
) -> tuple[str, str | None, list[Path]]:
    """Public entry for measurement: the diff of `files` (absolute, inside
    the working copy `top`) as a review builds it for one copy: files git
    ignores left out, generated files as a line count, the base the last commit
    before `first_ts`. Returns (diff, base or None, the files kept).
    `TimeoutError` when git runs past `timeout` seconds, `DiffError` when a file
    cannot be read: a measurement needs all of them."""
    deadline = _Deadline(time.time() + timeout)
    unread: dict[Path, str] = {}
    try:
        kept = _not_ignored(top, files, deadline, unread)
        diff, base, _ = _copy_diff(
            top, kept, first_ts, MAX_DIFF_CHARS, deadline, unread
        )
    except DiffError:
        raise
    except _ReviewFailedError as failure:
        raise TimeoutError(failure.reason) from None
    if unread:
        raise DiffError(next(iter(unread.values())))
    return diff, base, kept


@dataclass
class _Window:
    """What every reviewer call of one review shares."""

    rule: str | None
    everything: list[Event]
    goal: str
    events_text: str
    diff: str
    outside: list[Path]
    unread: list[Path]
    readable: list[Path]
    copies: list[Path]
    # Paths for `reviewers.select`: relative to their own working copy, or
    # absolute for a file outside any repo.
    match_paths: list[str]
    add_dirs: list[Path]
    # Files whose line hashes the store kept (keys of `fingerprints`).
    hashed: dict[str, list[str]]


def _prepare(
    store: Store,
    repo_root: Path,
    session_id: str,
    lock: dict[str, Any],
    process_started: float,
    deadline: _Deadline,
    common: dict[str, Any],
) -> _Window | None:
    """Window, diff and fingerprints, once for all calls; None when there is
    nothing to review (the caller records `skipped`, with `common["skip"]` as the
    reason). `DiffError` when files of the window could not be read and there is no
    diff of others: the window then waits."""
    upto = str(lock["upto"])
    boundary = lock.get("boundary")
    everything, window = _window(store, session_id, boundary, upto)
    changed = _changed(window, repo_root)
    first_ts = window[0].ts if window else process_started
    since = {
        Path(item["file"]): float(item["since"])
        for item in put_off(store.reviews(session_id))
        if os.path.exists(item["file"])
    }
    again = [p for p in since if p not in changed]
    unread: dict[Path, str] = {}
    copies, outside = _gather(changed + again, deadline, unread)
    files = [p for group in copies.values() for p in group] + outside
    snapshots = {str(p): file_snapshot(p) for p in files}
    common["fingerprints"] = {k: v[0] for k, v in snapshots.items()}
    diff = ""
    budget = MAX_DIFF_CHARS
    for top, group in copies.items():
        text = ""
        # The window's own files first, always: they give the copy its base.
        starts = {first_ts: [p for p in group if p not in since]}
        for path in group:
            if path in since:
                starts.setdefault(since[path], []).append(path)
        for start, files_of in starts.items():
            try:
                part, base, head = _copy_diff(
                    top, files_of, start, budget, deadline, unread
                )
            except _RefusedError as refusal:
                unread.update(dict.fromkeys(files_of, refusal.detail))
                continue
            text += part
            # One element per working copy, in the order of the diff; a dict, so
            # a snapshot key can join it later without changing the format.
            if start == first_ts:
                common["copies"].append({"top": str(top), "base": base, "head": head})
        if text:
            diff += f"### Working copy {top}\n{text}\n"
            budget = max(0, MAX_DIFF_CHARS - len(diff))
    common["unread"] = [
        {"file": str(p), "why": why, "since": since.get(p, first_ts)}
        for p, why in unread.items()
    ]
    if not diff.strip():
        for path in changed:
            if path in unread:
                raise DiffError(unread[path])
    if unread:
        first = f"{len(unread)} not read, first: {next(iter(unread.values()))}"
        _log_error(repo_root, f"review {common['review_id']}", first)
    rule = lock.get("trigger_rule")
    if not diff.strip() and (not window or rule != "R4"):
        if outside and not copies:
            common["skip"] = "no_repo"
        return None
    if not diff.strip():
        diff = "(no diff: review of the process)"
    common["diff_cut"] = len(diff) > MAX_DIFF_CHARS
    hashes = {k: v[1] for k, v in snapshots.items() if v[0] and v[1] is not None}
    hashed: dict[str, list[str]] = {}
    try:
        store.save_line_hashes(session_id, str(common["review_id"]), hashes)
        hashed = hashes
    except (OSError, ValueError) as exc:
        _log_error(repo_root, f"review {common['review_id']}", f"line hashes: {exc!r}")
    # The reviewer's cwd is the store root; in dontAsk mode it cannot read
    # outside it, so each working copy of the window outside it is added.
    root = repo_root.resolve()
    return _Window(
        rule=rule,
        everything=everything,
        goal=goal_text(everything),
        events_text=events_text(window),
        diff=diff,
        outside=outside,
        unread=list(unread),
        readable=[p for p in files if p not in unread and os.path.exists(p)],
        copies=list(copies),
        match_paths=[
            p.relative_to(top).as_posix()
            for top, group in copies.items()
            for p in group
        ]
        + [p.as_posix() for p in outside],
        add_dirs=[top for top in copies if not _in(top, root)],
        hashed=hashed,
    )


def _call_reviewer(
    store: Store,
    repo_root: Path,
    session_id: str,
    reviewer: Reviewer,
    shared: _Window,
    process_started: float,
    deadline: _Deadline,
    row: dict[str, Any],
    route: Route | None,
) -> None:
    """One reviewer call and its findings; fills `row`, raises on failure."""
    cap_used = triggers.calls_in_turn(store.reviews(session_id), row.get("turn"))
    if cap_used >= triggers.max_reviews(triggers.load_mode(repo_root)):
        row["outcome"], row["reason"] = "skipped", "cap"
        return
    binary = _binary()
    choice = choose_model(reviewer, route)
    row["binary"], row["model"] = binary, choice.shown()
    row["model_note"] = choice.note
    if not binary:
        raise _ReviewFailedError("no_" + _harness())
    # Read at each call: what the earlier reviewers of this review stored is
    # "already reported" for the next one, which then does not repeat it.
    request = build_request(
        goal=shared.goal,
        rule=shared.rule,
        events_text=shared.events_text,
        diff=shared.diff,
        outside=shared.outside,
        readable=shared.readable,
        reported=_reported_text(store, session_id),
        unread=shared.unread,
        reviewer=reviewer,
    )
    # A call that has no time left is not made, and its request is not kept.
    left = min(review_timeout(), deadline.remaining())
    if store.debug_enabled():
        # Debug mode only: keep what the reviewer sees, secrets masked. A failed
        # save is logged and the review goes on.
        try:
            store.save_request(
                session_id, str(row["review_id"]), reviewer.name, debug_copy(request)
            )
            row["request_saved"] = True
        except (OSError, ValueError) as exc:
            _log_error(
                repo_root,
                f"review {row['review_id']}",
                f"request of {reviewer.name} not saved: {exc}",
            )
    # From here on the call counts against the cap, whatever becomes of it: in this
    # row, or in the row of the lock if this process dies.
    row["model_called"] = True
    store.mark_call(session_id, str(row["review_id"]), reviewer.name)
    try:
        items = _ask(
            binary, reviewer, shared.add_dirs, request, repo_root, left, row, route
        )
    except _NotStartedError:
        row["model_called"] = False
        raise
    accepted: list[Finding] = []
    kept: dict[str, dict[str, list[str]]] = {}
    known_ids = {e.id for e in shared.everything}
    stored_at = time.time()
    for raw in items:
        try:
            found = _make_finding(
                raw,
                session_id,
                repo_root.resolve(),
                shared.copies,
                row["fingerprints"],
                shared.hashed,
                kept,
                process_started,
                known_ids,
                row,
                stored_at,
                reviewer.name,
            )
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            row["rejected"] += 1
            continue
        if reviewers.severity_rank(found.severity) < reviewers.severity_rank(
            reviewer.min_severity
        ):
            row["below_threshold"] += 1
        else:
            accepted.append(found)
    for finding in accepted:
        if finding.lines is not None and finding.id in kept:
            try:
                store.save_line_hashes(session_id, finding.id, kept[finding.id])
            except (OSError, ValueError) as exc:  # judged by the whole file then
                _log_error(
                    repo_root, f"review {row['review_id']}", f"line hashes: {exc!r}"
                )
    store.add_findings(accepted)
    row["findings"] = len(accepted)
    row["findings_ready"] = time.time()
    row["outcome"] = "ok"


def _new_row(common: dict[str, Any], reviewer: str | None) -> dict[str, Any]:
    """A row for one call: the shared keys, then this call's own."""
    return {
        **common,
        "reviewer": reviewer,
        "findings_ready": None,
        "finished": None,
        "events_during": None,
        "outcome": "failed",
        "reason": None,
        "detail": None,
        "model_called": False,
        "findings": 0,
        "below_threshold": 0,
        "rejected": 0,
        "unknown_evidence_ids": 0,
        "request_saved": False,
        "binary": None,
        "model": None,
        "model_note": None,
        "call": None,
        "exit_code": None,
        "permission_denials": None,
        "cost_usd": None,
        "usage": None,
    }


def _append_row(
    store: Store, session_id: str, lock: dict[str, Any], row: dict[str, Any]
) -> None:
    """Close `row` at this moment and append it."""
    row["finished"] = time.time()
    try:
        ids = [e.id for e in store.events(session_id)]
        if lock.get("upto") in ids:
            row["events_during"] = len(ids) - ids.index(lock["upto"]) - 1
    except Exception:
        pass
    holder = store.read_review_lock(session_id)
    if holder is None or holder.get("review_id") != row["review_id"]:
        # Taken for abandoned and reclaimed (maybe another review runs now):
        # this row must not move the boundary back.
        row["lock_lost"] = True
    store.append_review(session_id, row)


def _fail(row: dict[str, Any], failure: BaseException, repo_root: Path) -> None:
    if isinstance(failure, _ReviewFailedError):
        row["outcome"], row["reason"] = "failed", failure.reason
        if isinstance(failure, DiffError):
            row["detail"] = failure.detail
            _log_error(repo_root, f"review {row['review_id']}", failure.detail)
    else:
        row["outcome"], row["reason"] = "failed", f"error:{type(failure).__name__}"
        _log_error(
            repo_root,
            f"review {row['review_id']}",
            f"{type(failure).__name__}: {failure}",
        )


def _extend_deadline(
    store: Store,
    repo_root: Path,
    session_id: str,
    lock: dict[str, Any],
    started_at: float,
    deadline: _Deadline,
    calls: int,
) -> None:
    """Room for `calls` reviewer calls: the lock's `deadline` and ours move to
    `locked_ts` + timeout x calls (`calls=1` at the start takes the lock over
    from the starter's start deadline). If the lock cannot be written, ours
    moves no later than what the lock says: running past it would let a hook
    take a live review for dead and start a second one. A lock that is no
    longer ours (or cannot be read) ends ours now: nothing more starts."""
    wanted = started_at + review_timeout() * calls
    review_id = str(lock["review_id"])
    try:
        done = store.extend_review_lock(session_id, review_id, wanted)
    except OSError:
        done = False
    if done:
        deadline.at = wanted
        return
    _log_error(repo_root, f"review {review_id}", "the lock deadline was not extended")
    try:
        held = store.read_review_lock(session_id)
    except OSError:
        held = {}
    if not held or held.get("review_id") != review_id:
        deadline.at = min(deadline.at, time.time())
        return
    kept = held.get("deadline")
    if isinstance(kept, int | float) and not isinstance(kept, bool):
        deadline.at = min(deadline.at, float(kept))


def debug_copy(request: str) -> str:
    """What debug mode keeps of a request: masked once more, under a head that says
    how it differs from what was sent, without the values."""
    copy, more = redact.redact_counted(request)
    found = ", ".join(f"{kind} {more[kind]}" for kind in sorted(more))
    return (
        "[Live Agent Review debug copy. This is not the exact request: a wider mask "
        "was put over this copy, so a secret hidden here may have been sent as it is. "
        f"Masked only in this copy: {found or 'nothing more'}.]\n\n{copy}"
    )


def _run_calls(
    store: Store,
    repo_root: Path,
    session_id: str,
    lock: dict[str, Any],
    process_started: float,
    started_at: float,
    deadline: _Deadline,
    common: dict[str, Any],
) -> list[dict[str, Any]]:
    """The rows of one review that has a window; each is appended as it ends."""
    shared = _prepare(
        store, repo_root, session_id, lock, process_started, deadline, common
    )
    if shared is None:
        row = _new_row(common, None)
        row["outcome"], row["reason"] = "skipped", row.pop("skip", "empty")
        _append_row(store, session_id, lock, row)
        return [row]
    try:
        route = reviewer_route(
            _worker(store, session_id), session=store.session_dir(session_id)
        )
        found = _check_reviewers(repo_root, route)
    except (reviewers.ConfigError, OSError) as exc:
        _log_error(repo_root, f"review {common['review_id']}", str(exc))
        row = _new_row(common, None)
        row["outcome"], row["reason"] = "failed", "config"
        row["detail"] = notices.brief(exc)
        _append_row(store, session_id, lock, row)
        return [row]
    chosen = reviewers.select(found, str(shared.rule), shared.match_paths)
    if not chosen:
        row = _new_row(common, None)
        row["outcome"], row["reason"] = "skipped", "no_reviewer"
        _append_row(store, session_id, lock, row)
        return [row]
    _extend_deadline(
        store, repo_root, session_id, lock, started_at, deadline, len(chosen)
    )
    rows: list[dict[str, Any]] = []
    for reviewer in chosen:
        row = _new_row(common, reviewer.name)
        try:
            _call_reviewer(
                store,
                repo_root,
                session_id,
                reviewer,
                shared,
                process_started,
                deadline,
                row,
                route,
            )
        except Exception as failure:
            _fail(row, failure, repo_root)
        _append_row(store, session_id, lock, row)
        if row["model_called"]:
            store.mark_call(session_id, str(row["review_id"]), None)
        rows.append(row)
    return rows


def _release_own_lock(store: Store, session_id: str, review_id: str) -> bool:
    """Remove our lock; True when it is no longer ours (removed, foreign or
    gone). On Windows a reader can hold the file: up to three tries, 0.05 s
    apart, as in `Store.extend_review_lock`. False: it is still ours (or
    unreadable), so nobody may decide about a next review from here."""
    for attempt in range(3):
        try:
            store.release_review_lock(session_id, review_id)
        except OSError:
            pass
        try:
            held = store.read_review_lock(session_id)
        except OSError:
            held = {}
        if held is None or (held and held.get("review_id") != review_id):
            return True
        if attempt < 2:
            time.sleep(0.05)
    return False


def run(repo_root: Path, session_id: str, review_id: str | None = None) -> int:
    process_started = time.time()
    store = Store(repo_root)
    manual = review_id is None
    if review_id is None:
        events = store.events(session_id)
        if not events:
            return 0
        trigger = events[-1]
        review_id = uuid.uuid4().hex
        rows = store.reviews(session_id)
        lock: dict[str, Any] = {
            "review_id": review_id,
            "trigger_event_id": trigger.id,
            "trigger_ts": trigger.ts,
            "trigger_rule": "cli",
            "boundary": boundary_of(rows),
            "upto": trigger.id,
            "locked_ts": time.time(),
            "source": "cli",
            "turn": triggers.turn_of(trigger, events, rows),
        }
        store.reclaim_stale_lock(session_id)
        if not store.acquire_review_lock(session_id, lock):
            _log_error(repo_root, f"review {session_id}", "a review is already running")
            return 1
    else:
        found = store.read_review_lock(session_id)
        if not found or found.get("review_id") != review_id:
            _log_error(repo_root, f"review {session_id}", f"lock is not {review_id}")
            return 1
        lock = found
    common: dict[str, Any] = {
        "review_id": review_id,
        "source": lock.get("source"),
        "trigger_event_id": lock.get("trigger_event_id"),
        "trigger_ts": lock.get("trigger_ts"),
        "trigger_rule": lock.get("trigger_rule"),
        "boundary": lock.get("boundary"),
        "upto": lock.get("upto"),
        "locked_ts": lock.get("locked_ts"),
        "turn": lock.get("turn"),
        "process_started": process_started,
        "fingerprints": {},
        "copies": [],
        "unread": None,
        "diff_cut": False,
    }
    locked_ts = lock.get("locked_ts")
    started_at = (
        float(locked_ts)
        if isinstance(locked_ts, int | float) and not isinstance(locked_ts, bool)
        else process_started
    )
    deadline = _Deadline(started_at + review_timeout())
    failed = False
    try:
        try:
            # Take the lock over: the starter's short start deadline gives way
            # to ours before any git work, so a slow preparation is not taken
            # for a dead review.
            _extend_deadline(
                store, repo_root, session_id, lock, started_at, deadline, 1
            )
            rows = _run_calls(
                store,
                repo_root,
                session_id,
                lock,
                process_started,
                started_at,
                deadline,
                common,
            )
            failed = any(row["outcome"] == "failed" for row in rows)
        except Exception as failure:
            # The shared part (window, git) broke: one row, no reviewer named.
            row = _new_row(common, None)
            _fail(row, failure, repo_root)
            _append_row(store, session_id, lock, row)
            failed = True
    finally:
        released = _release_own_lock(store, session_id, review_id)
    if released and not manual:
        try:
            triggers.start_review_after(store, session_id)
        except Exception as failure:
            _log_error(repo_root, f"review {review_id}", f"next review: {failure!r}")
    return 1 if failed else 0
