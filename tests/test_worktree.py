from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from live_agent_review import worktree
from live_agent_review.store import Store

# read at import, before the `no_hurry_for_git` fixture raises it for the tests
SHIPPED_BUDGET_SECONDS = worktree.SNAPSHOT_BUDGET_SECONDS


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        capture_output=True,
        check=True,
    )
    return done.stdout.decode()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / ".gitignore").write_text(
        ".live-agent-review/\nnode_modules/\ndist/\n", encoding="utf-8"
    )
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


def names(observed: worktree.Observed | None, top: Path) -> list[str]:
    assert observed is not None
    return [p.relative_to(top).as_posix() for p in observed.changed]


def test_a_file_made_between_snapshots_is_reported(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "new.py").write_text("y = 1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["new.py"]
    assert seen is not None and seen.cut == 0 and seen.error is None
    assert all(p.is_absolute() for p in seen.changed)


def test_ignored_files_are_not_reported(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "x.js").write_text("1\n", encoding="utf-8")
    (repo / "dist").mkdir()
    (repo / "dist" / "y.js").write_text("1\n", encoding="utf-8")
    (repo / "kept.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["kept.py"]


def test_a_changed_tracked_file_is_reported_once(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "a.py").write_text("x = 22\n", encoding="utf-8")
    first = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(first, repo) == ["a.py"]
    second = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert second is not None and second.changed == [] and second.cut == 0


def test_a_deleted_file_is_reported(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "a.py").unlink()
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["a.py"]


def test_a_file_written_and_committed_in_one_call_is_reported(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "b.py").write_text("b = 1\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "inside one call")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["a.py", "b.py"]
    again = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert again is not None and again.changed == []


def test_committing_already_seen_files_is_not_a_change(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    for name in ("x.ts", "y.ts", "z.ts"):
        (repo / name).write_text(f"// {name}\n", encoding="utf-8")
    first = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(first, repo) == ["x.ts", "y.ts", "z.ts"]
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a call that only commits")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == []


def test_committing_part_of_the_seen_files_is_not_a_change(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "x.ts").write_text("// x\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 5\n", encoding="utf-8")
    first = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(first, repo) == ["a.py", "x.ts"]
    git(repo, "add", "x.ts")
    git(repo, "commit", "-q", "-m", "part")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == []


def test_a_seen_file_changed_again_and_committed_in_one_call_is_a_change(
    repo: Path,
) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "x.ts").write_text("// x\n", encoding="utf-8")
    worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    (repo / "x.ts").write_text("// x, longer now\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "changed and committed")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["x.ts"]


def test_reverting_a_seen_file_to_head_is_a_change(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "a.py").write_text("x = 22\n", encoding="utf-8")
    first = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(first, repo) == ["a.py"]
    git(repo, "checkout", "--", "a.py")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["a.py"]


def test_committing_a_seen_deletion_is_not_a_change(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "a.py").unlink()
    first = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(first, repo) == ["a.py"]
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "delete")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == []


def test_committing_a_file_a_tool_wrote_is_not_a_change(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "w.py").write_text("w = 1\n", encoding="utf-8")
    worktree.note_edit(store, "s1", repo / "w.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "commit what Write made")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == []


def test_secret_files_are_in_neither_the_list_nor_the_state(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
    (repo / "ok.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["ok.py"]
    state = (store.root / "sessions" / "s1" / "worktree.json").read_text("utf-8")
    assert ".env" not in state and "ok.py" in state


def test_a_directory_that_is_not_a_repo_gives_none_and_writes_nothing(
    tmp_path: Path,
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    store = Store(plain)
    assert (
        worktree.observe(store, "s1", plain, now=time.time(), call_seconds=None) is None
    )
    worktree.baseline(store, "s1", plain, now=time.time())
    assert not (store.root / "sessions" / "s1" / "worktree.json").exists()


def test_a_subdirectory_of_the_copy_is_the_copy(repo: Path) -> None:
    store = Store(repo)
    sub = repo / "pkg" / "deep"
    sub.mkdir(parents=True)
    worktree.baseline(store, "s1", sub, now=time.time())
    (repo / "top.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", sub, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["top.py"]


def test_a_linked_working_copy_is_a_copy_of_its_own(repo: Path) -> None:
    copy = repo / ".worktrees" / "feat"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(copy))
    store = Store(repo)
    worktree.baseline(store, "s1", copy, now=time.time())
    (copy / "w.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", copy, now=time.time(), call_seconds=0.1)
    assert names(seen, copy) == ["w.py"]


def index_state(repo: Path) -> tuple[bytes, int]:
    index = repo / ".git" / "index"
    return index.read_bytes(), index.stat().st_mtime_ns


def test_observe_does_not_touch_the_index(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    # Same content, newer stat: a plain `git status` would refresh the index.
    later = time.time() + 5
    os.utime(repo / "a.py", (later, later))
    before = index_state(repo)
    time.sleep(0.05)
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert seen is not None and seen.error is None
    assert index_state(repo) == before
    # the control: without the guard git does rewrite the index
    subprocess.run(["git", "status", "--porcelain"], cwd=repo, check=True)
    assert index_state(repo) != before


def test_without_a_baseline_only_recent_files_count(repo: Path) -> None:
    store = Store(repo)
    now = time.time()
    old = repo / "old.py"
    old.write_text("1\n", encoding="utf-8")
    os.utime(old, (now - 1000, now - 1000))
    (repo / "fresh.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", repo, now=now, call_seconds=2.0)
    assert names(seen, repo) == ["fresh.py"]


def test_without_a_copy_snapshot_the_last_baseline_time_is_the_floor(
    repo: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q")
    store = Store(repo)
    now = time.time()
    worktree.baseline(store, "s1", repo, now=now - 100)  # a snapshot of `repo` only
    mid = other / "mid.py"
    mid.write_text("1\n", encoding="utf-8")
    os.utime(mid, (now - 50, now - 50))  # after `since`, long before the call
    seen = worktree.observe(store, "s1", other, now=now, call_seconds=1.0)
    assert names(seen, other) == ["mid.py"]


def test_git_failure_is_an_error_and_leaves_the_state(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    path = store.root / "sessions" / "s1" / "worktree.json"
    before = path.read_bytes()

    def boom(*args: object, **kwargs: object) -> object:
        raise subprocess.TimeoutExpired("git", 1.0)

    monkeypatch.setattr(subprocess, "run", boom)
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert seen is not None
    assert (seen.changed, seen.cut, seen.error) == ([], 0, "timeout")
    assert path.read_bytes() == before


def test_a_broken_state_file_counts_as_empty(repo: Path) -> None:
    store = Store(repo)
    path = store.root / "sessions" / "s1" / "worktree.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    (repo / "n.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=1.0)
    assert names(seen, repo) == ["n.py"]
    assert json.loads(path.read_text("utf-8"))["copies"]


def test_the_list_is_cut_at_the_limit_and_the_rest_counted(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worktree, "MAX_CHANGED_FILES", 3)
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    for n in range(5):
        (repo / f"f{n}.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert seen is not None
    assert len(seen.changed) == 3 and seen.cut == 2


def test_the_store_directory_is_never_reported(repo: Path) -> None:
    (repo / ".gitignore").write_text("", encoding="utf-8")  # not excluded by git
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "no ignore")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (store.root / "events.jsonl").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert seen is not None and seen.changed == []


# -- fixes after review -------------------------------------------------------


def test_note_edit_records_the_file_so_the_next_call_does_not_report_it(
    repo: Path,
) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "a.py").write_text("x = 5\n", encoding="utf-8")
    worktree.note_edit(store, "s1", repo / "a.py")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert seen is not None and seen.changed == []


def test_note_edit_without_a_snapshot_of_the_copy_does_nothing(repo: Path) -> None:
    store = Store(repo)
    (repo / "a.py").write_text("x = 5\n", encoding="utf-8")
    worktree.note_edit(store, "s1", repo / "a.py")
    assert not (store.root / "sessions" / "s1" / "worktree.json").exists()


def test_all_git_calls_of_one_snapshot_share_one_budget(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "b.py").write_text("b = 1\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c")
    real = subprocess.run
    timeouts: list[float] = []

    def spy(*args: object, **kwargs: object) -> object:
        timeouts.append(float(kwargs["timeout"]))  # type: ignore[arg-type]
        time.sleep(0.1)
        return real(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", spy)
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["b.py"]
    assert len(timeouts) == 2 and timeouts[1] < timeouts[0] - 0.05
    assert timeouts[0] <= worktree.SNAPSHOT_BUDGET_SECONDS


def test_a_snapshot_holds_a_call_for_one_second_at_most() -> None:
    assert SHIPPED_BUDGET_SECONDS == 1.0


def test_an_exhausted_budget_is_a_timeout(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worktree, "SNAPSHOT_BUDGET_SECONDS", 0.0)
    store = Store(repo)
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert seen is not None and seen.error == "timeout" and seen.changed == []


def test_a_huge_status_is_cut_before_the_secret_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = "# branch.oid abc\0" + "".join(f"? d{n % 90}/f{n}.py\0" for n in range(50000))
    monkeypatch.setattr(worktree, "_run_git", lambda *a, **k: raw.encode())
    checked: list[str] = []
    from live_agent_review.capture import is_secret_file as real

    def counting(name: str) -> bool:
        checked.append(name)
        return real(name)

    monkeypatch.setattr(worktree, "is_secret_file", counting)
    head, entries, over = worktree._snapshot(tmp_path, time.monotonic() + 5)
    # The cost bound is structural, not a clock: the per-path secret check runs
    # on the cut only, however long the status is.
    assert len(checked) <= worktree.MAX_ENTRIES
    assert head == "abc" and len(entries) == worktree.MAX_ENTRIES
    assert over == 50000 - worktree.MAX_ENTRIES


def test_a_failed_second_git_call_still_saves_the_new_state(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    path = store.root / "sessions" / "s1" / "worktree.json"
    state = json.loads(path.read_text("utf-8"))
    state["copies"][str(repo)]["head"] = "0" * 40  # an object that does not exist
    path.write_text(json.dumps(state), encoding="utf-8")
    (repo / "b.py").write_text("b = 1\n", encoding="utf-8")
    first = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(first, repo) == ["b.py"]
    assert first is not None and first.error == "git_failed"
    second = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert second is not None and second.changed == [] and second.error is None


def test_run_artifacts_are_not_changes(repo: Path) -> None:
    (repo / ".gitignore").write_text("", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "no ignore")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    cache = repo / "pkg" / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "m.cpython-312.pyc").write_bytes(b"\0")
    (repo / "stray.pyc").write_bytes(b"\0")
    (repo / ".coverage").write_bytes(b"\0")
    (repo / ".pytest_cache").mkdir()
    (repo / ".pytest_cache" / "v").write_text("1", encoding="utf-8")
    (repo / "pkg" / "real.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert names(seen, repo) == ["pkg/real.py"]


def test_a_nested_repo_is_not_a_file(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    nested = repo / "nested"
    nested.mkdir()
    git(nested, "init", "-q")
    (nested / "n.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(store, "s1", repo, now=time.time(), call_seconds=0.1)
    assert seen is not None and seen.changed == []


# -- linked working copies named by a shell command ----------------------


def _forms(path: Path) -> dict[str, str]:
    """The spellings of `path` a shell command may use."""
    real = path.resolve()
    out = {"posix": real.as_posix(), "native": str(real), "gitbash": real.as_posix()}
    if os.name == "nt" and real.drive:
        out["gitbash"] = f"/{real.drive[0].lower()}{real.as_posix()[2:]}"
    return out


def _add_copy(repo: Path, name: str) -> Path:
    git(repo, "worktree", "add", "-q", "-b", name, f"../{name}")
    return (repo.parent / name).resolve()


def _state(store: Store, session: str = "s1") -> dict[str, object]:
    path = store.root / "sessions" / session / "worktree.json"
    parsed: dict[str, object] = json.loads(path.read_text("utf-8"))
    return parsed


def _seen(
    store: Store, repo: Path, command: str | None, session: str = "s1"
) -> worktree.Observed:
    seen = worktree.observe(
        store, session, repo, now=time.time(), call_seconds=0.1, command=command
    )
    assert seen is not None
    return seen


def _command(kind: str, wt: Path) -> str:
    f = _forms(wt)
    return {
        "gitbash": f"printf x > {f['gitbash']}/f.txt",
        "native": f"type nul > {f['native']}\\f.txt",
        "posix": f"echo x > {f['posix']}/f.txt",
        "relative": "echo x > ../wt/f.txt",
        "dot-relative": "echo x > ./../wt/f.txt",
        "cd": f'cd "{f["posix"]}" && echo x > f.txt',
        "git-c": f"git -C {f['gitbash']} status",
    }[kind]


@pytest.mark.parametrize(
    "kind", ["gitbash", "native", "posix", "relative", "dot-relative", "cd", "git-c"]
)
def test_a_copy_named_in_the_command_is_snapshotted(repo: Path, kind: str) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (wt / "f.txt").write_text("x\n", encoding="utf-8")
    seen = _seen(store, repo, _command(kind, wt))
    assert seen.changed == [wt / "f.txt"]
    assert seen.error is None


def test_a_copy_the_session_never_named_is_not_snapshotted(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (wt / "f.txt").write_text("another session\n", encoding="utf-8")
    seen = _seen(store, repo, "ls && git status")
    assert seen.changed == []
    assert str(wt) not in _state(store)["copies"]  # type: ignore[operator]


def test_a_named_copy_stays_snapshotted_in_later_calls(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    assert _seen(store, repo, f"cd {_forms(wt)['posix']} && ls").changed == []
    (wt / "f.txt").write_text("x\n", encoding="utf-8")
    seen = _seen(store, repo, "echo nothing named here")
    assert seen.changed == [wt / "f.txt"]


def test_only_the_last_named_copies_stay_sticky(repo: Path) -> None:
    assert worktree.MAX_NAMED_COPIES == 5
    copies = [_add_copy(repo, f"c{n}") for n in range(6)]
    store = Store(repo)
    for copy in copies:
        _seen(store, repo, f"ls {_forms(copy)['posix']}")
    assert _state(store)["named"] == [str(c) for c in copies[1:]]
    # a copy named again moves to the end
    _seen(store, repo, f"ls {_forms(copies[2])['posix']}")
    expected = [str(c) for c in (*copies[1:2], *copies[3:], copies[2])]
    assert _state(store)["named"] == expected


def test_a_wrong_named_key_reads_as_empty(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    path = store.root / "sessions" / "s1" / "worktree.json"
    state = json.loads(path.read_text("utf-8"))
    state["named"] = "nonsense"
    path.write_text(json.dumps(state), encoding="utf-8")
    (wt / "f.txt").write_text("x\n", encoding="utf-8")
    assert _seen(store, repo, "ls").changed == []
    assert _state(store)["named"] == []


def test_a_copy_that_appears_mid_session_is_clean_when_first_seen(repo: Path) -> None:
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    time.sleep(0.05)
    new = _add_copy(repo, "new")
    seen = _seen(store, repo, "git worktree add ../new -b new")
    assert seen.changed == []  # the checkout's files are clean, not changes
    (new / "n.py").write_text("n = 1\n", encoding="utf-8")
    after = _seen(store, repo, f"cd {_forms(new)['posix']} && echo n > n.py")
    assert after.changed == [new / "n.py"]


def test_the_first_look_at_a_copy_takes_only_recent_dirty_files(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    now = time.time()
    old = wt / "old.py"
    old.write_text("1\n", encoding="utf-8")
    os.utime(old, (now - 1000, now - 1000))
    (wt / "fresh.py").write_text("1\n", encoding="utf-8")
    seen = worktree.observe(
        store, "s1", repo, now=now, call_seconds=2.0, command="cd ../wt && ls"
    )
    assert seen is not None
    assert seen.changed == [wt / "fresh.py"]


def test_a_longer_name_is_not_the_copy_named_by_its_prefix(repo: Path) -> None:
    wt1 = _add_copy(repo, "wt1")
    wt12 = _add_copy(repo, "wt12")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (wt1 / "a1.txt").write_text("1\n", encoding="utf-8")
    (wt12 / "a12.txt").write_text("1\n", encoding="utf-8")
    seen = _seen(store, repo, "cat ../wt12/a12.txt")
    assert seen.changed == [wt12 / "a12.txt"]
    assert _state(store)["named"] == [str(wt12)]


def test_an_absolute_path_inside_another_word_is_not_a_name(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    posix = _forms(wt)["posix"]
    copies = [wt]
    assert worktree._named(f"echo x{posix}/f", repo, copies) == []
    assert worktree._named(f"echo 1{posix}", repo, copies) == []
    assert worktree._named(f"echo {posix}", repo, copies) == [wt]
    assert worktree._named(f"echo '{posix}'", repo, copies) == [wt]
    assert worktree._named(f"echo {posix}x", repo, copies) == []
    assert worktree._named(f"cd {posix};ls", repo, copies) == [wt]
    assert worktree._named("cat x../wt/f", repo, copies) == []
    assert worktree._named("cat ../wt/f", repo, copies) == [wt]
    assert worktree._named("cat ../wtx", repo, copies) == []
    assert worktree._named("cat ../wt", repo, [repo.resolve(), wt]) == [wt]


def test_a_snapshot_leaves_every_index_alone(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    common = repo.resolve() / ".git"
    wt_index = common / "worktrees" / "wt" / "index"
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    later = time.time() + 5
    for path in (repo / "a.py", wt / "a.py"):
        os.utime(path, (later, later))
    before = (index_state(repo), wt_index.read_bytes(), wt_index.stat().st_mtime_ns)
    time.sleep(0.05)
    seen = _seen(store, repo, "ls ../wt")
    assert seen.error is None
    assert (
        index_state(repo),
        wt_index.read_bytes(),
        wt_index.stat().st_mtime_ns,
    ) == before
    # the control: without the guard git rewrites the index of the copy
    subprocess.run(["git", "status", "--porcelain"], cwd=wt, check=True)
    assert wt_index.stat().st_mtime_ns != before[2]


def test_one_budget_covers_all_copies_of_a_snapshot(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "mine.py").write_text("1\n", encoding="utf-8")
    (wt / "theirs.py").write_text("1\n", encoding="utf-8")
    monkeypatch.setattr(worktree, "SNAPSHOT_BUDGET_SECONDS", 1.5)
    real = subprocess.run

    def slow(*args: object, **kwargs: object) -> object:
        time.sleep(1.6)  # the first copy uses the whole budget
        return real(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", slow)
    seen = _seen(store, repo, "cat ../wt/x")
    assert seen.error == "timeout"
    assert seen.changed == [repo / "mine.py"]
    assert str(wt) not in _state(store)["copies"]  # type: ignore[operator]


def test_a_failed_copy_keeps_its_state_and_the_others_are_taken(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    _seen(store, repo, "ls ../wt")
    state_before = _state(store)["copies"][str(wt)]  # type: ignore[index]
    (repo / "mine.py").write_text("1\n", encoding="utf-8")
    (wt / "theirs.py").write_text("1\n", encoding="utf-8")
    real = worktree._run_git

    def flaky(argv: list[str], top: Path, deadline: float) -> bytes:
        if top == wt:
            raise worktree._GitError("git_failed")
        return real(argv, top, deadline)

    monkeypatch.setattr(worktree, "_run_git", flaky)
    seen = _seen(store, repo, "ls ../wt")
    assert seen.error == "git_failed"
    assert seen.changed == [repo / "mine.py"]
    assert _state(store)["copies"][str(wt)] == state_before  # type: ignore[index]


def test_a_broken_listing_leaves_only_the_copy_of_cwd(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    (repo / "mine.py").write_text("1\n", encoding="utf-8")
    (wt / "theirs.py").write_text("1\n", encoding="utf-8")
    gitdir = repo.resolve() / ".git" / "worktrees" / "wt" / "gitdir"
    for broken in ("\0\0 not a path", "", "Z:/no/such/place/.git"):
        gitdir.write_text(broken, encoding="utf-8")
        assert worktree._linked_copies(repo.resolve())[0] == [repo.resolve()]
        seen = _seen(store, repo, "ls ../wt")
        assert [p.name for p in seen.changed] in (["mine.py"], [])
        assert all(p.parent == repo.resolve() for p in seen.changed)
    gitdir.unlink()
    assert worktree._linked_copies(repo.resolve())[0] == [repo.resolve()]
    _seen(store, repo, "ls ../wt")


def test_a_copy_whose_directory_is_gone_is_skipped_and_forgotten(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    _seen(store, repo, "ls ../wt")
    assert _state(store)["named"] == [str(wt)]
    import shutil

    shutil.rmtree(wt)
    seen = _seen(store, repo, "ls")
    assert seen.error is None
    assert _state(store)["named"] == []


def test_the_listing_is_the_same_from_the_main_copy_and_a_linked_one(
    repo: Path,
) -> None:
    wt = _add_copy(repo, "wt")
    other = _add_copy(repo, "other")
    expected = {repo.resolve(), wt, other}
    assert set(worktree._linked_copies(repo.resolve())[0]) == expected
    assert set(worktree._linked_copies(wt)[0]) == expected
    assert worktree._linked_copies(repo.parent / "no-such")[0] == []


def test_a_baseline_takes_the_sticky_copies_too(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    _seen(store, repo, "ls ../wt")
    (wt / "before-the-prompt.txt").write_text("1\n", encoding="utf-8")
    worktree.baseline(store, "s1", repo, now=time.time())
    assert _seen(store, repo, "ls").changed == []


def test_a_tool_edit_in_a_linked_copy_is_not_reported_by_the_next_call(
    repo: Path,
) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    _seen(store, repo, "ls ../wt")
    (wt / "a.py").write_text("x = 9\n", encoding="utf-8")
    worktree.note_edit(store, "s1", wt / "a.py")
    assert _seen(store, repo, "ls").changed == []


def test_changed_files_of_all_copies_are_sorted_together_and_cut(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    monkeypatch.setattr(worktree, "MAX_CHANGED_FILES", 3)
    for name in ("m1.py", "m2.py"):
        (repo / name).write_text("1\n", encoding="utf-8")
    for name in ("w1.py", "w2.py"):
        (wt / name).write_text("1\n", encoding="utf-8")
    seen = _seen(store, repo, "ls ../wt")
    assert len(seen.changed) == 3 and seen.cut == 1
    assert seen.changed == sorted(seen.changed)


def _nested(repo: Path) -> tuple[Path, Path, list[Path]]:
    for name in ("a", "b"):
        git(repo, "worktree", "add", "-q", "-b", name, f".worktrees/{name}")
    a, b = (repo / ".worktrees" / "a").resolve(), (repo / ".worktrees" / "b").resolve()
    return a, b, worktree._linked_copies(a)[0]


def test_the_deepest_copy_holding_the_path_is_the_one_named(repo: Path) -> None:
    a, b, copies = _nested(repo)
    assert set(copies) == {repo.resolve(), a, b}
    assert worktree._named(f"cd {b.as_posix()} && ls", a, copies) == [b]
    assert worktree._named(f"cd {_forms(b)['gitbash']}", a, copies) == [b]
    assert worktree._named(f"cat {b.as_posix()}/src/x.py", a, copies) == [b]
    # from the main copy, a path inside a nested copy names that copy
    main = repo.resolve()
    assert worktree._named(f"cat {a.as_posix()}/src/x.py", main, copies) == [a]


def test_the_main_copy_is_never_named_by_a_command(repo: Path) -> None:
    a, b, copies = _nested(repo)
    main = repo.resolve()
    assert worktree._named(f"cd {main.as_posix()}", a, copies) == []
    assert worktree._named("cat ../../AGENTS.md", a, copies) == []
    assert worktree._named("ls ../..", a, copies) == []
    assert worktree._named("cd ../../src && ls", a, copies) == []
    both = f"cp {b.as_posix()}/x {main.as_posix()}/y"
    assert worktree._named(both, a, copies) == [b]


def test_a_path_that_leaves_the_copy_does_not_name_it(repo: Path) -> None:
    a, b, copies = _nested(repo)
    main = repo.resolve()
    assert worktree._named("cd ../../../other && ls", a, copies) == []
    assert worktree._named(f"cd {main.as_posix()}/../sibling", a, copies) == []
    assert worktree._named(f"cd {b.as_posix()}/../../x", a, copies) == []


def test_a_path_with_dots_is_folded_before_it_names_a_copy(repo: Path) -> None:
    a, b, copies = _nested(repo)
    assert worktree._named("cd ../../.worktrees/b && touch x", a, copies) == [b]
    folded = str(a).replace("/", "\\") + "\\..\\b"
    assert worktree._named(f"cd {folded}", repo.resolve(), copies) == [b]
    assert worktree._named(f"cd {a.as_posix()}/../b", repo.resolve(), copies) == [b]


def test_a_redirect_without_a_space_names_the_copy(repo: Path) -> None:
    a, b, copies = _nested(repo)
    assert worktree._named("echo x >../b/f.py", a, copies) == [b]
    assert worktree._named("cat <../b/f.py", a, copies) == [b]
    assert worktree._named("(cd ../b;ls)", a, copies) == [b]


def test_a_command_with_crlf_names_the_copy(repo: Path) -> None:
    a, b, copies = _nested(repo)
    assert worktree._named("cd ../b\r\nls\r\n", a, copies) == [b]


def test_a_value_after_an_equals_sign_names_the_copy(repo: Path) -> None:
    a, b, copies = _nested(repo)
    assert worktree._named(f"git --work-tree={b.as_posix()} status", a, copies) == [b]
    assert worktree._named("X=../b make", a, copies) == [b]


def test_a_quoted_path_with_a_space_names_the_copy(repo: Path) -> None:
    git(repo, "worktree", "add", "-q", "-b", "sp", "../path with space/b")
    spaced = (repo.parent / "path with space" / "b").resolve()
    copies = worktree._linked_copies(repo.resolve())[0]
    assert spaced in copies
    assert worktree._named(f'cd "{spaced.as_posix()}" && ls', repo, copies) == [spaced]
    assert worktree._named(f"cd '{spaced.as_posix()}'", repo, copies) == [spaced]
    assert worktree._named("cd ../path\\ with\\ space/b", repo, copies) == []


def test_a_relative_gitdir_of_a_linked_copy_is_resolved_from_its_entry(
    repo: Path,
) -> None:
    wt = _add_copy(repo, "wt")
    entry = repo.resolve() / ".git" / "worktrees" / "wt"
    relative = os.path.relpath(wt / ".git", entry).replace("\\", "/")
    assert not relative.startswith("/") and ":" not in relative
    (entry / "gitdir").write_text(relative + "\n", encoding="utf-8")
    assert set(worktree._linked_copies(repo.resolve())[0]) == {repo.resolve(), wt}


@pytest.mark.skipif(os.name != "nt", reason="drive letters")
def test_one_record_per_copy_whatever_the_case_of_the_drive_letter(repo: Path) -> None:
    wt = _add_copy(repo, "wt")

    def low(p: Path) -> Path:
        return Path(str(p)[0].lower() + str(p)[1:])

    store = Store(repo)
    worktree.baseline(store, "s1", low(repo), now=time.time())
    _seen(store, low(repo), "ls ../wt")
    (wt / "e.py").write_text("edit\n", encoding="utf-8")
    worktree.note_edit(store, "s1", low(wt) / "e.py")
    assert _seen(store, low(repo), "ls").changed == []
    state = _state(store)
    assert set(state["copies"]) == {str(repo.resolve()), str(wt)}  # type: ignore[call-overload]
    assert state["named"] == [str(wt)]


def test_a_copy_pushed_out_of_the_sticky_list_loses_its_record(repo: Path) -> None:
    copies = [_add_copy(repo, f"c{n}") for n in range(6)]
    store = Store(repo)
    for copy in copies:
        _seen(store, repo, f"ls {_forms(copy)['posix']}")
    records = _state(store)["copies"]
    assert str(copies[0]) not in records  # type: ignore[operator]
    assert all(str(c) in records for c in copies[1:])  # type: ignore[operator]


def test_a_copy_re_added_at_the_same_path_is_looked_at_as_new(repo: Path) -> None:
    wt = _add_copy(repo, "wt")
    store = Store(repo)
    worktree.baseline(store, "s1", repo, now=time.time())
    _seen(store, repo, "ls ../wt")
    git(repo, "worktree", "remove", "--force", str(wt))
    _seen(store, repo, "ls")  # the directory is gone: forgotten with its record
    (repo / "g.txt").write_text("g\n", encoding="utf-8")
    git(repo, "add", "g.txt")
    git(repo, "commit", "-q", "-m", "elsewhere")
    git(repo, "worktree", "add", "-q", "-b", "again", "../wt")
    seen = _seen(store, repo, "git -C ../wt status")
    assert [p for p in seen.changed if wt in p.parents] == []


def test_a_cwd_seen_through_a_symlink_still_finds_its_sibling(repo: Path) -> None:
    _, b, copies = _nested(repo)
    link = repo.parent / "via-link"
    try:
        if os.name == "nt":  # a junction needs no privilege
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(repo)],
                check=True,
                capture_output=True,
            )
        else:
            os.symlink(repo, link, target_is_directory=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("cannot create a link to a directory here")
    assert link.resolve() == repo.resolve() != link
    cwd = link / ".worktrees" / "a"
    assert worktree._named("cd ../b && ls", cwd, copies) == [b]
    assert worktree._named("ls src && cat x.py", cwd, copies) == []


@pytest.mark.skipif(os.name != "nt", reason="Git Bash maps /tmp to %TEMP% on Windows")
def test_slash_tmp_is_the_temp_directory_on_windows(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tempfile

    _, b, copies = _nested(repo)
    a = copies[1] if copies[1].name == "a" else copies[2]
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(repo.parent))
    assert worktree._named("cd /tmp/repo/.worktrees/b && ls", a, copies) == [b]
    assert worktree._named("cat > /tmp/repo/.worktrees/b/x.py", a, copies) == [b]
    assert worktree._named("cd /tmpx/repo/.worktrees/b", a, copies) == []
    assert worktree._named("cd /tmp/repo/.worktrees/a/src", a, copies) == []


def test_a_tilde_word_is_the_home_directory(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, b, copies = _nested(repo)
    a = copies[1] if copies[1].name == "a" else copies[2]
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: repo.parent))
    assert worktree._named("cd ~/repo/.worktrees/b && ls", a, copies) == [b]
    assert worktree._named("cd ~", a, copies) == []
    assert worktree._named("cd ~someone/repo/.worktrees/b", a, copies) == []


# --- the call window of a sticky copy the command did not name -----------------


def _sticky(repo: Path, store: Store, name: str = "wt") -> Path:
    wt = _add_copy(repo, name)
    assert _seen(store, repo, f"ls {_forms(wt)['posix']}").changed == []
    return wt


def _edit(wt: Path, rel: str, *, old: bool) -> Path:
    path = wt / rel
    path.write_text("changed\n", encoding="utf-8")
    if old:
        past = time.time() - 1000
        os.utime(path, (past, past))
    return path


def test_an_edit_older_than_the_call_window_in_a_sticky_copy_is_not_put_on_the_call(
    repo: Path,
) -> None:
    store = Store(repo)
    wt = _sticky(repo, store)
    _edit(wt, "a.py", old=True)
    assert _seen(store, repo, "echo nothing named").changed == []


def test_an_edit_inside_the_call_window_in_a_sticky_copy_is_put_on_the_call(
    repo: Path,
) -> None:
    store = Store(repo)
    wt = _sticky(repo, store)
    _edit(wt, "a.py", old=False)
    assert _seen(store, repo, "echo nothing named").changed == [wt / "a.py"]


def test_a_deletion_in_a_sticky_copy_the_command_did_not_name_is_not_put_on_it(
    repo: Path,
) -> None:
    store = Store(repo)
    wt = _sticky(repo, store)
    (wt / "a.py").unlink()
    assert _seen(store, repo, "echo nothing named").changed == []


def test_a_deletion_in_a_copy_the_command_names_is_put_on_the_call(
    repo: Path,
) -> None:
    store = Store(repo)
    wt = _sticky(repo, store)
    (wt / "a.py").unlink()
    seen = _seen(store, repo, f"ls {_forms(wt)['posix']}")
    assert seen.changed == [wt / "a.py"]


def test_an_old_edit_in_a_copy_the_command_names_is_put_on_the_call(
    repo: Path,
) -> None:
    store = Store(repo)
    wt = _sticky(repo, store)
    _edit(wt, "a.py", old=True)
    seen = _seen(store, repo, f"ls {_forms(wt)['posix']}")
    assert seen.changed == [wt / "a.py"]


def test_what_the_window_left_out_does_not_surface_when_the_copy_is_named(
    repo: Path,
) -> None:
    store = Store(repo)
    wt = _sticky(repo, store)
    _edit(wt, "a.py", old=True)
    _edit(wt, "late.py", old=True)
    assert _seen(store, repo, "echo nothing named").changed == []
    assert _seen(store, repo, f"ls {_forms(wt)['posix']}").changed == []


def test_another_sessions_commit_in_a_sticky_copy_is_not_put_on_the_call(
    repo: Path,
) -> None:
    store = Store(repo)
    wt = _sticky(repo, store)
    f = _edit(wt, "other.py", old=True)
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "elsewhere")
    assert f.exists()
    assert _seen(store, repo, "echo nothing named").changed == []


def test_the_window_holds_for_a_sticky_copy_without_a_record(repo: Path) -> None:
    store = Store(repo)
    wt = _sticky(repo, store)
    path = store.root / "sessions" / "s1" / "worktree.json"
    state = json.loads(path.read_text("utf-8"))
    state["since"] = time.time() - 5000  # a floor the old file would pass
    del state["copies"][str(wt)]
    path.write_text(json.dumps(state), encoding="utf-8")
    _edit(wt, "a.py", old=True)
    _edit(wt, "fresh.py", old=False)
    assert _seen(store, repo, "echo nothing named").changed == [wt / "fresh.py"]


def test_the_window_does_not_cut_the_count(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worktree, "MAX_ENTRIES", 2)
    store = Store(repo)
    wt = _sticky(repo, store)
    for n in range(5):
        _edit(wt, f"f{n}.py", old=True)
    assert _seen(store, repo, "echo nothing named").cut == 0


# --- a damaged entry of the listing is an error, not silence -------------------

_GITDIR_DAMAGE = {
    "garbage": b"\0\0 not a path",
    "not-utf8": b"\xff\xfe\x80\x81",
    "not-dot-git": b"C:/somewhere/else",
    "empty": b"",
}


@pytest.mark.parametrize("damage", sorted(_GITDIR_DAMAGE))
def test_a_damaged_gitdir_entry_is_an_error_and_the_other_copies_are_taken(
    repo: Path, damage: str
) -> None:
    store = Store(repo)
    bad = _sticky(repo, store, "bad")
    good = _sticky(repo, store, "good")
    (repo.resolve() / ".git" / "worktrees" / "bad" / "gitdir").write_bytes(
        _GITDIR_DAMAGE[damage]
    )
    _edit(good, "a.py", old=False)
    seen = _seen(store, repo, "echo nothing named")
    assert seen.error is not None and "bad" in seen.error
    assert "\0" not in seen.error and "somewhere" not in seen.error
    assert seen.changed == [good / "a.py"]
    assert bad.is_dir()


def test_a_copy_directory_deleted_without_prune_is_not_an_error(repo: Path) -> None:
    import shutil

    store = Store(repo)
    wt = _sticky(repo, store)
    shutil.rmtree(wt)
    copies, error = worktree._linked_copies(repo.resolve())
    assert error is None and copies == [repo.resolve()]
    assert _seen(store, repo, "ls").error is None


def test_a_repository_without_linked_copies_is_not_an_error(repo: Path) -> None:
    assert worktree._linked_copies(repo.resolve()) == ([repo.resolve()], None)
