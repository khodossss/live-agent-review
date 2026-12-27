"""What the relay needs to know about Codex to work as a plugin of it.

The hooks of the Codex plugin run the published package through `uvx` and come
in by the same door as those of the Claude Code plugin (`hook.run`,
`plugin.session_start`). Only this differs:

- the places where hooks of `live-agent-review install` may already be
  (`config_files`);
- the reviewer is Codex unless the user chose another. Its binary is often not on
  PATH in the desktop app, but the program that runs the hook is Codex itself: it
  is looked up among the parent processes (`prepare_reviewer`);
- which projects it works in. Codex turns an installed plugin on for every
  directory at once, and trusting its hooks once is enough for all of them. So the
  plugin does nothing in a project until the user chooses it (`enabled_in`,
  `choose`). The choice lies in a file of ours beside the user's configuration,
  not in the project, where a cloned repository could switch the plugin on, and
  not among Codex's own plugin settings, which `codex plugin add` resets.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

HARNESS_ENV = "LIVE_AGENT_REVIEW_REVIEWER_HARNESS"
BINARY_ENV = "LIVE_AGENT_REVIEW_CODEX"
MAX_ANCESTORS = 10
# Names of the Codex binary: also as its releases call it, not its helpers.
_CODEX = re.compile(r"codex(-(x86_64|aarch64)[\w-]*|-v?\d[\w.-]*)?", re.IGNORECASE)
# What may stand between Codex and this process: a shell, `uvx`, Python.
_BETWEEN = re.compile(
    r"-?(\w*sh|powershell|cmd|nu|elvish|env|busybox|conhost|py|uv|uvx|python[\w.]*"
    r"|live-agent-review[\w-]*)",
    re.IGNORECASE,
)
# Seconds `enable` and `disable` wait for each other.
LOCK_SECONDS = 10.0
GUIDE = "https://github.com/khodossss/live-agent-review#codex-plugin"


def config_files(root: Path, start: Path, main: Path | None) -> list[Path]:
    """The files Codex takes hooks from in a session started in `start`: `.codex`
    from the project root down to it, the same in the main working copy of a
    linked worktree, and the user's own."""
    folders = [root, *(p for p in (start, *start.parents) if root in p.parents)]
    if main is not None:
        folders += [main / folder.relative_to(root) for folder in folders]
    homes = [folder / ".codex" for folder in folders]
    homes.append(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
    return [home / name for home in homes for name in ("hooks.json", "config.toml")]


def _ancestors_windows() -> Iterator[tuple[int, str]]:
    """Through the process snapshot: a CIM query takes seconds here."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        """PROCESSENTRY32W"""

        _fields_ = (
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        )

    api = ctypes.WinDLL("kernel32")
    api.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    api.OpenProcess.restype = wintypes.HANDLE
    for name in ("Process32FirstW", "Process32NextW"):
        getattr(api, name).argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    parents: dict[int, int] = {}
    entry = Entry(dwSize=ctypes.sizeof(Entry))
    snapshot = api.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    more = api.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        parents[entry.th32ProcessID] = entry.th32ParentProcessID
        more = api.Process32NextW(snapshot, ctypes.byref(entry))
    api.CloseHandle(snapshot)
    pid = os.getppid()
    for _ in range(MAX_ANCESTORS):
        # PROCESS_QUERY_LIMITED_INFORMATION
        process = api.OpenProcess(0x1000, False, pid)
        if process:
            size = wintypes.DWORD(32768)
            path = ctypes.create_unicode_buffer(size.value)
            if api.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
                yield pid, path.value
            api.CloseHandle(process)
        pid = parents.get(pid, 0)


def _ancestors_posix() -> Iterator[tuple[int, str]]:
    pid = str(os.getppid())
    for _ in range(MAX_ANCESTORS):
        row = subprocess.run(
            ["ps", "-o", "ppid=,comm=", "-p", pid],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.split(None, 1)
        if len(row) != 2:
            return
        try:  # Linux
            path = os.readlink(f"/proc/{pid}/exe")
        except OSError:  # another user's process, or macOS: a full path in `comm`
            path = row[1].strip()
        yield int(pid), path
        pid = row[0]


def _parent() -> tuple[int, str] | None:
    """The Codex that runs this process: its id and executable. None when a program
    of an unknown name stands before it: that may be a renamed Codex inside of
    another one, whose command line says nothing about ours."""
    found = _ancestors_windows() if sys.platform == "win32" else _ancestors_posix()
    for pid, path in found:
        name = Path(path).name.removesuffix(".exe").removesuffix(".EXE")
        if _CODEX.fullmatch(name):
            return (pid, path) if Path(path).is_file() else None
        if not _BETWEEN.fullmatch(name):
            return None
    return None


def parent_codex() -> str | None:
    found = _parent()
    return found[1] if found else None


def _command_line_windows(pid: int) -> str | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    api = ctypes.WinDLL("kernel32")
    api.OpenProcess.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    query = ctypes.WinDLL("ntdll").NtQueryInformationProcess
    query.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG),
    ]
    process = api.OpenProcess(0x1000, False, pid)
    if not process:
        return None
    try:
        # ProcessCommandLineInformation: a UNICODE_STRING, then its characters.
        buffer = ctypes.create_string_buffer(1 << 17)
        size = wintypes.ULONG()
        if query(process, 60, buffer, len(buffer), ctypes.byref(size)) != 0:
            return None
        head = 2 * ctypes.sizeof(ctypes.c_void_p)
        length = int.from_bytes(buffer.raw[:2], "little")
        return buffer.raw[head : head + length].decode("utf-16-le", "replace")
    finally:
        api.CloseHandle(process)


def parent_command_line() -> str | None:
    """How the Codex that runs this hook was started; None when that is not known."""
    found = _parent()
    if found is None:
        return None
    if sys.platform == "win32":
        return _command_line_windows(found[0])
    return subprocess.run(
        ["ps", "-ww", "-o", "args=", "-p", str(found[0])],
        capture_output=True,
        text=True,
        timeout=5,
    ).stdout


def worker_info(payload: dict[str, Any]) -> dict[str, Any]:
    from live_agent_review import codex_provider

    return codex_provider.worker_info(payload, parent_command_line())


# -- the projects --------------------------------------------------------------


def _scope_file() -> Path:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return home / "live-agent-review.json"


def _key(project: Path) -> str:
    return os.path.normcase(os.path.realpath(project))


def read_scope() -> dict[str, Any] | None:
    """`{"all_projects": bool, "on": [...], "off": [...]}`; None before the first
    choice. Raises `ValueError` or `OSError` for a file that cannot be used."""
    try:
        data = json.loads(_scope_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    lists = [data.get("on"), data.get("off")] if isinstance(data, dict) else [None]
    if not all(isinstance(x, list) for x in lists):
        raise ValueError(f"{_scope_file()} is damaged")
    return {
        "all_projects": data.get("all_projects") is True,
        "on": [str(x) for x in data["on"]],
        "off": [str(x) for x in data["off"]],
    }


def enabled_in(project: Path) -> bool:
    """Whether the user chose `project` (the main working copy, which stands for
    its linked ones). Anything unclear is a no."""
    try:
        scope = read_scope()
    except (OSError, ValueError):
        return False
    if scope is None:
        return False
    key = _key(project)
    return key in scope["on"] or (scope["all_projects"] and key not in scope["off"])


def _patiently(action: Callable[[], None]) -> None:
    """Try again while another process is in the way, for `LOCK_SECONDS`."""
    end = time.monotonic() + LOCK_SECONDS
    while True:
        try:
            return action()
        except (BlockingIOError, PermissionError):
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


@contextmanager
def _scope_lock(path: Path) -> Iterator[None]:
    """One change of `path` at a time. The system frees the lock when its owner
    dies; the empty lock file stays, deleting it would let two owners in."""
    with open(path.with_name(f"{path.name}.lock"), "ab") as handle:
        if sys.platform == "win32":
            import msvcrt

            def lock() -> None:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def lock() -> None:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

        _patiently(lock)
        try:
            yield
        finally:
            if sys.platform == "win32":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def choose(project: Path | None, on: bool) -> Path:
    """Turn the plugin on or off for `project`, or for all of them (None). Returns
    the file written. A damaged file is not replaced: it raises as `read_scope`.
    Raises `OSError` when the choice could not be written: none is lost silently."""
    path = _scope_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _scope_lock(path):
        _write_choice(path, project, on)
    return path


def _write_choice(path: Path, project: Path | None, on: bool) -> None:
    scope = read_scope() or {"all_projects": False, "on": [], "off": []}
    if project is None:
        scope = {
            "all_projects": on,
            "on": scope["on"] if on else [],
            "off": [],
        }
    else:
        key = _key(project)
        for name in ("on", "off"):
            scope[name] = [x for x in scope[name] if x != key]
        if on:
            scope["on"].append(key)
        elif scope["all_projects"]:
            scope["off"].append(key)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps(scope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        # On Windows a hook that reads the file at this moment is in the way.
        _patiently(lambda: os.replace(temp, path))
    finally:
        temp.unlink(missing_ok=True)


def _command(words: str) -> str:
    """How to run our command line: at this very version, which `uv` already has."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        return f"uvx live-agent-review@{version('live-agent-review')} {words}"
    except PackageNotFoundError:
        return f"uvx live-agent-review {words}"


def not_chosen() -> str | None:
    """What a session hears in a project the user has not chosen: how to choose,
    until the first choice was made anywhere; then nothing."""
    try:
        if read_scope() is not None:
            return None
    except (OSError, ValueError) as exc:
        return f"off in every project: {exc}"
    return (
        "installed, and off until you choose a project. To have this one reviewed, "
        f"run `{_command('enable')}` in it; `{_command('disable')}` ends this "
        f"message. What a review sends and costs: {GUIDE}"
    )


def first_session() -> str:
    """What the user hears once in a project the plugin has not recorded yet."""
    reviewer = "Codex" if os.environ.get(HARNESS_ENV) == "codex" else "Claude Code"
    return (
        "on in this project. After enough changes a separate read-only "
        f"{reviewer} run reviews them; each review is an extra model call. "
        f"To turn it off here: `{_command('disable')}`. More: {GUIDE}"
    )


def prepare_reviewer() -> None:
    """Choose the reviewer in this process's environment, which the review
    process inherits. A choice the user made there stands."""
    if os.environ.setdefault(HARNESS_ENV, "codex") != "codex":
        return
    if os.environ.get(BINARY_ENV) or shutil.which("codex"):
        return
    found = parent_codex()
    if found is not None:
        os.environ[BINARY_ENV] = found
