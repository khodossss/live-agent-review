"""Session state on disk: the event log and the findings queue.

Lives under `<worker repo>/.live-agent-review/`, one store per repo, keyed by the
worker's session id. Three processes share it: the hook (appends events, takes
findings to deliver), the reviewer run (reads events, adds findings) and the
CLI (reads everything). Writes must be safe under that concurrency.

Event log: `sessions/<session_id>/events.jsonl`, one event per line (compact
JSON, UTF-8, `\\n`). A line is appended with a single write system call and no
lock; on Windows that is `FILE_APPEND_DATA`-only access, because `open(..., "a")`
and `O_APPEND` lose and tear lines when several processes write.

Invariants:
- the session id is untrusted hook input: it is checked as a directory name
  (also against Windows trailing dots and device names) before any path is
  built, so nothing is written outside `sessions/`;
- event ids are unique but not comparable: order is the order of lines;
- readers skip a last line without `\\n` (a write in flight) and lines that do
  not parse into an `Event` (broken, or an event type this version does not
  know).

Findings: `findings.jsonl` of the same directory, one compact JSON line per
finding (`Finding.to_dict()`), appended with the same single write; read back in
line order with the same skipping rules. Line order is not the review order: a
review that lost its lock may append after a newer one. A finding names its
review by `review_id` (the `reviews.jsonl` row); lines written before that field
existed read with `review_id` and `ts` None.

Review state, all in the session directory and all appended or created
atomically (no function of this module writes in another way):
- `review.lock`: a JSON object created with `O_CREAT | O_EXCL`, so of two
  concurrent starters one gets `False`. It names the review that holds the
  window (review id, trigger event and rule, boundary, `upto`, time, source).
  Only its owner removes it. A starter writes it with a start `deadline`,
  `locked_ts + START_GRACE_SECONDS`; the review process replaces it with its
  own as soon as it has found the lock, and moves it again once it knows how
  many reviewer calls it will make (`extend_review_lock`: the lock is rewritten
  through a temporary file and `os.replace`, never created by it). So a process
  that dies before taking its lock over frees the window within
  `START_GRACE_SECONDS + STALE_GRACE_SECONDS`, not the whole review timeout.
  A process that dies earlier, or was never started, frees the window sooner: the
  lock names the `starter`, which leaves `review.start` (the review id and the
  pid of the started process, one file per session, overwritten) right after the
  start. So a slow start is told from one that failed (`_never_took_over`).
  With its deadline the process writes its `pid`. A lock is abandoned when that
  process is gone (`process_gone`; not asked for a `cli` lock, which may come
  from another machine or container), or when `now` is past its numeric
  `deadline` plus `STALE_GRACE_SECONDS`; without one, when its `locked_ts` (or,
  if unreadable, mtime) is older than the review timeout plus
  `STALE_GRACE_SECONDS`. One
  claimant wins the right to take it (an exclusive `review.lock.reclaim`: two
  `os.replace` of one path can both succeed on Windows), moves it to a unique
  name, deletes it and appends a `failed` row with reason `stale_lock` to
  `reviews.jsonl`;
- `reviews.jsonl`: one row per reviewer call (or one row for a review that made
  none), appended by the review process as each call ends (also when it was
  skipped or failed). The last whole row's `upto` is the
  boundary: events after it belong to the next review. The boundary moves on a
  failed review too, or an unavailable reviewer would be started on every step.

Turn ends: `turn_ends.jsonl`, one row per `Stop` of a session nobody attends;
the fields are named in `turn_end`.

Delivery outcomes: `deliveries/<finding id>.json` of the session directory, one
JSON object per finding that met a delivery boundary, created exclusively and
never rewritten (`claim_delivery`); the record's fields are named in
`delivery`. A finding without such a file has not been judged yet. Each
printing of a finding is an attempt: `attempts/<finding id>.<n>.json`, created
exclusively (`claim_attempt`), and `attempts/<finding id>.<n>.lost` when the
harness is found to have dropped that output (`mark_attempt_lost`).

Line hashes: `lines/<review_id>.json` of the session directory, one JSON
object per review, absolute path -> `models.line_hashes` of that file when the
request was built (files without a fingerprint left out), created once
exclusively (`save_line_hashes`); `lines/<finding id>.json` the same for a file
that was not in the review's window, taken when the finding was stored. No text
of the files, only hashes.

Debug mode: the `debug` file in the store root (`DEBUG_MARK`). Only the review
process reads it; then `requests/<review_id>.<reviewer>.txt` of the session
directory keeps the request sent to the reviewer (one file per reviewer call,
the built-in reviewer is `default`), redacted by the caller, created with one
exclusive write. Without the mark there is no `requests` directory.

No dataclass and no heavy import here: this module loads on every hook step.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from live_agent_review.models import Event, Finding

STORE_DIR = ".live-agent-review"
# Its presence in the store turns on debug mode: the review process then keeps
# the request it sends. `live-agent-review install --debug` creates it,
# `install` drops it.
DEBUG_MARK = "debug"
# A review that has not ended by then is cut off; the same number sets when an
# unreleased lock counts as abandoned (override: `LIVE_AGENT_REVIEW_REVIEW_TIMEOUT`).
REVIEW_TIMEOUT_SECONDS = 300.0
REVIEW_TIMEOUT_ENV = "LIVE_AGENT_REVIEW_REVIEW_TIMEOUT"
# Slack over the timeout for process start-up and for writing the outcome row.
STALE_GRACE_SECONDS = 60.0
# A starter's lock carries `deadline` = `locked_ts` + this until the review
# process takes it over with its own deadline; a process that dies before that
# leaves a lock abandoned after this plus `STALE_GRACE_SECONDS`.
START_GRACE_SECONDS = 60.0
# A starter killed right after the start leaves no `review.start`, though the process
# runs. This long after the lock was taken it may still write its `pid` there.
NO_NOTE_GRACE_SECONDS = 5.0
_SESSION_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}")
# Windows device names are not usable as directory names, with or without an
# extension; checked on every OS so ids mean the same everywhere.
_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{n}" for n in range(1, 10)}
    | {f"LPT{n}" for n in range(1, 10)}
)


class UnknownEventError(LookupError):
    """`events(after=...)` got an id that is not in the session's log."""


def process_gone(pid: object) -> bool:
    """Whether no process `pid` runs. Any doubt, a reused number too, is False:
    then the lock's deadline decides."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER: no such
        try:
            return bool(kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0)
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        # A child of this very process stays as a zombie until it is asked for.
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return True
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def review_timeout() -> float:
    """Seconds a reviewer may run: the env override if it is a positive number."""
    raw = os.environ.get(REVIEW_TIMEOUT_ENV)
    if raw:
        try:
            value = float(raw)
        except ValueError:
            return REVIEW_TIMEOUT_SECONDS
        if value > 0:
            return value
    return REVIEW_TIMEOUT_SECONDS


def _kernel32() -> Any:
    if sys.platform != "win32":
        raise OSError("windows only")
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CreateFileW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    kernel32.WriteFile.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_void_p,
    ]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    return kernel32


_KERNEL32: Any = None


def append_bytes(path: Path, data: bytes) -> None:
    """Append `data` to `path` with one write call, creating the file."""
    if sys.platform == "win32":
        import ctypes

        global _KERNEL32
        if _KERNEL32 is None:
            _KERNEL32 = _kernel32()
        kernel32 = _KERNEL32
        file_append_data = 0x0004  # the only access: no seek, so appends are atomic
        share_all = 0x1 | 0x2 | 0x4
        open_always = 4
        file_attribute_normal = 0x80
        handle = kernel32.CreateFileW(
            str(path),
            file_append_data,
            share_all,
            None,
            open_always,
            file_attribute_normal,
            None,
        )
        if handle is None or handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            written = ctypes.c_uint32(0)
            if not kernel32.WriteFile(
                handle, data, len(data), ctypes.byref(written), None
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            if written.value != len(data):
                raise OSError(f"short write {written.value}/{len(data)}")
        finally:
            kernel32.CloseHandle(handle)
    else:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            written_bytes = os.write(fd, data)
        finally:
            os.close(fd)
        if written_bytes != len(data):
            raise OSError(f"short write {written_bytes}/{len(data)}")


def _check_session_id(session_id: str) -> str:
    # Windows drops a trailing dot, so `a.` and `a` would share a directory.
    if (
        not _SESSION_ID.fullmatch(session_id)
        or session_id.endswith(".")
        or session_id.split(".")[0].upper() in _RESERVED
    ):
        raise ValueError(f"invalid session id: {session_id[:40]!r}")
    return session_id


def _parse_events(lines: list[bytes]) -> list[Event]:
    found: list[Event] = []
    for line in lines:
        try:
            found.append(Event.from_dict(json.loads(line.decode("utf-8"))))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return found


_TAIL_BLOCK = 65536


def _read_range(handle: Any, start: int, length: int) -> bytes:
    handle.seek(start)
    data: bytes = handle.read(length)
    return data


def _boundary_line_end(buf: bytes, after: str | None, whole: bool) -> int | None:
    """Index of the `\\n` that ends the line of the event `after` in `buf`, the
    last such line; None if `buf` has none. `whole`: `buf` starts at a line
    start (the first line is not cut)."""
    if after is None:
        return None
    needle = b'{"id":"' + after.encode("utf-8") + b'"'
    end = len(buf)
    while True:
        start = buf.rfind(needle, 0, end)
        if start < 0:
            return None
        end = start + len(needle) - 1  # next search ends before this hit
        if start == 0:
            if not whole:
                continue
        elif buf[start - 1 : start] != b"\n":
            continue
        stop = buf.find(b"\n", start)
        if stop < 0:
            return None
        hit = _parse_events([buf[start:stop]])
        if hit and hit[0].id == after:
            return stop


def _create_exclusive(path: Path, data: bytes) -> bool:
    """Create `path` holding `data`; False if it already exists. The file
    appears at once, so a reader sees it empty at worst; a failed write removes
    it, so no partial file is left to block the next attempt."""
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        return False
    try:
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
        finally:
            os.close(fd)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return True


def boundary_of(rows: Sequence[dict[str, Any]]) -> str | None:
    """The review boundary: `upto` of the last row whose review still held its
    lock (`lock_lost` rows are late rows of reviews taken for abandoned; their
    `upto` may be older than the boundary already set). A review that no
    reviewer took (`no_reviewer`) or that could not read the changes (`no_diff`)
    saw nothing: what it covered still waits."""
    waiting = ("no_reviewer", "no_diff")
    return judged_to([r for r in rows if r.get("reason") not in waiting])


def put_off(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The changed files no review has seen because they could not be read, newest
    first (`unread` of the rows, one element per file). They lie before the boundary,
    so nothing else brings them back. A review that came about read them or names
    them again; one that failed or was skipped before its model settles nothing."""
    found: dict[str, dict[str, Any]] = {}
    came_about: set[object] = {
        r.get("review_id")
        for r in rows
        if r.get("outcome") == "ok" or r.get("reason") in ("empty", "no_repo")
    }
    for row in reversed(rows):
        for item in row.get("unread") or []:
            found.setdefault(item["file"], item)
        if row.get("review_id") in came_about:
            break
    return list(found.values())


def judged_to(rows: Sequence[dict[str, Any]]) -> str | None:
    """The last event the trigger rules have already acted on: `boundary_of`
    with the `no_reviewer` and `no_diff` rows counted."""
    for row in reversed(rows):
        if row.get("lock_lost") is not True:
            upto = row.get("upto")
            return upto if isinstance(upto, str) else None
    return None


def _read_rows(path: Path) -> list[dict[str, Any]]:
    """JSON objects of a JSONL file; a last line without `\\n` and bad lines skipped."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    rows: list[dict[str, Any]] = []
    for line in raw.split(b"\n")[:-1]:
        try:
            row = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _replace(temp: Path, path: Path) -> None:
    """`os.replace`. On Windows a reader can hold the file: up to three tries,
    0.05 s apart."""
    for attempt in range(3):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if attempt == 2:
                raise
            time.sleep(0.05)


class Store:
    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        self.root = repo_root / STORE_DIR

    def _events_path(self, session_id: str) -> Path:
        return self.root / "sessions" / _check_session_id(session_id) / "events.jsonl"

    def append_event(self, event: Event) -> None:
        path = self._events_path(event.session_id)
        line = json.dumps(event.to_dict(), ensure_ascii=False, separators=(",", ":"))
        path.parent.mkdir(parents=True, exist_ok=True)
        append_bytes(path, line.encode("utf-8") + b"\n")

    def events(self, session_id: str, after: str | None = None) -> list[Event]:
        """Events of the session in line order, optionally only those after an id.

        `after=None` gives all events; a session without a log gives `[]`.
        With `after` the result is the events strictly after the line holding
        that id; an id that is not in the session's log (also when there is no
        log) raises `UnknownEventError`, never an empty list or the whole log.
        A last line without `\\n` and lines that do not parse are skipped.
        """
        path = self._events_path(session_id)
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raw = b""
        found = _parse_events(raw.split(b"\n")[:-1])
        if after is None:
            return found
        for index, event in enumerate(found):
            if event.id == after:
                return found[index + 1 :]
        raise UnknownEventError(after)

    def _session_dir(self, session_id: str) -> Path:
        return self.root / "sessions" / _check_session_id(session_id)

    def session_dir(self, session_id: str) -> Path:
        """The session's directory (the id is checked; nothing is created)."""
        return self._session_dir(session_id)

    def events_tail(
        self, session_id: str, after: str | None, max_lines: int
    ) -> list[Event]:
        """The newest events after the boundary `after`, at most `max_lines`.

        The log is read from its end in blocks until the boundary's line or
        `max_lines` complete lines are in hand; the whole file is never read, so
        the cost is bounded by `max_lines`, not by the log. A hit on the boundary
        is checked by parsing its line (an id quoted inside a prompt must not
        pass). `after=None` gives the last `max_lines` events.

        This is an approximation by design: when the boundary lies farther back
        than `max_lines` lines, the answer is the last `max_lines` events (which
        are all after the boundary), not everything after it. Rules that judge
        the newest events are not affected; a count over the window undercounts
        (see `triggers`). The same reading makes an id that is not in the log
        indistinguishable from a far boundary unless the log is shorter than
        `max_lines`: only then does it raise `UnknownEventError`. Anyone who
        needs the exact window uses `events(after=...)`.
        """
        path = self._events_path(session_id)
        try:
            handle = path.open("rb")
        except FileNotFoundError:
            if after is None:
                return []
            raise UnknownEventError(after) from None
        with handle:
            size = handle.seek(0, os.SEEK_END)
            pos = size
            buf = b""
            while pos > 0:
                step = min(_TAIL_BLOCK, pos)
                pos -= step
                buf = _read_range(handle, pos, step) + buf
                if _boundary_line_end(buf, after, pos == 0) is not None:
                    break
                if buf.count(b"\n") > max_lines:
                    break
        lines = buf.split(b"\n")[:-1]
        if after is None:
            if pos > 0:
                lines = lines[1:]  # the first line is cut at the block edge
            return _parse_events(lines[-max_lines:])
        stop = _boundary_line_end(buf, after, pos == 0)
        if stop is not None:
            return _parse_events(buf[stop + 1 :].split(b"\n")[:-1][-max_lines:])
        if pos == 0:
            raise UnknownEventError(after)
        return _parse_events(lines[1:][-max_lines:])

    @property
    def debug_mark(self) -> Path:
        return self.root / DEBUG_MARK

    def debug_enabled(self) -> bool:
        """Whether this store keeps what the reviewer sees (`install --debug`)."""
        return self.debug_mark.is_file()

    def save_request(
        self, session_id: str, review_id: str, reviewer: str, text: str
    ) -> None:
        """Write the (already redacted) request of one reviewer call, debug mode
        only: one create-and-write of `requests/<review_id>.<reviewer>.txt`
        (one file per reviewer call; the built-in reviewer is `default`).
        Raises `OSError` on failure (also if the file exists) or `ValueError` on
        a bad id; the caller decides what that means."""
        name = f"{_check_session_id(review_id)}.{_check_session_id(reviewer)}.txt"
        path = self._session_dir(session_id) / "requests" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not _create_exclusive(path, text.encode("utf-8")):
            raise FileExistsError(str(path))

    def save_line_hashes(
        self, session_id: str, review_id: str, hashes: dict[str, list[str]]
    ) -> None:
        """Create `lines/<review_id>.json` holding `hashes`. Raises `OSError`
        (also if it exists) or `ValueError` on a bad id; the caller decides."""
        path = (
            self._session_dir(session_id)
            / "lines"
            / f"{_check_session_id(review_id)}.json"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(hashes, separators=(",", ":"))
        if not _create_exclusive(path, data.encode("utf-8")):
            raise FileExistsError(str(path))

    def line_hashes(self, session_id: str, review_id: str) -> dict[str, list[str]]:
        """The line hashes a review kept; empty when there are none or the file
        does not parse."""
        try:
            path = (
                self._session_dir(session_id)
                / "lines"
                / f"{_check_session_id(review_id)}.json"
            )
            raw = json.loads(path.read_bytes())
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {
            str(k): [str(h) for h in v] for k, v in raw.items() if isinstance(v, list)
        }

    def add_findings(self, findings: Sequence[Finding]) -> None:
        """Append one line per finding to the findings of its session."""
        for finding in findings:
            text = json.dumps(
                finding.to_dict(), ensure_ascii=False, separators=(",", ":")
            )
            path = self._session_dir(finding.session_id) / "findings.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            append_bytes(path, text.encode("utf-8") + b"\n")

    def findings(self, session_id: str) -> list[Finding]:
        """All findings of the session in line order (broken lines skipped)."""
        found: list[Finding] = []
        for row in _read_rows(self._session_dir(session_id) / "findings.jsonl"):
            try:
                found.append(Finding.from_dict(row))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        return found

    # -- review state -------------------------------------------------------

    def _lock_path(self, session_id: str) -> Path:
        return self._session_dir(session_id) / "review.lock"

    def acquire_review_lock(self, session_id: str, lock: dict[str, Any]) -> bool:
        """Create `review.lock` holding `lock`; False if one already exists."""
        path = self._lock_path(session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(lock, ensure_ascii=False, separators=(",", ":"))
        return _create_exclusive(path, data.encode("utf-8"))

    def read_review_lock(self, session_id: str) -> dict[str, Any] | None:
        """The lock's content; None if there is no lock, `{}` if it is unreadable
        (or still being written)."""
        try:
            raw = self._lock_path(session_id).read_bytes()
        except FileNotFoundError:
            return None
        except PermissionError:  # Windows: being renamed or deleted right now
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def extend_review_lock(
        self, session_id: str, review_id: str, deadline: float
    ) -> bool:
        """Write `deadline` and the `pid` of this process, which is the review's,
        into the lock if it is `review_id`'s own; False if it is not, if there
        is no lock (one is never created here) or if the replace did not go
        through (on Windows a reader can hold the file: up to three tries,
        0.05 s apart)."""
        return self._rewrite_lock(
            session_id, review_id, deadline=deadline, pid=os.getpid()
        )

    def note_start(self, session_id: str, review_id: str, pid: int) -> None:
        """Leave `review.start`: the starter did start the review process. Not in
        the lock, which that process may be rewriting at this moment."""
        path = self._session_dir(session_id) / "review.start"
        temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            temp.write_bytes(json.dumps({"review_id": review_id, "pid": pid}).encode())
            _replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    def _never_took_over(self, session_id: str, lock: dict[str, Any]) -> bool:
        """Whether no process will ever take this lock over from its starter: what
        it started is gone, or it is gone itself and has started nothing.
        The starter is asked before its note is read: a note of a starter that
        was gone by then cannot come any more."""
        if "pid" in lock:
            return False
        starter_gone = process_gone(lock.get("starter"))
        try:
            note = json.loads(
                (self._session_dir(session_id) / "review.start").read_bytes()
            )
        except FileNotFoundError:
            note = None
        except (OSError, ValueError):  # unreadable: the deadline decides
            return False
        if isinstance(note, dict) and note.get("review_id") == lock.get("review_id"):
            return process_gone(note.get("pid"))
        taken = lock.get("locked_ts")
        return (
            starter_gone
            and isinstance(taken, int | float)
            and time.time() - taken > NO_NOTE_GRACE_SECONDS
        )

    def mark_call(self, session_id: str, review_id: str, reviewer: str | None) -> bool:
        """Note in the review's own lock that a call of `reviewer` is under way
        (None: it is over, its row is written). If the process dies in between,
        the row of the abandoned lock counts that call. False as above."""
        return self._rewrite_lock(session_id, review_id, calling=reviewer)

    def _rewrite_lock(self, session_id: str, review_id: str, **fields: Any) -> bool:
        lock = self.read_review_lock(session_id)
        if lock is None or lock.get("review_id") != review_id:
            return False
        path = self._lock_path(session_id)
        temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        data = json.dumps({**lock, **fields}, ensure_ascii=False, separators=(",", ":"))
        try:
            temp.write_bytes(data.encode("utf-8"))
            _replace(temp, path)
            return True
        except OSError:
            return False
        finally:
            temp.unlink(missing_ok=True)

    def release_review_lock(self, session_id: str, review_id: str) -> bool:
        """Remove the lock only if it is `review_id`'s own."""
        lock = self.read_review_lock(session_id)
        if lock is None or lock.get("review_id") != review_id:
            return False
        try:
            self._lock_path(session_id).unlink()
        except (FileNotFoundError, PermissionError):
            return False
        return True

    def lock_is_stale(
        self, session_id: str, lock: dict[str, Any], now: float | None = None
    ) -> bool:
        if lock.get("source") != "cli" and (
            process_gone(lock.get("pid")) or self._never_took_over(session_id, lock)
        ):
            return True
        now = time.time() if now is None else now
        deadline = lock.get("deadline")
        if isinstance(deadline, int | float) and not isinstance(deadline, bool):
            return now > deadline + STALE_GRACE_SECONDS
        limit = review_timeout() + STALE_GRACE_SECONDS
        locked_ts = lock.get("locked_ts")
        if isinstance(locked_ts, int | float) and not isinstance(locked_ts, bool):
            return now - locked_ts > limit
        try:
            mtime = self._lock_path(session_id).stat().st_mtime
        except FileNotFoundError:
            return False
        return now - mtime > limit

    def reclaim_stale_lock(self, session_id: str) -> bool:
        """Take an abandoned lock away and record its review as failed.

        True for the one caller that won; the others (and a lock that is not
        abandoned) get False and do nothing.
        """
        lock = self.read_review_lock(session_id)
        if lock is None or not self.lock_is_stale(session_id, lock):
            return False
        path = self._lock_path(session_id)
        claim = path.with_name(path.name + ".reclaim")
        if not _create_exclusive(claim, b"1"):
            # Another claimant is at work, unless it died: its claim is old.
            try:
                abandoned = time.time() - claim.stat().st_mtime > STALE_GRACE_SECONDS
                if abandoned:
                    claim.unlink()
            except OSError:
                return False
            if not abandoned or not _create_exclusive(claim, b"1"):
                return False
        try:
            # Two claimants cannot both rename the lock away: on Windows a
            # rename of one path by two processes can succeed twice. So the
            # claim file (exclusive create) names the single winner, who then
            # checks that the lock it found is still the stale one.
            again = self.read_review_lock(session_id)
            if (
                again is None
                or again.get("review_id") != lock.get("review_id")
                or not self.lock_is_stale(session_id, again)
            ):
                return False
            taken = path.with_name(f"{path.name}.stale-{uuid.uuid4().hex}")
            # On Windows the rename fails while another claimant still reads
            # the lock: up to three tries, 0.05 s apart, as in
            # `extend_review_lock`.
            for attempt in range(3):
                try:
                    os.replace(path, taken)
                    break
                except FileNotFoundError:
                    return False
                except PermissionError:
                    if attempt == 2:
                        return False
                    time.sleep(0.05)
            try:
                taken.unlink()
            except OSError:
                pass
            self._record_stale(session_id, lock)
            return True
        finally:
            try:
                claim.unlink()
            except OSError:
                pass

    def _record_stale(self, session_id: str, lock: dict[str, Any]) -> None:
        previous = boundary_of(self.reviews(session_id))
        upto = lock.get("upto")
        if upto is None:
            upto = previous
        self.append_review(
            session_id,
            {
                "review_id": lock.get("review_id"),
                "source": lock.get("source"),
                "trigger_event_id": lock.get("trigger_event_id"),
                "trigger_ts": lock.get("trigger_ts"),
                "trigger_rule": lock.get("trigger_rule"),
                "boundary": lock.get("boundary", previous),
                "upto": upto,
                "locked_ts": lock.get("locked_ts"),
                **({"turn": lock["turn"]} if "turn" in lock else {}),
                # The request may have been sent: the call counts.
                **(
                    {"reviewer": lock["calling"], "model_called": True}
                    if lock.get("calling")
                    else {}
                ),
                "finished": time.time(),
                "outcome": "failed",
                "reason": "stale_lock",
            },
        )

    def append_review(self, session_id: str, row: dict[str, Any]) -> None:
        path = self._session_dir(session_id) / "reviews.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        append_bytes(path, line.encode("utf-8") + b"\n")

    def reviews(self, session_id: str) -> list[dict[str, Any]]:
        """Outcome rows of the session in line order (broken lines skipped)."""
        return _read_rows(self._session_dir(session_id) / "reviews.jsonl")

    def last_review(self, session_id: str) -> dict[str, Any] | None:
        rows = self.reviews(session_id)
        return rows[-1] if rows else None

    def append_turn_end(self, session_id: str, row: dict[str, Any]) -> None:
        path = self._session_dir(session_id) / "turn_ends.jsonl"
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        append_bytes(path, line.encode("utf-8") + b"\n")

    def turn_ends(self, session_id: str) -> list[dict[str, Any]]:
        """What `turn_end` recorded at each `Stop`, in line order."""
        return _read_rows(self._session_dir(session_id) / "turn_ends.jsonl")

    # -- delivery outcomes ----------------------------------------------------

    def _deliveries_dir(self, session_id: str) -> Path:
        return self._session_dir(session_id) / "deliveries"

    def claim_delivery(
        self, session_id: str, finding_id: str, record: dict[str, Any]
    ) -> bool:
        """Create `deliveries/<finding_id>.json` holding `record`; False if the
        finding already has an outcome (another hook claimed it). The file is
        created exclusively and never rewritten (see `delivery`)."""
        path = (
            self._deliveries_dir(session_id) / f"{_check_session_id(finding_id)}.json"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        return _create_exclusive(path, data.encode("utf-8"))

    def delivery_ids(self, session_id: str) -> set[str]:
        """Ids of the findings that have an outcome record; names only, no file
        is opened (this runs on every hook step once there are findings)."""
        try:
            with os.scandir(self._deliveries_dir(session_id)) as entries:
                return {
                    entry.name[: -len(".json")]
                    for entry in entries
                    if entry.name.endswith(".json")
                }
        except OSError:
            return set()

    def deliveries(self, session_id: str) -> dict[str, dict[str, Any]]:
        """Outcome records of the session by finding id. A record still being
        written (empty) or unreadable reads as `{}`: the finding is claimed all
        the same."""
        found: dict[str, dict[str, Any]] = {}
        try:
            paths = list(self._deliveries_dir(session_id).glob("*.json"))
        except OSError:
            return found
        for path in paths:
            try:
                row = json.loads(path.read_bytes().decode("utf-8"))
            except (OSError, ValueError):
                row = {}
            found[path.stem] = row if isinstance(row, dict) else {}
        return found

    # -- delivery attempts ------------------------------------------------------

    def _attempts_dir(self, session_id: str) -> Path:
        return self._session_dir(session_id) / "attempts"

    def claim_attempt(
        self, session_id: str, finding_id: str, attempt: int, record: dict[str, Any]
    ) -> bool:
        """Create `attempts/<finding_id>.<attempt>.json` holding `record`; False
        if that attempt is already claimed (another hook printed it). Created
        exclusively, never rewritten (see `delivery`)."""
        name = f"{_check_session_id(finding_id)}.{int(attempt)}.json"
        path = self._attempts_dir(session_id) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        return _create_exclusive(path, data.encode("utf-8"))

    def mark_attempt_lost(
        self, session_id: str, finding_id: str, attempt: int, record: dict[str, Any]
    ) -> bool:
        """Create `attempts/<finding_id>.<attempt>.lost`: the harness dropped
        that attempt's output. Exclusive, like the attempt itself."""
        name = f"{_check_session_id(finding_id)}.{int(attempt)}.lost"
        path = self._attempts_dir(session_id) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        return _create_exclusive(path, data.encode("utf-8"))

    def attempt_states(self, session_id: str) -> dict[str, dict[int, bool]]:
        """Per finding id, its attempts and whether each was found lost; names
        only, no file is opened (this runs on every hook step)."""
        found: dict[str, dict[int, bool]] = {}
        try:
            with os.scandir(self._attempts_dir(session_id)) as entries:
                names = [entry.name for entry in entries]
        except OSError:
            return found
        for name in names:
            parts = name.rsplit(".", 2)
            if len(parts) != 3 or parts[2] not in ("json", "lost"):
                continue
            try:
                number = int(parts[1])
            except ValueError:
                continue
            states = found.setdefault(parts[0], {})
            states[number] = states.get(number, False) or parts[2] == "lost"
        return found

    def attempt(self, session_id: str, finding_id: str, attempt: int) -> dict[str, Any]:
        """The attempt record; `{}` while it is still being written or when it
        cannot be read."""
        name = f"{_check_session_id(finding_id)}.{int(attempt)}.json"
        try:
            row = json.loads(
                (self._attempts_dir(session_id) / name).read_bytes().decode("utf-8")
            )
        except (OSError, ValueError):
            return {}
        return row if isinstance(row, dict) else {}

    def attempt_age(
        self, session_id: str, finding_id: str, attempt: int
    ) -> float | None:
        """Seconds since the attempt file was last written; None if it is
        missing or cannot be read."""
        name = f"{_check_session_id(finding_id)}.{int(attempt)}.json"
        try:
            written = (self._attempts_dir(session_id) / name).stat().st_mtime
        except OSError:
            return None
        return max(0.0, time.time() - written)
