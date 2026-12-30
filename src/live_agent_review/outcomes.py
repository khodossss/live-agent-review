"""What became of each review and of each finding, for `status` and `usage`.

Reads the records the hook and the review process leave (`Store`); writes
nothing. The hook never imports this module.

A review is one `review_id`: several rows when several reviewers were called.
The fate of a finding is its delivery record in words (`fates`); a finding
without a record is `waiting` (no boundary has reached it, and only the same
session can show it) or, once printed, `not confirmed`. A change is covered when
it lies in the window of a review that ended well or found nothing to review, or
of the one that runs now.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from live_agent_review import delivery, notices, usage
from live_agent_review.models import Event, Finding
from live_agent_review.store import Store
from live_agent_review.triggers import counts_against_cap, is_code_change

Row = dict[str, Any]
SHOWN = "shown"
NOT_CONFIRMED = "printed, not confirmed"
WAITING = "waiting"
_WORDS = {
    delivery.DELIVERED: SHOWN,
    delivery.UNCONFIRMED: NOT_CONFIRMED,
    delivery.DUPLICATE: "repeated",
    delivery.OVERFLOW: "did not fit",
    delivery.LOST: "dropped by the client",
}


def fates(store: Store, session_id: str) -> list[tuple[Finding, str]]:
    records = store.deliveries(session_id)
    attempts = store.attempt_states(session_id)
    found = []
    for finding in store.findings(session_id):
        record = records.get(finding.id)
        states = attempts.get(finding.id)
        if record is not None:
            outcome = record.get("outcome")
            if outcome == delivery.STALE:
                fate = f"outdated ({record.get('stale_by') or 'file'})"
            else:
                fate = _WORDS.get(str(outcome), NOT_CONFIRMED)
        elif states and not states[max(states)]:
            fate = NOT_CONFIRMED
        else:
            fate = WAITING
        found.append((finding, fate))
    return found


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def _number(value: object) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _cost(rows: Sequence[Row]) -> float | None:
    known = [c for r in rows if (c := _number(r.get("cost_usd"))) is not None]
    return sum(known) if known else None


def _by_review(rows: Sequence[Row]) -> dict[str, list[Row]]:
    found: dict[str, list[Row]] = {}
    for row in rows:
        found.setdefault(str(row.get("review_id")), []).append(row)
    return found


def uncovered(
    events: Sequence[Event], rows: Sequence[Row], lock: Row | None
) -> list[Event]:
    """Code changes that no good review had in its window."""
    at = {event.id: n for n, event in enumerate(events)}
    seen: set[int] = set()
    for row in [*rows, *([lock] if lock else [])]:
        if row is not lock and not (
            row.get("outcome") == "ok" or row.get("reason") == "empty"
        ):
            continue
        upto = at.get(str(row.get("upto")))
        if upto is not None:
            seen.update(range(at.get(str(row.get("boundary")), -1) + 1, upto + 1))
    return [e for n, e in enumerate(events) if n not in seen and is_code_change(e)]


def headline(store: Store, session_id: str) -> str:
    """What was recorded in a session, in numbers. A review counts as finished when
    one of its reviewers answered; skipped ones are neither finished nor failed."""
    events = store.events(session_id)
    reviews = _by_review(store.reviews(session_id)).values()
    ends = [{str(row.get("outcome")) for row in rows} for rows in reviews]
    judged = fates(store, session_id)
    text = (
        f"events {len(events)}, reviews finished {sum('ok' in e for e in ends)}, "
        f"failed {sum('failed' in e and 'ok' not in e for e in ends)}, "
        f"findings {len(judged)}, shown {sum(fate == SHOWN for _, fate in judged)}"
    )
    if not events:
        return text
    last = datetime.fromtimestamp(events[-1].ts).strftime("%Y-%m-%d %H:%M")
    return f"{text}, last event {last}"


def summary(store: Store, session_id: str) -> list[str]:
    """Lines about the reviews that did not come about, what did not reach the
    worker and what was spent. No text of a finding."""
    lines: list[str] = []
    rows = store.reviews(session_id)
    lock = store.read_review_lock(session_id)
    dead = sum(r.get("reason") == "stale_lock" for r in rows)
    if lock is not None and store.lock_is_stale(session_id, lock):
        dead, lock = dead + 1, None
    if lock is not None:
        lines.append("1 review is running")
    if dead:
        lines.append(f"{_count(dead, 'review', 'reviews')} ended without a result")
    failed = Counter(
        str(r.get("reason"))
        for r in rows
        if r.get("outcome") == "failed" and r.get("reason") != "stale_lock"
    )
    if failed:
        why = ", ".join(f"{reason} {n}" for reason, n in failed.most_common())
        lines.append(f"reviews failed: {why}")
    broken = [r for r in rows if r.get("outcome") == "failed"]
    if broken:
        lines.append(f"last failure: {notices.why(broken[-1])}")
    capped = sum(r.get("reason") == "cap" for r in rows)
    if capped:
        lines.append(f"skipped at the limit of reviews per turn: {capped}")
    homeless = sum(r.get("reason") == "no_repo" for r in rows)
    if homeless:
        lines.append(f"skipped, the files are not in a git repository: {homeless}")
    left_out = notices.unread(rows)
    if left_out:
        lines.append(f"changed files waiting for the next review: {left_out}")
    judged = fates(store, session_id)
    missed = Counter(fate for _, fate in judged if fate != SHOWN)
    if missed:
        what = ", ".join(f"{n} {fate}" for fate, n in missed.most_common())
        lines.append(f"findings not shown to the agent: {what}")
    lines += _wasted(rows, judged)
    events = store.events(session_id)
    blind = Counter(
        str(e.data["worktree_error"]) for e in events if e.data.get("worktree_error")
    )
    if blind:
        what = ", ".join(f"{error} {n}" for error, n in blind.most_common())
        lines.append(f"looking for changed files after a command failed: {what}")
    left = uncovered(events, rows, lock)
    if left:
        lines.append(f"changes without a review: {len(left)}")
    ends = store.turn_ends(session_id)
    waited = sum(_number(r.get("waited")) or 0.0 for r in ends)
    if waited >= 1:
        cut = sum(r.get("ended") == "limit" for r in ends)
        text = f"waited for reviews at the end of a turn: {waited:.0f} s"
        lines.append(f"{text}, not long enough {cut} times" if cut else text)
    calls = [r for r in rows if counts_against_cap(r)]
    if calls:
        lines.append(f"recorded cost: {usage.line(calls)}")
    return lines


def _wasted(rows: Sequence[Row], judged: Sequence[tuple[Finding, str]]) -> list[str]:
    """What the reviews with findings cost of which not one was shown."""
    shown = {f.review_id for f, fate in judged if fate in (SHOWN, NOT_CONFIRMED)}
    with_findings = {f.review_id for f, _ in judged}
    calls = [r for r in rows if counts_against_cap(r)]
    lost = [
        found
        for review_id, found in _by_review(calls).items()
        if review_id in with_findings - shown
    ]
    if not lost:
        return []
    text = f"reviews with none of their findings shown: {len(lost)}"
    price, total = _cost([r for found in lost for r in found]), _cost(calls)
    if price is not None and total is not None:
        text += f", ${price:.2f} of ${total:.2f}"
    return [text]


def details(store: Store, session_id: str) -> list[str]:
    """Each review of the session with its findings and their fates."""
    by_review: dict[str | None, list[tuple[Finding, str]]] = {}
    for finding, fate in fates(store, session_id):
        by_review.setdefault(finding.review_id, []).append((finding, fate))
    lines = ["reviews:"]
    for review_id, rows in _by_review(store.reviews(session_id)).items():
        lines.append(f"  {_review_line(rows)}")
        for finding, fate in by_review.pop(review_id, []):
            lines.append(f"    {_finding_line(finding, fate)}")
    lock = store.read_review_lock(session_id)
    if lock is not None:
        state = (
            "no result" if store.lock_is_stale(session_id, lock) else "still running"
        )
        lines.append(f"  {lock.get('trigger_rule')}: {state}")
    for rest in by_review.values():  # stored, and the row not written (yet)
        lines += [f"    {_finding_line(finding, fate)}" for finding, fate in rest]
    return lines if len(lines) > 1 else []


def _review_line(rows: Sequence[Row]) -> str:
    first = rows[0]
    ends = [
        "ok" if r.get("outcome") == "ok" else f"{r.get('outcome')} ({r.get('reason')})"
        for r in rows
    ]
    parts = [f"{first.get('trigger_rule')}: {', '.join(ends)}"]
    began = _number(first.get("locked_ts"))
    ended = _number(rows[-1].get("finished"))
    if began is not None and ended is not None:
        parts.append(f"{ended - began:.0f} s")
    price = _cost(rows)
    if price is not None:
        parts.append(f"${price:.2f}")
    return ", ".join(parts)


def _finding_line(finding: Finding, fate: str) -> str:
    text = " ".join(finding.message.split())
    where = f" {finding.file}:" if finding.file else ""
    return f"{fate}: [{finding.severity.value}]{where} {text}"
