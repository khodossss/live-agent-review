"""Snapshot of the working copies a shell call touched. Plain code, no LLM.

An edit made through a shell (a heredoc, `node -e`, `npm i`, `sed -i`) leaves
no trace in the tool call itself. The hook asks git instead: after a shell call
(`observe`) and at a user request (`baseline`) it takes the dirty files of a
working copy with their `(mtime_ns, size)` and compares with the previous
snapshot of the same copy; the difference is the files that call changed. A
file that left the dirty list, or that the moved HEAD names, is a change only
when its stat on disk differs from the previous record (absent from it counts
as different): a commit of what was already seen is not a change, a write
committed within the call or a revert to HEAD (`git checkout -- f`) is.

Which copies a shell call snapshots, in this order, without repeats:
1. the copy of the session's `cwd` (the harness returns the shell there after
   every call, so a `cd` into another copy does not move it);
2. the linked working copies of the same repository that the text of this
   command names by a path (`git worktree add ../task`, then `cd ../task && ...`);
3. the linked copies earlier commands of the session named, "sticky": the last
   `MAX_NAMED_COPIES` of them, the latest first. The state keeps them as
   `named`; a copy named again moves to the end; a copy whose directory is gone
   is skipped and forgotten. A copy that leaves `named` loses its record in
   `copies`, and so does one named when it was not in `named`: its first look
   is a first observation (a commit made elsewhere, or a copy made again at
   the same path, is not put on the call).
A sticky copy this command did not name is looked at through the call window:
only a file that is on the disk now with an mtime not older than the call's
start minus one second (the floor of a first look without `since`) is put on
the call, whatever the record says, a file from a moved HEAD included (another
session's commit leaves old mtimes), and `cut` does not grow (what lies past
the limit cannot be dated). A deleted file is not put on it: another session's
deletion put on this call is worse than a lost one of this session's own, and
that one comes through the command that names the copy. The record of the copy
is still renewed whole, so what the window left out does not come back when a
later command names the copy. The copy of `cwd` and the copies the command
names have no window.
A copy the session never named is not snapshotted: another session may be
working in it, and its edits would be put on this one. The main copy (its
`.git` is a directory) is never named by a command: it is snapshotted when it
is the copy of `cwd`, else not (a read of `../../AGENTS.md` from a linked copy
must not make the main copy, where another session may work, a copy of this
one). The copies of a repository are listed from the disk without git
(`_linked_copies`: the common git directory of the copy, its `worktrees/*/gitdir`
files, a relative path from the entry's directory); a failure to read the common
directory gives an empty list, and then only the copy of `cwd` is snapshotted;
an entry that cannot be read, is not UTF-8 or does not end in `.git` is skipped
and is the `error` of the call (`bad_worktree_entry:<name>`, no content of the
file), the other copies are taken; a missing `worktrees/` or an entry whose copy
directory is gone is not a failure. Naming is by words
(`_named`): a quoted string is one word, a part after the last `=` of a word is
a word too, the separators are white space (`\\r` included) and `;&|()<>` and
the backquote. A word is a path (`\\` is `/`, Git Bash `/c/a` is `c:/a`, on
Windows `/tmp/x` is `%TEMP%/x`, `~` or `~/x` is the home directory (`~user`
is not), relative from `cwd`), folded with `normpath` (`..` resolved; the
case ignored on Windows), and names the deepest copy that holds it, itself or
a file inside (`../wt` is not `../wt12`). The command is the whole
`tool_input.command`. A copy is keyed by `str(path.resolve())`, in `copies`
and in `named`, however the harness spells the path.

State: `<store>/sessions/<session_id>/worktree.json`,
`{"since": float|null, "named": ["<top>", ...], "copies": {"<top>": {"head":
str|null, "entries": {"<rel>": [mtime_ns, size] | null}, "truncated": int}}}`;
`since` is the time of the last `baseline`. Read whole, written through a
temporary file and `os.replace`; an unreadable file counts as empty, a failed
write is swallowed (the next call recomputes from the older state: more files
than needed, none lost). No locks.

Invariants:
- one `git status --porcelain=v2` per snapshotted copy, `GIT_OPTIONAL_LOCKS=0`:
  the index of no repo of the worker is ever changed. A second git call (`git
  diff --name-only OLD NEW`) only when HEAD of that copy moved, so a commit
  inside the call does not hide its files. All git calls of all copies of one
  snapshot share one budget, `SNAPSHOT_BUDGET_SECONDS` (a later call gets what
  is left; none left is a `timeout`). A copy whose `status` failed
  (`timeout` | `git_failed`) keeps its state and gives no files, the other
  copies are still taken while there is time, and the result's `error` is the
  first failure; a failed `diff` still saves the copy's new state and returns
  the changes found by the entries, with the error;
- secret files (`capture.is_secret_file`) are in neither the answer nor the
  state; so are the store directory and run artifacts git does not ignore when
  there is no `.gitignore` for them: a path with a `__pycache__`,
  `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `node_modules`, `.tox`, `.nox`
  or `.venv` component, a file `.coverage`, a `.pyc` or `.pyo`. Other artifacts
  outside `.gitignore` are changes. Directories (an untracked nested repo is
  listed by git as `dir/`) are not files and are skipped. Files git ignores are
  not listed by git. The cheap filters run first, then the sort and the cut to
  `MAX_ENTRIES`, and the secret check only on the cut;
- `note_edit` records a file an Edit/Write/NotebookEdit has just written (no
  git), so that the next shell call does not report it again; it finds the
  copy of the file itself, linked ones included;
- no snapshot of a copy yet (its first observation): the dirty files whose
  mtime is not older than `since`, or, without one, than the call's start minus
  one second. A copy fresh from `git worktree add` is clean and attributes
  nothing;
- `baseline` takes the copy of `cwd` and the sticky copies, and sets `since`;
  a command names nothing there;
- at most `MAX_ENTRIES` paths are stat-ed per copy, the rest are counted as
  `cut`; the files of all copies together are sorted and at most
  `MAX_CHANGED_FILES` paths are returned, the rest counted;
- the hook is on the time budget: `subprocess` is imported inside the function,
  and so is nothing heavy at start-up.

Not seen: in a sticky copy this command did not name, a deleted file and a file
written with an mtime in the past (`touch -d`, an archive unpacked with its
times); a separate clone and a copy of another repository; a linked copy the
session did not name by a path (only through a variable, a template, a script
or an alias, or by a path with a backslash-escaped space `My\\ Repo`); the main
copy when the session stands in a linked one; an absolute path written
through a symbolic link (a copy is known by its resolved path); a file outside
every working copy; a change that gave the file back its previous state within one call.

Seen too broadly: a HEAD moved by `checkout`, `switch`, `pull`, `merge` or
`reset` puts on the call every file between the two commits that was clean
before it (or dirty with another stat), files the worker did not write
included. Any path names a copy, a read too (`cat ../other/f`, `ls ../other`):
the copy is then sticky, and what another session writes in it exactly during
a later shell call of this session (its mtime in that call's window) is put on
that call, reviewed against this session's goal and its findings delivered to
this worker.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import stat
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from live_agent_review.capture import is_secret_file
from live_agent_review.store import STORE_DIR, Store

SNAPSHOT_BUDGET_SECONDS = 1.0
MAX_NAMED_COPIES = 5
MAX_ENTRIES = 5000
MAX_CHANGED_FILES = 200
STATE_FILE = "worktree.json"

_STATUS = [
    "git",
    "--literal-pathspecs",
    "-c",
    "core.quotepath=off",
    "status",
    "--porcelain=v2",
    "--branch",
    "-z",
    "--untracked-files=all",
    "--no-renames",
]
# Fields before the path in a porcelain v2 record, by its first letter.
_PATH_AFTER = {"1": 8, "2": 9, "u": 10}


@dataclass(frozen=True)
class Observed:
    """`changed`: absolute paths, sorted, at most `MAX_CHANGED_FILES`; `cut`: how
    many more there were; `error`: the first failure (`timeout`, `git_failed`,
    `git_dir_unreadable`, `bad_worktree_entry:<name>`), else None."""

    changed: list[Path]
    cut: int
    error: str | None


class _GitError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _real(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _find_top(cwd: Path) -> Path | None:
    """The working copy holding `cwd`, resolved: the one spelling of a copy, so
    that `str(top)` is its key in the state and in `named`."""
    for candidate in (cwd, *cwd.parents):
        if (candidate / ".git").exists():
            return _real(candidate)
    return None


def _run_git(argv: list[str], top: Path, deadline: float) -> bytes:
    import subprocess

    left = deadline - time.monotonic()
    if left <= 0:
        raise _GitError("timeout")
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    try:
        done = subprocess.run(
            argv,
            cwd=top,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=min(left, SNAPSHOT_BUDGET_SECONDS),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise _GitError("timeout") from None
    except (OSError, subprocess.SubprocessError):
        raise _GitError("git_failed") from None
    if done.returncode != 0:
        raise _GitError("git_failed")
    return done.stdout


def _parse_status(raw: bytes) -> tuple[str | None, list[str]]:
    """(HEAD commit or None, dirty paths relative to the root of the copy)."""
    head: str | None = None
    paths: list[str] = []
    records = raw.decode("utf-8", errors="replace").split("\0")
    skip = False
    for record in records:
        if skip:  # the original path of a rename (not produced with --no-renames)
            skip = False
            continue
        if not record:
            continue
        if record.startswith("# "):
            parts = record.split(" ", 2)
            if len(parts) == 3 and parts[1] == "branch.oid" and parts[2] != "(initial)":
                head = parts[2]
            continue
        kind = record[0]
        if kind in _PATH_AFTER:
            fields = record.split(" ", _PATH_AFTER[kind])
            if len(fields) > _PATH_AFTER[kind]:
                paths.append(fields[_PATH_AFTER[kind]])
            skip = kind == "2"
        elif kind == "?" and record.startswith("? "):
            paths.append(record[2:])
    return head, paths


_NOISE_DIRS = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        ".tox",
        ".nox",
        ".venv",
    }
)


def _cheap_keep(rel: str) -> bool:
    """Not the store, not a run artifact, not a directory (no secret check)."""
    if not rel or rel.endswith("/"):
        return False
    parts = rel.split("/")
    if parts[0] == STORE_DIR or not _NOISE_DIRS.isdisjoint(parts):
        return False
    name = parts[-1]
    return name != ".coverage" and not name.endswith((".pyc", ".pyo"))


def _keep(rel: str) -> bool:
    return _cheap_keep(rel) and not is_secret_file(rel.rsplit("/", 1)[-1])


def is_work_file(rel: str) -> bool:
    """A path (relative to its working copy, `/`-separated) a snapshot may
    report: not the store, not a run artifact, not a directory, not a secret
    file. Public for measurement, which takes files from git history."""
    return _keep(rel)


def _stat(top: Path, rel: str) -> list[int] | None:
    try:
        st = os.stat(top / rel)
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_size]


def _state_path(store: Store, session_id: str) -> Path:
    return store.session_dir(session_id) / STATE_FILE


def _read_state(path: Path) -> dict[str, Any]:
    try:
        parsed = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        return {"since": None, "named": [], "copies": {}}
    if not isinstance(parsed, dict) or not isinstance(parsed.get("copies"), dict):
        return {"since": None, "named": [], "copies": {}}
    since = parsed.get("since")
    if isinstance(since, bool) or not isinstance(since, int | float):
        since = None
    named = parsed.get("named")
    if not isinstance(named, list) or not all(isinstance(n, str) for n in named):
        named = []
    return {
        "since": since,
        "named": named[-MAX_NAMED_COPIES:],
        "copies": parsed["copies"],
    }


def _write_state(path: Path, state: dict[str, Any]) -> None:
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_bytes(json.dumps(state, separators=(",", ":")).encode("utf-8"))
        os.replace(temp, path)
    except OSError:
        pass
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _snapshot(
    top: Path, deadline: float
) -> tuple[str | None, dict[str, list[int] | None], int]:
    """(HEAD, entries, number of paths past `MAX_ENTRIES`)."""
    head, paths = _parse_status(_run_git([*_STATUS], top, deadline))
    wanted = sorted({p for p in paths if _cheap_keep(p)})
    entries: dict[str, list[int] | None] = {}
    prefix = os.path.join(top, "")
    for rel in wanted[:MAX_ENTRIES]:
        if is_secret_file(rel.rsplit("/", 1)[-1]):
            continue
        try:
            st = os.stat(prefix + rel)
        except OSError:
            entries[rel] = None
            continue
        if not stat.S_ISDIR(st.st_mode):
            entries[rel] = [st.st_mtime_ns, st.st_size]
    return head, entries, max(0, len(wanted) - MAX_ENTRIES)


def _git_common_dir(top: Path) -> Path:
    """The common git directory of the copy at `top`, from files only."""
    dotgit = top / ".git"
    if dotgit.is_dir():
        return dotgit
    first = dotgit.read_text(encoding="utf-8").splitlines()[0]
    if not first.startswith("gitdir:"):
        raise ValueError("not a gitdir file")
    gitdir = top / first[len("gitdir:") :].strip()  # absolute stays itself
    try:
        common = gitdir.joinpath(
            gitdir.joinpath("commondir").read_text(encoding="utf-8").strip()
        )
    except FileNotFoundError:
        return gitdir
    return common


def _linked_copies(top: Path) -> tuple[list[Path], str | None]:
    """The main copy and the linked copies of the repository of the copy at
    `top`, existing directories, resolved; read from the disk, no git; and the
    first failure, else None. A failure is: the common git directory or
    `worktrees/` cannot be read (`git_dir_unreadable`, the list is then empty),
    or an entry `worktrees/<name>/gitdir` cannot be read, is not UTF-8 or does
    not end in `.git` (`bad_worktree_entry:<name>`; the entry is skipped, the
    other copies are listed). Not a failure: no `worktrees/` directory, and an
    entry whose copy directory is gone (what `git worktree prune` removes)."""
    try:
        common = _git_common_dir(top).resolve()
        found: list[Path] = []
        if common.name == ".git":
            found.append(common.parent)
        entries = common / "worktrees"
        names = sorted(e.name for e in entries.iterdir()) if entries.is_dir() else []
    except (OSError, ValueError, IndexError):
        return [], "git_dir_unreadable"
    error: str | None = None
    for name in names:
        try:
            raw = (entries / name / "gitdir").read_text(encoding="utf-8").strip()
            where = entries / name / raw  # a relative path is from the entry
            if where.name != ".git":
                raise ValueError("not a .git path")
            if where.parent.is_dir():
                found.append(where.parent.resolve())
        except (OSError, ValueError):
            error = error or f"bad_worktree_entry:{name}"
    result: list[Path] = []
    for copy in found:
        if copy not in result and copy.is_dir():
            result.append(copy)
    return result, error


_WORD = re.compile(r"""(?:"[^"]*"?|'[^']*'?|[^\s;&|()<>`"'])+""")
_MAX_WORD = 1000


def _fold(text: str) -> str:
    return text.lower() if sys.platform == "win32" else text


def _as_path(word: str, base: str) -> str:
    """The normalized absolute path a word of a command stands for."""
    text = word.replace("\\", "/")
    if text == "~" or text.startswith("~/"):
        text = _real(Path.home()).as_posix() + text[1:]
    if sys.platform == "win32":
        if text == "/tmp" or text.startswith("/tmp/"):
            import tempfile  # only when a word asks for it: keep start-up light

            # Git for Windows mounts /tmp on the user's temporary directory.
            temp = _real(Path(tempfile.gettempdir())).as_posix()
            text = temp + text[len("/tmp") :]
        elif text[:1] == "/" and text[1:2].isalpha() and text[2:3] in ("", "/"):
            text = f"{text[1]}:{text[2:]}"  # Git Bash /c/a -> c:/a
        drive = text[1:3] == ":/"
    else:
        drive = False
    if not (text.startswith("/") or drive):
        text = f"{base}/{text}"
    return posixpath.normpath(text)


def _inside(path: str, copy: str) -> bool:
    return path == copy or path.startswith(copy + "/")


def _named(command: str, cwd: Path, copies: list[Path]) -> list[Path]:
    """The linked `copies` whose directory holds a path the `command` names.
    The command is cut into words (a quoted string is one word, without its
    quotes; a part after the last `=` of a word counts as a word too); a word
    is a path (`\\` is `/`, Git Bash `/c/a` is `c:/a`, on Windows `/tmp/x` is
    `%TEMP%/x`, `~` or `~/x` is the home directory, a relative one is from
    `cwd`, then `..` folded) and names the deepest copy holding it. The main
    copy (its `.git` is a directory) and the copy of `cwd` are never named: they
    are snapshotted, or not, by `cwd` alone."""
    keys = {copy: _fold(copy.as_posix()) for copy in copies}
    base = _fold(_real(cwd).as_posix())

    def deepest(path: str) -> Path | None:
        holding = [c for c, key in keys.items() if _inside(path, key)]
        return max(holding, key=lambda c: len(keys[c]), default=None)

    home = deepest(posixpath.normpath(base))
    mains = {copy for copy in copies if (copy / ".git").is_dir()}
    words: set[str] = set()
    for found in _WORD.finditer(command):
        word = found.group().replace('"', "").replace("'", "")
        if 0 < len(word) <= _MAX_WORD:
            words.add(word)
            if "=" in word:
                words.add(word.rsplit("=", 1)[1])
    named: set[Path] = set()
    for word in words:
        if not word:
            continue
        copy = deepest(_fold(_as_path(word, base)))
        if copy is not None and copy != home and copy not in mains:
            named.add(copy)
    return [copy for copy in copies if copy in named]


def _copies_to_take(
    top: Path, state: dict[str, Any], command: str | None, cwd: Path
) -> tuple[list[tuple[Path, bool]], str | None]:
    """The copies after the one of `cwd`, by the rule of the module docstring,
    each with `True` when it is sticky and this command did not name it (the
    call window applies), and the failure of the listing; updates
    `state["named"]` (a copy named now goes to the end, a gone one leaves, the list is
    cut to `MAX_NAMED_COPIES`)."""
    listed, listing_error = _linked_copies(top)
    here = top
    named_now = _named(command, cwd, listed) if command else []
    before = [Path(n) for n in state["named"]]
    named = [c for c in before if c not in named_now and c.is_dir()] + named_now
    named = named[-MAX_NAMED_COPIES:]
    state["named"] = [str(c) for c in named]
    # A copy leaving the list, or named after it was out of it, is looked at as
    # new: an old record would put a commit made elsewhere, or the files of a
    # copy made again at the same path, on this call.
    for copy in before:
        if copy not in named and copy != here:
            state["copies"].pop(str(copy), None)
    for copy in named_now:
        if copy not in before:
            state["copies"].pop(str(copy), None)
    sticky = [c for c in reversed(named) if c not in named_now]
    order = [(c, False) for c in named_now] + [(c, True) for c in sticky]
    return [(c, w) for c, w in order if c in listed and c != here], listing_error


def _call_floor(now: float, call_seconds: float | None) -> float:
    """The earliest mtime (seconds) a call that ended at `now` can have made: its
    start minus one second of slack."""
    return now - (call_seconds or 0.0) - 1.0


def _take_copy(
    top: Path,
    deadline: float,
    state: dict[str, Any],
    *,
    now: float,
    call_seconds: float | None,
    window: bool = False,
) -> tuple[list[Path], int, str | None]:
    """Snapshot one copy and put its record into `state`; (changed files,
    cut, error). A failed `status` raises `_GitError` and leaves the state.
    `window`: a sticky copy this command did not name: only a file present now
    with an mtime in the call window is put on the call, and `cut` stays 0."""
    head, entries, over = _snapshot(top, deadline)
    error: str | None = None
    previous = state["copies"].get(str(top))
    changed: set[str] = set()
    cut = 0
    call_floor = _call_floor(now, call_seconds)
    disk: dict[str, list[int] | None] = {}

    def now_stat(rel: str) -> list[int] | None:
        if rel in entries:
            return entries[rel]
        if rel not in disk:
            disk[rel] = _stat(top, rel)
        return disk[rel]

    if isinstance(previous, dict) and isinstance(previous.get("entries"), dict):
        before: dict[str, Any] = previous["entries"]

        def unchanged_since_seen(rel: str) -> bool:
            # Committed as it was seen: same stat on disk as in the last record.
            return rel in before and before[rel] == now_stat(rel)

        for rel in set(before) | set(entries):
            if not unchanged_since_seen(rel):
                changed.add(rel)
        old_head = previous.get("head")
        if head is not None and isinstance(old_head, str) and old_head != head:
            try:
                raw = _run_git(
                    [
                        "git",
                        "--literal-pathspecs",
                        "-c",
                        "core.quotepath=off",
                        "diff",
                        "--name-only",
                        "--no-renames",
                        "-z",
                        old_head,
                        head,
                    ],
                    top,
                    deadline,
                )
            except _GitError as failure:
                error = failure.reason  # the entries' changes still count
            else:
                changed.update(
                    rel
                    for rel in raw.decode("utf-8", errors="replace").split("\0")
                    if rel and _cheap_keep(rel) and not unchanged_since_seen(rel)
                )
        if over != previous.get("truncated", 0) and not window:
            cut += over
    else:
        since = state["since"]
        floor = call_floor if window or since is None else since
        threshold = floor * 1e9
        for rel, entry in entries.items():
            if entry is not None and entry[0] >= threshold:
                changed.add(rel)
        if not window:
            cut += over
    if window:
        threshold = call_floor * 1e9
        changed = {
            rel for rel in changed if (st := now_stat(rel)) and st[0] >= threshold
        }
    kept = sorted(rel for rel in changed if rel and _keep(rel))
    state["copies"][str(top)] = {"head": head, "entries": entries, "truncated": over}
    return [top / rel for rel in kept], cut, error


def baseline(store: Store, session_id: str, cwd: Path, *, now: float) -> None:
    """Take the snapshot of the working copy of `cwd` and of the sticky copies,
    and set `since` to `now` (the hook calls it at a user request: what changed
    before is not a shell call's). Nothing is written when `cwd` is in no
    working copy or git fails for it; a sticky copy that fails is left as it
    was."""
    top = _find_top(cwd)
    if top is None:
        return
    deadline = time.monotonic() + SNAPSHOT_BUDGET_SECONDS
    try:
        head, entries, over = _snapshot(top, deadline)
    except _GitError:
        return
    path = _state_path(store, session_id)
    state = _read_state(path)
    state["since"] = now
    state["copies"][str(top)] = {"head": head, "entries": entries, "truncated": over}
    for copy, _ in _copies_to_take(top, state, None, cwd)[0]:
        try:
            head, entries, over = _snapshot(copy, deadline)
        except _GitError:
            continue
        state["copies"][str(copy)] = {
            "head": head,
            "entries": entries,
            "truncated": over,
        }
    _write_state(path, state)


def observe(
    store: Store,
    session_id: str,
    cwd: Path,
    *,
    now: float,
    call_seconds: float | None,
    command: str | None = None,
) -> Observed | None:
    """The files changed since the last snapshot in the working copy of `cwd`,
    in the linked copies `command` names and in the sticky ones; None when `cwd`
    is in no working copy (nothing is written)."""
    top = _find_top(cwd)
    if top is None:
        return None
    deadline = time.monotonic() + SNAPSHOT_BUDGET_SECONDS
    path = _state_path(store, session_id)
    state = _read_state(path)
    named_before = list(state["named"])
    later, listing_error = _copies_to_take(top, state, command, cwd)
    copies = [(top, False), *later]
    paths: list[Path] = []
    cut = 0
    error: str | None = None
    taken = False
    for copy, window in copies:
        try:
            files, more, failure = _take_copy(
                copy, deadline, state, now=now, call_seconds=call_seconds, window=window
            )
        except _GitError as failed:
            error = error or failed.reason
            continue
        taken = True
        paths.extend(files)
        cut += more
        error = error or failure
    error = error or listing_error
    if taken or state["named"] != named_before:
        _write_state(path, state)
    paths.sort()
    return Observed(
        changed=paths[:MAX_CHANGED_FILES],
        cut=cut + max(0, len(paths) - MAX_CHANGED_FILES),
        error=error,
    )


def note_edit(store: Store, session_id: str, path: Path) -> None:
    """Record the stat of a file a tool has just written, if the working copy
    holding it has a snapshot: the next `observe` then does not report it. No
    git. Nothing is written without a snapshot of that copy."""
    path = _real(path.parent) / path.name
    top = _find_top(path.parent)
    if top is None:
        return
    try:
        rel = path.relative_to(top).as_posix()
    except ValueError:
        return
    if not _keep(rel):
        return
    state_path = _state_path(store, session_id)
    state = _read_state(state_path)
    copy = state["copies"].get(str(top))
    if not isinstance(copy, dict) or not isinstance(copy.get("entries"), dict):
        return
    entry = _stat(top, rel)
    if entry is None:
        return
    copy["entries"][rel] = entry
    _write_state(state_path, state)
