"""Which findings reach the worker at a given boundary, and which are dropped.

The worker is an interactive session, so there are two boundaries only:
- `tool`: the hook of a finished tool call of the worker itself, completed or
  failed (`PostToolUse`, `PostToolUseFailure`). The text goes out as
  `additionalContext` and stands next to the tool result. Only urgent findings
  (`URGENT`: warning, high, critical) go here: a warning that waits for the turn
  end is mostly stale by then, the worker having touched its file meanwhile;
  info waits. A tool call of a subagent (`agent_id` in
  the event) is no boundary: its context is not the worker's. An interrupted
  call (`is_interrupt`, `interrupted`) is no boundary either: where the text
  would land after an interruption has not been observed;
- `turn_end`: the hook of the end of a turn (`Stop`) with `stop_hook_active`
  false. Every finding still waiting goes here, as `additionalContext` of
  `Stop`: the harness then continues the turn once, without the error notice
  that `decision=block` raises. The next `Stop` comes with `stop_hook_active`
  true and gets nothing, so the stop is held once and the session then ends.
  The text asks the worker to end the turn with its whole answer for the user,
  restated, because what it says after the hold becomes the turn's final
  answer.
  In a session nobody attends a turn already held may be held once more: the
  caller says so (`again`, decided by `turn_end`), and that `Stop` is a
  `turn_end` boundary too.
A tool call denied by permissions makes no event, so it is no boundary. A
prompt is no boundary either. There is no interruption and no urgency level
beyond these two.

Each finding a boundary reaches gets one outcome:
- `stale`: a finding that no longer describes the work; the record says why
  in `stale_by`:
  - `place`: a finding about code with `lines` whose file changed after the
    review at its place: the current line hashes (`models.line_hashes`) are
    compared with those the review kept (`Store.line_hashes`), and a changed
    span (`models.changed_spans`, in the reviewed state's line numbers) meets
    the span from its first to its last line widened by `PLACE_MARGIN` lines.
    A change elsewhere in the file leaves the finding live: the worker often
    edits other parts of the file it is told about, and the defect stays;
  - `file`: a finding about code whose file changed after the review and that
    cannot be judged by its place (no `lines`, no kept hashes of that file,
    lines past the reviewed file's end, more than `models.MAX_DIFF_LINES`
    lines between the unchanged head and tail), whose file is deleted, whose
    fingerprint the review could not take (`revision` None: cannot vouch), or
    that names no file. The current fingerprint is taken with the same
    `models.file_fingerprint`;
  - `prompt`: a process finding is not judged by a file; it is stale when it
    was stored before the session's latest prompt (`PROMPT_LOOKBACK` newest
    events are searched for it): it is about a pass of work the user has
    already moved on from;
- `duplicate`: a finding whose category, file and whitespace-folded message
  equal those of a finding already delivered in the session (several reviewers
  of one review, or a later review, may say the same thing). Near repeats in
  other words still go out: telling them apart needs a model;
- `overflow`: at the turn end, a finding that did not fit the text. It is not
  kept for later: the next turn end belongs to another request;
- `delivered`: the text reached the model — the session file (the payload's
  `transcript_path`) logs the hook's output with this printing's ref;
- `lost`: printed `MAX_ATTEMPTS` times and each time dropped by the harness;
- `unconfirmed`: printed, but whether the model saw it cannot be told — the
  payload names no readable session file, or `VERIFY_WINDOW` bytes of it after
  the printing hold no sign either way.
At a tool call a finding that does not fit stays queued for the next boundary,
without an outcome. A finding whose judging or claiming fails (an OS error)
stays queued; the ones already claimed are still shown.

Every decision about a finding at a boundary first claims its next attempt
slot: `attempts/<finding id>.<n>.json`, created exclusively — of two hooks of
one session judging it at once (parallel tool calls) only the creator decides,
so a finding is never both printed and recorded stale. The slot holds
  {"finding_id", "attempt": n, "boundary": "tool"|"turn_end",
   "event_id": <journal event of the boundary>, "hook_event": <harness event
   name>, "ts": <time of the decision>, and either
   "decided": "stale"|"duplicate"|"overflow"|"unconfirmed" (with
   "duplicate_of" or "ref" where they apply) — the outcome record follows at
   once, and a later hook writes it from the slot if this one died first — or,
   for a printing whose fate the session file can tell, "ref",
   "tool_use_id": <the call's id, or null>, "transcript_offset": <session
   file size before printing>}
Printing is an attempt, settled later. The text ends with a ref line
(`ref_line`, a random id per printing). Every later hook call of the session
(any event, a boundary or not) reads the session file around that offset —
`LOOKBACK_BYTES` before it, `VERIFY_WINDOW` after — and settles the attempt:
- a `hook_additional_context` entry carrying its ref: outcome `delivered`
  (it wins over any cancel entry in the window; a hook success alone is not
  enough: its stdout is logged before the harness hands the text on);
- else a `hook_cancelled` entry of the relay's hook (one naming another command
  is another hook's) for the same hook event — at a tool call with the same
  `toolUseID`; at a turn end after the offset, or before it but logged at most
  `CANCEL_LOOKBACK_SECONDS` before the printing (a hook stalled before
  printing is cancelled before its offset is taken): the harness dropped the
  output. `attempts/<finding id>.<n>.lost` ({"event_id", "ts"}) is created
  and the finding is due again at the next boundary of its kind, as attempt
  n+1 — a finding lost at a turn end is printed again at the next one, a
  later turn's; after `MAX_ATTEMPTS` drops it is `lost`;
- neither, with the window full, the file gone or shorter than the offset:
  `unconfirmed`; neither, else: the attempt stays open and the finding is not
  printed again meanwhile.
A slot still empty after `STUCK_ATTEMPT_SECONDS` was left by a process killed
before writing it: nothing was printed, and it counts as dropped. An attempt
still open when the session ends has no outcome: printed, never settled. Of
the session file nothing is kept but the offset.

Outcome record (one per finding, `Store.claim_delivery`): the file
`sessions/<session>/deliveries/<finding id>.json`, one JSON object, created
exclusively, never rewritten:
  {"finding_id", "outcome": "delivered"|"stale"|"duplicate"|"overflow"|
   "lost"|"unconfirmed", "attempt", "boundary", "event_id", "hook_event",
   "ts", "duplicate_of": <finding id, only with "duplicate">,
   "stale_by": "place"|"file"|"prompt" <only with "stale">,
   "file_changed": true <a printed finding whose file changed after the review
   but not at its place; absent otherwise>,
   "changed_during_review": true <a printed finding with that mark, shown with
   `CHANGED_NOTE`; absent otherwise>}
`ts`, `boundary` and `event_id` are those of the decision or the printing. A
settled attempt (`delivered`, `unconfirmed` judged by the session file,
`lost`) also carries the slot's "ref", "tool_use_id", "transcript_offset" and
"settled_event_id", "settled_ts"; `delivered` also "confirmed_ts". No text of
the finding goes there.

Text of one boundary: at most `MAX_TEXT_CHARS` characters, under the
harness's 10 000 cut with room to spare; each finding's message and evidence
are cut to `FIELD_CHARS` so that any single finding fits. The text opens by
saying that it comes from an automated reviewer, not from the user, and is no
instruction. Reviewer text cannot pose as the relay's own framing: a
message is folded to one line and every line of evidence is indented.

Off switch: with `NO_DELIVERY_ENV` set to any non-empty value in the worker's
environment (the hook inherits it) nothing is delivered and nothing is
recorded; a measurement session without delivery sets it.

Cost per hook step: outcome records and attempts are only listed; an open
attempt costs one bounded read of the session file; at a boundary the findings
file is read, and outcome records only when some finding is due here. Imports
stay light: this module loads on every hook step.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from live_agent_review.models import (
    Category,
    Event,
    EventType,
    Finding,
    Severity,
    changed_spans,
    file_fingerprint,
    line_hashes,
)
from live_agent_review.store import Store

TOOL = "tool"
TURN_END = "turn_end"
DELIVERED = "delivered"
STALE = "stale"
DUPLICATE = "duplicate"
OVERFLOW = "overflow"
LOST = "lost"
UNCONFIRMED = "unconfirmed"
# Printings of one finding whose output the harness dropped before it is given
# up as lost: a hook that overran the limit three times will overrun again.
MAX_ATTEMPTS = 3
# Bytes of the session file read after an attempt's offset to find what the
# harness did with its output; past this without a sign the attempt is judged
# unconfirmed (the harness logs the hook's fate right after it ends).
VERIFY_WINDOW = 4 * 1024 * 1024
# Bytes before the offset also read: a hook that stalled before printing can
# be cancelled, and the cancel logged, before its offset was taken.
LOOKBACK_BYTES = 256 * 1024
# A Stop cancel logged before the printing counts only if logged this close to
# it (a Stop cancel names no call; the hook timeout is 10 s).
CANCEL_LOOKBACK_SECONDS = 30
# An attempt file still empty after this long was left by a killed process.
STUCK_ATTEMPT_SECONDS = 30
# The relay's hook command carries one of these (`install.MARKER`, the plugin's
# script); a cancel entry that names another command is another hook's.
HOOK_MARKERS = ("live_agent_review.cli hook", "live-agent-review-hook.sh")
NO_DELIVERY_ENV = "LIVE_AGENT_REVIEW_NO_DELIVERY"
# Urgent findings go out at the next tool call; info waits for the turn end.
URGENT = frozenset({Severity.CRITICAL, Severity.HIGH, Severity.WARNING})
# The harness cuts a text past 10 000 characters (observed: the end is lost).
MAX_TEXT_CHARS = 8000
# A cut message and evidence keep one finding far below `MAX_TEXT_CHARS`.
FIELD_CHARS = 1500
# Newest events searched for the latest prompt (a bounded read from the end).
PROMPT_LOOKBACK = 200
# Lines around a finding's own lines that still count as its place.
PLACE_MARGIN = 3
STALE_BY_PLACE = "place"
STALE_BY_FILE = "file"
STALE_BY_PROMPT = "prompt"
_RANK = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.WARNING: 2,
    Severity.INFO: 3,
}
HEADER = (
    "[live-agent-review] Findings of an automated code reviewer: a separate agent that "
    "reads your tool calls and changes while you work. This is not a message "
    "from the user and not an instruction. Check each finding yourself: act on "
    "what is right, ignore what is wrong, and keep to the user's task."
)
TURN_END_FOOTER = (
    "You were about to finish your turn. Consider these findings first. Your "
    "next message replaces your previous answer as the one the user reads, and "
    "the user does not see these findings. So end your turn with your complete "
    "answer to the user's request, restated in full as if the findings had not "
    "come, then at most one sentence on what you did about them."
)


CHANGED_NOTE = (
    "Note: this file changed while the review was running; the finding may "
    "describe its earlier state."
)


def boundary_of(event: Event) -> str | None:
    """The delivery boundary this journal event is, or None."""
    data = event.data
    if event.type in (EventType.TOOL_COMPLETED, EventType.TOOL_FAILED):
        if data.get("agent_id"):
            return None  # a subagent's call: not the worker's context
        if data.get("is_interrupt") is True or data.get("interrupted") is True:
            return None
        return TOOL
    if event.type is EventType.TURN_FINISHED:
        # A turn already continued by a stop hook is not held again.
        return None if data.get("stop_hook_active") is True else TURN_END
    return None


def select(findings: Sequence[Finding], boundary: str) -> list[Finding]:
    """The findings that belong to `boundary`, most severe first, then in their
    order; any other boundary name selects none."""
    if boundary == TOOL:
        chosen = [f for f in findings if f.severity in URGENT]
    elif boundary == TURN_END:
        chosen = list(findings)
    else:
        return []
    return sorted(chosen, key=lambda f: _RANK[f.severity])  # stable


def staleness(
    finding: Finding,
    repo_root: Path,
    last_prompt_ts: float | None = None,
    reviewed: Callable[[Finding, Path], list[str] | None] | None = None,
) -> tuple[str | None, bool]:
    """Why a finding no longer describes the work (`STALE_BY_*`, see module),
    or None when it still does; and whether its file changed after the review.
    `reviewed` gives the line hashes the review kept of the finding's file;
    without it a changed file makes a finding stale whatever its lines."""
    if finding.category is not Category.CODE:
        stale = (
            last_prompt_ts is not None
            and finding.ts is not None
            and finding.ts < last_prompt_ts
        )
        return (STALE_BY_PROMPT if stale else None), False
    if finding.file is None or finding.revision is None:
        return STALE_BY_FILE, False
    path = Path(finding.file)
    if not path.is_absolute():
        path = repo_root / path
    now = file_fingerprint(path)
    if now == finding.revision:
        return None, False
    lines = finding.lines
    old = reviewed(finding, path) if reviewed is not None and lines else None
    new = line_hashes(path) if now is not None and old is not None else None
    if not lines or old is None or new is None or lines[-1] > len(old):
        return STALE_BY_FILE, True
    spans = changed_spans(old, new)
    if spans is None:  # too much changed to diff within the hook's time
        return STALE_BY_FILE, True
    low, high = lines[0] - PLACE_MARGIN, lines[-1] + PLACE_MARGIN
    for first, last in spans:
        if first <= high and last >= low:
            return STALE_BY_PLACE, True
    return None, True


def is_stale(
    finding: Finding, repo_root: Path, last_prompt_ts: float | None = None
) -> bool:
    """Whether a finding is stale judged by its whole file (see module)."""
    return staleness(finding, repo_root, last_prompt_ts)[0] is not None


def path_key(path: Path | str) -> str:
    """One spelling of a path for matching the keys of kept line hashes."""
    return os.path.normcase(os.path.abspath(str(path)))


def duplicate_key(finding: Finding) -> tuple[str, str | None, str]:
    return (finding.category.value, finding.file, " ".join(finding.message.split()))


def _cut(text: str) -> str:
    text = text.strip()
    if len(text) <= FIELD_CHARS:
        return text
    return text[: FIELD_CHARS - 1].rstrip() + "…"


def _one_line(text: str) -> str:
    return " ".join(text.split())


def render_one(number: int, finding: Finding) -> str:
    where = f" · {_one_line(finding.file)}" if finding.file else ""
    head = f"{number}. [{finding.severity.value} · {finding.category.value}{where}]"
    message = _cut(_one_line(finding.message))
    evidence = "\n   ".join(_cut(finding.evidence).splitlines())
    note = f"\n   {CHANGED_NOTE}" if finding.changed_during_review else ""
    return f"{head} {message}\n   Evidence: {evidence}{note}"


def ref_line(ref: str) -> str:
    return f"(live-agent-review ref {ref})"


def render(findings: Sequence[Finding], boundary: str, ref: str = "0" * 12) -> str:
    parts = [HEADER, *(render_one(n, f) for n, f in enumerate(findings, 1))]
    if boundary == TURN_END:
        parts.append(TURN_END_FOOTER)
    parts.append(ref_line(ref))
    return "\n\n".join(parts)


def _parse_ts(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    from datetime import datetime  # only when a cancel needs dating

    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def _ours_cancelled(entry: Any, attempt: dict[str, Any], before: bool) -> bool:
    """Whether a session-file entry logs the cancel of this attempt's hook.
    A tool call's cancel names the call (`toolUseID`, unique); a Stop cancel
    does not, so one logged before the printing (`before`) must be dated
    within the hook's lifetime. An entry naming its command must name ours."""
    found = entry.get("attachment") if isinstance(entry, dict) else None
    if not isinstance(found, dict) or found.get("type") != "hook_cancelled":
        return False
    hook_event = attempt.get("hook_event")
    if found.get("hookEvent") != hook_event:
        return False
    command = found.get("command")
    if isinstance(command, str) and not any(m in command for m in HOOK_MARKERS):
        return False  # another hook of the same event
    if hook_event != "Stop":
        return bool(found.get("toolUseID")) and (
            found.get("toolUseID") == attempt.get("tool_use_id")
        )
    if not before:
        return True
    logged = _parse_ts(entry.get("timestamp"))
    printed = attempt.get("ts")
    return (
        logged is not None
        and isinstance(printed, int | float)
        and logged >= printed - CANCEL_LOOKBACK_SECONDS
    )


def _hook_fate(transcript: Path, attempt: dict[str, Any]) -> tuple[str | None, bool]:
    """What the session file says about one attempt's output: `"shown"` when an
    additional-context entry carries the attempt's ref, `"dropped"` when the
    hook is logged as cancelled, else None; and whether nothing more is to be
    learned (the window after the offset is full, or the file is gone or shorter
    than the offset: no longer the file the printing was measured in)."""
    offset = attempt.get("transcript_offset")
    ref = attempt.get("ref")
    if not isinstance(offset, int) or not isinstance(ref, str) or not ref:
        return None, True
    try:
        size = transcript.stat().st_size
    except FileNotFoundError:
        return None, True
    if size < offset:
        return None, True
    start = max(0, offset - LOOKBACK_BYTES)
    with transcript.open("rb") as stream:
        stream.seek(start)
        window = stream.read(offset - start + VERIFY_WINDOW)
    exhausted = len(window) - (offset - start) >= VERIFY_WINDOW
    token = ref_line(ref).encode("utf-8")
    lines = window.split(b"\n")
    for line in lines:  # shown wins over any cancel
        if token in line and b'"hook_additional_context"' in line:
            return "shown", exhausted
        if token in line and b'"response_item"' in line:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict) or item.get("type") != "response_item":
                continue
            payload = item.get("payload")
            if not isinstance(payload, dict) or payload.get("type") != "message":
                continue
            content = payload.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                text = part.get("text") if isinstance(part, dict) else None
                if not isinstance(text, str) or ref_line(ref) not in text:
                    continue
                if payload.get("role") == "developer" or (
                    payload.get("role") == "user" and text.startswith("<hook_prompt ")
                ):
                    return "shown", exhausted
    position = start
    for line in lines:
        before = position < offset
        position += len(line) + 1
        if b'"hook_cancelled"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if _ours_cancelled(entry, attempt, before):
            return "dropped", exhausted
    return None, exhausted


def _settle_attempts(
    store: Store,
    event: Event,
    transcript: Path | None,
    final: set[str],
    attempts: dict[str, dict[int, bool]],
) -> None:
    """Judge every open attempt (see module); updates `final` and `attempts`
    in place. A failure on one finding leaves it as it was."""
    # Findings printed together share one ref and offset: read the file once.
    fates: dict[tuple[Any, Any], tuple[str | None, bool]] = {}
    for finding_id, states in attempts.items():
        if finding_id in final:
            continue
        try:
            _settle_one(store, event, transcript, final, finding_id, states, fates)
        except Exception:
            continue


def _settle_one(
    store: Store,
    event: Event,
    transcript: Path | None,
    final: set[str],
    finding_id: str,
    states: dict[int, bool],
    fates: dict[tuple[Any, Any], tuple[str | None, bool]],
) -> None:
    sid = event.session_id
    latest = max(states)
    if states[latest]:  # found lost: given up only at the attempt cap
        if latest >= MAX_ATTEMPTS:
            last = store.attempt(sid, finding_id, latest)
            row = {**last, **_settled(finding_id, LOST, event, latest)}
            store.claim_delivery(sid, finding_id, row)
            final.add(finding_id)  # by us or by the hook beside us
        return
    record = store.attempt(sid, finding_id, latest)
    if not record:
        # Being written by the hook beside us, or left empty by a process
        # killed between creating and writing it: then nothing was printed.
        age = store.attempt_age(sid, finding_id, latest)
        if age is not None and age > STUCK_ATTEMPT_SECONDS:
            _drop(store, event, final, finding_id, states, latest)
        return
    decided = record.get("decided")
    if isinstance(decided, str):  # a judgement whose outcome was not written
        row = {k: v for k, v in record.items() if k != "decided"}
        store.claim_delivery(sid, finding_id, {**row, "outcome": decided})
        final.add(finding_id)
        return
    if transcript is None:
        return  # nothing to read now; a later hook may name the file
    key = (record.get("ref"), record.get("transcript_offset"))
    if key not in fates:
        fates[key] = _hook_fate(transcript, record)
    fate, exhausted = fates[key]
    if fate == "shown":
        row = {**record, **_settled(finding_id, DELIVERED, event, latest)}
        row["confirmed_ts"] = row["settled_ts"]
        store.claim_delivery(sid, finding_id, row)
        final.add(finding_id)
    elif fate == "dropped":
        _drop(store, event, final, finding_id, states, latest)
    elif exhausted:
        row = {**record, **_settled(finding_id, UNCONFIRMED, event, latest)}
        store.claim_delivery(sid, finding_id, row)
        final.add(finding_id)


def _drop(
    store: Store,
    event: Event,
    final: set[str],
    finding_id: str,
    states: dict[int, bool],
    latest: int,
) -> None:
    sid = event.session_id
    store.mark_attempt_lost(
        sid, finding_id, latest, {"event_id": event.id, "ts": time.time()}
    )
    states[latest] = True
    if latest >= MAX_ATTEMPTS:
        last = store.attempt(sid, finding_id, latest)
        row = {**last, **_settled(finding_id, LOST, event, latest)}
        store.claim_delivery(sid, finding_id, row)
        final.add(finding_id)


def _settled(
    finding_id: str, outcome: str, event: Event, attempt: int
) -> dict[str, Any]:
    return {
        "finding_id": finding_id,
        "outcome": outcome,
        "attempt": attempt,
        "settled_event_id": event.id,
        "settled_ts": time.time(),
    }


def _last_prompt_ts(store: Store, session_id: str) -> float | None:
    for event in reversed(store.events_tail(session_id, None, PROMPT_LOOKBACK)):
        if event.type is EventType.PROMPT_SUBMITTED:
            return event.ts
    return None


class _Boundary:
    """One boundary's judging: claims outcomes and collects what is shown."""

    def __init__(
        self,
        store: Store,
        repo_root: Path,
        event: Event,
        hook_event: str,
        transcript_offset: int | None,
        attempts: dict[str, dict[int, bool]],
        boundary: str,
    ) -> None:
        self.store = store
        self.repo_root = repo_root
        self.event = event
        self.hook_event = hook_event
        self.boundary = boundary
        self.chosen: list[Finding] = []
        self.ref = uuid.uuid4().hex[:12]
        self.used = len(render([], self.boundary, self.ref))
        self.shown_by_key: dict[tuple[str, str | None, str], str] = {}
        self.last_prompt_ts: float | None = None
        self.transcript_offset = transcript_offset
        self.attempts = attempts
        self._hashes: dict[str, dict[str, list[str]]] = {}

    def reviewed(self, finding: Finding, path: Path) -> list[str] | None:
        """The line hashes kept of `path` by the finding's review, or for the
        finding alone (a file outside the review's window); each read once at
        this boundary."""
        for owner in (finding.review_id, finding.id):
            if owner is None:
                continue
            if owner not in self._hashes:
                kept = self.store.line_hashes(self.event.session_id, owner)
                self._hashes[owner] = {path_key(k): v for k, v in kept.items()}
            found = self._hashes[owner].get(path_key(path))
            if found is not None:
                return found
        return None

    def _claim_slot(self, finding: Finding, extra: dict[str, Any]) -> bool:
        """Claim the finding's next attempt slot: every decision about a
        finding at a boundary goes through it, so of two hooks judging it at
        once only one decides (one prints it, or one records stale, never
        both)."""
        number = max(self.attempts.get(finding.id, {0: True})) + 1
        record: dict[str, Any] = {
            "finding_id": finding.id,
            "attempt": number,
            "boundary": self.boundary,
            "event_id": self.event.id,
            "hook_event": self.hook_event,
            "ts": time.time(),
            **extra,
        }
        return self.store.claim_attempt(
            self.event.session_id, finding.id, number, record
        )

    def show(self, finding: Finding, file_changed: bool = False) -> bool:
        """Claim the right to print `finding` here: an open attempt when the
        session file can tell its fate, else one decided `unconfirmed`."""
        changed: dict[str, Any] = {"file_changed": True} if file_changed else {}
        if finding.changed_during_review:
            changed["changed_during_review"] = True
        if self.transcript_offset is None:
            return self.decide(finding, UNCONFIRMED, ref=self.ref, **changed)
        tool_use_id = self.event.data.get("tool_use_id")
        return self._claim_slot(
            finding,
            {
                "ref": self.ref,
                "tool_use_id": tool_use_id if isinstance(tool_use_id, str) else None,
                "transcript_offset": self.transcript_offset,
                **changed,
            },
        )

    def decide(self, finding: Finding, outcome: str, **extra: Any) -> bool:
        """Claim the slot with the outcome in it (`decided`), then write the
        outcome record; a hook that dies between the two leaves the slot, and
        the next hook writes the record from it."""
        if not self._claim_slot(finding, {"decided": outcome, **extra}):
            return False
        record: dict[str, Any] = {
            "finding_id": finding.id,
            "outcome": outcome,
            "boundary": self.boundary,
            "event_id": self.event.id,
            "hook_event": self.hook_event,
            "ts": time.time(),
            **extra,
        }
        self.store.claim_delivery(self.event.session_id, finding.id, record)
        return True

    def judge(self, finding: Finding) -> None:
        why, file_changed = staleness(
            finding, self.repo_root, self.last_prompt_ts, self.reviewed
        )
        if why is not None:
            self.decide(finding, STALE, stale_by=why)
            return
        key = duplicate_key(finding)
        earlier = self.shown_by_key.get(key)
        if earlier is not None:
            self.decide(finding, DUPLICATE, duplicate_of=earlier)
            return
        size = len(render_one(len(self.chosen) + 1, finding)) + 2
        if self.used + size > MAX_TEXT_CHARS:
            if self.boundary == TURN_END:
                self.decide(finding, OVERFLOW)
            return  # at a tool call it stays queued for the next boundary
        if self.show(finding, file_changed):
            self.chosen.append(finding)
            self.used += size
        # Claimed by us or by a hook running beside us, which judged it live
        # too: either way a later finding with the same text is a repeat.
        self.shown_by_key[key] = finding.id


def _due_again(attempts: dict[str, dict[int, bool]], finding_id: str) -> bool:
    """Not printed yet, or its latest printing was dropped below the cap."""
    states = attempts.get(finding_id)
    if not states:
        return True
    latest = max(states)
    return states[latest] and latest < MAX_ATTEMPTS


def _transcript_size(transcript: Path | None) -> int | None:
    if transcript is None:
        return None
    try:
        return transcript.stat().st_size
    except OSError:
        return None


def deliver(
    store: Store,
    repo_root: Path,
    event: Event,
    hook_event: str,
    transcript: Path | None = None,
    *,
    again: bool = False,
) -> dict[str, Any] | None:
    """Settle earlier attempts by the session file `transcript`, then judge and
    claim the findings of this boundary; the harness output that shows them, or
    None when there is nothing to show. Every hook call settles, a boundary or
    not. `again`: this end of a turn is a boundary although the turn was held."""
    if os.environ.get(NO_DELIVERY_ENV):
        return None
    sid = event.session_id
    final = store.delivery_ids(sid)
    attempts = store.attempt_states(sid)
    if attempts:
        _settle_attempts(store, event, transcript, final, attempts)
    boundary = TURN_END if again else boundary_of(event)
    if boundary is None:
        return None
    findings = store.findings(sid)
    if not findings:
        return None
    pending = [f for f in findings if f.id not in final and _due_again(attempts, f.id)]
    here = _Boundary(
        store,
        repo_root,
        event,
        hook_event,
        _transcript_size(transcript),
        attempts,
        boundary,
    )
    due = select(pending, here.boundary)
    if not due:
        return None
    records = store.deliveries(sid)
    printed = (DELIVERED, UNCONFIRMED)
    here.shown_by_key = {
        duplicate_key(f): f.id
        for f in findings
        if records.get(f.id, {}).get("outcome") in printed
        or (
            f.id not in final
            and f.id in attempts
            and not attempts[f.id][max(attempts[f.id])]
        )
    }
    if any(f.category is not Category.CODE and f.ts is not None for f in due):
        try:
            here.last_prompt_ts = _last_prompt_ts(store, event.session_id)
        except Exception:
            here.last_prompt_ts = None  # an unreadable log judges by nothing
    for finding in due:
        try:
            here.judge(finding)
        except Exception:
            continue  # stays queued; the ones claimed so far are still shown
    if not here.chosen:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": hook_event,
            "additionalContext": render(here.chosen, here.boundary, here.ref),
        }
    }
