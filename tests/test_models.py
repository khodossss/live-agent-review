from __future__ import annotations

import json
import time

import pytest

from live_agent_review.models import (
    MAX_DIFF_LINES,
    Category,
    Event,
    EventType,
    Finding,
    Severity,
    changed_spans,
    hash_lines,
)


def make_finding(**overrides: object) -> Finding:
    fields: dict[str, object] = {
        "id": "f-1",
        "session_id": "s-1",
        "severity": "high",
        "category": "code",
        "message": "API contract mismatch",
        "evidence": "Expected field is absent from response schema",
        "evidence_event_ids": ["evt-42"],
        "file": "src/auth.py",
        "revision": "content-hash",
    }
    return Finding.from_dict({**fields, **overrides})


def test_event_survives_json_round_trip() -> None:
    event = Event(
        id="evt-1",
        session_id="s-1",
        type=EventType.TOOL_COMPLETED,
        ts=1.5,
        data={"tool": "Edit", "file": "src/auth.py"},
    )
    assert Event.from_dict(json.loads(json.dumps(event.to_dict()))) == event


def test_event_rejects_unknown_type() -> None:
    raw = {"id": "evt-1", "session_id": "s-1", "type": "plan.updated", "ts": 0}
    with pytest.raises(ValueError):
        Event.from_dict(raw)


def test_finding_survives_json_round_trip() -> None:
    finding = make_finding()
    assert finding.severity is Severity.HIGH
    assert finding.category is Category.CODE
    assert Finding.from_dict(json.loads(json.dumps(finding.to_dict()))) == finding


def test_finding_carries_its_review_and_time() -> None:
    finding = make_finding(review_id="rid-1", ts=12.5)
    assert (finding.review_id, finding.ts) == ("rid-1", 12.5)
    raw = finding.to_dict()
    assert (raw["review_id"], raw["ts"]) == ("rid-1", 12.5)
    assert Finding.from_dict(json.loads(json.dumps(raw))) == finding


def test_an_old_finding_line_without_review_and_time_still_reads() -> None:
    finding = make_finding()  # the line has neither key
    assert finding.review_id is None and finding.ts is None


def test_process_finding_needs_no_file() -> None:
    finding = make_finding(category="process", file=None, revision=None)
    assert finding.file is None
    assert finding.evidence_event_ids == ("evt-42",)


@pytest.mark.parametrize("field", ["message", "evidence"])
def test_finding_without_message_or_evidence_is_rejected(field: str) -> None:
    with pytest.raises(ValueError):
        make_finding(**{field: "  "})


def test_finding_reviewer_round_trips() -> None:
    finding = make_finding(reviewer="sec")
    assert finding.reviewer == "sec"
    assert finding.to_dict()["reviewer"] == "sec"
    assert Finding.from_dict(json.loads(json.dumps(finding.to_dict()))) == finding


def test_a_finding_line_without_reviewer_reads_as_none() -> None:
    old = make_finding().to_dict()
    del old["reviewer"]
    assert Finding.from_dict(old).reviewer is None
    assert (
        make_finding().reviewer is None and make_finding().to_dict()["reviewer"] is None
    )


def big(n: int) -> list[str]:
    return hash_lines(b"".join(f"line {i}\n".encode() for i in range(n)))


def test_changed_spans_cut_the_common_head_and_tail() -> None:
    old = big(20_000)
    new = [*old[:10_000], "inserted", *old[10_000:]]
    new[12_000] = "edited"  # old line 12 000 (index 11 999) is replaced
    started = time.perf_counter()
    spans = changed_spans(old, new)
    assert time.perf_counter() - started < 1.0
    assert spans == [(10_000, 10_001), (12_000, 12_000)]


def test_changed_spans_give_up_on_a_large_middle() -> None:
    old = big(20_000)
    new = ["first", *old[1:-1], "last"]  # both ends changed: the middle is all
    assert changed_spans(old, new) is None
    assert MAX_DIFF_LINES < 20_000
