"""The contract between capture, review and delivery: events in, findings out."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

# Set in the environment of a reviewer session: every hook then does nothing.
REVIEWER_ENV = "LIVE_AGENT_REVIEW_REVIEWER"


class EventType(StrEnum):
    """What the worker harness lets us observe. Nothing here is simulated."""

    PROMPT_SUBMITTED = "prompt.submitted"
    TOOL_COMPLETED = "tool.completed"
    TOOL_FAILED = "tool.failed"
    TURN_FINISHED = "turn.finished"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    HIGH = "high"
    CRITICAL = "critical"


class Category(StrEnum):
    CODE = "code"
    PROCESS = "process"


@dataclass(frozen=True, slots=True)
class Event:
    """One observed step of the worker session."""

    id: str
    session_id: str
    type: EventType
    ts: float
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "type": self.type.value,
            "ts": self.ts,
            "data": self.data,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Event:
        return cls(
            id=str(raw["id"]),
            session_id=str(raw["session_id"]),
            type=EventType(raw["type"]),
            ts=float(raw["ts"]),
            data=dict(raw.get("data") or {}),
        )


@dataclass(frozen=True, slots=True)
class Finding:
    """One reviewer remark. It must point at evidence, or it is not a finding.

    `review_id` is the `reviews.jsonl` row of the review that produced it (the
    trigger, window and timings live there; the order of lines in
    `findings.jsonl` is not a reliable link) and `ts` the time it was stored.
    `reviewer` is the name of the reviewer profile whose call produced it. All
    three are optional: lines written before they existed read as None.

    `lines` are the line numbers the finding is about in the file at
    `revision`, ascending and unique (one line, or the first and last of a
    range: delivery judges the span from the first to the last); None when the
    reviewer named none or they cannot be vouched for (see `review`).

    `changed_during_review`: the file changed while the review ran and was not in
    its window, so the finding may describe an earlier state than `revision`.
    """

    id: str
    session_id: str
    severity: Severity
    category: Category
    message: str
    evidence: str
    evidence_event_ids: tuple[str, ...] = ()
    file: str | None = None
    revision: str | None = None
    review_id: str | None = None
    ts: float | None = None
    reviewer: str | None = None
    lines: tuple[int, ...] | None = None
    changed_during_review: bool = False

    def __post_init__(self) -> None:
        if not self.message.strip():
            raise ValueError("finding without a message")
        if not self.evidence.strip():
            raise ValueError("finding without evidence")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "severity": self.severity.value,
            "category": self.category.value,
            "message": self.message,
            "evidence": self.evidence,
            "evidence_event_ids": list(self.evidence_event_ids),
            "file": self.file,
            "revision": self.revision,
            "review_id": self.review_id,
            "ts": self.ts,
            "reviewer": self.reviewer,
            "lines": None if self.lines is None else list(self.lines),
            **({"changed_during_review": True} if self.changed_during_review else {}),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Finding:
        file = raw.get("file")
        revision = raw.get("revision")
        review_id = raw.get("review_id")
        ts = raw.get("ts")
        reviewer = raw.get("reviewer")
        lines = raw.get("lines")
        return cls(
            id=str(raw["id"]),
            session_id=str(raw["session_id"]),
            severity=Severity(raw["severity"]),
            category=Category(raw["category"]),
            message=str(raw["message"]),
            evidence=str(raw["evidence"]),
            evidence_event_ids=tuple(
                str(event_id) for event_id in raw.get("evidence_event_ids") or ()
            ),
            file=None if file is None else str(file),
            revision=None if revision is None else str(revision),
            review_id=None if review_id is None else str(review_id),
            ts=None if ts is None else float(ts),
            reviewer=None if reviewer is None else str(reviewer),
            lines=None if lines is None else clean_lines(lines),
            changed_during_review=raw.get("changed_during_review") is True,
        )


def file_fingerprint(path: Path) -> str | None:
    """`sha256:<hex>` of the file's bytes; None if it is not a readable file.

    Taken when a review request is built; delivery compares it with the file's
    current fingerprint to tell a stale finding from a live one.
    """
    import hashlib  # models is imported on every hook step: keep it lazy

    try:
        if not path.is_file():
            return None
        return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


LINE_HASH_CHARS = 16


def clean_lines(raw: object) -> tuple[int, ...] | None:
    """Line numbers as a finding keeps them: positive integers, ascending and
    unique; None for anything else (not a list, a non-integer, nothing left)."""
    if not isinstance(raw, list | tuple):
        return None
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in raw):
        return None
    numbers = sorted({n for n in raw if n > 0})
    return tuple(numbers) or None


def hash_lines(data: bytes) -> list[str]:
    """One short hash per line of `data`, line ends normalized (`\\n`,
    `\\r\\n` and `\\r` end a line alike). Hashes, not text."""
    import hashlib  # lazy, as in `file_fingerprint`

    return [
        hashlib.sha256(line).hexdigest()[:LINE_HASH_CHARS] for line in data.splitlines()
    ]


def file_snapshot(path: Path) -> tuple[str | None, list[str] | None]:
    """`file_fingerprint` and `hash_lines` of one read of the file, so the
    two describe the same state; (None, None) if it is not a readable file.
    Taken when a review request is built: delivery then tells which lines
    changed since without keeping any text of the file."""
    import hashlib

    try:
        if not path.is_file():
            return None, None
        data = path.read_bytes()
    except OSError:
        return None, None
    return "sha256:" + hashlib.sha256(data).hexdigest(), hash_lines(data)


def line_hashes(path: Path) -> list[str] | None:
    """`hash_lines` of the file now; None if it is not a readable file."""
    try:
        if not path.is_file():
            return None
        return hash_lines(path.read_bytes())
    except OSError:
        return None


# Lines left between the common head and tail of the two states past which the
# spans are not computed: difflib on 5 000 lines changed every 50th line takes
# about 45 ms, on 20 000 about 0.8 s, and delivery runs in a hook with a 10 s
# limit that also pays a ~5 s start delay.
MAX_DIFF_LINES = 5000


def changed_spans(old: list[str], new: list[str]) -> list[tuple[int, int]] | None:
    """Where `new` differs from `old`, in `old`'s 1-based line numbers, each
    span inclusive. A deletion or replacement covers the old lines it removes;
    an insertion covers the two old lines around it (only one at either end).
    The common head and tail are cut first; None when what is left of either
    side is longer than `MAX_DIFF_LINES` (the caller then judges the whole
    file)."""
    head = 0
    limit = min(len(old), len(new))
    while head < limit and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < limit - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    old_mid = old[head : len(old) - tail]
    new_mid = new[head : len(new) - tail]
    if not old_mid and not new_mid:
        return []
    if max(len(old_mid), len(new_mid)) > MAX_DIFF_LINES:
        return None
    import difflib  # lazy: only a boundary with a changed file needs it

    spans: list[tuple[int, int]] = []
    matcher = difflib.SequenceMatcher(None, old_mid, new_mid, autojunk=False)
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        i1, i2 = i1 + head, i2 + head
        if i1 == i2:  # inserted between old lines i1 and i1 + 1
            spans.append((max(i1, 1), max(min(i1 + 1, len(old)), 1)))
        else:
            spans.append((i1 + 1, i2))
    return spans
