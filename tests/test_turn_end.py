"""The end of a turn in a session nobody attends: it waits for a running review."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from live_agent_review import cli, delivery, hook, triggers, turn_end
from live_agent_review.models import (
    Category,
    Finding,
    Severity,
    file_fingerprint,
)
from live_agent_review.store import Store

SID = "sess-t"


class Reviews:
    """Stands for the detached review process: `spawn` runs in a thread, holds the
    lock for `delay` seconds, stores its findings and its row, frees the lock."""

    def __init__(self, repo: Path) -> None:
        self.repo, self.store = repo, Store(repo)
        self.started: list[str] = []
        self.delay = 0.3
        self.findings = 1
        self.dies = False
        self.pid: int | None = None
        self.gate: threading.Event | None = None
        self.threads: list[threading.Thread] = []

    def spawn(self, root: Path, session_id: str, review_id: str) -> None:
        self.started.append(review_id)
        thread = threading.Thread(target=self.work, args=(review_id,), daemon=True)
        self.threads.append(thread)
        thread.start()

    def hold(self) -> None:
        """The reviews run until `let_go`, however slow the computer is."""
        self.gate = threading.Event()

    def let_go(self) -> None:
        assert self.gate is not None
        self.gate.set()
        self.join()

    def running(self) -> bool:
        return self.store.read_review_lock(SID) is not None

    def work(self, review_id: str) -> None:
        if self.gate is not None:
            self.gate.wait(120)
        else:
            time.sleep(self.delay)
        if self.pid is not None:
            self.store._rewrite_lock(SID, review_id, pid=self.pid)
        if self.dies:
            return
        lock = self.store.read_review_lock(SID) or {}
        for _ in range(self.findings):
            self.store.add_findings([self.finding(review_id)])
        row = {**lock, "outcome": "ok", "findings": self.findings}
        self.store.append_review(SID, {**row, "model_called": True, "cost_usd": 0.1})
        self.store.release_review_lock(SID, review_id)
        triggers.start_review_after(self.store, SID)

    def finding(self, review_id: str) -> Finding:
        return Finding(
            id=uuid.uuid4().hex,
            session_id=SID,
            severity=Severity.INFO,
            category=Category.CODE,
            message=f"finding of {review_id}",
            evidence="a.py:1",
            file="a.py",
            revision=file_fingerprint(self.repo / "a.py"),
            review_id=review_id,
            ts=time.time(),
        )

    def join(self) -> None:
        for thread in self.threads:
            thread.join(60)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / ".git").mkdir()
    (tmp_path / "a.py").write_text("x = 1\n", "utf-8")
    (tmp_path / "session.jsonl").write_bytes(b"")
    for name in ("CLAUDE_PROJECT_DIR", hook.REVIEWER_ENV, delivery.NO_DELIVERY_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(turn_end.ATTENDED_ENV, "0")
    return tmp_path


@pytest.fixture
def reviews(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Reviews:
    stand = Reviews(repo)
    monkeypatch.setattr(triggers, "spawn_review", stand.spawn)
    return stand


@pytest.fixture
def polls(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The sleeps of the wait at the end of a turn. How long a turn is held is judged
    by their number: seconds of the clock also measure the load of the computer."""
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        time.sleep(seconds)

    watched = SimpleNamespace(
        sleep=sleep, time=time.time, perf_counter=time.perf_counter
    )
    monkeypatch.setattr(turn_end, "time", watched)
    return slept


# As many sleeps as fit into two seconds: a turn held for nothing goes on after them.
SOON = int(2 / turn_end.POLL_SECONDS)


def send(repo: Path, event: str, wait: float | None = 60, **more: Any) -> str:
    codex = more.pop("codex", False)
    payload = {
        "hook_event_name": event,
        "session_id": SID,
        "cwd": str(repo),
        "prompt_id": "turn-1",
        "transcript_path": str(repo / "session.jsonl"),
        **more,
    }
    out = io.StringIO()
    code = hook.run(io.StringIO(json.dumps(payload)), out, codex=codex, wait=wait)
    assert code == 0
    return out.getvalue()


def edit(repo: Path, text: str = "x = 2\n") -> str:
    (repo / "a.py").write_text(text, "utf-8")
    target = {"file_path": str(repo / "a.py")}
    return send(repo, "PostToolUse", tool_name="Edit", tool_input=target)


def run_tests(repo: Path) -> str:
    command = {"command": "pytest -q"}
    return send(repo, "PostToolUse", tool_name="Bash", tool_input=command)


def stop(repo: Path, active: bool = False, **more: Any) -> str:
    return send(repo, "Stop", stop_hook_active=active, **more)


def rows(repo: Path) -> list[dict[str, Any]]:
    return Store(repo).turn_ends(SID)


def no_errors(repo: Path) -> bool:
    return not (repo / ".live-agent-review" / hook.ERROR_LOG).exists()


def test_the_closing_review_is_waited_for_and_its_finding_holds_the_turn(
    repo: Path, reviews: Reviews, polls: list[float]
) -> None:
    edit(repo)
    out = stop(repo)
    assert f"finding of {reviews.started[0]}" in out
    assert len(reviews.started) == 1
    (row,) = rows(repo)
    assert row["ended"] == "finished" and row["held"] is True
    assert row["waited"] > 0.2 and 0 < len(polls) < 25
    assert no_errors(repo)


def test_a_review_begun_in_the_middle_of_the_turn_is_waited_for(
    repo: Path, reviews: Reviews
) -> None:
    edit(repo)
    run_tests(repo)
    assert len(reviews.started) == 1  # R3 covers the last change: no second review
    assert f"finding of {reviews.started[0]}" in stop(repo)
    assert len(reviews.started) == 1


def test_changes_after_the_running_review_get_one_more(
    repo: Path, reviews: Reviews
) -> None:
    edit(repo)
    run_tests(repo)
    edit(repo, "x = 3\n")
    reviews.findings = 1
    out = stop(repo)
    reviews.join()
    assert len(reviews.started) == 2  # by us or by the first one, never by both
    assert f"finding of {reviews.started[1]}" in out


@pytest.mark.parametrize("value", ["1", None])
def test_a_session_with_a_person_does_not_wait(
    repo: Path,
    reviews: Reviews,
    polls: list[float],
    monkeypatch: pytest.MonkeyPatch,
    value: str | None,
) -> None:
    if value is None:
        monkeypatch.delenv(turn_end.ATTENDED_ENV)
    else:
        monkeypatch.setenv(turn_end.ATTENDED_ENV, value)
    reviews.hold()
    edit(repo)
    assert stop(repo) == ""
    assert polls == [] and reviews.running()
    assert rows(repo) == []
    reviews.let_go()
    # The finding waits for the next boundary, as before.
    assert "finding of" in send(repo, "Stop", stop_hook_active=False)


def test_hooks_installed_without_a_limit_do_not_wait(
    repo: Path, reviews: Reviews, polls: list[float]
) -> None:
    """The harness would cancel them after 10 seconds and drop the output."""
    reviews.hold()
    edit(repo)
    assert send(repo, "Stop", wait=None, stop_hook_active=False) == ""
    assert polls == [] and reviews.running()
    reviews.let_go()


def test_a_slow_review_does_not_hold_the_turn_past_the_limit(
    repo: Path, reviews: Reviews, polls: list[float]
) -> None:
    reviews.hold()
    edit(repo)
    began = time.monotonic()
    assert send(repo, "Stop", wait=3, stop_hook_active=False) == ""
    assert time.monotonic() - began > 2.9 and 0 < len(polls) <= 16
    assert reviews.running()
    (row,) = rows(repo)
    assert (row["ended"], row["held"]) == ("limit", False)
    assert row["review_id"] == reviews.started[0]
    reviews.let_go()
    # A resumed session gets it at its first boundary.
    assert "finding of" in stop(repo, prompt_id="turn-2")


def ended_process() -> int:
    """The number of a process that has run and ended."""
    done = subprocess.Popen([sys.executable, "-c", ""])
    done.wait()
    return done.pid


def test_a_review_process_that_died_ends_the_wait_at_once(
    repo: Path,
    reviews: Reviews,
    polls: list[float],
    capsys: pytest.CaptureFixture[str],
) -> None:
    reviews.dies = True
    reviews.pid = ended_process()
    edit(repo)
    said = json.loads(stop(repo))  # to the user only, the turn is not held
    assert set(said) == {"systemMessage"} and "without a result" in str(said)
    (row,) = rows(repo)
    assert row["ended"] == "finished" and len(polls) < SOON
    store = Store(repo)
    assert store.read_review_lock(SID) is None
    assert [r["reason"] for r in store.reviews(SID)] == ["stale_lock"]
    assert "ended without a result" in usage_of(repo, capsys, "status")


def test_a_hook_killed_before_it_started_the_review_does_not_hold_the_turn(
    repo: Path,
    reviews: Reviews,
    polls: list[float],
    capsys: pytest.CaptureFixture[str],
) -> None:
    now = time.time() - 10
    edit(repo)
    reviews.join()
    store = Store(repo)
    last = store.events(SID)[-1].id
    lock = {"review_id": "cut", "upto": last, "locked_ts": now, "source": "hook"}
    store.acquire_review_lock(
        SID, {**lock, "deadline": now + 60, "starter": ended_process()}
    )
    assert "ended without a result" in usage_of(repo, capsys, "status")
    stop(repo)
    (row,) = rows(repo)
    assert row["ended"] != "limit" and len(polls) < SOON
    assert store.read_review_lock(SID) is None
    assert "stale_lock" in [r.get("reason") for r in store.reviews(SID)]


def test_a_review_that_dies_at_its_start_does_not_hold_the_turn(
    repo: Path,
    reviews: Reviews,
    polls: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hook that waits has started it itself, so the starter is alive."""
    edit(repo)
    reviews.join()
    monkeypatch.setattr(triggers, "spawn_review", lambda *a: ended_process())
    stop(repo)
    (row,) = rows(repo)
    assert row["ended"] != "limit" and len(polls) < SOON
    assert "stale_lock" in [r.get("reason") for r in Store(repo).reviews(SID)]


def test_a_dead_review_process_does_not_hold_the_turn_past_the_limit(
    repo: Path, reviews: Reviews
) -> None:
    reviews.dies = True
    edit(repo)
    assert send(repo, "Stop", wait=3, stop_hook_active=False) == ""
    assert rows(repo)[0]["ended"] == "limit"
    assert len(reviews.started) == 1


def test_a_turn_without_changes_is_not_delayed(
    repo: Path, reviews: Reviews, polls: list[float]
) -> None:
    run_tests(repo)
    assert stop(repo) == ""
    (row,) = rows(repo)
    assert row["ended"] == "idle" and polls == []


def test_the_fix_is_reviewed_once_and_then_the_turn_ends(
    repo: Path, reviews: Reviews
) -> None:
    """Every review has something to say and the worker changes the code each
    time: the turn still ends, after `MAX_HOLDS` holds, and nothing is started
    that nobody could read."""
    edit(repo)
    outputs = [stop(repo)]
    for number in range(4):
        edit(repo, f"x = 1{number}\n")
        outputs.append(stop(repo, active=True))
    held = [bool(o) for o in outputs]
    assert held == [True, True, False, False, False]
    assert len(reviews.started) == turn_end.MAX_HOLDS == 2
    texts = "".join(outputs)
    assert all(texts.count(f"finding of {r}") == 1 for r in reviews.started)
    assert rows(repo)[-1]["ended"] == "last"
    # The next turn reviews what this one left.
    assert stop(repo, prompt_id="turn-2")
    assert len(reviews.started) == 3


def test_the_limit_is_one_for_all_holds_of_a_turn(
    repo: Path, reviews: Reviews, polls: list[float]
) -> None:
    reviews.delay = 1
    edit(repo)
    assert stop(repo)
    limit = rows(repo)[0]["waited"] + 0.5  # half a second is left for the next hold
    polls.clear()
    reviews.hold()
    edit(repo, "x = 5\n")
    assert send(repo, "Stop", wait=limit, stop_hook_active=True) == ""
    assert rows(repo)[1]["ended"] == "limit" and len(polls) <= 3
    reviews.let_go()


def test_a_turn_continued_by_another_hook_is_not_held(
    repo: Path, reviews: Reviews
) -> None:
    edit(repo)
    assert stop(repo, active=True) == ""
    assert reviews.started == []


def test_with_delivery_switched_off_nothing_waits(
    repo: Path,
    reviews: Reviews,
    polls: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(delivery.NO_DELIVERY_ENV, "1")
    reviews.hold()
    edit(repo)
    assert stop(repo) == ""
    assert polls == [] and reviews.running()
    assert rows(repo) == []
    reviews.let_go()


def test_a_failure_while_waiting_lets_the_turn_end(
    repo: Path, reviews: Reviews, monkeypatch: pytest.MonkeyPatch
) -> None:
    edit(repo)

    def broken(*_: Any) -> None:
        raise OSError("disk")

    monkeypatch.setattr(Store, "read_review_lock", broken)
    assert stop(repo) == ""


def meta(source: Any) -> str:
    payload = {"source": source, "base_instructions": {"text": "y" * 50_000}}
    return json.dumps({"type": "session_meta", "payload": payload}) + "\n"


@pytest.mark.parametrize(
    ("first", "waits"),
    [
        (meta("exec"), True),
        (meta("cli"), False),
        (meta("vscode"), False),
        (meta({"subagent": "review"}), False),
        ("not json\n", False),
        ("", False),
    ],
)
def test_codex_exec_is_known_by_its_session_file(
    repo: Path, reviews: Reviews, first: str, waits: bool
) -> None:
    # The variable of a Claude Code session around it says nothing about Codex.
    (repo / "session.jsonl").write_text(first, "utf-8")
    edit(repo)
    out = stop(repo, codex=True)
    assert bool(rows(repo)) is waits
    if waits:
        assert json.loads(out)["decision"] == "block"
    else:
        assert out == ""
    reviews.join()


def test_no_session_file_means_no_waiting(repo: Path, reviews: Reviews) -> None:
    edit(repo)
    assert stop(repo, codex=True, transcript_path=None) == ""
    assert rows(repo) == []
    reviews.join()


@pytest.mark.parametrize(
    ("words", "wait"),
    [
        (["hook"], None),
        (["hook", "--wait", "120"], 120.0),
        (["hook", "--codex", "--plugin", "--wait", "7"], 7.0),
        (["hook", "--wait"], None),
        (["hook", "--wait", "soon"], None),
        (["hook", "--wait", "nan"], None),
        (["hook", "--wait", "99999"], float(turn_end.WAIT_SECONDS)),
    ],
)
def test_the_limit_comes_with_the_command(
    monkeypatch: pytest.MonkeyPatch, words: list[str], wait: float | None
) -> None:
    seen: list[Any] = []

    def run(*_: Any, **named: Any) -> int:
        seen.append(named["wait"])
        return 0

    monkeypatch.setattr(hook, "run", run)
    assert cli.main(words) == 0
    assert seen == [wait]


def usage_of(repo: Path, capsys: pytest.CaptureFixture[str], *words: str) -> str:
    capsys.readouterr()
    assert cli.main([*words, "--project", str(repo)]) == 0
    return capsys.readouterr().out


def test_status_and_usage_name_what_did_not_arrive(
    repo: Path, reviews: Reviews, capsys: pytest.CaptureFixture[str]
) -> None:
    reviews.hold()
    edit(repo)
    send(repo, "Stop", wait=3, stop_hook_active=False)
    out = usage_of(repo, capsys, "status")
    assert "1 review is running" in out
    reviews.let_go()
    out = usage_of(repo, capsys, "status")
    assert "findings not shown to the agent: 1 waiting" in out
    assert "$0.10 of $0.10" in out
    out = usage_of(repo, capsys, "usage", "--session", SID)
    assert f"finding of {reviews.started[0]}" in out
    assert "waiting" in out


def test_status_names_a_review_that_died(
    repo: Path, reviews: Reviews, capsys: pytest.CaptureFixture[str]
) -> None:
    reviews.dies = True
    edit(repo)
    send(repo, "Stop", wait=3, stop_hook_active=False)
    store = Store(repo)
    store.extend_review_lock(SID, reviews.started[0], time.time() - 1000)
    assert "1 review ended without a result" in usage_of(repo, capsys, "status")


def test_status_says_when_the_last_changes_have_no_review(
    repo: Path, reviews: Reviews, capsys: pytest.CaptureFixture[str]
) -> None:
    edit(repo)
    stop(repo)
    assert "without a review" not in usage_of(repo, capsys, "status")
    edit(repo, "x = 9\n")
    assert "changes without a review" in usage_of(repo, capsys, "status")


def test_the_user_hears_once_that_reviews_fail(repo: Path, reviews: Reviews) -> None:
    store = Store(repo)

    def ended(review_id: str, outcome: str, **more: Any) -> None:
        store.append_review(SID, {"review_id": review_id, "outcome": outcome, **more})

    send(repo, "UserPromptSubmit", prompt="go")
    ended("r1", "failed", reason="timeout")
    said = json.loads(run_tests(repo))
    assert (
        set(said) == {"systemMessage"} and "no answer in time" in said["systemMessage"]
    )
    assert run_tests(repo) == ""
    ended("r2", "failed", reason="timeout")
    assert run_tests(repo) == ""  # the same reason is not told again
    ended("r3", "failed", reason="config", detail="no such model")
    assert "no such model" in send(repo, "UserPromptSubmit", prompt="go on")
    ended("r4", "failed", reason="no_claude")
    ended("r5", "ok")
    assert run_tests(repo) == ""  # it works again
    assert no_errors(repo)


def test_a_failure_at_the_end_of_a_codex_turn_does_not_hold_it(
    repo: Path, reviews: Reviews
) -> None:
    row = {"review_id": "r1", "outcome": "failed", "reason": "exit_code"}
    Store(repo).append_review(SID, row)
    said = json.loads(send(repo, "Stop", codex=True, stop_hook_active=False))
    assert set(said) == {"systemMessage"} and no_errors(repo)
