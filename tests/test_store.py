from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from live_agent_review.models import Event, EventType
from live_agent_review.store import Store, UnknownEventError

SRC = Path(__file__).resolve().parents[1] / "src"


def make_event(n: int, session: str = "s1", **data: Any) -> Event:
    return Event(
        id=f"e{n}",
        session_id=session,
        type=EventType.TOOL_COMPLETED,
        ts=float(n),
        data=dict(data),
    )


def events_file(tmp_path: Path, session: str = "s1") -> Path:
    return tmp_path / ".live-agent-review" / "sessions" / session / "events.jsonl"


def test_append_and_read_in_order(tmp_path: Path) -> None:
    store = Store(tmp_path)
    for n in range(5):
        store.append_event(make_event(n))
    assert [e.id for e in store.events("s1")] == [f"e{n}" for n in range(5)]
    assert events_file(tmp_path).read_bytes().count(b"\n") == 5


def test_one_event_is_one_compact_utf8_line(tmp_path: Path) -> None:
    event = make_event(1, text="привет")
    Store(tmp_path).append_event(event)
    raw = events_file(tmp_path).read_bytes()
    assert raw.endswith(b"\n")
    assert json.loads(raw.decode("utf-8")) == event.to_dict()
    assert "привет".encode() in raw
    assert b", " not in raw and b": " not in raw


def test_sessions_do_not_mix(tmp_path: Path) -> None:
    store = Store(tmp_path)
    store.append_event(make_event(1, session="a"))
    store.append_event(make_event(2, session="b"))
    assert [e.id for e in store.events("a")] == ["e1"]
    assert [e.id for e in store.events("b")] == ["e2"]


def test_missing_session_has_no_events(tmp_path: Path) -> None:
    assert Store(tmp_path).events("nope") == []


@pytest.mark.parametrize(
    ("after", "expected"),
    [("e0", ["e1", "e2"]), ("e1", ["e2"]), ("e2", [])],
)
def test_after_returns_events_strictly_after(
    tmp_path: Path, after: str, expected: list[str]
) -> None:
    store = Store(tmp_path)
    for n in range(3):
        store.append_event(make_event(n))
    assert [e.id for e in store.events("s1", after=after)] == expected


def test_unknown_after_is_an_explicit_error(tmp_path: Path) -> None:
    store = Store(tmp_path)
    store.append_event(make_event(1))
    with pytest.raises(UnknownEventError):
        store.events("s1", after="missing")


def test_unknown_after_without_session_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(UnknownEventError):
        Store(tmp_path).events("nope", after="e1")
    assert issubclass(UnknownEventError, LookupError)


@pytest.mark.parametrize(
    "bad",
    [
        "../x",
        "",
        "a/b",
        "a\\b",
        ".hidden",
        "x" * 129,
        "a b",
        "a.",
        "CON",
        "con",
        "PRN",
        "Aux",
        "NUL",
        "nul.txt",
        "COM1",
        "com9.log",
        "LPT1",
        "lpt9.x.y",
    ],
)
def test_invalid_session_id_is_rejected(tmp_path: Path, bad: str) -> None:
    store = Store(tmp_path)
    with pytest.raises(ValueError):
        store.append_event(make_event(1, session=bad))
    with pytest.raises(ValueError):
        store.events(bad)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_names_that_only_look_reserved_are_fine(tmp_path: Path) -> None:
    store = Store(tmp_path)
    for name in ["CONSOLE", "com10", "COM0", "nulled", "a.b", "x-1"]:
        store.append_event(make_event(1, session=name))
        assert len(store.events(name)) == 1


def test_non_ascii_survives(tmp_path: Path) -> None:
    store = Store(tmp_path)
    store.append_event(make_event(1, text="Проверка ✓ 日本語 é"))
    assert store.events("s1")[0].data["text"] == "Проверка ✓ 日本語 é"


def test_broken_and_incomplete_lines_are_skipped(tmp_path: Path) -> None:
    store = Store(tmp_path)
    store.append_event(make_event(1))
    path = events_file(tmp_path)
    with path.open("ab") as fh:
        fh.write(b"{not json\n")
        fh.write(b'{"id": "x", "session_id": "s1", "type": "alien", "ts": 1}\n')
    store.append_event(make_event(2))
    with path.open("ab") as fh:
        fh.write(b'{"id": "e3", "session_id"')
    assert [e.id for e in store.events("s1")] == ["e1", "e2"]
    assert [e.id for e in store.events("s1", after="e1")] == ["e2"]


CHILD = """
import sys, time
from pathlib import Path
from live_agent_review.models import Event, EventType
from live_agent_review.store import Store

root, proc = Path(sys.argv[1]), int(sys.argv[2])
count, start_at = int(sys.argv[3]), float(sys.argv[4])
store = Store(root)
while time.time() < start_at:
    time.sleep(0.001)
for n in range(count):
    size = 20 + (n * 37 + proc * 101) % 5000
    store.append_event(
        Event(
            id=f"{proc}-{n}",
            session_id="shared",
            type=EventType.TOOL_COMPLETED,
            ts=time.time(),
            data={"proc": proc, "n": n, "pad": "ü" * size},
        )
    )
"""


def test_append_from_several_processes_loses_nothing(tmp_path: Path) -> None:
    procs, count = 6, 250
    env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONUTF8": "1"}
    start_at = time.time() + 3.0
    children = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                CHILD,
                str(tmp_path),
                str(p),
                str(count),
                str(start_at),
            ],
            env=env,
            stderr=subprocess.PIPE,
        )
        for p in range(procs)
    ]
    for child in children:
        _, err = child.communicate(timeout=120)
        assert child.returncode == 0, err.decode(errors="replace")

    raw = events_file(tmp_path, "shared").read_bytes()
    lines = raw.split(b"\n")
    assert lines.pop() == b""
    assert len(lines) == procs * count
    seen: set[tuple[int, int]] = set()
    for line in lines:
        data = json.loads(line.decode("utf-8"))["data"]
        seen.add((data["proc"], data["n"]))
    assert seen == {(p, n) for p in range(procs) for n in range(count)}
    assert len(Store(tmp_path).events("shared")) == procs * count


def test_a_failed_request_write_leaves_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(tmp_path)

    def broken(fd: int, data: bytes) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(os, "write", broken)
    with pytest.raises(OSError):
        store.save_request("s1", "r1", "default", "text")
    monkeypatch.undo()
    assert not list((tmp_path / ".live-agent-review").rglob("r1.*"))
    store.save_request("s1", "r1", "default", "text")  # not blocked by a leftover
