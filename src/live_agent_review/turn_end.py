"""The end of a turn in a session nobody attends: wait for a running review.

A review ends after the turn that started it. With a person at the session its
findings go out at the next boundary; a one-shot run (`claude -p`, `codex exec`)
has no next boundary, and what the review cost is lost. No other hook helps
there: both clients drop the hooks still running in the background when such a
run ends, and a hook at the end of the session cannot make the worker go on. So
the `Stop` hook itself waits, for a bounded time, and then delivers.

Who waits. The hook must be told the limit by its own command (`--wait`,
written with a longer harness timeout by `install` and the plugin): a hook
installed without it is cancelled after 10 seconds, so it does not wait. And the
session must be known to have no person in it (`unattended`):
- Claude Code: `ATTENDED_ENV` is `0` in the hook's environment (observed under
  `claude -p`; `1` in an IDE session). The variable is not in the client's
  documentation, so its absence means a person;
- Codex: the first line of the session file is `session_meta` with the source
  `exec`. The Claude Code variable is not read there: it may be inherited.
Any doubt means a person, and the turn ends at once, as without this module.

What bounds it:
- all waits of one turn share one limit (`--wait`, at most `WAIT_SECONDS`);
- a turn is held at most `MAX_HOLDS` times. The second hold brings the review of
  what the worker changed after the first. After the last one no review is
  started in that turn (`spent`): nobody would read it. The changes keep waiting
  for a review, which a resumed session makes at its next turn end;
- while waiting, a review is asked for at most twice, each time by the usual
  rules and under the exclusive lock (`triggers`): when the turn ends, and once
  when the running review is over, for the changes made while it ran;
- each `Stop` leaves a row, and a `Stop` that continues a held turn counts as a
  boundary only when the rows of the same turn allow it. No row, or no turn id:
  no second hold.

A reviewer that fails frees the lock, and the wait is over. So it is when the
review process died: its lock is taken away and the review recorded as failed
(`Store.lock_is_stale`), also when it died before it took its lock over, or when
the hook that asked for it was killed before it could start one (a few seconds
later then). Only a review that hangs holds the turn to the limit.

Row of `turn_ends.jsonl` (`Store.append_turn_end`), one per `Stop` of such a
session: {"event_id", "turn", "ts", "waited": seconds, "ended": "idle" (no
review to wait for) | "finished" (the review is over, with or without a
result) | "limit" | "last" (no more holds in this
turn) | "error", "review_id": <the review still running, only with "limit">,
"held": whether findings were handed over}.

Imports stay light: this module loads on every hook step.
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from live_agent_review import triggers
from live_agent_review.models import Event
from live_agent_review.store import Store

ATTENDED_ENV = "CLAUDE_CODE_SESSION_ATTENDED"
# The longest of the 53 reviews of the 0.2.0 smoke took 82 s, 95 of 100 at most
# 60 s; the rest is room for a second one after a fix.
WAIT_SECONDS = 120
# The harness limit of the `Stop` hook: the wait, and what any hook call may take.
STOP_TIMEOUT_SECONDS = WAIT_SECONDS + 20
MAX_HOLDS = 2
POLL_SECONDS = 0.2
# The first line of a Codex session file holds the whole base instructions.
_META_BYTES = 1024 * 1024
LAST = "last"


@dataclass
class Wait:
    """How the wait at one `Stop` went."""

    ended: str
    waited: float = 0.0
    boundary: bool = True  # whether findings may be handed over here
    review_id: str | None = None
    error: Exception | None = None


def parse_limit(words: list[str]) -> float | None:
    """The seconds after `--wait` in the hook's command line, if usable."""
    try:
        value = float(words[words.index("--wait") + 1])
    except (ValueError, IndexError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return min(value, float(WAIT_SECONDS))


def unattended(transcript: Path | None, codex: bool) -> bool:
    if not codex:
        return os.environ.get(ATTENDED_ENV) == "0"
    if transcript is None:
        return False
    try:
        with transcript.open("rb") as stream:
            first = json.loads(stream.readline(_META_BYTES))
    except (OSError, ValueError):
        return False
    meta = first.get("payload") if isinstance(first, dict) else None
    return (
        isinstance(meta, dict)
        and first.get("type") == "session_meta"
        and meta.get("source") == "exec"
    )


def _turn(event: Event) -> str | None:
    turn = event.data.get("prompt_id")
    return turn if isinstance(turn, str) and turn else None


def _rows(store: Store, event: Event) -> list[dict[str, Any]]:
    turn = _turn(event)
    if turn is None:
        return []
    return [r for r in store.turn_ends(event.session_id) if r.get("turn") == turn]


def _holds(rows: list[dict[str, Any]]) -> int:
    return sum(r.get("held") is True for r in rows)


def spent(store: Store, event: Event) -> bool:
    """Whether the turn of `event` was held for the last time already."""
    return _holds(_rows(store, event)) >= MAX_HOLDS


def wait(store: Store, event: Event, limit: float, began: float) -> Wait:
    """Start the review due at this `Stop`, if any, and wait until none runs or
    the turn's limit is reached, counted from `began` (`time.perf_counter`)."""
    entered = time.perf_counter()
    result = Wait("idle")
    try:
        rows = _rows(store, event)
        if event.data.get("stop_hook_active") is True and not (
            any(r.get("ended") != LAST for r in rows) and _holds(rows) < MAX_HOLDS
        ):
            return Wait(LAST, boundary=False)
        deadline = began + limit - sum(_seconds(r) for r in rows)
        _until_done(store, event, deadline, result)
    except Exception as exc:  # the turn ends; what is ready is still delivered
        result.ended, result.error = "error", exc
    result.waited = time.perf_counter() - entered
    return result


def _seconds(row: dict[str, Any]) -> float:
    value = row.get("waited")
    return float(value) if isinstance(value, int | float) else 0.0


def _until_done(store: Store, event: Event, deadline: float, result: Wait) -> None:
    sid = event.session_id
    for _ in range(2):
        if time.perf_counter() >= deadline:
            result.ended = "limit"
            return
        triggers.maybe_start_review(store, sid, event)
        lock = store.read_review_lock(sid)
        if lock is None:
            return
        while lock is not None:
            left = deadline - time.perf_counter()
            if left <= 0:
                running = lock.get("review_id")
                result.ended = "limit"
                result.review_id = running if isinstance(running, str) else None
                return
            if store.lock_is_stale(sid, lock):
                store.reclaim_stale_lock(sid)
            time.sleep(min(POLL_SECONDS, left))
            lock = store.read_review_lock(sid)
        result.ended = "finished"


def record(store: Store, event: Event, result: Wait, held: bool) -> None:
    """Leave the row of this `Stop`. Called before the findings are printed: a
    hold that is not on record must not happen."""
    row: dict[str, Any] = {
        "event_id": event.id,
        "turn": _turn(event),
        "ts": time.time(),
        "waited": round(result.waited, 3),
        "ended": result.ended,
        "held": held,
    }
    if result.review_id is not None:
        row["review_id"] = result.review_id
    store.append_turn_end(event.session_id, row)
