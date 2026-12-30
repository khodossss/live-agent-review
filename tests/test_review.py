from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from io import StringIO
from pathlib import Path
from typing import Any

import pytest

from live_agent_review import (
    cli,
    hook,
    notices,
    outcomes,
    redact,
    review,
    reviewers,
    triggers,
)
from live_agent_review.capture import event_from_payload
from live_agent_review.delivery import staleness
from live_agent_review.models import (
    Event,
    EventType,
    Finding,
    file_fingerprint,
    line_hashes,
)
from live_agent_review.store import (
    START_GRACE_SECONDS,
    Store,
    boundary_of,
    judged_to,
)

# The limit of a review whose fake reviewer hangs, in seconds. It has to outlast git
# and the start of the fake on a busy machine: over 4 s were seen for the start alone.
HANGS = "15"

FAKE = """\
import json
import os
import sys
import time

d = os.environ["FAKE_DIR"]
request = sys.stdin.buffer.read()
with open(os.path.join(d, "request.txt"), "wb") as handle:
    handle.write(request)
call = {
    "argv": sys.argv[1:],
    "reviewer": os.environ.get("LIVE_AGENT_REVIEW_REVIEWER"),
    "no_git_status": os.environ.get("CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS"),
    "cwd": os.getcwd(),
}
with open(os.path.join(d, "call.json"), "w") as handle:
    json.dump(call, handle)
# Every call is also kept on its own: calls/<n>.json and calls/<n>.txt.
calls = os.path.join(d, "calls")
os.makedirs(calls, exist_ok=True)
number = len([n for n in os.listdir(calls) if n.endswith(".json")])
with open(os.path.join(calls, f"{number}.txt"), "wb") as handle:
    handle.write(request)
with open(os.path.join(calls, f"{number}.json"), "w") as handle:
    json.dump(call, handle)
mode = os.environ.get("FAKE_MODE", "ok")
if os.environ.get("FAKE_MODES"):  # one mode per call, in order; later ones are ok
    modes = os.environ["FAKE_MODES"].split(",")
    mode = modes[number] if number < len(modes) else "ok"
if mode == "sleep":
    with open(os.path.join(d, "pid"), "w") as handle:
        handle.write(str(os.getpid()))
    time.sleep(120)
if mode == "exit":
    sys.stderr.write("boom password=hunter2hunter2")
    sys.exit(3)
if mode == "badjson":
    print("this is not json")
    sys.exit(0)
if mode == "iserror":
    print(json.dumps({"type": "result", "subtype": "error_max_turns",
                      "is_error": True}))
    sys.exit(0)
if mode == "nostructured":
    print(json.dumps({"type": "result", "subtype": "success",
                      "is_error": False, "result": "text"}))
    sys.exit(0)
if os.environ.get("FAKE_TOUCH"):  # the worker edits a file during the call
    with open(os.environ["FAKE_TOUCH"], "a") as handle:
        handle.write("touched = True\\n")
found = json.loads(os.environ.get("FAKE_FINDINGS", "[]"))
if os.environ.get("FAKE_FINDINGS_PER_CALL"):  # one list of findings per call
    per_call = json.loads(os.environ["FAKE_FINDINGS_PER_CALL"])
    found = per_call[number] if number < len(per_call) else []
if "--output-schema" in sys.argv:
    with open(sys.argv[sys.argv.index("--output-schema")+1]) as schema:
        loaded = json.load(schema)
        assert "findings" in loaded["properties"]
    with open(os.path.join(d, "schema.json"), "w") as handle:
        json.dump(loaded, handle)
    with open(sys.argv[sys.argv.index("-o")+1],"w") as answer:
        json.dump({"findings":found},answer)
    print("ignored")
    print(json.dumps({"type": "turn.completed", "usage": {
        "input_tokens": 10, "cached_input_tokens": 6, "output_tokens": 2}}))
    sys.exit(0)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "total_cost_usd": 0.0123, "permission_denials": [1, 2],
                  "modelUsage": {"m": {"inputTokens": 1, "outputTokens": 2,
                                       "cacheReadInputTokens": 3,
                                       "cacheCreationInputTokens": 4}},
                  "structured_output": {"findings": found}}))
"""


def git(cwd: Path, *args: str, date: str | None = None) -> str:
    env = dict(os.environ)
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        check=True,
    )
    return done.stdout.decode()


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake `claude`: records what it got into `FAKE_DIR`, answers by mode."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "fake_claude.py"
    script.write_text(FAKE, encoding="utf-8")
    if sys.platform == "win32":
        target = bin_dir / "claude.cmd"
        target.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        target = bin_dir / "claude"
        target.write_text(f"#!{sys.executable}\n{FAKE}", encoding="utf-8")
        target.chmod(0o755)
    record = tmp_path / "record"
    record.mkdir()
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CLAUDE", str(target))
    monkeypatch.setenv("FAKE_DIR", str(record))
    monkeypatch.delenv("FAKE_MODE", raising=False)
    monkeypatch.delenv("FAKE_MODES", raising=False)
    monkeypatch.delenv("FAKE_FINDINGS_PER_CALL", raising=False)
    monkeypatch.delenv("FAKE_TOUCH", raising=False)
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", raising=False)
    monkeypatch.delenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", raising=False)
    monkeypatch.delenv("LIVE_AGENT_REVIEW_MODEL", raising=False)
    monkeypatch.delenv("LIVE_AGENT_REVIEW_REVIEWER", raising=False)
    # The user's own Codex and its provider have no part in the tests.
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.delenv("LIVE_AGENT_REVIEW_CODEX_PROVIDER", raising=False)
    return record


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / ".gitignore").write_text(
        ".live-agent-review/\n.worktrees/\n", encoding="utf-8"
    )
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init", date="2020-01-01T00:00:00")
    return root


def ev(n: int, kind: EventType, **data: Any) -> Event:
    return Event(id=f"e{n}", session_id="s1", type=kind, ts=time.time(), data=data)


def edit_event(n: int, path: Path) -> Event:
    return ev(
        n,
        EventType.TOOL_COMPLETED,
        tool="Edit",
        input={"file_path": str(path)},
    )


def journal(store: Store, *events: Event) -> None:
    for event in events:
        store.append_event(event)


def take_lock(
    store: Store,
    upto: str,
    rule: str = "R1",
    boundary: str | None = None,
    turn: str | None = None,
) -> str:
    assert store.acquire_review_lock(
        "s1",
        {
            "review_id": "rid-" + upto,
            "trigger_event_id": upto,
            "trigger_ts": 1.0,
            "trigger_rule": rule,
            "boundary": boundary,
            "upto": upto,
            "locked_ts": time.time(),
            "source": "hook",
            **({} if turn is None else {"turn": turn}),
        },
    )
    return "rid-" + upto


def last_row(store: Store) -> dict[str, Any]:
    row = store.last_review("s1")
    assert row is not None
    return row


def request_text(fake: Path) -> str:
    return (fake / "request.txt").read_text(encoding="utf-8")


def standard_window(repo: Path) -> Store:
    store = Store(repo)
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "b.py").write_text("y = 1\n", encoding="utf-8")
    (repo / ".env").write_text("TOKEN=SECRET123\n", encoding="utf-8")
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="сделай x равным двум"),
        edit_event(2, repo / "a.py"),
        edit_event(3, repo / "b.py"),
        edit_event(4, repo / ".env"),
        ev(5, EventType.TURN_FINISHED),
    )
    return store


def test_successful_review(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    findings = [
        {
            "severity": "high",
            "category": "code",
            "message": "плохо",
            "evidence": "e2",
            "evidence_event_ids": ["e2"],
            "file": "a.py",
        },
        {
            "severity": "info",
            "category": "process",
            "message": "без доказательства",
            "evidence": "  ",
            "evidence_event_ids": [],
            "file": None,
        },
        {
            "severity": "warning",
            "category": "code",
            "message": "вне репо",
            "evidence": "x",
            "evidence_event_ids": [],
            "file": "/nowhere/else.py",
        },
    ]
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps(findings))
    before = time.time()
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0

    got = store.findings("s1")
    assert [f.message for f in got] == ["плохо", "вне репо"]
    assert got[0].file == "a.py"
    assert got[0].revision == file_fingerprint(repo / "a.py")
    assert got[1].file is None and got[1].revision is None

    row = last_row(store)
    assert row["outcome"] == "ok" and row["reason"] is None
    assert (row["findings"], row["rejected"]) == (2, 1)
    assert row["trigger_event_id"] == row["upto"] == "e5"
    assert row["trigger_rule"] == "R1" and row["source"] == "hook"
    assert row["boundary"] is None and row["events_during"] == 0
    assert before <= row["process_started"] <= row["findings_ready"] <= row["finished"]
    assert row["permission_denials"] == 2 and row["cost_usd"] == 0.0123
    assert row["usage"] == {"input": 1, "cache_write": 4, "cache_read": 3, "output": 2}
    assert row["exit_code"] == 0 and row["model"] == "sonnet"
    prints = row["fingerprints"]
    assert sorted(Path(p).name for p in prints) == ["a.py", "b.py"]
    assert all(v == file_fingerprint(Path(k)) for k, v in prints.items())
    assert store.read_review_lock("s1") is None

    call = json.loads((fake / "call.json").read_text(encoding="utf-8"))
    argv = call["argv"]
    assert argv[:5] == ["-p", "--model", "sonnet", "--output-format", "json"]
    assert argv[5] == "--json-schema"
    schema = json.loads(argv[6])
    assert schema["additionalProperties"] is False
    assert argv[7:] == [
        "--tools", "Read,Grep,Glob", "--strict-mcp-config",
        "--permission-mode", "dontAsk", "--settings", review.SETTINGS,
    ]  # fmt: skip
    assert call["reviewer"] == "1"
    # No git status snapshot of the review moment in the reviewer's context.
    assert call["no_git_status"] == "1"
    assert Path(call["cwd"]).resolve() == repo.resolve()

    text = request_text(fake)
    assert "сделай x равным двум" in text
    assert "-x = 1" in text and "+x = 2" in text  # tracked, uncommitted
    assert "+y = 1" in text  # untracked, whole
    assert "SECRET123" not in text and ".env" not in text.split("## Diff")[1]
    assert "The worker has NOT finished" not in text  # R1
    # the request, with the diff, is nowhere in the store
    for path in (repo / ".live-agent-review").rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert b"+x = 2" not in data and b"SECRET123" not in data


def test_midturn_rule_is_told_to_the_reviewer(repo: Path, fake: Path) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e4", rule="R2")
    assert review.run(repo, "s1", rid) == 0
    assert "The worker has NOT finished" in request_text(fake)
    assert last_row(store)["trigger_rule"] == "R2"


@pytest.mark.parametrize(
    ("mode", "reason", "extra"),
    [
        ("badjson", "invalid_output", {}),
        ("iserror", "invalid_output", {"subtype": "error_max_turns"}),
        ("nostructured", "invalid_output", {}),
        ("exit", "exit_code", {"exit_code": 3}),
    ],
)
def test_reviewer_failures(
    repo: Path,
    fake: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    reason: str,
    extra: dict[str, Any],
) -> None:
    store = standard_window(repo)
    monkeypatch.setenv("FAKE_MODE", mode)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 1
    row = last_row(store)
    assert (row["outcome"], row["reason"]) == ("failed", reason)
    for key, value in extra.items():
        assert row[key] == value
    if mode == "exit":
        assert "boom" in row["stderr_tail"] and "hunter2" not in row["stderr_tail"]
    assert store.findings("s1") == [] and store.read_review_lock("s1") is None
    assert row["upto"] == "e5"  # the boundary moves on failure too


def test_no_claude(repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = standard_window(repo)
    monkeypatch.delenv("LIVE_AGENT_REVIEW_CLAUDE")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 1
    row = last_row(store)
    assert (row["outcome"], row["reason"]) == ("failed", "no_claude")
    assert not (fake / "call.json").exists()


def test_a_configured_binary_that_does_not_start_is_no_claude(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    monkeypatch.setenv(
        "LIVE_AGENT_REVIEW_CLAUDE", str(repo / "no" / "such" / "claude.exe")
    )
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 1
    row = last_row(store)
    assert (row["outcome"], row["reason"]) == ("failed", "no_claude")
    # no model was called, so the cap does not count it
    assert row["model_called"] is False and not triggers.counts_against_cap(row)


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        done = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            check=False,
        )
        return str(pid) in done.stdout.decode(errors="replace")
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_timeout_kills_the_reviewer(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", HANGS)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 1
    row = last_row(store)
    assert (row["outcome"], row["reason"]) == ("failed", "timeout")
    pid = int((fake / "pid").read_text())
    deadline = time.time() + 10
    while alive(pid) and time.time() < deadline:
        time.sleep(0.2)
    assert not alive(pid)


def test_empty_window_or_empty_diff_is_skipped_without_a_call(
    repo: Path, fake: Path
) -> None:
    store = Store(repo)
    # failures only, no edits, so no diff (and not R4: that one goes on)
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        ev(2, EventType.TOOL_FAILED, tool="Bash", input={"command": "false"}),
    )
    rid = take_lock(store, "e2", rule="R3")
    assert review.run(repo, "s1", rid) == 0
    row = last_row(store)
    assert (row["outcome"], row["reason"]) == ("skipped", "empty")
    assert not (fake / "call.json").exists()
    # an edit that changed nothing: empty diff as well
    journal(store, edit_event(3, repo / "a.py"))
    rid = take_lock(store, "e3", boundary="e2")
    assert review.run(repo, "s1", rid) == 0
    assert last_row(store)["reason"] == "empty"
    assert not (fake / "call.json").exists()


def test_boundary_second_review_gets_only_later_events(repo: Path, fake: Path) -> None:
    store = Store(repo)
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="цель задачи"),
        edit_event(2, repo / "a.py"),
        ev(3, EventType.TURN_FINISHED),
    )
    rid = take_lock(store, "e3")
    # an event that arrives while the first review runs belongs to the next one
    journal(store, ev(4, EventType.TOOL_COMPLETED, tool="Read", input={}))
    assert review.run(repo, "s1", rid) == 0
    first = request_text(fake)
    assert '"id":"e2"' in first and '"id":"e3"' in first and '"id":"e4"' not in first
    assert last_row(store)["events_during"] == 1

    (repo / "b.py").write_text("y = 1\n", encoding="utf-8")
    journal(store, edit_event(5, repo / "b.py"), ev(6, EventType.TURN_FINISHED))
    rid = take_lock(store, "e6", boundary=last_row(store)["upto"])
    assert review.run(repo, "s1", rid) == 0
    second = request_text(fake)
    for gone in ('"id":"e2"', '"id":"e3"'):
        assert gone not in second
    for there in ('"id":"e4"', '"id":"e5"', '"id":"e6"'):
        assert there in second
    assert "цель задачи" in second  # the goal is the whole session's prompts


def test_edit_in_a_linked_working_copy_is_in_the_diff(repo: Path, fake: Path) -> None:
    copy = repo / ".worktrees" / "feat"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(copy))
    (copy / "a.py").write_text("x = 3\n", encoding="utf-8")
    store = Store(repo)  # the session was started in the main repo
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        edit_event(2, copy / "a.py"),
        ev(3, EventType.TURN_FINISHED),
    )
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    text = request_text(fake)
    assert "+x = 3" in text and "-x = 1" in text
    assert str(copy.resolve()) in text
    assert last_row(store)["outcome"] == "ok"


def test_committed_changes_stay_in_the_diff(repo: Path, fake: Path) -> None:
    store = Store(repo)
    journal(store, ev(1, EventType.PROMPT_SUBMITTED, prompt="go"))
    time.sleep(1.1)  # the base is chosen by whole seconds
    (repo / "a.py").write_text("x = 5\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "mid-session commit")
    journal(store, edit_event(2, repo / "a.py"), ev(3, EventType.TURN_FINISHED))
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    text = request_text(fake)
    assert "+x = 5" in text and "-x = 1" in text


def test_file_outside_any_repo_goes_by_path_only(
    repo: Path, fake: Path, tmp_path: Path
) -> None:
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "o.txt").write_text("OUTSIDE-CONTENT\n", encoding="utf-8")
    store = Store(repo)
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    journal(
        store,
        edit_event(1, repo / "a.py"),
        edit_event(2, other / "o.txt"),
        ev(3, EventType.TURN_FINISHED),
    )
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    text = request_text(fake)
    assert str((other / "o.txt").resolve()) in text and "OUTSIDE-CONTENT" not in text
    assert str((other / "o.txt").resolve()) in last_row(store)["fingerprints"]


def test_no_git_means_no_diff_and_a_skip(tmp_path: Path, fake: Path) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    store = Store(root)
    journal(store, edit_event(1, root / "a.py"), ev(2, EventType.TURN_FINISHED))
    rid = take_lock(store, "e2")
    assert review.run(root, "s1", rid) == 0
    assert last_row(store)["reason"] == "no_repo"


def test_lock_that_is_not_ours_ends_with_code_one(repo: Path, fake: Path) -> None:
    store = standard_window(repo)
    take_lock(store, "e5")
    assert review.run(repo, "s1", "someone-else") == 1
    assert store.read_review_lock("s1") is not None  # not removed
    assert store.reviews("s1") == []
    assert review.run(repo, "s1", "no-lock-at-all-for-this") == 1
    assert (repo / ".live-agent-review" / "review-errors.log").exists()


def test_manual_run_takes_its_own_lock(repo: Path, fake: Path) -> None:
    store = standard_window(repo)
    assert review.run(repo, "s1") == 0
    row = last_row(store)
    assert (row["source"], row["trigger_rule"], row["upto"]) == ("cli", "cli", "e5")
    assert store.read_review_lock("s1") is None
    assert review.run(repo, "nothing-here") == 0  # no events: nothing happens


def test_manual_run_does_not_run_beside_a_live_lock(repo: Path, fake: Path) -> None:
    store = standard_window(repo)
    take_lock(store, "e5")
    assert review.run(repo, "s1") == 1
    assert store.reviews("s1") == []


def test_cli_passes_the_review_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[tuple[Path, str, str | None]] = []

    def fake_run(root: Path, sid: str, rid: str | None = None) -> int:
        seen.append((root, sid, rid))
        return 0

    monkeypatch.setattr(review, "run", fake_run)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["review", "--session", "s9", "--review-id", "r9"]) == 0
    assert cli.main(["review", "--session", "s9"]) == 0
    assert seen == [(Path.cwd(), "s9", "r9"), (Path.cwd(), "s9", None)]


def test_detached_process_runs_the_review(repo: Path, fake: Path) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    started = time.time()
    triggers.spawn_review(repo, "s1", rid)
    assert time.time() - started < 5  # it did not wait
    deadline = time.time() + 60
    while not store.reviews("s1") and time.time() < deadline:
        time.sleep(0.2)
    row = last_row(store)
    assert row["outcome"] == "ok" and row["review_id"] == rid


def test_commit_in_the_second_of_the_first_event_stays_in_the_diff(
    repo: Path, fake: Path
) -> None:
    store = Store(repo)
    first = ev(1, EventType.PROMPT_SUBMITTED, prompt="go")
    journal(store, first)
    same_second = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(int(first.ts)))
    (repo / "a.py").write_text("x = 7\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "same second", date=same_second + "+0000")
    journal(store, edit_event(2, repo / "a.py"), ev(3, EventType.TURN_FINISHED))
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    text = request_text(fake)
    assert "+x = 7" in text and "-x = 1" in text


def test_r4_with_an_empty_diff_still_goes_to_the_reviewer(
    repo: Path, fake: Path
) -> None:
    store = Store(repo)
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        ev(2, EventType.TOOL_FAILED, tool="Bash", input={"command": "false"}),
    )
    rid = take_lock(store, "e2", rule="R4")
    assert review.run(repo, "s1", rid) == 0
    assert last_row(store)["outcome"] == "ok"
    text = request_text(fake)
    assert "(no diff: review of the process)" in text and '"id":"e2"' in text


def test_secret_in_a_finding_is_masked_before_it_is_stored(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    token = "sk-" + "a1" * 10
    found = [
        {"severity": "high", "category": "code", "message": f"key {token} leaked",
         "evidence": f"api_key = {token}", "evidence_event_ids": ["e2"],
         "file": "a.py"},
    ]  # fmt: skip
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps(found))
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    raw = (
        repo / ".live-agent-review" / "sessions" / "s1" / "findings.jsonl"
    ).read_text(encoding="utf-8")
    assert token not in raw and "[redacted:" in raw
    assert "SECRET-RULE" not in raw
    assert "Never quote secret values" in request_text(fake)


def test_unknown_evidence_ids_are_dropped_and_counted(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    found = [
        {"severity": "info", "category": "code", "message": "m", "evidence": "e",
         "evidence_event_ids": ["e2", "ghost", "e3", "ghost2"], "file": None},
    ]  # fmt: skip
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps(found))
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    (got,) = store.findings("s1")
    assert got.evidence_event_ids == ("e2", "e3")
    assert last_row(store)["unknown_evidence_ids"] == 2


def test_relative_finding_path_is_taken_from_the_working_copy(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = repo / ".worktrees" / "b"
    git(repo, "worktree", "add", "-q", "-b", "b", str(copy))
    (copy / "a.py").write_text("x = 3\n", encoding="utf-8")  # a.py is in both
    store = Store(repo)
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        edit_event(2, copy / "a.py"),
        ev(3, EventType.TURN_FINISHED),
    )
    found = [
        {"severity": "info", "category": "code", "message": "m", "evidence": "e",
         "evidence_event_ids": ["e2"], "file": "a.py"},
    ]  # fmt: skip
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps(found))
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    (got,) = store.findings("s1")
    assert got.file == ".worktrees/b/a.py"
    assert got.revision == file_fingerprint(copy / "a.py")
    assert got.revision != file_fingerprint(repo / "a.py")


@pytest.mark.parametrize("suffix", [":12", ":12:4", ":12-20"])
def test_a_line_number_after_the_path_is_cut_off(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    store = Store(repo)
    target = repo / "calc.py"
    target.write_text("x = 1\n", encoding="utf-8")
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        edit_event(2, target),
        ev(3, EventType.TURN_FINISHED),
    )
    found = [
        {"severity": "info", "category": "code", "message": "m", "evidence": "e",
         "evidence_event_ids": ["e2"], "file": "calc.py" + suffix},
        {"severity": "info", "category": "code", "message": "m", "evidence": "e",
         "evidence_event_ids": ["e2"], "file": str(target) + suffix},
    ]  # fmt: skip
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps(found))
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    row = last_row(store)
    for got in store.findings("s1"):
        assert got.file == "calc.py"
        assert got.revision is not None
        assert got.revision == row["fingerprints"][str(target.resolve())]


def test_exhausted_deadline_is_a_timeout_without_a_model_call(
    repo: Path, fake: Path
) -> None:
    store = standard_window(repo)
    assert store.acquire_review_lock(
        "s1",
        {
            "review_id": "rid-old",
            "trigger_event_id": "e5",
            "trigger_rule": "R1",
            "boundary": None,
            "upto": "e5",
            "locked_ts": time.time() - 10_000,  # the process was started very late
            "source": "hook",
        },
    )
    assert review.run(repo, "s1", "rid-old") == 1
    row = last_row(store)
    assert (row["outcome"], row["reason"]) == ("failed", "timeout")
    assert not (fake / "call.json").exists()


def test_git_gets_the_rest_of_the_deadline_and_claude_the_whole_rest(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", "100")
    assert store.acquire_review_lock(
        "s1",
        {
            "review_id": "rid-late",
            "trigger_event_id": "e5",
            "trigger_rule": "R1",
            "boundary": None,
            "upto": "e5",
            "locked_ts": time.time() - 90,  # about ten seconds are left
            "source": "hook",
        },
    )
    git_timeouts: list[float] = []
    real_run = subprocess.run

    def spy(*args: Any, **kwargs: Any) -> Any:
        git_timeouts.append(kwargs["timeout"])
        return real_run(*args, **kwargs)

    claude_timeouts: list[float] = []
    real_invoke = review._invoke

    def spy_invoke(
        argv: list[str], request: str, cwd: Path, timeout: float
    ) -> tuple[int | None, str, str]:
        claude_timeouts.append(timeout)
        return real_invoke(argv, request, cwd, timeout)

    monkeypatch.setattr(subprocess, "run", spy)
    monkeypatch.setattr(review, "_invoke", spy_invoke)
    assert review.run(repo, "s1", "rid-late") == 0
    assert git_timeouts and all(0 < t <= 10 for t in git_timeouts)
    assert len(claude_timeouts) == 1 and 0 < claude_timeouts[0] <= 10


def test_a_lock_taken_away_marks_the_row_lock_lost(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    ok_answer = json.dumps(
        {"subtype": "success", "is_error": False, "structured_output": {"findings": []}}
    )

    def steal(
        argv: list[str], request: str, cwd: Path, timeout: float
    ) -> tuple[int | None, str, str]:
        (repo / ".live-agent-review/sessions/s1/review.lock").unlink()
        assert store.acquire_review_lock("s1", {"review_id": "newcomer"})
        return 0, ok_answer, ""

    monkeypatch.setattr(review, "_invoke", steal)
    assert review.run(repo, "s1", rid) == 0
    assert last_row(store)["lock_lost"] is True
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["review_id"] == "newcomer"  # not removed


def test_own_lock_is_not_lost(repo: Path, fake: Path) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    assert not last_row(store).get("lock_lost")


def test_only_a_started_model_call_counts_against_the_cap(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    # a boundary that is not in the journal: refused before any call
    rid = take_lock(store, "e5", boundary="no-such-event")
    assert review.run(repo, "s1", rid) == 1
    row = last_row(store)
    assert row["reason"] == "error:UnknownEventError"
    assert row["model_called"] is False and not triggers.counts_against_cap(row)

    # git (or request building) breaks before the call
    def broken(*args: Any, **kwargs: Any) -> str:
        raise OSError("git is gone")

    with monkeypatch.context() as patch:
        patch.setattr(review, "_copy_diff", broken)
        rid = take_lock(store, "e5", boundary="e1")
        assert review.run(repo, "s1", rid) == 1
    row = last_row(store)
    assert row["reason"] == "error:OSError" and row["model_called"] is False
    assert not triggers.counts_against_cap(row)

    # after the call: a bad answer and a timeout both used the model
    monkeypatch.setenv("FAKE_MODE", "badjson")
    rid = take_lock(store, "e5", boundary="e2")
    assert review.run(repo, "s1", rid) == 1
    row = last_row(store)
    assert row["reason"] == "invalid_output" and row["model_called"] is True
    assert triggers.counts_against_cap(row)

    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", HANGS)
    rid = take_lock(store, "e5", boundary="e1")
    assert review.run(repo, "s1", rid) == 1
    row = last_row(store)
    assert row["reason"] == "timeout" and row["model_called"] is True
    assert triggers.counts_against_cap(row)


def test_copies_outside_the_store_root_are_added_for_the_reviewer(
    repo: Path, fake: Path, tmp_path: Path
) -> None:
    inner = repo / ".worktrees" / "feat"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(inner))
    (inner / "a.py").write_text("x = 3\n", encoding="utf-8")
    outer = tmp_path / "outer"
    outer.mkdir()
    git(outer, "init", "-q")
    (outer / "o.py").write_text("o = 1\n", encoding="utf-8")
    git(outer, "add", "-A")
    git(outer, "commit", "-q", "-m", "init", date="2020-01-01T00:00:00")
    (outer / "o.py").write_text("o = 2\n", encoding="utf-8")
    store = Store(repo)
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        edit_event(2, inner / "a.py"),
        edit_event(3, outer / "o.py"),
        ev(4, EventType.TURN_FINISHED),
    )
    rid = take_lock(store, "e4")
    assert review.run(repo, "s1", rid) == 0
    argv = json.loads((fake / "call.json").read_text(encoding="utf-8"))["argv"]
    added = [argv[i + 1] for i, arg in enumerate(argv) if arg == "--add-dir"]
    assert added == [str(outer.resolve())]  # one value per flag; none for `inner`
    assert str(inner.resolve()) not in argv
    assert argv.index("--add-dir") == argv.index("--strict-mcp-config") + 1
    assert argv.index("--add-dir") < argv.index("--settings")


def test_findings_carry_the_review_id_and_time_of_their_review(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    found = [
        {"severity": "info", "category": "code", "message": "m", "evidence": "e",
         "evidence_event_ids": ["e2"], "file": "a.py"},
        {"severity": "info", "category": "process", "message": "m", "evidence": "e",
         "evidence_event_ids": ["e2"], "file": None},
    ]  # fmt: skip
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps(found))
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    row = last_row(store)
    got = store.findings("s1")
    assert len(got) == 2
    for finding in got:
        assert finding.review_id == rid == row["review_id"]
        assert finding.ts is not None
        assert row["process_started"] <= finding.ts <= row["findings_ready"]


def test_the_row_names_base_and_head_of_each_working_copy(
    repo: Path, fake: Path, tmp_path: Path
) -> None:
    inner = repo / ".worktrees" / "feat"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(inner))
    (inner / "a.py").write_text("x = 3\n", encoding="utf-8")
    outer = tmp_path / "outer"
    outer.mkdir()
    git(outer, "init", "-q")
    (outer / "o.py").write_text("o = 1\n", encoding="utf-8")
    git(outer, "add", "-A")
    git(outer, "commit", "-q", "-m", "init", date="2020-01-01T00:00:00")
    (outer / "o.py").write_text("o = 2\n", encoding="utf-8")
    bare = tmp_path / "fresh"  # a repo with no commit: no base, no head
    bare.mkdir()
    git(bare, "init", "-q")
    (bare / "n.py").write_text("n = 1\n", encoding="utf-8")
    store = Store(repo)
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        edit_event(2, inner / "a.py"),
        edit_event(3, outer / "o.py"),
        edit_event(4, bare / "n.py"),
        ev(5, EventType.TURN_FINISHED),
    )
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    inner_head = git(inner, "rev-parse", "HEAD").strip()
    outer_head = git(outer, "rev-parse", "HEAD").strip()
    assert last_row(store)["copies"] == [
        {"top": str(inner.resolve()), "base": inner_head, "head": inner_head},
        {"top": str(outer.resolve()), "base": outer_head, "head": outer_head},
        {"top": str(bare.resolve()), "base": None, "head": None},
    ]


def test_base_and_head_differ_when_the_worker_commits_in_the_window(
    repo: Path, fake: Path, tmp_path: Path
) -> None:
    old = git(repo, "rev-parse", "HEAD").strip()
    late = tmp_path / "late"  # its only commit is made after the window opened
    late.mkdir()
    git(late, "init", "-q")
    store = Store(repo)
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        edit_event(2, repo / "a.py"),
        edit_event(3, late / "l.py"),
        ev(4, EventType.TURN_FINISHED),
    )
    (repo / "a.py").write_text("x = 5\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "mid-window")  # dated now: after the window start
    (late / "l.py").write_text("l = 1\n", encoding="utf-8")
    git(late, "add", "-A")
    git(late, "commit", "-q", "-m", "first")
    rid = take_lock(store, "e4")
    assert review.run(repo, "s1", rid) == 0
    new = git(repo, "rev-parse", "HEAD").strip()
    assert new != old
    assert last_row(store)["copies"] == [
        {"top": str(repo.resolve()), "base": old, "head": new},
        {
            "top": str(late.resolve()),
            "base": None,
            "head": git(late, "rev-parse", "HEAD").strip(),
        },
    ]
    assert "+x = 5" in request_text(fake)  # the diff runs from `base`, not `head`


def debug_on(repo: Path) -> None:
    mark = repo / ".live-agent-review" / "debug"
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text("", encoding="utf-8")


def saved_requests(repo: Path) -> Path:
    return repo / ".live-agent-review" / "sessions" / "s1" / "requests"


def test_debug_mode_saves_the_request_as_sent_with_secrets_masked(
    repo: Path, fake: Path
) -> None:
    debug_on(repo)
    store = standard_window(repo)
    secret = "sk-ant-api03-" + "A1b2C3d4E5f6G7h8I9j0" * 3
    (repo / "a.py").write_text(f'KEY = "{secret}"\n', encoding="utf-8")
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    saved = saved_requests(repo) / f"{rid}.default.txt"
    assert saved.is_file()
    sent = request_text(fake)
    assert secret not in sent and "+KEY = " in sent
    text = saved.read_text(encoding="utf-8")
    assert secret not in text
    head, _, copy = text.partition("\n\n")
    assert copy == redact.redact(sent)
    assert "not the exact request" in head
    row = last_row(store)
    assert row["request_saved"] is True


def test_a_debug_copy_names_what_only_it_hides() -> None:
    sent = 'admin_password = "sunshine"\ntoken=[redacted:token]\n'
    head, _, copy = review.debug_copy(sent).partition("\n\n")
    assert "sunshine" not in head + copy
    assert "Masked only in this copy: secret 1." in head
    assert "Masked only in this copy: nothing more." in review.debug_copy("x = 1")
    # What a wider mask swallows is told apart from a mark that only changed.
    pem = "-----BEGIN CERTIFICATE-----\nMII\n-----END CERTIFICATE-----"
    for text, counted in {
        'auth_token = "sunshine flower [redacted:token] and more"': "secret 1",
        f'admin_password = "sunshine"\n{pem}': "pem 1, secret 1",
        'a_password = "sunshine"\nb_key = "[redacted:hex][redacted:hex]"': "secret 1",
        "--api-key=[redacted:token], url://u:[redacted:url-password]@h": "nothing more",
        '{"prompt":"token=[redacted:secret]\\n"} key=[redacted:hex].': "nothing more",
    }.items():
        assert f"only in this copy: {counted}." in review.debug_copy(text), text


def test_a_secret_masked_only_in_the_debug_copy_is_not_written(
    repo: Path, fake: Path
) -> None:
    debug_on(repo)
    store = standard_window(repo)
    (repo / "a.py").write_text('admin_password = "sunshine"\n', encoding="utf-8")
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    assert "sunshine" in request_text(fake)  # the narrow mask of the diff
    saved = saved_requests(repo) / f"{rid}.default.txt"
    assert "Masked only in this copy: secret 1." in saved.read_text(encoding="utf-8")
    for path in (repo / ".live-agent-review").rglob("*"):
        if path.is_file():
            assert b"sunshine" not in path.read_bytes()


def test_without_the_mark_no_request_is_stored_anywhere(repo: Path, fake: Path) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    assert not saved_requests(repo).exists()
    marker = "+x = 2"  # a diff line: only the request carries it
    assert marker in request_text(fake)
    for path in (repo / ".live-agent-review").rglob("*"):
        if path.is_file():
            assert marker not in path.read_text(encoding="utf-8", errors="replace")
    assert last_row(store)["request_saved"] is False


def test_a_failed_save_does_not_stop_the_review(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    debug_on(repo)
    store = standard_window(repo)

    def broken(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(Store, "save_request", broken)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    row = last_row(store)
    assert row["outcome"] == "ok" and row["request_saved"] is False
    log = repo / ".live-agent-review" / "review-errors.log"
    assert "disk full" in log.read_text(encoding="utf-8")


def test_diff_cut_is_recorded(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    assert last_row(store)["diff_cut"] is False
    monkeypatch.setattr(review, "MAX_DIFF_CHARS", 10)
    journal(store, edit_event(6, repo / "a.py"), ev(7, EventType.TURN_FINISHED))
    rid = take_lock(store, "e7", boundary="e5")
    assert review.run(repo, "s1", rid) == 0
    assert last_row(store)["diff_cut"] is True
    assert "diff cut" in request_text(fake)


def test_a_review_without_working_copies_has_an_empty_list(
    repo: Path, fake: Path
) -> None:
    store = Store(repo)
    journal(store, ev(1, EventType.PROMPT_SUBMITTED, prompt="go"))
    rid = take_lock(store, "e1")
    assert review.run(repo, "s1", rid) == 0  # skipped: nothing to review
    assert last_row(store)["copies"] == []


def test_a_new_multibyte_file_is_not_cut_below_the_budget(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    # 2 bytes a character: read by bytes, half the budget would be cut unmarked
    (repo / "c.py").write_text("ж" * 600 + "\nшлюз\n", encoding="utf-8")
    monkeypatch.setattr(review, "MAX_DIFF_CHARS", 1000)
    journal(store, edit_event(6, repo / "c.py"), ev(7, EventType.TURN_FINISHED))
    assert review.run(repo, "s1", take_lock(store, "e7", boundary="e5")) == 0
    assert "+шлюз" in request_text(fake)
    assert last_row(store)["diff_cut"] is False


# -- reviewers as agent files, schedule in live-agent-review.toml ------


def write_toml(repo: Path, text: str) -> None:
    (repo / "live-agent-review.toml").write_text(text, encoding="utf-8")


def write_agent(repo: Path, filename: str, text: str) -> Path:
    folder = repo / ".claude" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    path.write_text(text, encoding="utf-8")
    return path


def all_calls(fake: Path) -> list[dict[str, Any]]:
    folder = fake / "calls"
    if not folder.exists():
        return []
    files = sorted(folder.glob("*.json"), key=lambda f: int(f.stem))
    return [json.loads(f.read_text(encoding="utf-8")) for f in files]


def all_requests(fake: Path) -> list[str]:
    folder = fake / "calls"
    files = sorted(folder.glob("*.txt"), key=lambda f: int(f.stem))
    return [f.read_text(encoding="utf-8") for f in files]


def all_rows(store: Store) -> list[dict[str, Any]]:
    return store.reviews("s1")


def model_of(call: dict[str, Any]) -> str:
    argv = call["argv"]
    return str(argv[argv.index("--model") + 1])


def master_request(
    *,
    goal: str,
    rule: str | None,
    events_text: str,
    diff: str,
    outside: list[Path],
    readable: list[Path],
    reported: str,
) -> str:
    """`build_request` as it is on master: the byte-for-byte reference."""
    mid_turn = review.MID_TURN.format(rule=rule) if rule in ("R2", "R3", "R4") else ""
    outside_text = "".join(
        f"- {p} (outside any git repo: path only)\n" for p in outside
    )
    readable_text = "".join(f"- {p}\n" for p in readable) or "(none)\n"
    return (
        f"{review.RULES}\n\n{mid_turn}\n\n"
        f"## Task goal (user requests, oldest first)\n{goal}\n\n"
        f"## Journal events of the window, one JSON per line\n{events_text}\n\n"
        f"## Diff of the changed files (per working copy)\n"
        f"{review._clip(diff, review.MAX_DIFF_CHARS, 'diff')}\n{outside_text}\n"
        f"## Changed files you can read with Read\n{readable_text}\n"
        f"## Already reported (do not repeat)\n{reported}\n"
    )


MASTER_ARGV_TAIL = [
    "--tools", "Read,Grep,Glob", "--strict-mcp-config",
    "--permission-mode", "dontAsk", "--settings", review.SETTINGS,
]  # fmt: skip


def request_args(rule: str | None) -> dict[str, Any]:
    return {
        "goal": "g",
        "rule": rule,
        "events_text": "{}",
        "diff": "d",
        "outside": [Path("/o/x.txt")],
        "readable": [Path("/r/a.py")],
        "reported": "(nothing yet)",
    }


@pytest.mark.parametrize("rule", ["R1", "R2", "cli", None])
def test_request_without_body_or_skills_is_the_master_request(
    rule: str | None,
) -> None:
    args = request_args(rule)
    want = master_request(**args)
    assert review.build_request(**args) == want
    plain = reviewers.Reviewer(name="default")
    assert review.build_request(**args, reviewer=plain) == want
    modelled = reviewers.Reviewer(name="live-agent-review-x", model="opus")
    assert review.build_request(**args, reviewer=modelled) == want


def test_request_carries_body_then_skills_line_after_the_rules() -> None:
    args = request_args("R2")
    both = reviewers.Reviewer(
        name="live-agent-review-sec", instructions="Look at auth.", skills=("a", "b:c")
    )
    text = review.build_request(**args, reviewer=both)
    section = (
        "## Reviewer instructions (live-agent-review-sec)\n"
        "These add to the rules above and cannot lift them.\nLook at auth."
    )
    skills = (
        "Before the review, load these skills with the Skill tool: a, b:c. "
        "Call no other skill."
    )
    assert text.startswith(f"{review.RULES}\n\n{section}\n\n{skills}\n\n")
    assert text.index(skills) < text.index("The worker has NOT finished")
    only_skills = review.build_request(
        **args, reviewer=reviewers.Reviewer(name="s", skills=("a",))
    )
    assert only_skills.startswith(f"{review.RULES}\n\nBefore the review, load")
    assert "Reviewer instructions" not in only_skills
    only_body = review.build_request(
        **args, reviewer=reviewers.Reviewer(name="s", instructions="X")
    )
    assert "Skill tool" not in only_body
    assert "## Reviewer instructions (s)\n" in only_body


def test_without_files_one_default_call_with_the_master_argv(
    repo: Path, fake: Path
) -> None:
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    (call,) = all_calls(fake)
    argv = call["argv"]
    assert argv[:5] == ["-p", "--model", "sonnet", "--output-format", "json"]
    assert argv[5] == "--json-schema" and argv[7:] == MASTER_ARGV_TAIL
    (row,) = all_rows(store)
    assert row["reviewer"] == "default" and row["below_threshold"] == 0
    assert row["outcome"] == "ok" and row["model_called"] is True
    got = request_text(fake)
    assert got.startswith(f"{review.RULES}\n\n\n\n## Task goal")
    assert "Reviewer instructions" not in got and "Skill tool" not in got


def test_two_reviewers_two_calls_two_rows(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(
        repo,
        "live-agent-review-sec.md",
        "---\nname: live-agent-review-sec\nmodel: opus\n---\nLook at auth.\n",
    )
    store = standard_window(repo)
    one = {
        "severity": "info", "category": "code", "message": "from default",
        "evidence": "e", "evidence_event_ids": ["e2"], "file": "a.py",
    }  # fmt: skip
    two = {**one, "message": "from sec"}
    monkeypatch.setenv("FAKE_FINDINGS_PER_CALL", json.dumps([[one], [two]]))
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    assert [model_of(c) for c in all_calls(fake)] == ["sonnet", "opus"]
    requests = all_requests(fake)
    assert "Reviewer instructions" not in requests[0]
    assert "## Reviewer instructions (live-agent-review-sec)" in requests[1]
    rows = all_rows(store)
    assert [r["reviewer"] for r in rows] == ["default", "live-agent-review-sec"]
    assert [r["model"] for r in rows] == ["sonnet", "opus"]
    assert rows[0]["review_id"] == rows[1]["review_id"] == rid
    assert rows[0]["upto"] == rows[1]["upto"] == "e5"
    assert rows[0]["fingerprints"] == rows[1]["fingerprints"]
    assert rows[0]["copies"] == rows[1]["copies"]
    assert rows[0]["diff_cut"] == rows[1]["diff_cut"]
    assert [r["findings"] for r in rows] == [1, 1]
    assert [(f.message, f.reviewer) for f in store.findings("s1")] == [
        ("from default", "default"),
        ("from sec", "live-agent-review-sec"),
    ]
    assert all(f.review_id == rid for f in store.findings("s1"))
    assert store.read_review_lock("s1") is None


def test_the_model_env_overrides_the_file_of_every_reviewer(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(repo, "live-agent-review-sec.md", "---\nmodel: opus\n---\nx")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODEL", "haiku")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    assert [model_of(c) for c in all_calls(fake)] == ["haiku", "haiku"]


def test_a_model_of_the_file_is_used_and_inherit_falls_back(
    repo: Path, fake: Path
) -> None:
    write_agent(repo, "live-agent-review-a.md", "---\nmodel: opus\n---\nx")
    write_agent(repo, "live-agent-review-b.md", "---\nmodel: inherit\n---\nx")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    assert [model_of(c) for c in all_calls(fake)] == ["sonnet", "opus", "sonnet"]


def test_a_replacement_leaves_no_built_in_call(repo: Path, fake: Path) -> None:
    write_agent(
        repo, "live-agent-review.md", "---\nname: live-agent-review\n---\nMine."
    )
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    assert [r["reviewer"] for r in all_rows(store)] == ["live-agent-review"]
    assert "Mine." in request_text(fake)


def test_agent_fields_tools_and_permission_mode_never_reach_argv(
    repo: Path, fake: Path
) -> None:
    write_agent(
        repo,
        "live-agent-review.md",
        "---\nname: live-agent-review\ntools: Write, Bash\n"
        "permissionMode: bypassPermissions\nmodel: opus\n"
        "hooks:\n  PreToolUse:\n    - matcher: Bash\n---\nbody\n",
    )
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    (call,) = all_calls(fake)
    argv = call["argv"]
    assert argv[:5] == ["-p", "--model", "opus", "--output-format", "json"]
    assert argv[7:] == MASTER_ARGV_TAIL
    assert "--agent" not in argv and "--setting-sources" not in argv


def test_skills_add_the_skill_tool_and_the_loading_line(repo: Path, fake: Path) -> None:
    write_agent(
        repo,
        "live-agent-review-sk.md",
        "---\nname: live-agent-review-sk\nskills: [my-skill, other]\n---\nBody\n",
    )
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    first, second = (c["argv"] for c in all_calls(fake))
    assert first[7:] == MASTER_ARGV_TAIL
    assert second[second.index("--tools") + 1] == "Read,Grep,Glob,Skill"
    assert "--setting-sources" not in second and "--agent" not in second
    plain, skilled = all_requests(fake)
    assert "Skill tool" not in plain
    assert (
        "Before the review, load these skills with the Skill tool: my-skill, other. "
        "Call no other skill."
    ) in skilled
    assert skilled.index("Body") < skilled.index("Before the review, load")


def test_a_disabled_default_leaves_only_the_others(repo: Path, fake: Path) -> None:
    write_agent(repo, "live-agent-review-sec.md", "x")
    write_toml(repo, "[reviewers.default]\nenabled = false\n")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    assert [r["reviewer"] for r in all_rows(store)] == ["live-agent-review-sec"]


def test_untouched_paths_select_nobody(repo: Path, fake: Path) -> None:
    write_agent(repo, "live-agent-review-sql.md", "x")
    write_toml(
        repo,
        "[reviewers.default]\nenabled = false\n"
        '[reviewers.live-agent-review-sql]\npaths = ["**/*.sql"]\n',
    )
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    (row,) = all_rows(store)
    assert (row["outcome"], row["reason"]) == ("skipped", "no_reviewer")
    assert row["reviewer"] is None and row["model_called"] is False
    assert row["upto"] == "e5" and row["review_id"] == rid
    assert not triggers.counts_against_cap(row)
    assert all_calls(fake) == [] and store.read_review_lock("s1") is None


def test_paths_pick_the_reviewer_whose_files_were_touched(
    repo: Path, fake: Path
) -> None:
    write_agent(repo, "live-agent-review-py.md", "x")
    write_agent(repo, "live-agent-review-sql.md", "x")
    write_toml(
        repo,
        "[reviewers.default]\nenabled = false\n"
        '[reviewers.live-agent-review-py]\npaths = ["**/*.py"]\n'
        '[reviewers.live-agent-review-sql]\npaths = ["**/*.sql"]\n',
    )
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    assert [r["reviewer"] for r in all_rows(store)] == ["live-agent-review-py"]


def test_a_broken_schedule_is_a_config_failure_without_a_call(
    repo: Path, fake: Path
) -> None:
    write_toml(repo, "[reviewers.a\n")
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 1
    (row,) = all_rows(store)
    assert (row["outcome"], row["reason"]) == ("failed", "config")
    assert row["reviewer"] is None and row["model_called"] is False
    assert row["upto"] == "e5"
    assert all_calls(fake) == [] and store.read_review_lock("s1") is None
    log = (repo / ".live-agent-review" / "review-errors.log").read_text(
        encoding="utf-8"
    )
    assert "live-agent-review.toml" in log


def test_an_unknown_key_is_a_config_failure_too(repo: Path, fake: Path) -> None:
    write_toml(repo, "[reviewers.default]\nmodel = 'x'\n")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 1
    assert last_row(store)["reason"] == "config"
    log = repo / ".live-agent-review" / "review-errors.log"
    assert "model" in log.read_text(encoding="utf-8")


def test_two_agent_files_with_one_name_fail_as_config_and_the_hook_is_silent(
    repo: Path, fake: Path
) -> None:
    write_agent(
        repo, "live-agent-review-a.md", "---\nname: live-agent-review-d\n---\nx"
    )
    write_agent(
        repo, "live-agent-review-b.md", "---\nname: live-agent-review-d\n---\nx"
    )
    payload = {
        "hook_event_name": "UserPromptSubmit",
        "session_id": "s9",
        "prompt": "go",
        "cwd": str(repo),
    }
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(repo)}
    done = subprocess.run(
        install_hook_argv(),
        input=json.dumps(payload).encode("utf-8"),
        cwd=repo,
        env=env,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0 and done.stdout == b"" and done.stderr == b""
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 1
    (row,) = all_rows(store)
    assert (row["outcome"], row["reason"]) == ("failed", "config")
    assert row["reviewer"] is None and all_calls(fake) == []
    log = (repo / ".live-agent-review" / "review-errors.log").read_text(
        encoding="utf-8"
    )
    assert "live-agent-review-d" in log


def install_hook_argv() -> list[str]:
    from live_agent_review.install import hook_argv

    return hook_argv()


def test_a_file_with_a_foreign_name_is_skipped_without_a_failure(
    repo: Path, fake: Path
) -> None:
    write_agent(repo, "live-agent-review-odd.md", "---\nname: odd\n---\nx")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    assert [r["reviewer"] for r in all_rows(store)] == ["default"]


def test_an_empty_window_skips_before_anything_is_read(repo: Path, fake: Path) -> None:
    write_toml(repo, "[reviewers.a\n")  # broken, but never read
    store = Store(repo)
    journal(store, ev(1, EventType.PROMPT_SUBMITTED, prompt="go"))
    assert review.run(repo, "s1", take_lock(store, "e1")) == 0
    (row,) = all_rows(store)
    assert (row["outcome"], row["reason"]) == ("skipped", "empty")
    assert row["reviewer"] is None


def test_min_severity_drops_and_counts(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_toml(repo, '[reviewers.default]\nmin_severity = "high"\n')
    store = standard_window(repo)

    def one(severity: str) -> dict[str, Any]:
        return {
            "severity": severity, "category": "code", "message": severity,
            "evidence": "e", "evidence_event_ids": ["e2"], "file": "a.py",
        }  # fmt: skip

    found = [one("info"), one("warning"), one("high"), one("critical")]
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps(found))
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    assert [f.message for f in store.findings("s1")] == ["high", "critical"]
    row = last_row(store)
    assert (row["findings"], row["below_threshold"]) == (2, 2)


def test_the_cap_is_checked_before_every_call(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(repo, "live-agent-review-a.md", "x")
    write_agent(repo, "live-agent-review-b.md", "x")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "1")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    rows = all_rows(store)
    assert [(r["reviewer"], r["outcome"], r["reason"]) for r in rows] == [
        ("default", "ok", None),
        ("live-agent-review-a", "skipped", "cap"),
        ("live-agent-review-b", "skipped", "cap"),
    ]
    assert len(all_calls(fake)) == 1
    assert [triggers.counts_against_cap(r) for r in rows] == [True, False, False]


def test_the_cap_counts_only_the_calls_of_the_lock_turn(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "1")
    store = standard_window(repo)
    store.append_review(
        "s1",
        {"review_id": "old", "upto": None, "model_called": True, "turn": "e0"},
    )
    assert review.run(repo, "s1", take_lock(store, "e5", turn="e1")) == 0
    assert len(all_calls(fake)) == 1
    row = last_row(store)
    assert (row["outcome"], row["turn"]) == ("ok", "e1")


def test_the_calls_of_the_same_turn_still_hit_the_cap(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "1")
    store = standard_window(repo)
    store.append_review(
        "s1",
        {"review_id": "old", "upto": None, "model_called": True, "turn": "e1"},
    )
    assert review.run(repo, "s1", take_lock(store, "e5", turn="e1")) == 0
    assert all_calls(fake) == []
    assert (last_row(store)["reason"], last_row(store)["turn"]) == ("cap", "e1")


def test_a_manual_review_belongs_to_the_turn_of_the_last_prompt(
    repo: Path, fake: Path
) -> None:
    store = standard_window(repo)
    assert review.run(repo, "s1") == 0
    assert last_row(store)["turn"] == "e1"


def test_a_failed_first_call_does_not_stop_the_second(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(repo, "live-agent-review-sec.md", "x")
    monkeypatch.setenv("FAKE_MODES", "exit,ok")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 1
    rows = all_rows(store)
    assert [(r["reviewer"], r["outcome"], r["reason"]) for r in rows] == [
        ("default", "failed", "exit_code"),
        ("live-agent-review-sec", "ok", None),
    ]
    assert rows[0]["exit_code"] == 3 and rows[1]["exit_code"] == 0
    assert len(all_calls(fake)) == 2


def test_a_failure_in_the_last_call_only_still_ends_with_one(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(repo, "live-agent-review-sec.md", "x")
    monkeypatch.setenv("FAKE_MODES", "ok,badjson")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 1
    assert [r["outcome"] for r in all_rows(store)] == ["ok", "failed"]


def test_debug_keeps_one_request_per_reviewer(repo: Path, fake: Path) -> None:
    write_agent(
        repo, "live-agent-review-sec.md", "---\nname: live-agent-review-sec\n---\nT"
    )
    debug_on(repo)
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    folder = saved_requests(repo)
    assert sorted(p.name for p in folder.iterdir()) == [
        f"{rid}.default.txt",
        f"{rid}.live-agent-review-sec.txt",
    ]
    sent = all_requests(fake)
    saved = (folder / f"{rid}.live-agent-review-sec.txt").read_text(encoding="utf-8")
    assert saved == review.debug_copy(sent[1])
    assert saved.endswith(redact.redact(sent[1]))
    assert "Reviewer instructions" in saved
    assert [r["request_saved"] for r in all_rows(store)] == [True, True]


def test_the_lock_deadline_covers_every_selected_call(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(repo, "live-agent-review-sec.md", "x")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", "100")
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    seen: list[tuple[dict[str, Any] | None, float]] = []
    real_invoke = review._invoke

    def spy(
        argv: list[str], request: str, cwd: Path, timeout: float
    ) -> tuple[int | None, str, str]:
        seen.append((store.read_review_lock("s1"), timeout))
        return real_invoke(argv, request, cwd, timeout)

    monkeypatch.setattr(review, "_invoke", spy)
    assert review.run(repo, "s1", rid) == 0
    assert len(seen) == 2
    for lock, timeout in seen:
        assert lock is not None and lock["review_id"] == rid
        assert lock["deadline"] - lock["locked_ts"] == pytest.approx(200)
        assert 0 < timeout <= 100  # one call never gets more than one timeout
    assert store.read_review_lock("s1") is None


def test_the_review_takes_its_lock_over_before_it_prepares_the_request(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The start deadline a starter writes is replaced by the process's own one
    # before any git work, so a slow preparation is never taken for a dead one.
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", "100")
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    held = store.read_review_lock("s1")
    assert held is not None
    start = held["locked_ts"] + START_GRACE_SECONDS
    assert store.extend_review_lock("s1", rid, start)
    seen: list[dict[str, Any] | None] = []
    real_prepare = review._prepare

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(store.read_review_lock("s1"))
        return real_prepare(*args, **kwargs)

    monkeypatch.setattr(review, "_prepare", spy)
    assert review.run(repo, "s1", rid) == 0
    assert len(seen) == 1 and seen[0] is not None
    assert seen[0]["deadline"] - held["locked_ts"] == pytest.approx(100)


def test_a_lock_that_cannot_be_extended_keeps_the_single_timeout(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(repo, "live-agent-review-sec.md", "x")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", "100")
    monkeypatch.setattr(Store, "extend_review_lock", lambda *a, **k: False)
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    timeouts: list[float] = []
    real_invoke = review._invoke

    def spy(
        argv: list[str], request: str, cwd: Path, timeout: float
    ) -> tuple[int | None, str, str]:
        timeouts.append(timeout)
        return real_invoke(argv, request, cwd, timeout)

    monkeypatch.setattr(review, "_invoke", spy)
    assert review.run(repo, "s1", rid) == 0
    assert len(timeouts) == 2 and all(0 < t <= 100 for t in timeouts)
    assert (repo / ".live-agent-review" / "review-errors.log").exists()


def test_a_review_that_cannot_take_its_lock_over_keeps_to_the_lock_deadline(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The lock still says start deadline + grace: running longer would let a
    # hook reclaim it from a live review and start a second one.
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", "100")
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    held = store.read_review_lock("s1")
    assert held is not None
    assert store.extend_review_lock("s1", rid, held["locked_ts"] + START_GRACE_SECONDS)
    monkeypatch.setattr(Store, "extend_review_lock", lambda *a, **k: False)
    timeouts: list[float] = []
    real_invoke = review._invoke

    def spy(
        argv: list[str], request: str, cwd: Path, timeout: float
    ) -> tuple[int | None, str, str]:
        timeouts.append(timeout)
        return real_invoke(argv, request, cwd, timeout)

    monkeypatch.setattr(review, "_invoke", spy)
    review.run(repo, "s1", rid)
    assert len(timeouts) == 1
    assert 0 < timeouts[0] <= START_GRACE_SECONDS


def test_a_review_whose_lock_was_taken_before_the_takeover_calls_no_model(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")

    def taken(self: Store, session_id: str, review_id: str, deadline: float) -> bool:
        # Reclaimed and taken by another review between `run`'s check and here.
        other = {"review_id": "other", "upto": "e5", "locked_ts": time.time()}
        self._lock_path(session_id).write_text(json.dumps(other), encoding="utf-8")
        return False

    monkeypatch.setattr(Store, "extend_review_lock", taken)
    review.run(repo, "s1", rid)
    assert all_calls(fake) == []
    rows = all_rows(store)
    assert rows and all(r.get("lock_lost") for r in rows)
    assert all(r["model_called"] is False for r in rows)
    held = store.read_review_lock("s1")
    assert held is not None and held["review_id"] == "other"


def test_the_exhausted_deadline_fails_the_rest_without_a_call(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(repo, "live-agent-review-sec.md", "x")
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", HANGS)
    monkeypatch.setattr(Store, "extend_review_lock", lambda *a, **k: False)
    assert review.run(repo, "s1", rid) == 1
    rows = all_rows(store)
    assert [(r["reviewer"], r["reason"]) for r in rows] == [
        ("default", "timeout"),
        ("live-agent-review-sec", "timeout"),
    ]
    assert rows[0]["model_called"] is True and rows[1]["model_called"] is False
    assert len(all_calls(fake)) == 1


def test_a_manual_run_ignores_rules_but_not_paths(repo: Path, fake: Path) -> None:
    write_agent(repo, "live-agent-review-sql.md", "x")
    write_toml(
        repo,
        '[reviewers.default]\nrules = ["R4"]\n'
        '[reviewers.live-agent-review-sql]\npaths = ["**/*.sql"]\n',
    )
    store = standard_window(repo)
    assert review.run(repo, "s1") == 0
    rows = all_rows(store)
    assert [r["reviewer"] for r in rows] == ["default"]
    assert rows[0]["trigger_rule"] == "cli" and rows[0]["source"] == "cli"


def test_rules_decide_which_reviewers_a_hook_review_runs(
    repo: Path, fake: Path
) -> None:
    write_agent(repo, "live-agent-review-late.md", "x")
    write_toml(
        repo,
        '[reviewers.default]\nrules = ["R4"]\n'
        '[reviewers.live-agent-review-late]\nrules = ["R1"]\n',
    )
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5", rule="R1")) == 0
    assert [r["reviewer"] for r in all_rows(store)] == ["live-agent-review-late"]


def test_the_user_directory_is_searched(
    repo: Path, fake: Path, isolated_home: Path
) -> None:
    write_agent(isolated_home, "live-agent-review-mine.md", "Mine.")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    assert [r["reviewer"] for r in all_rows(store)] == [
        "default",
        "live-agent-review-mine",
    ]


def test_a_bad_model_env_is_a_config_failure_without_a_call(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODEL", "x&type,nul>PWNED.txt")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 1
    (row,) = all_rows(store)
    assert (row["outcome"], row["reason"]) == ("failed", "config")
    assert row["reviewer"] is None and row["model_called"] is False
    assert all_calls(fake) == []
    log = (repo / ".live-agent-review" / "review-errors.log").read_text(
        encoding="utf-8"
    )
    assert "LIVE_AGENT_REVIEW_MODEL" in log


def test_a_bad_model_in_a_file_is_a_config_failure_without_a_call(
    repo: Path, fake: Path
) -> None:
    write_agent(
        repo, "live-agent-review.md", "---\nname: live-agent-review\nmodel: a b\n---\nx"
    )
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 1
    assert last_row(store)["reason"] == "config" and all_calls(fake) == []


def test_skills_also_turn_off_skill_shell_execution(repo: Path, fake: Path) -> None:
    write_agent(repo, "live-agent-review-sk.md", "---\nskills: [a]\n---\nx")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    plain, skilled = (c["argv"] for c in all_calls(fake))
    assert plain[-2:] == ["--settings", review.SETTINGS]
    assert skilled[-2] == "--settings"
    assert json.loads(skilled[-1]) == {
        **json.loads(review.SETTINGS),
        "disableSkillShellExecution": True,
    }


def test_a_call_that_missed_its_deadline_keeps_no_request(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(repo, "live-agent-review-sec.md", "x")
    debug_on(repo)
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", HANGS)
    monkeypatch.setattr(Store, "extend_review_lock", lambda *a, **k: False)
    assert review.run(repo, "s1", rid) == 1
    rows = all_rows(store)
    assert [r["request_saved"] for r in rows] == [True, False]
    assert [p.name for p in saved_requests(repo).iterdir()] == [f"{rid}.default.txt"]


def test_the_error_log_keeps_the_review_id_whole_and_masks_only_the_detail(
    repo: Path, fake: Path
) -> None:
    write_agent(
        repo,
        "live-agent-review-x.md",
        "---\nname: live-agent-review-x\nskills: [password=hunter2hunter2]\n---\nx",
    )
    store = standard_window(repo)
    rid = "0123456789abcdef0123456789abcdef"
    assert store.acquire_review_lock(
        "s1",
        {
            "review_id": rid,
            "trigger_event_id": "e5",
            "trigger_ts": 1.0,
            "trigger_rule": "R1",
            "boundary": None,
            "upto": "e5",
            "locked_ts": time.time(),
            "source": "hook",
        },
    )
    assert review.run(repo, "s1", rid) == 1
    log = (repo / ".live-agent-review" / "review-errors.log").read_text(
        encoding="utf-8"
    )
    assert f"review {rid}:" in log
    assert "hunter2hunter2" not in log and "redacted" in log
    assert last_row(store)["review_id"] == rid


def test_the_error_log_keeps_the_session_id_whole(repo: Path, fake: Path) -> None:
    sid = "0123456789abcdef0123456789abcdef"
    store = Store(repo)
    assert store.acquire_review_lock("s1", {"review_id": "other", "locked_ts": 1.0})
    store.release_review_lock("s1", "other")
    assert review.run(repo, sid, "no-such-review") == 1
    log = (repo / ".live-agent-review" / "review-errors.log").read_text(
        encoding="utf-8"
    )
    assert f"review {sid}:" in log


def test_the_default_block_with_paths_skips_the_replacement_when_untouched(
    repo: Path, fake: Path
) -> None:
    write_agent(repo, "live-agent-review.md", "---\nname: live-agent-review\n---\nx")
    write_toml(repo, '[reviewers.default]\npaths = ["**/*.sql"]\n')
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    (row,) = all_rows(store)
    assert (row["outcome"], row["reason"]) == ("skipped", "no_reviewer")
    assert row["reviewer"] is None and all_calls(fake) == []


def test_the_default_block_picks_by_paths_and_the_row_is_the_replacements(
    repo: Path, fake: Path
) -> None:
    write_agent(repo, "live-agent-review.md", "---\nname: live-agent-review\n---\nx")
    write_toml(repo, '[reviewers.default]\npaths = ["**/*.py"]\n')
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    (row,) = all_rows(store)
    assert row["reviewer"] == "live-agent-review" and row["outcome"] == "ok"
    assert len(all_calls(fake)) == 1


def test_both_blocks_for_the_main_reviewer_fail_as_config(
    repo: Path, fake: Path
) -> None:
    write_agent(repo, "live-agent-review.md", "---\nname: live-agent-review\n---\nx")
    write_toml(repo, "[reviewers.default]\n[reviewers.live-agent-review]\n")
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 1
    (row,) = all_rows(store)
    assert (row["outcome"], row["reason"]) == ("failed", "config")
    assert all_calls(fake) == []


def test_another_hex_in_the_detail_is_masked_but_the_own_ids_are_not(
    repo: Path, fake: Path
) -> None:
    other = "fedcba9876543210fedcba9876543210"
    write_agent(
        repo,
        "live-agent-review-x.md",
        f"---\nname: live-agent-review-x\nskills: [{other}!]\n---\nx",
    )
    store = standard_window(repo)
    rid = "0123456789abcdef0123456789abcdef"
    assert store.acquire_review_lock(
        "s1",
        {
            "review_id": rid,
            "trigger_event_id": "e5",
            "trigger_ts": 1.0,
            "trigger_rule": "R1",
            "boundary": None,
            "upto": "e5",
            "locked_ts": time.time(),
            "source": "hook",
        },
    )
    assert review.run(repo, "s1", rid) == 1
    log = (repo / ".live-agent-review" / "review-errors.log").read_text(
        encoding="utf-8"
    )
    assert f"review {rid}:" in log and other not in log


# -- a later reviewer of one review sees what the earlier ones reported --------


def test_a_later_reviewer_is_told_what_the_earlier_ones_of_its_review_reported(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_agent(
        repo, "live-agent-review-sec.md", "---\nname: live-agent-review-sec\n---\nx\n"
    )
    store = standard_window(repo)
    one = {
        "severity": "high", "category": "code", "message": "from default",
        "evidence": "e", "evidence_event_ids": ["e2"], "file": "a.py",
    }  # fmt: skip
    monkeypatch.setenv("FAKE_FINDINGS_PER_CALL", json.dumps([[one], []]))
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    first, second = all_requests(fake)
    tail = "## Already reported (do not repeat)\n"
    assert first.endswith(f"{tail}(nothing yet)\n")
    assert second.endswith(f"{tail}- [high] a.py: from default\n")


# -- the public entry for measurement -----------------------------


def test_public_argv_is_the_relay_argv(repo: Path, fake: Path) -> None:
    write_agent(
        repo,
        "live-agent-review-sec.md",
        "---\nname: live-agent-review-sec\nmodel: opus\nskills: [a]\n---\nx\n",
    )
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    found = {r.name: r for r in reviewers.load(repo)}
    binary = os.environ["LIVE_AGENT_REVIEW_CLAUDE"]
    for call, name in zip(
        all_calls(fake), ["default", "live-agent-review-sec"], strict=True
    ):
        assert [binary, *call["argv"]] == review.reviewer_argv(binary, found[name])
    other = repo.parent / "elsewhere"
    tail = review.reviewer_argv(binary, found["default"], [other])[-6:]
    assert tail[:2] == ["--add-dir", str(other)]


def test_public_call_returns_raw_findings_and_what_the_row_records(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = [
        {
            "severity": "high", "category": "code", "file": "nowhere.py",
            "message": "leak password=hunter2hunter2", "evidence": "x",
            "evidence_event_ids": ["e404"],
        }
    ]  # fmt: skip
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps(raw))
    # The user's own setting does not bring the snapshot back.
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS", "0")
    sec = reviewers.Reviewer(name="live-agent-review-sec", model="opus")
    got = review.call_reviewer("the request", sec, cwd=repo, timeout=60)
    assert got.reason is None and got.exit_code == 0
    assert (got.model, got.subtype) == ("opus", "success")
    assert (got.cost_usd, got.permission_denials) == (0.0123, 2)
    (finding,) = got.findings
    assert finding["evidence_event_ids"] == ["e404"]  # not checked: raw
    assert finding["file"] == "nowhere.py"
    assert "hunter2hunter2" not in finding["message"]  # but masked
    (call,) = all_calls(fake)
    assert call["reviewer"] == "1" and call["no_git_status"] == "1"
    assert [
        os.environ["LIVE_AGENT_REVIEW_CLAUDE"],
        *call["argv"],
    ] == review.reviewer_argv(os.environ["LIVE_AGENT_REVIEW_CLAUDE"], sec)
    assert request_text(fake) == "the request"
    assert store_untouched(repo)


def store_untouched(repo: Path) -> bool:
    return not (repo / ".live-agent-review").exists()


@pytest.mark.parametrize(
    ("mode", "reason", "code"),
    [("exit", "exit_code", 3), ("badjson", "invalid_output", 0),
     ("iserror", "invalid_output", 0), ("nostructured", "invalid_output", 0)],
)  # fmt: skip
def test_public_call_names_a_failure_like_the_row_does(
    repo: Path,
    fake: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    reason: str,
    code: int,
) -> None:
    monkeypatch.setenv("FAKE_MODE", mode)
    got = review.call_reviewer("r", reviewers.Reviewer(name="default"), cwd=repo)
    assert (got.reason, got.exit_code, got.findings) == (reason, code, [])
    if mode == "exit":
        assert got.stderr_tail is not None and "hunter2hunter2" not in got.stderr_tail


def test_public_call_without_claude_or_with_a_bad_model(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = reviewers.Reviewer(name="default")
    missing = str(repo / "no-such-claude.exe")
    got = review.call_reviewer("r", plain, cwd=repo, binary=missing)
    assert got.reason == "no_claude" and all_calls(fake) == []
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MODEL", "x; rm -rf /")
    assert review.call_reviewer("r", plain, cwd=repo).reason == "config"
    assert all_calls(fake) == []


def test_public_goal_and_events_text_are_what_the_request_carries(
    repo: Path, fake: Path
) -> None:
    store = standard_window(repo)
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    events = store.events("s1")
    sent = request_text(fake)
    assert (
        f"## Task goal (user requests, oldest first)\n{review.goal_text(events)}\n"
        in sent
    )
    assert f"one JSON per line\n{review.events_text(events)}\n" in sent


# -- changes made through a shell, ignored and generated files -----------------


def shell_event(n: int, *paths: Path) -> Event:
    return ev(
        n,
        EventType.TOOL_COMPLETED,
        tool="Bash",
        input={"command": "node gen.js"},
        changed_files=[str(p) for p in paths],
    )


def test_files_of_a_shell_event_are_in_the_diff(repo: Path, fake: Path) -> None:
    store = Store(repo)
    (repo / "a.py").write_text("x = 7\n", encoding="utf-8")
    (repo / "made.py").write_text("made = 1\n", encoding="utf-8")
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        shell_event(2, repo / "a.py", repo / "made.py"),
        ev(3, EventType.TURN_FINISHED),
    )
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    text = request_text(fake)
    assert "+x = 7" in text and "+made = 1" in text
    assert str((repo / "made.py").resolve()) in text
    assert str((repo / "made.py").resolve()) in last_row(store)["fingerprints"]


def test_a_file_written_and_committed_after_the_window_start_is_in_the_diff(
    repo: Path, fake: Path
) -> None:
    store = Store(repo)
    journal(store, ev(1, EventType.PROMPT_SUBMITTED, prompt="go"))
    time.sleep(1.1)  # the base is chosen by whole seconds
    (repo / "c.py").write_text("committed = 1\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "inside the call")
    journal(store, shell_event(2, repo / "c.py"), ev(3, EventType.TURN_FINISHED))
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    assert "+committed = 1" in request_text(fake)


def test_an_ignored_path_is_in_no_part_of_the_review(repo: Path, fake: Path) -> None:
    (repo / ".gitignore").write_text(
        ".live-agent-review/\n.worktrees/\ndist/\n", encoding="utf-8"
    )
    git(repo, "commit", "-q", "-am", "ignore dist")
    store = Store(repo)
    (repo / "dist").mkdir()
    (repo / "dist" / "x.js").write_text("IGNOREDBODY\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        edit_event(2, repo / "dist" / "x.js"),
        edit_event(3, repo / "a.py"),
        ev(4, EventType.TURN_FINISHED),
    )
    rid = take_lock(store, "e4")
    assert review.run(repo, "s1", rid) == 0
    text = request_text(fake)
    assert "IGNOREDBODY" not in text
    assert "+x = 2" in text
    # the edit event itself is journal text and names the path; the file lists do not
    prints = last_row(store)["fingerprints"]
    assert not any("x.js" in key for key in prints)
    listed = text.split("## Changed files you can read with Read")[1]
    listed = listed.split("## Already reported")[0]
    assert "x.js" not in listed


def test_a_generated_file_is_a_line_with_counts_not_a_diff(
    repo: Path, fake: Path
) -> None:
    store = Store(repo)
    (repo / "package-lock.json").write_text(
        "".join(f'"lock{n}": 1\n' for n in range(3000)), encoding="utf-8"
    )
    (repo / "a.py").write_text("x = 9\n", encoding="utf-8")
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        shell_event(2, repo / "package-lock.json", repo / "a.py"),
        ev(3, EventType.TURN_FINISHED),
    )
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    text = request_text(fake)
    assert "+x = 9" in text
    assert '"lock17"' not in text
    assert "### Generated files (content left out; Read them if needed)" in text
    assert "- package-lock.json: +3000 -0 lines" in text
    assert (
        str((repo / "package-lock.json").resolve()) in last_row(store)["fingerprints"]
    )


def test_many_paths_are_given_to_git_in_batches(repo: Path, fake: Path) -> None:
    names_ = [f"d/{n:03d}_" + "p" * 52 + ".py" for n in range(700)]
    (repo / "d").mkdir()
    for name in names_:
        (repo / name).write_text("v = 1\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "many", date="2020-01-02T00:00:00")
    (repo / names_[-1]).write_text("v = 99999\n", encoding="utf-8")
    store = Store(repo)
    journal(
        store,
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        *(edit_event(n + 2, repo / name) for n, name in enumerate(names_)),
        ev(800, EventType.TURN_FINISHED),
    )
    rid = take_lock(store, "e800")
    assert review.run(repo, "s1", rid) == 0
    assert "+v = 99999" in request_text(fake)


def test_a_shell_event_file_in_a_sibling_linked_copy_is_in_its_group_and_added(
    repo: Path, fake: Path, tmp_path: Path
) -> None:
    git(repo, "worktree", "add", "-q", "-b", "wt", "../wt")
    sibling = (tmp_path / "wt").resolve()
    (sibling / "a.py").write_text("x = 8\n", encoding="utf-8")
    (sibling / "made.py").write_text("made = 1\n", encoding="utf-8")
    store = Store(repo)
    events = [
        ev(1, EventType.PROMPT_SUBMITTED, prompt="go"),
        shell_event(2, sibling / "a.py", sibling / "made.py"),
        ev(3, EventType.TURN_FINISHED),
    ]
    journal(store, *events)
    copies, outside = review._gather(
        review._changed(events[1:], repo), review._Deadline(time.time() + 60), {}
    )
    assert copies == {sibling: [sibling / "a.py", sibling / "made.py"]}
    assert outside == []
    rid = take_lock(store, "e3")
    assert review.run(repo, "s1", rid) == 0
    text = request_text(fake)
    assert "+x = 8" in text and "+made = 1" in text
    assert f"### Working copy {sibling}" in text
    argv = json.loads((fake / "call.json").read_text(encoding="utf-8"))["argv"]
    added = [argv[i + 1] for i, arg in enumerate(argv) if arg == "--add-dir"]
    assert added == [str(sibling)]


# -- the decision about the next review, taken when a review ends --


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Review processes the end of a review would start (the start is replaced)."""
    ids: list[str] = []
    monkeypatch.setattr(
        triggers, "spawn_review", lambda root, sid, rid: ids.append(rid)
    )
    return ids


def late_change(store: Store, repo: Path) -> None:
    """Events the worker journals while a review of `e5` runs."""
    journal(
        store,
        edit_event(6, repo / "late.py"),
        ev(7, EventType.TURN_FINISHED),
    )


def test_changes_made_during_a_review_get_the_next_one(
    repo: Path, fake: Path, started: list[str]
) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    late_change(store, repo)
    assert review.run(repo, "s1", rid) == 0
    assert len(started) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None
    assert lock["review_id"] == started[0] != rid
    assert lock["source"] == "after_review"
    assert (lock["upto"], lock["trigger_event_id"]) == ("e7", "e7")
    assert (lock["trigger_rule"], lock["boundary"]) == ("R1", "e5")


def test_the_row_of_the_next_review_says_after_review(
    repo: Path, fake: Path, started: list[str]
) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    late_change(store, repo)
    assert review.run(repo, "s1", rid) == 0
    (repo / "late.py").write_text("late = 1\n", encoding="utf-8")
    assert review.run(repo, "s1", started[0]) == 0
    rows = store.reviews("s1")
    assert [row["source"] for row in rows] == ["hook", "after_review"]
    assert rows[-1]["upto"] == "e7"


def test_nothing_due_after_the_boundary_starts_nothing(
    repo: Path, fake: Path, started: list[str]
) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    journal(
        store,
        ev(6, EventType.PROMPT_SUBMITTED, prompt="and one more thing"),
        ev(7, EventType.TURN_FINISHED),
    )
    assert review.run(repo, "s1", rid) == 0
    assert started == []
    assert store.read_review_lock("s1") is None


def test_the_cap_stops_the_chain(
    repo: Path,
    fake: Path,
    started: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "1")
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    late_change(store, repo)
    assert review.run(repo, "s1", rid) == 0
    assert any(row.get("model_called") for row in store.reviews("s1"))
    assert started == []
    assert store.read_review_lock("s1") is None


def test_a_manual_run_decides_nothing_about_a_next_review(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(
        triggers, "start_review_after", lambda store, sid: asked.append(sid)
    )
    store = standard_window(repo)
    assert review.run(repo, "s1") == 0
    assert asked == []
    assert store.read_review_lock("s1") is None


def test_a_hook_that_left_on_a_live_lock_is_covered_by_the_end_of_the_review(
    repo: Path, fake: Path, started: list[str]
) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    # the hook stored the event, found the review's lock and left
    journal(store, edit_event(6, repo / "late.py"), ev(7, EventType.TURN_FINISHED))
    triggers.maybe_start_review(store, "s1", store.events("s1")[-1])
    assert started == []
    assert review.run(repo, "s1", rid) == 0
    assert len(started) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["upto"] == "e7"


def test_an_error_in_the_decision_keeps_the_exit_code_and_goes_to_the_log(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(store: Store, session_id: str) -> None:
        raise RuntimeError("decision broke")

    monkeypatch.setattr(triggers, "start_review_after", boom)
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    log = (repo / ".live-agent-review" / "review-errors.log").read_text(
        encoding="utf-8"
    )
    assert "decision broke" in log and rid in log
    assert store.read_review_lock("s1") is None


def test_a_failed_removal_of_the_lock_is_repeated_and_the_decision_follows(
    repo: Path,
    fake: Path,
    started: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    late_change(store, repo)
    real = Path.unlink
    refused: list[Path] = []

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "review.lock" and not refused:
            refused.append(self)
            raise PermissionError("a reader holds the file")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    assert review.run(repo, "s1", rid) == 0
    assert len(refused) == 1
    assert len(started) == 1
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["source"] == "after_review"


def test_a_lock_that_cannot_be_removed_starts_nothing(
    repo: Path,
    fake: Path,
    started: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = standard_window(repo)
    rid = take_lock(store, "e5")
    late_change(store, repo)
    real = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "review.lock":
            raise PermissionError("a reader holds the file")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    assert review.run(repo, "s1", rid) == 0
    assert started == []


@pytest.mark.parametrize(
    "mode,reason", [("ok", None), ("exit", "exit_code"), ("badjson", "invalid_output")]
)
def test_codex_review(
    repo: Path,
    fake: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    reason: str | None,
) -> None:
    store = standard_window(repo)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEWER_HARNESS", "codex")
    monkeypatch.setenv(
        "LIVE_AGENT_REVIEW_CODEX", os.environ["LIVE_AGENT_REVIEW_CLAUDE"]
    )
    monkeypatch.setenv("FAKE_MODE", mode)
    monkeypatch.setenv(
        "FAKE_FINDINGS",
        json.dumps(
            [
                dict(
                    severity="high",
                    category="code",
                    message="bug",
                    evidence="e2",
                    evidence_event_ids=["e2"],
                    file="a.py",
                )
            ]
        ),
    )
    review.run(repo, "s1")
    call = json.loads((fake / "call.json").read_text())
    args = call["argv"]
    assert args[0] == "exec" and args[-1] == "-" and "read-only" in args
    off = {args[i + 1] for i, arg in enumerate(args) if arg == "--disable"}
    assert off == {"hooks", "apps", "shell_tool", "multi_agent"}
    assert "--add-dir" not in args and "--model" not in args
    assert call["reviewer"] == "1" and not Path(call["cwd"]).exists()
    assert len(store.findings("s1")) == int(reason is None)
    row = json.loads(
        next((repo / ".live-agent-review").rglob("reviews.jsonl")).read_text(
            encoding="utf8"
        )
    )
    assert row.get("reason") == reason and row["model_called"]
    if mode == "ok":
        tokens = {"input": 4, "cache_write": 0, "cache_read": 6, "output": 2}
        assert "--json" in args and row["usage"] == tokens


def placed_finding(lines: Any) -> dict[str, Any]:
    return dict(
        severity="high",
        category="code",
        message="bug",
        evidence="e2",
        evidence_event_ids=["e2"],
        file="a.py",
        lines=lines,
    )


def test_lines_are_asked_for_kept_and_backed_by_line_hashes(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    monkeypatch.setenv(
        "FAKE_FINDINGS",
        json.dumps([placed_finding([3, 1, 1]), placed_finding(["x"])]),
    )
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    got = store.findings("s1")
    assert [f.lines for f in got] == [(1, 3), None]  # bad lines drop, not the finding
    assert "lines: the line numbers" in request_text(fake)
    kept = store.line_hashes("s1", rid)
    assert sorted(Path(k).name for k in kept) == ["a.py", "b.py"]
    assert kept[str((repo / "a.py").resolve())] == line_hashes(repo / "a.py")
    assert "x = 2" not in json.dumps(kept)  # hashes, never text


def test_lines_stay_when_the_file_changed_only_far_below_them(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    body = "".join(f"x{n} = {n}\n" for n in range(20))
    (repo / "a.py").write_text(body, encoding="utf-8")
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps([placed_finding([2])]))
    monkeypatch.setenv("FAKE_TOUCH", str(repo / "a.py"))  # appends a line
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    (got,) = store.findings("s1")
    assert got.lines == (2,)
    kept = store.line_hashes("s1", rid)
    assert staleness(got, repo, None, lambda _f, path: kept[str(path.resolve())]) == (
        None,
        True,
    )


def outside_finding(
    repo: Path, monkeypatch: pytest.MonkeyPatch, touched: bool
) -> tuple[Store, Finding]:
    """A finding about c.py, which no event of the window names."""
    store = standard_window(repo)
    body = "".join(f"z{n} = {n}\n" for n in range(20))
    (repo / "c.py").write_text(body, encoding="utf-8")
    os.utime(repo / "c.py", (time.time() - 60, time.time() - 60))
    found = {**placed_finding([2]), "file": "c.py"}
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps([found]))
    if touched:
        monkeypatch.setenv("FAKE_TOUCH", str(repo / "c.py"))
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    (got,) = store.findings("s1")
    return store, got


@pytest.mark.parametrize("touched", [True, False])
def test_a_finding_outside_the_window_is_live_until_its_place_changes(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, touched: bool
) -> None:
    """The worker's script changed the file while the review ran (smoke of
    0.2.0): the defect was there, and the finding was dropped as outdated."""
    store, got = outside_finding(repo, monkeypatch, touched)
    assert got.changed_during_review is touched
    assert got.lines == (2,)
    kept = store.line_hashes("s1", got.id)

    def judged() -> tuple[str | None, bool]:
        return staleness(got, repo, None, lambda _f, p: kept[str(p.resolve())])

    assert judged() == (None, False)
    text = (repo / "c.py").read_text(encoding="utf-8")
    (repo / "c.py").write_text(text + "more = 1\n", encoding="utf-8")
    assert judged() == (None, True)
    (repo / "c.py").write_text(text.replace("z1 = 1", "z1 = 5"), encoding="utf-8")
    assert judged() == ("place", True)
    (repo / "c.py").unlink()
    assert judged()[0] == "file"


def test_lines_are_dropped_when_the_file_changed_during_the_call(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps([placed_finding([1])]))
    monkeypatch.setenv("FAKE_TOUCH", str(repo / "a.py"))
    rid = take_lock(store, "e5")
    assert review.run(repo, "s1", rid) == 0
    (got,) = store.findings("s1")
    # The fingerprint stays the one of the request; the lines cannot be vouched.
    assert (
        got.revision == last_row(store)["fingerprints"][str((repo / "a.py").resolve())]
    )
    assert got.revision != file_fingerprint(repo / "a.py")
    assert got.lines is None


def test_codex_is_made_to_give_lines(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex structured output takes only properties listed as required: the
    schema makes `lines` required and nullable, and the request asks for it."""
    store = standard_window(repo)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEWER_HARNESS", "codex")
    monkeypatch.setenv(
        "LIVE_AGENT_REVIEW_CODEX", os.environ["LIVE_AGENT_REVIEW_CLAUDE"]
    )
    monkeypatch.setenv("FAKE_FINDINGS", json.dumps([placed_finding([1])]))
    review.run(repo, "s1")
    schema = json.loads((fake / "schema.json").read_text(encoding="utf-8"))
    item = schema["properties"]["findings"]["items"]
    assert set(item["required"]) == set(item["properties"])
    assert item["properties"]["lines"]["type"] == ["array", "null"]
    assert item["properties"]["lines"]["items"] == {"type": "integer"}
    assert "Give them" in request_text(fake)
    assert [f.lines for f in store.findings("s1")] == [(1,)]


# -- what became of a call, and the cap ----------------------------------------


def use_codex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEWER_HARNESS", "codex")
    monkeypatch.setenv(
        "LIVE_AGENT_REVIEW_CODEX", os.environ["LIVE_AGENT_REVIEW_CLAUDE"]
    )


def never_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows while a killed process still holds its working directory."""

    def busy(path: Any, *_: Any, **__: Any) -> None:
        raise PermissionError(13, "in use", str(path))

    monkeypatch.setattr(shutil, "rmtree", busy)
    real_sleep = time.sleep
    monkeypatch.setattr(time, "sleep", lambda _: real_sleep(0.001))


@pytest.mark.parametrize(
    ("mode", "outcome", "reason", "state"),
    [
        ("sleep", "failed", "timeout", "killed"),
        ("exit", "failed", "exit_code", "finished"),
        ("ok", "ok", None, "finished"),
    ],
)
def test_a_failed_cleanup_never_replaces_the_result(
    repo: Path,
    fake: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    outcome: str,
    reason: str | None,
    state: str,
) -> None:
    store = standard_window(repo)
    use_codex(monkeypatch)
    never_removed(monkeypatch)
    monkeypatch.setenv("FAKE_MODE", mode)
    limit = HANGS if mode == "sleep" else "60"
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", limit)
    review.run(repo, "s1", take_lock(store, "e5"))
    row = last_row(store)
    assert (row["outcome"], row["reason"], row["call"]) == (outcome, reason, state)
    assert row["model_called"] is True and row["cleanup_error"] == "PermissionError"


@pytest.mark.parametrize("mode", ["sleep", "exit", "badjson"])
def test_the_cap_holds_when_calls_fail(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    store = standard_window(repo)
    use_codex(monkeypatch)
    never_removed(monkeypatch)
    monkeypatch.setenv("FAKE_MODE", mode)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "1")
    limit = HANGS if mode == "sleep" else "60"
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEW_TIMEOUT", limit)
    monkeypatch.setattr(
        triggers, "spawn_review", lambda root, sid, rid: review.run(root, sid, rid)
    )
    for n in range(6, 9):
        journal(store, edit_event(10 * n, repo / "a.py"))
        end = ev(n, EventType.TURN_FINISHED, prompt_id="turn")
        journal(store, end)
        triggers.maybe_start_review(store, "s1", end)
    assert len(all_calls(fake)) == 1
    assert [r["model_called"] for r in store.reviews("s1")] == [True]


def test_the_cap_holds_for_events_at_the_same_time(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    store = standard_window(repo)
    use_codex(monkeypatch)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "1")
    monkeypatch.setattr(
        triggers, "spawn_review", lambda root, sid, rid: review.run(root, sid, rid)
    )
    ends = [ev(n, EventType.TURN_FINISHED, prompt_id="turn") for n in range(6, 12)]
    journal(store, *ends)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda e: triggers.maybe_start_review(store, "s1", e), ends))
    assert len(all_calls(fake)) == 1


def test_a_review_that_dies_during_a_call_counts(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)

    def die(*_: Any) -> None:
        raise SystemExit(9)

    monkeypatch.setattr(review, "_invoke", die)
    monkeypatch.setattr(review, "_release_own_lock", lambda *_: False)
    with pytest.raises(SystemExit):
        review.run(repo, "s1", take_lock(store, "e5", turn="turn"))
    lock = store.read_review_lock("s1")
    assert lock is not None and lock["calling"] == "default"
    monkeypatch.setattr(Store, "lock_is_stale", lambda *_: True)
    assert store.reclaim_stale_lock("s1")
    row = last_row(store)
    assert (row["reason"], row["model_called"]) == ("stale_lock", True)
    assert triggers.calls_in_turn(store.reviews("s1"), "turn") == 1


def test_a_program_that_does_not_start_is_no_call(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_REVIEWER_HARNESS", "codex")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CODEX", str(repo / "no-such-codex.exe"))
    review.run(repo, "s1", take_lock(store, "e5"))
    row = last_row(store)
    assert (row["reason"], row["call"]) == ("no_codex", "not_started")
    assert row["model_called"] is False


def test_an_uncertain_provider_stops_the_review_before_the_call(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    use_codex(monkeypatch)
    home = repo.parent / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text('model_provider = "gone"', encoding="utf-8")
    review.run(repo, "s1", take_lock(store, "e5"))
    row = last_row(store)
    assert (row["reason"], row["model_called"]) == ("config", False)
    assert all_calls(fake) == []
    log = (repo / ".live-agent-review" / review.ERROR_LOG).read_text(encoding="utf-8")
    assert "'gone' is not defined" in log


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_no_known_secret_leaves_in_a_request(
    repo: Path, monkeypatch: pytest.MonkeyPatch, client: str
) -> None:
    """Both reviewers get one and the same request; every way into it is tried, from
    the input of the hook to the text on the stdin of the reviewer."""
    secret = "sk-ant-api03-" + "A1b2C3d4E5f6G7h8I9j0" * 3
    monkeypatch.setenv(reviewers.HARNESS_ENV, client)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CODEX", sys.executable)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CLAUDE", sys.executable)
    sent: list[str] = []

    def ask(binary: str, reviewer: Any, dirs: Any, request: str, *_: Any) -> list[Any]:
        sent.append(request)
        return [
            {
                "severity": "high",
                "category": "code",
                "message": f"{secret} is written into the code",
                "evidence": secret,
                "evidence_event_ids": [],
                "file": "a.py",
                "lines": [1],
            }
        ]

    monkeypatch.setattr(review, "_ask", ask)
    (repo / "a.py").write_text(f'KEY = "{secret}"\nx = 2\n', encoding="utf-8")
    (repo / "new.py").write_text(f"# {secret}\ny = 1\n", encoding="utf-8")
    shared = {"session_id": "s1", "cwd": str(repo)}
    events: list[dict[str, Any]] = [
        {"hook_event_name": "UserPromptSubmit", "prompt": f"use {secret}"},
        *(
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Write",
                "tool_input": {"file_path": str(repo / name), "content": secret},
                "tool_response": secret,
            }
            for name in ("a.py", "new.py")
        ),
        {
            "hook_event_name": "PostToolUseFailure",
            "tool_name": "Bash",
            "tool_input": {"command": f"curl -d {secret} x.test"},
            "error": f"Exit code 1\nrefused {secret}",
        },
    ]
    store = Store(repo)
    for payload in events:
        event = event_from_payload({**shared, **payload})
        assert event is not None
        store.append_event(event)
    debug_on(repo)
    assert review.run(repo, "s1") == 0
    # The second request also holds what was reported.
    (repo / "a.py").write_text(f'KEY = "{secret}"\nx = 3\n', encoding="utf-8")
    store.append_event(edit_event(9, repo / "a.py"))
    assert review.run(repo, "s1") == 0
    assert len(sent) == 2 and "is written into the code" in sent[1]
    for request in sent:
        assert secret not in request and "[redacted:token]" in request
    assert "+x = 2" in sent[0] and "+y = 1" in sent[0]
    records = [p for p in store.root.rglob("*") if p.is_file()]
    assert len(records) > 4
    assert not [p.name for p in records if secret.encode() in p.read_bytes()]


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_a_secret_above_the_change_does_not_leave_in_the_hunk_header(
    repo: Path, monkeypatch: pytest.MonkeyPatch, client: str
) -> None:
    """Git writes a line of the file that is not in the hunk after its second `@@`."""
    files = {
        "settings.py": ('API_KEY = "sk-proj-', 'A1b2C3d4E5f6G7h8I9j0"'),
        "app.yaml": ("password: ", "made-up-yaml-81"),
        "deploy.sh": ("DB_PASSWORD=", "made-up-shell-82"),
        "long.js": ('const client = connect({ name: "app", password: "', "x9-" * 30),
    }
    for name, (start, secret) in files.items():
        text = f"{start}{secret}\n  a\n  b\n  c\n  d\n  e = 1\n"
        (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "files", date="2020-01-02T00:00:00")
    monkeypatch.setenv(reviewers.HARNESS_ENV, client)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CODEX", sys.executable)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CLAUDE", sys.executable)
    sent: list[str] = []

    def ask(binary: str, reviewer: Any, dirs: Any, request: str, *_: Any) -> list[Any]:
        sent.append(request)
        return []

    monkeypatch.setattr(review, "_ask", ask)
    store = Store(repo)
    debug_on(repo)
    for n, name in enumerate(files):
        path = repo / name
        text = path.read_text(encoding="utf-8").replace("e = 1", "e = 2")
        path.write_text(text, encoding="utf-8")
        store.append_event(edit_event(n, path))
    raw = git(repo, "diff", "HEAD")
    assert "made-up-yaml-81" in raw and "x9-x9-" in raw  # Git does repeat them
    assert review.run(repo, "s1") == 0
    assert len(sent) == 1 and sent[0].count("+  e = 2") == len(files)
    assert sent[0].splitlines().count("@@ -3,4 +3,4 @@") == len(files)
    kept = [p.read_text("utf-8") for p in store.root.rglob("*") if p.is_file()]
    assert any("+  e = 2" in text for text in kept)  # the debug copy of the request
    for _, secret in files.values():
        part = secret[:12]
        assert part not in sent[0] and not [text for text in kept if part in text]


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_lines_like_a_file_header_and_the_end_of_a_key_are_masked_in_a_request(
    repo: Path, monkeypatch: pytest.MonkeyPatch, client: str
) -> None:
    """A removed `-- a/x` reads `--- a/x` in a diff, and a hunk can begin in a key."""
    body = "q7Zt2LmX9vKp4RsW1yBn6HdJ3cFg8TaU5eQo0iVx" * 2
    old, new = "-- a/x password='made-up-83'", "++ b/x password='made-up-84'"
    key = f"-----BEGIN PRIVATE KEY-----\n{body}\n{body}\n{body}\nmadeUpTail71=="
    text = f"{key}\n-----END PRIVATE KEY-----\n{old}\nselect 1;\n"
    path = repo / "query.sql"
    path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "files", date="2020-01-02T00:00:00")
    path.write_text(text.replace(old, new), encoding="utf-8")
    monkeypatch.setenv(reviewers.HARNESS_ENV, client)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CODEX", sys.executable)
    monkeypatch.setenv("LIVE_AGENT_REVIEW_CLAUDE", sys.executable)
    sent: list[str] = []

    def ask(binary: str, reviewer: Any, dirs: Any, request: str, *_: Any) -> list[Any]:
        sent.append(request)
        return [
            {
                "severity": "high",
                "category": "code",
                "message": "a password in a comment",
                "evidence": "query.sql:7",
                "evidence_event_ids": [],
                "file": "query.sql",
                "lines": [7],
            }
        ]

    monkeypatch.setattr(review, "_ask", ask)
    store = Store(repo)
    debug_on(repo)
    store.append_event(edit_event(1, path))
    assert review.run(repo, "s1") == 0
    lines = sent[0].splitlines()
    at = lines.index("@@ -4,5 +4,5 @@")
    assert lines[at - 2 : at + 8] == [
        "--- a/query.sql",
        "+++ b/query.sql",
        "@@ -4,5 +4,5 @@",
        " [redacted:private-key]",
        " [redacted:private-key]",
        " -----END PRIVATE KEY-----",
        "--- a/x password='[redacted:secret]'",
        "+++ b/x password='[redacted:secret]'",
        " select 1;",
        "",
    ]
    (finding,) = store.findings("s1")
    assert finding.lines == (7,)  # the line in the file, counted from the header
    kept = [p.read_text("utf-8") for p in store.root.rglob("*") if p.is_file()]
    assert any("+++ b/x" in text for text in kept)  # the debug copy of the request
    for secret in ("made-up-8", "madeUpTail71", body[:20]):
        assert secret not in sent[0] and not [text for text in kept if secret in text]


def test_the_reviewer_is_kept_from_files_with_a_secret_name() -> None:
    denied = json.loads(review.SETTINGS)["permissions"]["deny"]
    assert "Read(//**/.env)" in denied and "Read(//**/*.pem)" in denied


def test_a_failed_claude_says_why(repo: Path) -> None:
    info: dict[str, Any] = {}
    answer = {"is_error": True, "result": "Invalid API key"}
    with pytest.raises(review._ReviewFailedError):
        review._read_answer(1, json.dumps(answer), "", info)
    assert info["detail"] == "Invalid API key"
    assert review._error_text("no json") is None


# -- a failure to read the changes is a failed review, never "nothing changed" --

HOW = ["start", "code", "time"]


def break_git(
    monkeypatch: pytest.MonkeyPatch, command: str, how: str = "code", skip: int = 0
) -> None:
    """The git call `command` (its words in a row) fails, after `skip` good ones."""
    real = subprocess.run
    words = command.split()
    seen = 0

    def run(argv: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal seen
        called = [str(a) for a in argv]
        hit = called[0] == "git" and any(
            called[n : n + len(words)] == words for n in range(len(called))
        )
        if hit:
            seen += 1
        if not hit or seen <= skip:
            return real(argv, *args, **kwargs)
        if how == "start":
            raise FileNotFoundError(2, "no such program", "git")
        if how == "time":
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout", 1))
        return subprocess.CompletedProcess(argv, 128, b"", b"fatal: broken object\n")

    monkeypatch.setattr(subprocess, "run", run)


def failed_review(repo: Path, store: Store, fake: Path) -> dict[str, Any]:
    assert review.run(repo, "s1", take_lock(store, "e5")) == 1
    row = last_row(store)
    assert (row["outcome"], row["reason"]) == ("failed", "no_diff")
    assert row["model_called"] is False
    assert not (fake / "call.json").exists()
    return row


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize(
    "command",
    [
        "rev-parse --show-toplevel",
        "check-ignore",
        "rev-parse --verify",
        "rev-list",
        "diff",
        "ls-files",
    ],
)
def test_a_git_failure_is_a_failed_review(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, command: str, how: str
) -> None:
    store = standard_window(repo)
    break_git(monkeypatch, command, how)
    row = failed_review(repo, store, fake)
    assert f"git {command.split()[0]}" in row["detail"]
    if how == "code":
        assert "128" in row["detail"] and "broken object" in row["detail"]
    log = (repo / ".live-agent-review" / "review-errors.log").read_text("utf-8")
    assert f"git {command.split()[0]}" in log


def test_a_missing_object_costs_only_its_own_file(repo: Path, fake: Path) -> None:
    store = standard_window(repo)
    blob = git(repo, "rev-parse", "HEAD:a.py").strip()
    path = repo / ".git" / "objects" / blob[:2] / blob[2:]
    path.chmod(0o666)
    path.unlink()
    row = partial_review(repo, store, "a.py")
    assert "git diff" in row["unread"][0]["why"]
    assert "+++ b/b.py" in request_text(fake)


def test_the_line_counts_of_generated_files_do_not_vanish(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(repo)
    (repo / "uv.lock").write_text("a\n", encoding="utf-8")
    journal(store, edit_event(4, repo / "uv.lock"), ev(5, EventType.TURN_FINISHED))
    break_git(monkeypatch, "--numstat")
    failed_review(repo, store, fake)


def test_a_process_review_does_not_hide_a_git_failure(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    break_git(monkeypatch, "diff")
    assert review.run(repo, "s1", take_lock(store, "e5", rule="R4")) == 1
    assert last_row(store)["reason"] == "no_diff"
    assert not (fake / "call.json").exists()


def test_the_next_review_takes_the_unread_changes(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    with monkeypatch.context() as patch:
        break_git(patch, "diff")
        failed_review(repo, store, fake)
    rows = store.reviews("s1")
    assert (boundary_of(rows), judged_to(rows)) == (None, "e5")
    journal(store, ev(6, EventType.TURN_FINISHED))
    rid = take_lock(store, "e6", boundary=boundary_of(rows))
    assert review.run(repo, "s1", rid) == 0
    assert "+x = 2" in request_text(fake)
    assert outcomes.uncovered(store.events("s1"), store.reviews("s1"), None) == []


def test_status_shows_the_git_failure_and_the_unreviewed_changes(
    repo: Path,
    fake: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = standard_window(repo)
    with monkeypatch.context() as patch:
        break_git(patch, "diff")
        failed_review(repo, store, fake)
    monkeypatch.chdir(repo)
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "reviews failed: no_diff 1" in out
    assert "last failure: the changes could not be read" in out
    assert "broken object" in out
    assert "changes without a review: 3" in out
    told = notices.failure(store, ev(6, EventType.TURN_FINISHED))
    assert told is not None and "the changes could not be read" in told


def test_a_repository_without_commits_is_no_failure(tmp_path: Path, fake: Path) -> None:
    root = tmp_path / "young"
    root.mkdir()
    git(root, "init", "-q")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    store = Store(root)
    journal(store, edit_event(1, root / "a.py"), ev(2, EventType.TURN_FINISHED))
    assert review.run(root, "s1", take_lock(store, "e2")) == 0
    assert last_row(store)["outcome"] == "ok"
    assert "+x = 1" in request_text(fake)


def test_a_file_inside_the_git_directory_is_no_failure(repo: Path, fake: Path) -> None:
    store = Store(repo)
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    script = repo / ".git" / "hooks" / "pre-commit"
    script.parent.mkdir(exist_ok=True)
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    journal(
        store,
        edit_event(1, repo / "a.py"),
        edit_event(2, script),
        ev(3, EventType.TURN_FINISHED),
    )
    assert review.run(repo, "s1", take_lock(store, "e3")) == 0
    assert "+x = 2" in request_text(fake)


def test_measurement_gets_the_failure_and_not_an_empty_diff(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    break_git(monkeypatch, "diff")
    with pytest.raises(review.DiffError, match="broken object"):
        review.working_copy_diff(repo, [repo / "a.py"], 4e9)


def test_changes_outside_a_repository_are_not_called_no_changes(
    tmp_path: Path, fake: Path
) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    store = Store(root)
    journal(store, edit_event(1, root / "a.py"), ev(2, EventType.TURN_FINISHED))
    assert review.run(root, "s1", take_lock(store, "e2")) == 0
    row = last_row(store)
    assert (row["outcome"], row["reason"]) == ("skipped", "no_repo")
    summary = outcomes.summary(store, "s1")
    assert "skipped, the files are not in a git repository: 1" in summary
    assert "changes without a review: 1" in summary


def test_status_counts_the_failed_looks_for_changed_files(repo: Path) -> None:
    store = Store(repo)
    for n, error in enumerate(["timeout", "git_failed", "timeout"], 1):
        journal(
            store,
            ev(n, EventType.TOOL_COMPLETED, tool="Bash", worktree_error=error),
        )
    assert (
        "looking for changed files after a command failed: timeout 2, git_failed 1"
        in outcomes.summary(store, "s1")
    )


def test_status_names_the_errors_of_the_hooks(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    monkeypatch.chdir(repo)
    assert cli.main(["status"]) == 0
    assert "hook errors" not in capsys.readouterr().out
    assert hook.run(StringIO("[]"), StringIO()) == 0
    assert hook.run(StringIO(json.dumps([1])), StringIO()) == 0
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "hook errors: 2, last " in out and "hook-errors.log" in out


# -- one path that cannot be read does not hold up the others --


def hold(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Another program holds these files: neither git nor Python can read them."""
    real_open, real_run = Path.open, subprocess.run

    def locked(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.name in names:
            raise PermissionError(13, "held", str(self))
        return real_open(self, *args, **kwargs)

    def run(argv: Any, *args: Any, **kwargs: Any) -> Any:
        called = [str(a) for a in argv]
        held = [a for a in called if a.rsplit("/", 1)[-1] in names]
        if called[0] == "git" and "diff" in called and held:
            said = f"fatal: cannot hash {held[0]}\n".encode()
            return subprocess.CompletedProcess(argv, 128, b"", said)
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(Path, "open", locked)
    monkeypatch.setattr(subprocess, "run", run)


def unread_in(store: Store) -> list[str]:
    return [Path(u["file"]).name for u in last_row(store)["unread"]]


def partial_review(repo: Path, store: Store, *unread: str) -> dict[str, Any]:
    """The review of the window up to e5 goes on without the files `unread`."""
    assert review.run(repo, "s1", take_lock(store, "e5")) == 0
    row = last_row(store)
    assert row["outcome"] == "ok" and row["model_called"] is True
    assert unread_in(store) == list(unread)
    return row


@pytest.mark.parametrize("held", ["a.py", "b.py"])
def test_a_held_file_does_not_hold_up_the_other_changes(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, held: str
) -> None:
    store = standard_window(repo)  # a.py is known to git, b.py is new
    hold(monkeypatch, held)
    row = partial_review(repo, store, held)
    assert held in row["unread"][0]["why"]
    request = request_text(fake)
    other = "b.py" if held == "a.py" else "a.py"
    assert f"+++ b/{other}" in request and f"+++ b/{held}" not in request
    assert f"{held} (changed, but it could not be read" in request
    readable = request.split("## Changed files you can read with Read")[1]
    assert held not in readable.split("## ")[0]


def test_a_file_really_held_by_another_program(repo: Path, fake: Path) -> None:
    import ctypes

    # Not `skipif`: mypy on Linux must not look for WinDLL.
    if sys.platform != "win32":
        pytest.skip("files are locked by their share mode")
    store = standard_window(repo)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    handles = [
        kernel.CreateFileW(str(repo / name), 0x80000000, 0, None, 3, 0, None)
        for name in ("a.py", "b.py")
    ]
    try:
        journal(store, edit_event(6, repo / "c.py"))
        (repo / "c.py").write_text("z = 3\n", encoding="utf-8")
        assert review.run(repo, "s1", take_lock(store, "e6")) == 0
    finally:
        for handle in handles:
            kernel.CloseHandle(ctypes.c_void_p(handle))
    assert sorted(unread_in(store)) == ["a.py", "b.py"]
    assert "+z = 3" in request_text(fake)


def test_a_held_file_is_taken_by_the_next_review(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    with monkeypatch.context() as patch:
        hold(patch, "b.py")
        partial_review(repo, store, "b.py")
    rows = store.reviews("s1")
    assert boundary_of(rows) == "e5"  # what was read is not reviewed again
    (repo / "c.py").write_text("z = 3\n", encoding="utf-8")
    journal(store, edit_event(6, repo / "c.py"), ev(7, EventType.TURN_FINISHED))
    assert review.run(repo, "s1", take_lock(store, "e7", boundary="e5")) == 0
    request = request_text(fake)
    assert "+++ b/b.py" in request and "+z = 3" in request
    assert unread_in(store) == []


def test_a_file_held_for_good_is_no_failure_of_later_reviews(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    hold(monkeypatch, "b.py")
    partial_review(repo, store, "b.py")
    (repo / ".gitignore").write_text(".live-agent-review/\nc.log\n", encoding="utf-8")
    (repo / "c.log").write_text("z\n", encoding="utf-8")
    journal(store, edit_event(6, repo / "c.log"), ev(7, EventType.TURN_FINISHED))
    assert review.run(repo, "s1", take_lock(store, "e7", boundary="e5")) == 0
    row = last_row(store)
    assert (row["outcome"], row["reason"]) == ("skipped", "empty")
    assert unread_in(store) == ["b.py"]  # still known, and still in `status`
    # Still judged from the window it changed in, not from the last one.
    first, last = store.reviews("s1")
    assert last["unread"][0]["since"] == first["unread"][0]["since"]


def test_a_refused_batch_leaves_out_only_its_own_files(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    monkeypatch.setattr(review, "ARGV_PATH_CHARS", 1)  # a batch for each file
    break_git(monkeypatch, "diff", skip=1)
    partial_review(repo, store, "b.py")
    assert "+x = 2" in request_text(fake)


def put_off_b(repo: Path, store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    """The review up to e5 could not read b.py, which is free again; then c.py."""
    with monkeypatch.context() as patch:
        hold(patch, "b.py")
        partial_review(repo, store, "b.py")
    (repo / "c.py").write_text("z = 3\n", encoding="utf-8")
    journal(store, edit_event(6, repo / "c.py"), ev(7, EventType.TURN_FINISHED))


def waiting_line(store: Store) -> list[str]:
    return [x for x in outcomes.summary(store, "s1") if "waiting for the next" in x]


@pytest.mark.parametrize("how", ["model", "cap", "no_reviewer"])
def test_a_file_put_off_waits_until_a_review_came_about(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    store = standard_window(repo)
    put_off_b(repo, store, monkeypatch)
    schedule = repo / "live-agent-review.toml"
    with monkeypatch.context() as patch:
        if how == "model":
            patch.setenv("FAKE_MODE", "badjson")
        elif how == "cap":
            patch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "1")
        else:
            schedule.write_text('[reviewers.default]\npaths = ["*.sql"]\n', "utf-8")
        review.run(repo, "s1", take_lock(store, "e7", boundary="e5"))
    schedule.unlink(missing_ok=True)
    assert last_row(store)["outcome"] != "ok" and unread_in(store) == []
    (line,) = waiting_line(store)
    assert "b.py" in line
    (repo / "d.py").write_text("w = 4\n", encoding="utf-8")
    journal(store, edit_event(8, repo / "d.py"), ev(9, EventType.TURN_FINISHED))
    boundary = boundary_of(store.reviews("s1"))
    assert review.run(repo, "s1", take_lock(store, "e9", boundary=boundary)) == 0
    request = request_text(fake)
    assert "+++ b/b.py" in request and "+++ b/d.py" in request
    assert waiting_line(store) == []


def test_a_review_by_hand_takes_a_file_put_off_without_new_events(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    monkeypatch.chdir(repo)
    with monkeypatch.context() as patch:
        hold(patch, "b.py")
        partial_review(repo, store, "b.py")
        assert cli.main(["review", "--session", "s1"]) == 0
    row = last_row(store)  # still held: nothing to show, and nothing forgotten
    assert (row["reason"], unread_in(store)) == ("empty", ["b.py"])
    assert cli.main(["review", "--session", "s1"]) == 0
    assert last_row(store)["outcome"] == "ok"
    request = request_text(fake)
    assert "+++ b/b.py" in request and "+++ b/a.py" not in request
    assert waiting_line(store) == []
    assert cli.main(["review", "--session", "s1"]) == 0
    assert last_row(store)["reason"] == "empty"


def test_a_file_put_off_and_then_committed_is_still_reviewed(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(repo)
    now = time.time()
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "b.py").write_text("y = 1\n", encoding="utf-8")
    journal(
        store,
        replace(edit_event(1, repo / "a.py"), ts=now - 100),
        replace(edit_event(4, repo / "b.py"), ts=now - 99),
        replace(ev(5, EventType.TURN_FINISHED), ts=now - 98),
    )
    with monkeypatch.context() as patch:
        hold(patch, "b.py")
        partial_review(repo, store, "b.py")
    stamp = f"{int(now) - 50} +0000"
    monkeypatch.setenv("GIT_AUTHOR_DATE", stamp)
    monkeypatch.setenv("GIT_COMMITTER_DATE", stamp)
    git(repo, "add", "a.py", "b.py")
    git(repo, "commit", "-qm", "work")
    (repo / "c.py").write_text("z = 3\n", encoding="utf-8")
    journal(store, edit_event(6, repo / "c.py"), ev(7, EventType.TURN_FINISHED))
    assert review.run(repo, "s1", take_lock(store, "e7", boundary="e5")) == 0
    request = request_text(fake)
    assert "+y = 1" in request and "+z = 3" in request
    assert "+++ b/a.py" not in request  # reviewed before
    assert request.count("### Working copy") == 1
    head = git(repo, "rev-parse", "HEAD").strip()
    assert [c["base"] for c in last_row(store)["copies"]] == [head]


def test_the_user_is_not_told_of_a_review_that_did_not_come_about(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    hold(monkeypatch, "b.py")
    monkeypatch.setenv("LIVE_AGENT_REVIEW_MAX_REVIEWS", "0")
    review.run(repo, "s1", take_lock(store, "e5"))
    assert last_row(store)["reason"] == "cap"
    told = notices.failure(store, ev(6, EventType.TURN_FINISHED))
    assert told is not None and "b.py" in told and "were reviewed" not in told


@pytest.mark.parametrize("how", ["start", "time"])
def test_git_that_does_not_answer_is_not_the_fault_of_one_file(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    store = standard_window(repo)
    monkeypatch.setattr(review, "ARGV_PATH_CHARS", 1)  # a batch for each file
    break_git(monkeypatch, "diff", how, skip=1)
    failed_review(repo, store, fake)


def test_measurement_does_not_get_a_part_of_the_diff(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    standard_window(repo)
    hold(monkeypatch, "b.py")
    with pytest.raises(review.DiffError, match=r"b\.py"):
        review.working_copy_diff(repo, [repo / "a.py", repo / "b.py"], 4e9)


def test_only_held_files_are_a_failed_review(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    hold(monkeypatch, "a.py", "b.py")
    assert ".py" in failed_review(repo, store, fake)["detail"]
    assert boundary_of(store.reviews("s1")) is None


def test_a_directory_that_became_a_file_is_no_failure(repo: Path, fake: Path) -> None:
    store = Store(repo)
    (repo / "d").mkdir()
    (repo / "d" / "m.py").write_text("m = 0\n", encoding="utf-8")
    git(repo, "add", "d")
    git(repo, "commit", "-qm", "d")
    shutil.rmtree(repo / "d")
    (repo / "d").write_text("now a file\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    journal(
        store,
        edit_event(1, repo / "d" / "m.py"),
        edit_event(4, repo / "a.py"),
        ev(5, EventType.TURN_FINISHED),
    )
    partial_review(repo, store)
    assert "+x = 2" in request_text(fake)


def test_a_submodule_taken_away_does_not_hold_up_the_other_changes(
    repo: Path, fake: Path, tmp_path: Path
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-q")
    (source / "s.py").write_text("s = 0\n", encoding="utf-8")
    git(source, "add", ".")
    git(source, "commit", "-qm", "s")
    allow = ("-c", "protocol.file.allow=always")
    git(repo, *allow, "submodule", "add", "-q", str(source), "sub")
    git(repo, "commit", "-qm", "sub")
    git(repo, "submodule", "deinit", "-q", "-f", "sub")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    store = Store(repo)
    journal(
        store,
        edit_event(1, repo / "sub" / "s.py"),
        edit_event(4, repo / "a.py"),
        ev(5, EventType.TURN_FINISHED),
    )
    partial_review(repo, store, "s.py")
    assert "+x = 2" in request_text(fake)
    # The file is gone: the next review does not ask for it again.
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8")
    journal(store, edit_event(6, repo / "a.py"), ev(7, EventType.TURN_FINISHED))
    assert review.run(repo, "s1", take_lock(store, "e7", boundary="e5")) == 0
    assert unread_in(store) == []


def test_a_broken_copy_does_not_hold_up_another_one(
    repo: Path, fake: Path, tmp_path: Path
) -> None:
    store = standard_window(repo)
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)  # git cannot read this one
    (other / "o.py").write_text("o = 1\n", encoding="utf-8")
    journal(store, edit_event(6, other / "o.py"))
    assert review.run(repo, "s1", take_lock(store, "e6")) == 0
    assert unread_in(store) == ["o.py"]
    assert "+x = 2" in request_text(fake)


def test_a_file_git_cannot_judge_is_not_sent(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may be an ignored one."""
    store = standard_window(repo)
    real = subprocess.run

    def run(argv: Any, *args: Any, **kwargs: Any) -> Any:
        if "check-ignore" in argv and b"b.py" in kwargs["input"]:
            return subprocess.CompletedProcess(argv, 128, b"", b"fatal: no\n")
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    partial_review(repo, store, "b.py")
    assert "+++ b/b.py" not in request_text(fake)


def test_many_refused_paths_do_not_cost_a_git_call_each(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    def ask(rels: list[str]) -> str:
        nonlocal calls
        calls += 1
        raise review._RefusedError("no")

    unread: dict[str, str] = {}
    assert review._apart(ask, [str(n) for n in range(5000)], unread) == []
    assert len(unread) == 5000 and calls < 4 * review.MAX_REFUSALS


def test_status_and_the_user_hear_about_a_held_file(
    repo: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = standard_window(repo)
    hold(monkeypatch, "b.py")
    partial_review(repo, store, "b.py")
    (line,) = [x for x in outcomes.summary(store, "s1") if "waiting" in x]
    assert line.startswith("changed files waiting for the next review: 1, ")
    assert "b.py" in line and "cannot hash" in line
    event = ev(6, EventType.TURN_FINISHED)
    told = notices.failure(store, event)
    assert told is not None and "b.py" in told and "The other changes" in told
    assert notices.failure(store, event) is None  # once per session
