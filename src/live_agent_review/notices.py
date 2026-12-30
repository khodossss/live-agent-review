"""What the user, not the agent, hears about reviews that did not come about.

A review runs in the background, so its failure is known only to the records. The
hook tells it at its next call (`failure`), as a `systemMessage`, which both clients
show to the user and keep from the model.

Invariants:
- each reason is told once per session (`first_time`, `notices.txt` of its folder):
  a reviewer that is broken for good must not speak at every step;
- only a review that failed as a whole counts, and one that could not read some of the
  changed files. One of several reviewers that failed, a skipped review and all other
  successes are in `status` and `usage`;
- a line for the user never goes out together with findings for the agent: it waits
  for a call without them (`hook`);
- imports stay light: this module loads on every hook call.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence
from pathlib import Path

from live_agent_review import delivery
from live_agent_review.models import Event
from live_agent_review.redact import redact
from live_agent_review.store import Store, put_off

SAID_FILE = "notices.txt"
DETAIL_CHARS = 500

# Reasons of a review row, in words; any other is given as recorded.
REASONS = {
    "empty": "nothing changed since the last review",
    "no_repo": "the changed files are not in a git repository",
    "no_diff": "the changes could not be read, so they are not reviewed yet",
    "no_reviewer": "no reviewer fits these changes",
    "cap": "the limit of reviews per turn is reached",
    "config": "mistake in the reviewer settings, see `reviewers` and "
    ".live-agent-review/review-errors.log",
    "no_claude": "the `claude` command did not start",
    "no_codex": "the `codex` command did not start",
    "timeout": "the reviewer gave no answer in time",
    "exit_code": "the reviewer ended with an error. Check that it is signed in and "
    "that its model is available",
    "invalid_output": "the reviewer gave an answer that cannot be read",
    "stale_lock": "the review process ended without a result",
}


def brief(detail: object) -> str:
    """A message of any origin, fit for a record and for the screen."""
    return redact(" ".join(str(detail).split()))[:DETAIL_CHARS]


def why(row: dict[str, object]) -> str:
    """Why the review of this row did not come about."""
    reason, detail = str(row.get("reason")), row.get("detail")
    words = REASONS.get(reason, reason)
    if not isinstance(detail, str) or not detail:
        return words
    return detail if reason == "config" else f"{words} ({detail})"


def first_time(folder: Path, text: str) -> bool:
    """Whether `text` was not told in this session yet; it counts as told now."""
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    path = folder / SAID_FILE
    try:
        if key in path.read_text(encoding="utf-8").split():
            return False
    except FileNotFoundError:
        pass
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{key}\n")
    return True


def unread(rows: Sequence[dict[str, object]]) -> str | None:
    """How many changed files wait because they could not be read, and why the first
    one."""
    waiting = put_off(rows)
    if not waiting:
        return None
    first = waiting[0]
    return f"{len(waiting)}, {Path(first['file']).name} ({first['why']})"


def failure(store: Store, event: Event) -> str | None:
    """The line about the last review of the session, if it failed or left files out
    and the user has not heard why."""
    if os.environ.get(delivery.NO_DELIVERY_ENV) or event.data.get("agent_id"):
        return None
    rows = store.reviews(event.session_id)
    last = [r for r in rows if r.get("review_id") == rows[-1].get("review_id")]
    if not last:
        return None
    if any(r.get("outcome") != "failed" for r in last):
        left_out = unread(last)
        if left_out is None or not first_time(
            store.session_dir(event.session_id), left_out
        ):
            return None
        came_about = any(r.get("outcome") == "ok" for r in last)
        others = "The other changes were reviewed. " if came_about else ""
        return (
            "Live Agent Review: changed files the last review could not read: "
            f"{left_out}. {others}The next review tries these again. Your work is not "
            "affected."
        )
    reason = why(last[-1])
    if not first_time(store.session_dir(event.session_id), reason):
        return None
    return (
        f"Live Agent Review: the last review failed: {reason}. Your work is not "
        "affected. The status command shows all reviews."
    )
