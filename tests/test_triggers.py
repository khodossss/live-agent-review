from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from live_agent_review import hook, triggers
from live_agent_review.models import Event, EventType
from live_agent_review.store import STALE_GRACE_SECONDS, START_GRACE_SECONDS, Store

_counter = iter(range(10**6))


def ev(kind: EventType, tool: str | None = None, **inp: Any) -> Event:
    n = next(_counter)
    data: dict[str, Any] = {}
    if tool is not None:
        data["tool"] = tool
        data["input"] = inp
    return Event(id=f"e{n}", session_id="s1", type=kind, ts=1000.0 + n, data=data)


def edit(path: str = "a.py") -> Event:
    return ev(EventType.TOOL_COMPLETED, "Edit", file_path=path)


def fail(tool: str = "Bash") -> Event:
    return ev(EventType.TOOL_FAILED, tool, command="false")


def ok(tool: str = "Read") -> Event:
    return ev(EventType.TOOL_COMPLETED, tool, file_path="x")


def bash(command: str, kind: EventType = EventType.TOOL_COMPLETED) -> Event:
    return ev(kind, "Bash", command=command)


def stop() -> Event:
    return ev(EventType.TURN_FINISHED)


def prompt() -> Event:
    return ev(EventType.PROMPT_SUBMITTED)


def test_nothing_due_in_empty_or_prompt_only_window() -> None:
    assert not triggers.review_due([])
    assert not triggers.review_due([prompt(), prompt()])
    assert triggers.due_rule([]) is None


def test_r1_turn_end_after_code_change() -> None:
    assert triggers.due_rule([prompt(), edit(), stop()]) == "R1"
    assert (
        triggers.due_rule([ev(EventType.TOOL_COMPLETED, "Write", file_path="a")])
        is None
    )
    assert (
        triggers.due_rule(
            [ev(EventType.TOOL_COMPLETED, "NotebookEdit", notebook_path="n"), stop()]
        )
        == "R1"
    )


def test_r1_needs_the_turn_end_after_a_change() -> None:
    # a question-turn's end, then the next turn's first edit: mid-turn, not R1
    assert triggers.due_rule([prompt(), stop(), prompt(), edit()]) is None
    assert triggers.due_rule([edit(), stop(), prompt()]) == "R1"
    assert triggers.due_rule([edit(), stop(), ok()]) == "R1"
    assert triggers.due_rule([stop(), edit()]) is None


def test_r1_not_without_code_change() -> None:
    assert triggers.due_rule([prompt(), ok(), stop()]) is None
    # a failed call alone does not open a review at the end of a turn
    assert triggers.due_rule([prompt(), fail(), stop()]) is None
    # a code change that was only attempted does not count
    assert (
        triggers.due_rule([ev(EventType.TOOL_FAILED, "Edit", file_path="a"), stop()])
        is None
    )


def test_r2_three_files_but_not_two() -> None:
    assert triggers.due_rule([edit("a"), edit("b")]) is None
    assert triggers.due_rule([edit("a"), edit("b"), edit("c")]) == "R2"
    # the same file thrice is one file
    assert triggers.due_rule([edit("a"), edit("a"), edit("a")]) is None


def test_r2_six_edit_events_but_not_five() -> None:
    assert triggers.due_rule([edit("a")] * 5) is None
    assert triggers.due_rule([edit("a")] * 6) == "R2"


def test_r3_tests_after_a_code_change() -> None:
    for command in (
        "pytest -q",
        "uv run pytest tests/",
        "python -m pytest",
        "go test ./...",
        "cargo test",
        "npm test",
        "npm run test",
        "pnpm test",
        "yarn test",
        "npx jest",
        "npx vitest run",
        "uv run python tools/gate.py",
        "dotnet test",
        "mvn test",
        "./gradlew test",
        "gradle test",
        "make test",
        "tox",
        "nox -s tests",
        "python -m unittest",
    ):
        assert triggers.due_rule([edit(), bash(command)]) == "R3", command
    assert triggers.due_rule([edit(), bash("pytest", EventType.TOOL_FAILED)]) == "R3"


def test_r3_not_without_prior_change_or_for_other_commands() -> None:
    assert triggers.due_rule([bash("pytest")]) is None
    assert triggers.due_rule([bash("pytest"), edit()]) is None  # the change is later
    assert triggers.due_rule([edit(), bash("ls -la")]) is None
    assert triggers.due_rule([edit(), bash("git status")]) is None


def test_r4_three_failures_in_a_row_but_not_two() -> None:
    assert triggers.due_rule([fail(), fail()]) is None
    assert triggers.due_rule([fail(), fail(), fail()]) == "R4"
    assert triggers.due_rule([prompt(), fail(), fail(), fail()]) == "R4"


def test_r4_interrupted_by_a_success_or_by_non_call_events_ignored() -> None:
    assert triggers.due_rule([fail(), fail(), ok(), fail()]) is None
    assert triggers.due_rule([fail(), ok(), fail(), fail()]) is None
    assert triggers.due_rule([fail(), prompt(), fail(), stop(), fail()]) == "R4"


def test_rule_order_is_r1_first() -> None:
    assert triggers.due_rule([edit("a"), edit("b"), edit("c"), stop()]) == "R1"


def test_modes_change_volume_rules_and_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", raising=False)
    economy, thorough = triggers.MODES["economy"], triggers.MODES["thorough"]
    five = [edit(name) for name in "abcde"]
    assert triggers.due_rule(five, mode=economy) is None
    assert triggers.due_rule([*five, edit("f")], mode=economy) == "R2"
    assert triggers.due_rule([edit(), bash("pytest")], mode=economy) is None
    assert triggers.due_rule([edit(), stop()], mode=economy) == "R1"
    assert triggers.due_rule([fail()] * 3, mode=economy) == "R4"
    assert triggers.due_rule([edit("a"), edit("b")], mode=thorough) == "R2"
    assert triggers.max_reviews(economy) == 5
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "7")
    assert triggers.max_reviews(economy) == 7  # the ceiling set by hand wins


def test_load_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MODE", raising=False)
    config = tmp_path / "live-agent-review.toml"
    assert triggers.load_mode(tmp_path) is triggers.BALANCED
    config.write_text('mode = "economy"\n', encoding="utf-8")
    assert triggers.load_mode(tmp_path).name == "economy"
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODE", "thorough")
    assert triggers.load_mode(tmp_path).name == "thorough"
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODE", "cheap")
    assert triggers.load_mode(tmp_path) is triggers.BALANCED
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MODE")
    for text in ('mode = "cheap"', "mode = 1", "mode = "):
        config.write_text(text, encoding="utf-8")
        assert triggers.load_mode(tmp_path) is triggers.BALANCED


def test_the_hook_starts_no_test_review_in_economy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[str] = []
    monkeypatch.setattr(triggers, "spawn_review", lambda *a: started.append(a[1]))
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MODE", raising=False)
    store = Store(tmp_path)
    events = [edit(), bash("pytest")]
    write_events(store, events)
    session = events[-1].session_id
    config = tmp_path / "live-agent-review.toml"
    config.write_text('mode = "economy"', encoding="utf-8")
    triggers.maybe_start_review(store, session, events[-1])
    assert started == []
    config.unlink()
    triggers.maybe_start_review(store, session, events[-1])
    assert started == [session]


def write_events(store: Store, events: list[Event]) -> None:
    for event in events:
        store.append_event(event)


def test_max_reviews_default_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", raising=False)
    assert triggers.max_reviews() == 20
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "3")
    assert triggers.max_reviews() == 3
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "junk")
    assert triggers.max_reviews() == 20


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, str, str]]:
    calls: list[tuple[Path, str, str]] = []
    monkeypatch.setattr(
        triggers, "spawn_review", lambda root, sid, rid: calls.append((root, sid, rid))
    )
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", raising=False)
    return calls


def due_window(store: Store) -> Event:
    events = [prompt(), edit(), stop()]
    write_events(store, events)
    return events[-1]


def test_maybe_start_spawns_once_and_writes_the_lock(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    trigger = due_window(store)
    triggers.maybe_start_review(store, "s1", trigger)
    assert len(spawned) == 1
    root, sid, rid = spawned[0]
    assert (root, sid) == (tmp_path, "s1")
    lock = store.read_review_lock("s1")
    assert lock is not None
    assert lock["review_id"] == rid
    assert lock["trigger_event_id"] == trigger.id == lock["upto"]
    assert lock["trigger_rule"] == "R1" and lock["source"] == "hook"
    assert lock["boundary"] is None
    # the lock is live: a second call neither reads the journal nor spawns
    triggers.maybe_start_review(store, "s1", trigger)
    assert len(spawned) == 1


def test_the_starter_names_itself_and_the_process_it_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(triggers, "spawn_review", lambda *a: 4321)
    store = Store(tmp_path)
    triggers.maybe_start_review(store, "s1", due_window(store))
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["starter"] == os.getpid()
    note = json.loads((store.session_dir("s1") / "review.start").read_text())
    assert note == {"review_id": lock["review_id"], "pid": 4321}


def test_live_lock_means_the_journal_is_not_read(
    tmp_path: Path,
    spawned: list[tuple[Path, str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = Store(tmp_path)
    trigger = due_window(store)
    assert store.acquire_review_lock("s1", {"review_id": "x", "locked_ts": 9e99})

    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("journal read under a live lock")

    monkeypatch.setattr(Store, "events", boom)
    triggers.maybe_start_review(store, "s1", trigger)
    assert spawned == []


def test_not_due_spawns_nothing_and_takes_no_lock(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    events = [prompt(), ok()]
    write_events(store, events)
    triggers.maybe_start_review(store, "s1", events[-1])
    assert spawned == [] and store.read_review_lock("s1") is None


def capped_turn(store: Store, cap: int) -> Event:
    """One turn whose reviews used up `cap` model calls; returns its prompt."""
    first = prompt()
    events = [first, edit(), stop()]
    write_events(store, events)
    for n in range(cap):
        store.append_review(
            "s1",
            {
                "review_id": f"r{n}",
                "upto": events[-1].id,
                "outcome": "ok",
                "model_called": True,
                "turn": first.id,
            },
        )
    return first


def test_a_new_turn_gets_reviews_after_the_last_turn_used_up_the_cap(
    tmp_path: Path,
    spawned: list[tuple[Path, str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "2")
    store = Store(tmp_path)
    capped_turn(store, 2)
    second = prompt()
    events = [second, edit(), stop()]
    write_events(store, events)
    triggers.maybe_start_review(store, "s1", events[-1])
    assert len(spawned) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["turn"] == second.id


def test_the_cap_still_holds_within_one_turn(
    tmp_path: Path,
    spawned: list[tuple[Path, str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No prompt after the last review: the same turn, its reviews count.
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "2")
    store = Store(tmp_path)
    capped_turn(store, 2)
    events = [edit(), stop()]
    write_events(store, events)
    triggers.maybe_start_review(store, "s1", events[-1])
    assert spawned == []


def test_a_turn_inherited_from_the_last_review_is_written_into_the_lock(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    first = capped_turn(store, 1)
    events = [edit(), stop()]
    write_events(store, events)
    triggers.maybe_start_review(store, "s1", events[-1])
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["turn"] == first.id


def test_the_harness_prompt_id_names_the_turn_even_past_the_tail(
    tmp_path: Path,
    spawned: list[tuple[Path, str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The new prompt lies farther back than the tail the decision reads: the
    # turn still comes from the trigger's `prompt_id`, not from the last review.
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "1")
    monkeypatch.setattr(triggers, "TRIGGER_MAX_LINES", 3)
    store = Store(tmp_path)
    first = [prompt(), edit(), stop()]
    for event in first:
        event.data["prompt_id"] = "p1"
    write_events(store, first)
    store.append_review(
        "s1",
        {"review_id": "r0", "upto": first[-1].id, "model_called": True, "turn": "p1"},
    )
    second = [prompt(), ok(), ok(), ok(), ok(), edit(), stop()]
    for event in second:
        event.data["prompt_id"] = "p2"
    write_events(store, second)
    triggers.maybe_start_review(store, "s1", second[-1])
    assert len(spawned) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["turn"] == "p2"


def test_the_same_prompt_id_stays_under_the_cap(
    tmp_path: Path,
    spawned: list[tuple[Path, str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "1")
    store = Store(tmp_path)
    events = [prompt(), edit(), stop(), edit(), stop()]
    for event in events:
        event.data["prompt_id"] = "p1"
    write_events(store, events[:3])
    store.append_review(
        "s1",
        {"review_id": "r0", "upto": events[2].id, "model_called": True, "turn": "p1"},
    )
    write_events(store, events[3:])
    triggers.maybe_start_review(store, "s1", events[-1])
    assert spawned == []


def test_turn_of_skips_late_rows_of_lost_locks() -> None:
    rows: list[dict[str, Any]] = [{"turn": "a"}, {"turn": "b", "lock_lost": True}]
    assert triggers.turn_of(stop(), [edit()], rows) == "a"
    assert triggers.turn_of(stop(), [edit()], []) is None


def test_boundary_comes_from_the_last_review(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    first = due_window(store)
    store.append_review("s1", {"review_id": "r0", "upto": first.id, "outcome": "ok"})
    # after the boundary only a turn end: no code change since -> not due
    again = stop()
    store.append_event(again)
    triggers.maybe_start_review(store, "s1", again)
    assert spawned == []
    more = [edit(), stop()]
    write_events(store, more)
    triggers.maybe_start_review(store, "s1", more[-1])
    assert len(spawned) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["boundary"] == first.id


def test_review_cap_per_session(
    tmp_path: Path,
    spawned: list[tuple[Path, str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "2")
    store = Store(tmp_path)
    trigger = due_window(store)
    for name in ("r0", "r1"):
        store.append_review(
            "s1",
            {
                "review_id": name,
                "upto": None,
                "outcome": "failed",
                "model_called": True,
            },
        )
    triggers.maybe_start_review(store, "s1", trigger)
    assert spawned == []


def test_stale_lock_is_reclaimed_logged_and_decision_remade(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    trigger = due_window(store)
    old = {"review_id": "dead", "locked_ts": 1.0, "upto": trigger.id, "boundary": None}
    assert store.acquire_review_lock("s1", old)
    triggers.maybe_start_review(store, "s1", trigger)
    last = store.reviews("s1")[0]
    assert (last["review_id"], last["outcome"], last["reason"]) == (
        "dead",
        "failed",
        "stale_lock",
    )
    # the stale review's window was consumed (boundary moves also on failure)
    assert spawned == []


def test_spawn_failure_removes_the_lock_and_is_logged_by_the_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import json

    def refuse(root: Path, sid: str, rid: str) -> None:
        raise OSError("cannot spawn")

    monkeypatch.setattr(triggers, "spawn_review", refuse)
    monkeypatch.delenv(hook.REVIEWER_ENV, raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    out = io.StringIO()
    for payload in (
        {"hook_event_name": "UserPromptSubmit", "prompt": "go"},
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Edit",
            "tool_input": {"file_path": "a.py"},
        },
        {"hook_event_name": "Stop"},
    ):
        code = hook.run(io.StringIO(json.dumps({"session_id": "s1", **payload})), out)
        assert code == 0
    assert out.getvalue() == ""
    store = Store(tmp_path)
    assert store.read_review_lock("s1") is None
    log = (tmp_path / ".live-agent-review" / "hook-errors.log").read_text(
        encoding="utf-8"
    )
    assert "OSError" in log and "cannot spawn" in log


def test_hook_starts_the_review_on_a_due_event(
    tmp_path: Path,
    spawned: list[tuple[Path, str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import json

    monkeypatch.delenv(hook.REVIEWER_ENV, raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    out = io.StringIO()
    for payload in (
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Edit",
            "tool_input": {"file_path": "a.py"},
        },
        {"hook_event_name": "Stop"},
    ):
        hook.run(io.StringIO(json.dumps({"session_id": "s1", **payload})), out)
    assert out.getvalue() == ""
    assert len(spawned) == 1


def test_two_concurrent_calls_start_exactly_one_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(tmp_path)
    trigger = due_window(store)
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", raising=False)
    started: list[str] = []
    gate = threading.Barrier(8)
    monkeypatch.setattr(
        triggers, "spawn_review", lambda root, sid, rid: started.append(rid)
    )

    def call() -> None:
        gate.wait()
        triggers.maybe_start_review(Store(tmp_path), "s1", trigger)

    threads = [threading.Thread(target=call) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(started) == 1


def test_cap_counts_only_model_calls(
    tmp_path: Path,
    spawned: list[tuple[Path, str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "2")
    store = Store(tmp_path)
    trigger = due_window(store)
    for row in (
        {"outcome": "skipped", "reason": "empty"},
        {"outcome": "failed", "reason": "stale_lock"},
        {"outcome": "failed", "reason": "no_claude"},
        {"outcome": "failed", "reason": "error:UnknownEventError"},
        {"outcome": "ok", "reason": None, "model_called": True},
    ):
        store.append_review("s1", {"upto": None, **row})
    triggers.maybe_start_review(store, "s1", trigger)
    assert len(spawned) == 1  # only one counted row so far, cap is 2


def test_r2_fires_on_the_tail_when_the_boundary_is_far(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    first = ok()
    write_events(store, [first])
    store.append_review("s1", {"review_id": "r0", "upto": first.id, "outcome": "ok"})
    # a long stretch of reading since the boundary, then volume of changes
    write_events(store, [ok() for _ in range(5 * triggers.TRIGGER_MAX_LINES)])
    last = [edit("a.py"), edit("b.py"), edit("c.py")]
    write_events(store, last)
    triggers.maybe_start_review(store, "s1", last[-1])
    assert len(spawned) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["trigger_rule"] == "R2"
    assert lock["boundary"] == first.id  # the review itself starts at the boundary


def test_boundary_skips_a_row_of_a_review_that_lost_its_lock(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    first = due_window(store)
    store.append_review("s1", {"review_id": "r0", "upto": first.id, "outcome": "ok"})
    more = [edit(), stop()]
    write_events(store, more)
    # a late row of an old review, which was taken for abandoned and lost its lock
    store.append_review(
        "s1",
        {"review_id": "old", "upto": "e-way-back", "outcome": "ok", "lock_lost": True},
    )
    triggers.maybe_start_review(store, "s1", more[-1])
    assert len(spawned) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["boundary"] == first.id


def shell_change(*files: str, cut: int = 0, command: str = "sed -i s/a/b/ x") -> Event:
    event = bash(command)
    if files:
        event.data["changed_files"] = list(files)
    if cut:
        event.data["changed_files_cut"] = cut
    return event


def test_a_shell_call_with_changed_files_is_a_code_change() -> None:
    assert triggers.is_code_change(shell_change("/r/a.py"))
    assert triggers.is_code_change(shell_change(cut=3))
    assert not triggers.is_code_change(shell_change())
    failed = ev(EventType.TOOL_FAILED, "Bash", command="x")
    failed.data["changed_files"] = ["/r/a.py"]
    assert triggers.is_code_change(failed)
    other = ev(EventType.TOOL_COMPLETED, "Read", file_path="x")
    other.data["changed_files"] = ["/r/a.py"]
    assert not triggers.is_code_change(other)


def test_changed_paths() -> None:
    assert triggers.changed_paths(edit("a.py")) == ["a.py"]
    assert triggers.changed_paths(shell_change("/r/a", "/r/b")) == ["/r/a", "/r/b"]
    assert triggers.changed_paths(shell_change(cut=2)) == []
    assert triggers.changed_paths(bash("ls")) == []


def test_r1_after_a_shell_change() -> None:
    assert triggers.due_rule([prompt(), shell_change("/r/a.py"), stop()]) == "R1"
    assert triggers.due_rule([prompt(), shell_change(), stop()]) is None


def test_r2_three_files_in_one_shell_event() -> None:
    assert triggers.due_rule([shell_change("/a", "/b")]) is None
    assert triggers.due_rule([shell_change("/a", "/b", "/c")]) == "R2"
    # the same files across events and tools are counted once
    assert triggers.due_rule([shell_change("/a", "/b"), edit("/a")]) is None


def test_r3_change_and_tests_in_one_command() -> None:
    both = shell_change("/r/a.py", command="cat > a.py <<EOF\n[x]\nEOF\npytest -q")
    assert triggers.due_rule([both]) == "R3"
    plain = shell_change("/r/a.py", command="cat > a.py <<EOF\n[x]\nEOF")
    assert triggers.due_rule([plain]) is None


@pytest.mark.parametrize(
    "command",
    [
        "npm test",
        "npm run gate",
        "npm run test:e2e",
        "pnpm test",
        "yarn test",
        "pnpm run typecheck",
        "bun run check",
        "npx vitest run",
        "npx jest",
    ],
)
def test_r3_recognises_scripts_of_other_ecosystems(command: str) -> None:
    assert triggers.due_rule([edit(), bash(command)]) == "R3", command


@pytest.mark.parametrize(
    "command",
    ["npm run build", "npm install", "yarn add lodash", "npm run lint"],
)
def test_r3_ignores_other_package_scripts(command: str) -> None:
    assert triggers.due_rule([edit(), bash(command)]) is None, command


@pytest.mark.parametrize(
    "command",
    [
        "pnpm --filter web test",
        "pnpm -F web test",
        "pnpm --filter=web test",
        "pnpm -r test",
        "pnpm --recursive run typecheck",
        "yarn workspace web test",
        "yarn workspaces foreach run test",
        "npm test --workspace=web",
        "npm run test -w web",
        "npm --prefix web test",
        "cd app && pnpm test",
        "npm.cmd test",
        "C:\\x\\npm.cmd run test",
        "NPM.CMD run-script test:e2e",
        "pnpm 'test'",
        "npm run lint && npm test",
        "npm run check",
        "bun run gate",
    ],
)
def test_r3_package_manager_forms(command: str) -> None:
    assert triggers.due_rule([edit(), bash(command)]) == "R3", command


@pytest.mark.parametrize(
    "command",
    [
        "npm run lint:check",
        "npm run format:check",
        "pnpm run prettier:check",
        "npm run lint",
        "npm run build",
        "npm install",
        "yarn add lodash",
        "pnpm --filter web build",
        "yarn workspace web build",
        "npm run eslint-check",
        "echo npm",
    ],
)
def test_r3_package_manager_non_tests(command: str) -> None:
    assert triggers.due_rule([edit(), bash(command)]) is None, command


def test_package_script_test_is_linear_in_the_command_length() -> None:
    command = "pnpm " + "-x " * 1300
    assert triggers._package_script_test(command) is False
    assert triggers._package_script_test(command + "test") is True


CUSTOM = ("make ci", "./scripts/check.sh", "just verify")


def custom(command: str, commands: tuple[str, ...] = CUSTOM) -> str | None:
    return triggers.due_rule([edit(), bash(command)], lambda: commands)


def test_custom_commands_are_recognised_only_with_the_list() -> None:
    assert triggers.due_rule([edit(), bash("just verify")]) is None
    assert custom("just verify") == "R3"
    assert custom("./scripts/check.sh --fast") == "R3"
    assert custom("make ci") == "R3"


def test_custom_command_words_must_be_consecutive_and_case_exact() -> None:
    assert custom("just --quiet verify") is None
    assert custom("verify just") is None
    assert custom("Just Verify") is None
    assert custom("make   ci") == "R3"


def test_custom_command_in_a_later_segment_and_with_quotes() -> None:
    assert custom("cd app && just verify") == "R3"
    assert custom("cd app; make ci | tee out") == "R3"
    assert custom("'just' \"verify\"") == "R3"


def test_custom_list_adds_to_the_built_in_recognition() -> None:
    assert custom("pytest -q", ("make ci",)) == "R3"


def test_test_commands_are_not_asked_when_r1_or_r2_fired() -> None:
    def boom() -> tuple[str, ...]:
        raise AssertionError("asked")

    assert triggers.due_rule([edit(), stop()], boom) == "R1"
    assert triggers.due_rule([edit("a"), edit("b"), edit("c")], boom) == "R2"


def test_test_commands_are_not_asked_without_a_shell_call_or_a_change() -> None:
    def boom() -> tuple[str, ...]:
        raise AssertionError("asked")

    assert triggers.due_rule([edit()], boom) is None
    assert triggers.due_rule([bash("just verify")], boom) is None
    assert triggers.due_rule([edit(), ok("Read")], boom) is None


def test_test_commands_are_not_asked_when_built_in_recognised() -> None:
    def boom() -> tuple[str, ...]:
        raise AssertionError("asked")

    assert triggers.due_rule([edit(), bash("pytest")], boom) == "R3"
    assert triggers.due_rule([edit(), bash("pnpm -r test")], boom) == "R3"


def test_test_commands_are_asked_once_for_several_shell_calls() -> None:
    calls: list[int] = []

    def counted() -> tuple[str, ...]:
        calls.append(1)
        return ()

    window = [edit(), bash("ls"), bash("git status"), bash("pwd")]
    assert triggers.due_rule(window, counted) is None
    assert len(calls) == 1


def test_load_test_commands(tmp_path: Path) -> None:
    assert triggers.load_test_commands(tmp_path) == ()
    toml = tmp_path / "live-agent-review.toml"
    toml.write_text('[triggers]\ntest_commands = ["make ci", "just verify"]\n')
    assert triggers.load_test_commands(tmp_path) == ("make ci", "just verify")
    toml.write_text("[triggers\n")
    assert triggers.load_test_commands(tmp_path) == ()
    toml.write_bytes(b"[triggers]\n# \xff\xfe\n")
    assert triggers.load_test_commands(tmp_path) == ()
    toml.write_text('[triggers]\ntest_commands = [""]\n')
    assert triggers.load_test_commands(tmp_path) == ()
    toml.write_text("[triggers]\nbogus = 1\n")
    assert triggers.load_test_commands(tmp_path) == ()
    toml.write_text("[reviewers.default]\nenabled = true\n")
    assert triggers.load_test_commands(tmp_path) == ()


def test_parse_triggers_table() -> None:
    assert triggers.parse_triggers_table({}) == ()
    assert triggers.parse_triggers_table({"test_commands": ["a b"]}) == ("a b",)
    bads: list[Any] = [
        [],
        {"other": 1},
        {"test_commands": "make ci"},
        {"test_commands": [1]},
        {"test_commands": [" "]},
        {"test_commands": [""]},
        {"test_commands": ["x"] * 51},
        {"test_commands": ["x" * 201]},
    ]
    for bad in bads:
        with pytest.raises(ValueError):
            triggers.parse_triggers_table(bad)
    assert len(triggers.parse_triggers_table({"test_commands": ["x"] * 50})) == 50
    assert triggers.parse_triggers_table({"test_commands": ["x" * 200]})


def test_unknown_key_message_names_the_known_key() -> None:
    with pytest.raises(ValueError, match=r"unknown key \(known: test_commands\)"):
        triggers.parse_triggers_table({"other": 1})


def test_maybe_start_review_uses_the_custom_command_of_the_store_root(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    (tmp_path / "live-agent-review.toml").write_text(
        '[triggers]\ntest_commands = ["just verify"]\n', encoding="utf-8"
    )
    store = Store(tmp_path)
    events = [prompt(), edit(), bash("just verify")]
    write_events(store, events)
    triggers.maybe_start_review(store, "s1", events[-1])
    assert len(spawned) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["trigger_rule"] == "R3"


def test_maybe_start_review_without_the_file_does_not_start_on_it(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    events = [prompt(), edit(), bash("just verify")]
    write_events(store, events)
    triggers.maybe_start_review(store, "s1", events[-1])
    assert spawned == []


def test_windows_spawn_flags_open_no_console_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # DETACHED_PROCESS (0x8) leaves the venv launcher without a console, and
    # Windows gives the real interpreter a new visible one: no DETACHED_PROCESS.
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv(triggers.SPAWN_FLAGS_ENV, raising=False)
    flags = triggers._spawn_kwargs()["creationflags"]
    assert flags == 0x200 | 0x08000000  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    assert not flags & 0x8


def test_the_spawn_flags_variable_still_replaces_the_windows_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv(triggers.SPAWN_FLAGS_ENV, "8")
    assert triggers._spawn_kwargs() == {"creationflags": 8}


def test_hook_and_end_of_review_racing_start_exactly_one_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", raising=False)
    started: list[str] = []
    monkeypatch.setattr(
        triggers, "spawn_review", lambda root, sid, rid: started.append(rid)
    )
    errors: list[BaseException] = []

    def side(gate: threading.Barrier, call: Callable[[], None]) -> threading.Thread:
        def work() -> None:
            gate.wait()
            try:
                call()
            except BaseException as exc:
                errors.append(exc)

        return threading.Thread(target=work)

    for round_ in range(25):
        root = tmp_path / f"r{round_}"
        store = Store(root)
        trigger = due_window(store)
        started.clear()
        gate = threading.Barrier(2)
        threads = [
            side(
                gate, partial(triggers.maybe_start_review, Store(root), "s1", trigger)
            ),
            side(gate, partial(triggers.start_review_after, Store(root), "s1")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        assert len(started) == 1
        lock = store.read_review_lock("s1")
        assert lock is not None and lock["review_id"] == started[0]
        assert lock["source"] in ("hook", "after_review")


def test_start_review_after_judges_the_last_event_of_the_journal(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    triggers.start_review_after(store, "s1")  # no journal: nothing
    assert spawned == []
    trigger = due_window(store)
    triggers.start_review_after(store, "s1")
    assert len(spawned) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None
    assert lock["source"] == "after_review"
    assert lock["trigger_event_id"] == lock["upto"] == trigger.id


def test_the_hook_path_still_writes_source_hook_or_the_given_one(
    tmp_path: Path, spawned: list[tuple[Path, str, str]]
) -> None:
    store = Store(tmp_path)
    trigger = due_window(store)
    triggers.maybe_start_review(store, "s1", trigger, source="after_review")
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["source"] == "after_review"


def test_a_started_lock_is_abandoned_after_the_start_grace_if_nobody_takes_it(
    tmp_path: Path,
    spawned: list[tuple[Path, str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A review process that dies before it takes its lock over must not hold
    # the window for the whole review timeout.
    monkeypatch.delenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", raising=False)
    store = Store(tmp_path)
    triggers.maybe_start_review(store, "s1", due_window(store))
    lock = store.read_review_lock("s1")
    assert lock is not None
    assert lock["deadline"] - lock["locked_ts"] == pytest.approx(START_GRACE_SECONDS)
    limit = lock["locked_ts"] + START_GRACE_SECONDS + STALE_GRACE_SECONDS
    assert not store.lock_is_stale("s1", lock, now=limit - 1)
    assert store.lock_is_stale("s1", lock, now=limit + 1)


def skip_row(event: Event) -> dict[str, Any]:
    """The row of a review that no reviewer took."""
    return {"outcome": "skipped", "reason": "no_reviewer", "upto": event.id}


def started_rules(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[str, str | None]]:
    """(rule, boundary) of every review started from here on."""
    started: list[tuple[str, str | None]] = []

    def spawn(root: Path, sid: str, rid: str) -> None:
        lock = store.read_review_lock(sid)
        assert lock is not None
        started.append((lock["trigger_rule"], lock["boundary"]))
        store.release_review_lock(sid, rid)

    monkeypatch.setattr(triggers, "spawn_review", spawn)
    return started


def test_changes_no_reviewer_took_are_reviewed_at_the_turn_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(tmp_path)
    started = started_rules(store, monkeypatch)
    tests = bash("pytest")
    write_events(store, [edit(), tests])
    store.append_review("s1", skip_row(tests))
    end = ev(EventType.TURN_FINISHED)
    write_events(store, [end])
    triggers.maybe_start_review(store, "s1", end)
    assert started == [("R1", None)]


def test_a_skip_is_not_repeated_on_every_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(tmp_path)
    started = started_rules(store, monkeypatch)
    end = ev(EventType.TURN_FINISHED)
    write_events(store, [edit("a.py"), edit("b.py"), edit("c.py"), end])
    store.append_review("s1", skip_row(end))
    prompt = ev(EventType.PROMPT_SUBMITTED)
    write_events(store, [prompt])
    triggers.maybe_start_review(store, "s1", prompt)
    read = ok()
    write_events(store, [read])
    triggers.maybe_start_review(store, "s1", read)
    assert started == []


def test_a_finished_review_still_moves_the_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(tmp_path)
    started = started_rules(store, monkeypatch)
    first, tests = edit(), bash("pytest")
    write_events(store, [first, tests])
    store.append_review("s1", {"outcome": "ok", "reason": None, "upto": first.id})
    store.append_review("s1", skip_row(tests))
    end = ev(EventType.TURN_FINISHED)
    write_events(store, [end])
    triggers.maybe_start_review(store, "s1", end)
    assert started == []  # the only change was reviewed
    write_events(store, [edit(), end2 := ev(EventType.TURN_FINISHED)])
    triggers.maybe_start_review(store, "s1", end2)
    assert started == [("R1", first.id)]
