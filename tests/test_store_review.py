from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from live_agent_review.models import Category, Finding, Severity, file_fingerprint
from live_agent_review.store import (
    NO_NOTE_GRACE_SECONDS,
    STALE_GRACE_SECONDS,
    Store,
)


def finding(n: int, session: str = "s1", **kw: object) -> Finding:
    args: dict[str, object] = {
        "id": f"f{n}",
        "session_id": session,
        "severity": Severity.WARNING,
        "category": Category.CODE,
        "message": f"сообщение {n}",
        "evidence": "доказательство",
        "evidence_event_ids": ("e1", "e2"),
        "file": "src/a.py",
        "revision": "sha256:ab",
    }
    args.update(kw)
    return Finding(**args)  # type: ignore[arg-type]


def session_dir(root: Path, session: str = "s1") -> Path:
    return root / ".live-agent-review" / "sessions" / session


def test_findings_round_trip_in_line_order(tmp_path: Path) -> None:
    store = Store(tmp_path)
    assert store.findings("s1") == []
    store.add_findings([])
    assert not session_dir(tmp_path).exists()
    store.add_findings([finding(1), finding(2, file=None, revision=None)])
    store.add_findings([finding(3)])
    assert store.findings("s1") == [
        finding(1),
        finding(2, file=None, revision=None),
        finding(3),
    ]
    raw = (session_dir(tmp_path) / "findings.jsonl").read_bytes()
    assert raw.count(b"\n") == 3
    assert "сообщение 1".encode() in raw  # not escaped


def test_findings_skip_broken_and_unterminated_lines(tmp_path: Path) -> None:
    store = Store(tmp_path)
    store.add_findings([finding(1)])
    path = session_dir(tmp_path) / "findings.jsonl"
    with path.open("ab") as handle:
        handle.write(b"{broken\n")
        handle.write(json.dumps(finding(2).to_dict()).encode() + b"\n")
        handle.write(json.dumps(finding(3).to_dict()).encode())  # no newline
    assert [f.id for f in store.findings("s1")] == ["f1", "f2"]


def test_findings_check_the_session_id(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        Store(tmp_path).findings("../x")
    with pytest.raises(ValueError):
        Store(tmp_path).acquire_review_lock("..", {"review_id": "a"})


def test_lock_is_taken_once(tmp_path: Path) -> None:
    store = Store(tmp_path)
    assert store.read_review_lock("s1") is None
    assert store.acquire_review_lock("s1", {"review_id": "a", "locked_ts": 5.0})
    assert not store.acquire_review_lock("s1", {"review_id": "b", "locked_ts": 6.0})
    assert store.read_review_lock("s1") == {"review_id": "a", "locked_ts": 5.0}


def test_only_the_owner_releases_the_lock(tmp_path: Path) -> None:
    store = Store(tmp_path)
    store.acquire_review_lock("s1", {"review_id": "a", "locked_ts": 5.0})
    assert not store.release_review_lock("s1", "other")
    assert store.read_review_lock("s1") is not None
    assert store.release_review_lock("s1", "a")
    assert store.read_review_lock("s1") is None
    assert not store.release_review_lock("s1", "a")


def test_many_threads_take_the_lock_once(tmp_path: Path) -> None:
    store = Store(tmp_path)
    wins: list[int] = []
    gate = threading.Barrier(8)

    def go(n: int) -> None:
        gate.wait()
        if store.acquire_review_lock("s1", {"review_id": str(n), "locked_ts": 1.0}):
            wins.append(n)

    threads = [threading.Thread(target=go, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(wins) == 1


def test_stale_by_locked_ts(tmp_path: Path) -> None:
    store = Store(tmp_path)
    now = time.time()
    fresh = {"review_id": "a", "locked_ts": now}
    old = {"review_id": "a", "locked_ts": now - 10_000}
    assert not store.lock_is_stale("s1", fresh)
    assert store.lock_is_stale("s1", old)


def test_unreadable_lock_is_stale_by_mtime(tmp_path: Path) -> None:
    store = Store(tmp_path)
    path = session_dir(tmp_path) / "review.lock"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    assert store.read_review_lock("s1") == {}
    assert not store.lock_is_stale("s1", {})
    long_ago = time.time() - 10_000
    os.utime(path, (long_ago, long_ago))
    assert store.lock_is_stale("s1", {})


def test_reclaim_is_won_by_one_and_logs_the_failure(tmp_path: Path) -> None:
    store = Store(tmp_path)
    store.append_review("s1", {"review_id": "r0", "upto": "e0", "outcome": "ok"})
    store.acquire_review_lock(
        "s1",
        {
            "review_id": "dead",
            "locked_ts": 1.0,
            "upto": "e9",
            "boundary": "e0",
            "source": "hook",
            "trigger_event_id": "e9",
            "trigger_ts": 1.0,
        },
    )
    results: list[bool] = []
    gate = threading.Barrier(4)

    def go() -> None:
        gate.wait()
        results.append(Store(tmp_path).reclaim_stale_lock("s1"))

    threads = [threading.Thread(target=go) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(True) == 1
    assert store.read_review_lock("s1") is None
    assert list(session_dir(tmp_path).glob("review.lock*")) == []
    last = store.last_review("s1")
    assert last is not None
    assert (last["review_id"], last["outcome"], last["reason"]) == (
        "dead",
        "failed",
        "stale_lock",
    )
    assert last["upto"] == "e9" and last["boundary"] == "e0"


def test_reclaim_of_unreadable_lock_keeps_the_old_boundary(tmp_path: Path) -> None:
    store = Store(tmp_path)
    store.append_review("s1", {"review_id": "r0", "upto": "e0", "outcome": "ok"})
    path = session_dir(tmp_path) / "review.lock"
    path.write_bytes(b"{")
    long_ago = time.time() - 10_000
    os.utime(path, (long_ago, long_ago))
    assert store.reclaim_stale_lock("s1")
    last = store.last_review("s1")
    assert last is not None and last["upto"] == "e0"


def test_reviews_file_and_boundary(tmp_path: Path) -> None:
    store = Store(tmp_path)
    assert store.last_review("s1") is None and store.reviews("s1") == []
    store.append_review("s1", {"review_id": "a", "upto": "e1", "outcome": "ok"})
    store.append_review("s1", {"review_id": "b", "upto": "e5", "outcome": "failed"})
    path = session_dir(tmp_path) / "reviews.jsonl"
    with path.open("ab") as handle:
        handle.write(b'{"review_id": "c", "upto": "e9"')  # torn last line
    last = store.last_review("s1")
    assert last is not None and last["upto"] == "e5"
    assert [r["review_id"] for r in store.reviews("s1")] == ["a", "b"]


def test_file_fingerprint(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    assert file_fingerprint(target) is None
    assert file_fingerprint(tmp_path) is None
    target.write_bytes(b"abc")
    assert (
        file_fingerprint(target)
        == "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def _fill(
    store: Store, count: int, prompt_for: dict[int, str] | None = None
) -> list[str]:
    from live_agent_review.models import Event, EventType

    ids = []
    for n in range(count):
        data = {"prompt": prompt_for[n]} if prompt_for and n in prompt_for else {}
        event = Event(f"id{n}", "s1", EventType.TOOL_COMPLETED, float(n), data)
        store.append_event(event)
        ids.append(event.id)
    return ids


def test_tail_with_boundary_in_the_middle_gives_exactly_the_rest(
    tmp_path: Path,
) -> None:
    store = Store(tmp_path)
    ids = _fill(store, 300)
    got = store.events_tail("s1", "id120", 1000)
    assert [e.id for e in got] == ids[121:]
    assert got == store.events("s1", after="id120")
    assert store.events_tail("s1", ids[-1], 1000) == []


def test_tail_boundary_id_quoted_in_a_prompt_does_not_confuse(tmp_path: Path) -> None:
    store = Store(tmp_path)
    fake = 'say {"id":"id5"} and {"id":"id5"}'
    ids = _fill(store, 20, {10: fake, 19: fake})
    assert [e.id for e in store.events_tail("s1", "id5", 1000)] == ids[6:]


def test_tail_unknown_boundary_raises(tmp_path: Path) -> None:
    from live_agent_review.store import UnknownEventError

    store = Store(tmp_path)
    with pytest.raises(UnknownEventError):
        store.events_tail("s1", "nope", 10)  # no log at all
    _fill(store, 5, {2: '{"id":"nope"}'})
    with pytest.raises(UnknownEventError):
        store.events_tail("s1", "nope", 10)


def test_tail_without_boundary_parses_at_most_max_lines(tmp_path: Path) -> None:
    store = Store(tmp_path)
    ids = _fill(store, 50)
    assert [e.id for e in store.events_tail("s1", None, 20)] == ids[-20:]
    assert len(store.events_tail("s1", None, 2000)) == 50
    assert store.events_tail("other", None, 5) == []


def test_tail_with_a_far_boundary_is_capped_at_max_lines(tmp_path: Path) -> None:
    store = Store(tmp_path)
    ids = _fill(store, 5000)
    got = store.events_tail("s1", ids[10], 20)
    assert len(got) <= 20
    assert [e.id for e in got] == ids[-20:]


def test_tail_reads_only_the_end_of_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import live_agent_review.store as store_module

    store = Store(tmp_path)
    ids = _fill(store, 5000)
    size = (tmp_path / ".live-agent-review/sessions/s1/events.jsonl").stat().st_size
    seen: list[int] = []
    real = Path.read_bytes

    def no_whole_read(self: Path) -> bytes:
        if self.name == "events.jsonl":
            raise AssertionError("whole log read")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", no_whole_read)
    original = store_module._read_range

    def counting(handle: Any, start: int, length: int) -> bytes:
        data: bytes = original(handle, start, length)
        seen.append(len(data))
        return data

    monkeypatch.setattr(store_module, "_read_range", counting)
    for after in (None, ids[10], ids[-5]):
        seen.clear()
        got = store.events_tail("s1", after, 20)
        assert got and got[-1].id == ids[-1]
        assert 0 < sum(seen) < size // 2


def test_tail_finds_a_boundary_several_blocks_back(tmp_path: Path) -> None:
    store = Store(tmp_path)
    ids = _fill(store, 5000)
    got = store.events_tail("s1", ids[-3000], 4000)
    assert [e.id for e in got] == ids[-2999:]


# -- the lock's deadline -----------------------------------------------------


def lock_with(review_id: str = "r1", **extra: Any) -> dict[str, Any]:
    return {"review_id": review_id, "locked_ts": 1000.0, "upto": "e1", **extra}


def test_extend_review_lock_writes_the_deadline_and_keeps_the_rest(
    tmp_path: Path,
) -> None:
    store = Store(tmp_path)
    assert store.acquire_review_lock("s1", lock_with())
    assert store.extend_review_lock("s1", "r1", 1600.0) is True
    got = store.read_review_lock("s1")
    assert got == {**lock_with(), "deadline": 1600.0, "pid": os.getpid()}
    assert store.extend_review_lock("s1", "r1", 1700.0) is True
    assert (store.read_review_lock("s1") or {})["deadline"] == 1700.0
    leftovers = [p.name for p in session_dir(tmp_path).iterdir()]
    assert leftovers == ["review.lock"]  # no temporary file stays behind


def test_extend_review_lock_leaves_a_foreign_lock_alone(tmp_path: Path) -> None:
    store = Store(tmp_path)
    assert store.acquire_review_lock("s1", lock_with("other"))
    assert store.extend_review_lock("s1", "r1", 1600.0) is False
    assert store.read_review_lock("s1") == lock_with("other")


def test_extend_review_lock_never_creates_a_lock(tmp_path: Path) -> None:
    store = Store(tmp_path)
    assert store.extend_review_lock("s1", "r1", 1600.0) is False
    assert store.read_review_lock("s1") is None
    assert not (session_dir(tmp_path) / "review.lock").exists()


def test_extend_review_lock_retries_a_denied_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(tmp_path)
    assert store.acquire_review_lock("s1", lock_with())
    real = os.replace
    calls: list[int] = []

    def flaky(src: Any, dst: Any) -> None:
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("busy")
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    assert store.extend_review_lock("s1", "r1", 1600.0) is True
    assert len(calls) == 3
    calls.clear()

    def always(src: Any, dst: Any) -> None:
        calls.append(1)
        raise PermissionError("busy")

    monkeypatch.setattr(os, "replace", always)
    assert store.extend_review_lock("s1", "r1", 1700.0) is False
    assert len(calls) == 3
    assert (store.read_review_lock("s1") or {})["deadline"] == 1600.0
    assert [p.name for p in session_dir(tmp_path).iterdir()] == ["review.lock"]


def test_lock_is_stale_by_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", raising=False)
    store = Store(tmp_path)
    grace = STALE_GRACE_SECONDS
    # locked long ago, but the deadline was moved out: alive until it passes
    lock = lock_with(deadline=5000.0)
    assert not store.lock_is_stale("s1", lock, now=5000.0 + grace)
    assert store.lock_is_stale("s1", lock, now=5000.0 + grace + 1)
    # the old rule: locked_ts + timeout + grace
    plain = lock_with()
    assert not store.lock_is_stale("s1", plain, now=1000.0 + 300 + grace)
    assert store.lock_is_stale("s1", plain, now=1000.0 + 300 + grace + 1)
    # a deadline that is not a number is not used
    for bad in (True, "5000", None):
        odd = lock_with(deadline=bad)
        assert store.lock_is_stale("s1", odd, now=1000.0 + 300 + grace + 1)


def test_reclaim_waits_out_a_reader_holding_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows the rename fails while another process reads the lock."""
    store = Store(tmp_path)
    store.acquire_review_lock(
        "s1",
        {"review_id": "dead", "locked_ts": 1.0, "upto": "e9", "source": "hook"},
    )
    real = os.replace
    failures = [PermissionError("held by a reader")]

    def busy_once(src: Any, dst: Any) -> None:
        if failures and Path(src).name == "review.lock":
            raise failures.pop()
        real(src, dst)

    monkeypatch.setattr("live_agent_review.store.os.replace", busy_once)
    assert store.reclaim_stale_lock("s1") is True
    assert failures == [] and store.read_review_lock("s1") is None


def test_a_stale_lock_row_keeps_the_turn_of_its_lock(tmp_path: Path) -> None:
    store = Store(tmp_path)
    assert store.acquire_review_lock(
        "s1", {"review_id": "x", "upto": "e1", "locked_ts": 1.0, "turn": "p1"}
    )
    assert store.reclaim_stale_lock("s1")
    row = store.last_review("s1")
    assert row is not None and row["turn"] == "p1"


def test_a_lock_is_abandoned_as_soon_as_its_process_is_gone(tmp_path: Path) -> None:
    done = subprocess.Popen([sys.executable, "-c", ""])
    done.wait()
    store = Store(tmp_path)
    lock = {"review_id": "r1", "deadline": time.time() + 300}
    assert store.lock_is_stale("s1", {**lock, "pid": done.pid})
    # Its number may mean another process where a `cli` review was started.
    assert not store.lock_is_stale("s1", {**lock, "pid": done.pid, "source": "cli"})
    for alive in (os.getpid(), os.getppid(), None, "1", True, 0, -1):
        assert not store.lock_is_stale("s1", {**lock, "pid": alive})


def test_a_start_that_was_cut_off_is_told_from_a_slow_one(tmp_path: Path) -> None:
    done = subprocess.Popen([sys.executable, "-c", ""])
    done.wait()
    store = Store(tmp_path)
    now = time.time()
    lock = {"review_id": "r1", "deadline": now + 60, "starter": done.pid}
    lock["locked_ts"] = now - NO_NOTE_GRACE_SECONDS - 1
    assert store.acquire_review_lock("s1", lock)
    # The hook is still at work, or a version before 0.2.1 wrote the lock.
    assert not store.lock_is_stale("s1", {**lock, "starter": os.getpid()})
    assert not store.lock_is_stale("s1", {**lock, "starter": None})
    # It was killed a moment ago: the review may have been started unnoted.
    assert not store.lock_is_stale("s1", {**lock, "locked_ts": now})
    # The hook is gone, and the note is of an earlier review, or there is none.
    assert store.lock_is_stale("s1", lock)
    store.note_start("s1", "r0", os.getpid())
    assert store.lock_is_stale("s1", lock)
    # It did start the review: that one is slow, or has died, or took over.
    store.note_start("s1", "r1", os.getpid())
    assert not store.lock_is_stale("s1", lock)
    store.note_start("s1", "r1", done.pid)
    assert store.lock_is_stale("s1", lock)
    # Whoever started it: at the end of a turn that is the hook that waits.
    assert store.lock_is_stale("s1", {**lock, "starter": os.getpid(), "locked_ts": now})
    assert not store.lock_is_stale("s1", {**lock, "pid": os.getpid()})
    assert [p.name for p in store.session_dir("s1").iterdir() if "tmp" in p.name] == []


def test_the_review_process_names_itself_in_its_lock(tmp_path: Path) -> None:
    store = Store(tmp_path)
    assert store.acquire_review_lock("s1", {"review_id": "r1"})
    assert store.extend_review_lock("s1", "r1", time.time() + 5)
    assert (store.read_review_lock("s1") or {})["pid"] == os.getpid()
