"""`live-agent-review install` and `uninstall`: the relay's hooks in the settings
of the worker repo.

Writes to `.claude/settings.local.json` of the repo it runs in (the shared
`.claude/settings.json` is never touched) and adds the relay's paths to the
repo-local git exclude list, so none of this reaches a commit.

Invariants:
- foreign content stays whole: other keys, other groups and handlers in the
  same events, their order and values are not changed; the relay's own handler
  is recognised by `live_agent_review.cli hook` in its command;
- idempotent: a second run adds nothing; a stale relay handler (for example a
  moved interpreter) is updated in place; when nothing changes the file is not
  rewritten;
- the hook's interpreter must import `live_agent_review` under `-I`, else install
  refuses (`check_hook_importable`): the command's `|| true` would hide it;
- all or nothing: a settings file that is not valid JSON, has `hooks` or an
  event value of the wrong type, or is tracked by git is reported on stderr
  with exit code 1 and nothing is written (not the file, not the exclude list);
- the file is replaced through a temporary file in the same directory and
  `os.replace`;
- the exclude file path comes from `git rev-parse --git-path info/exclude`
  only, so a linked worktree (where `.git` is a file) writes the shared one;
- debug mode is what the last install said: `--debug` creates the store's
  `debug` mark (the review process then keeps a masked copy of what it sends),
  a plain install removes it; set after the exclude list, printed as
  `debug: on` or `debug: off`, and per working copy (the store of `root`);
  when the exclude list is not confirmed to hold the store (no git, or it
  could not be written), `--debug` removes the mark and exits 1 with the
  reason on stderr; the hooks stay installed;
- a fixed hint about `live-agent-review reviewers` (the interpreter of the hooks,
  without `-I`) is printed right after `debug:`; install reads no reviewer file.

`uninstall` takes out the relay's own handlers, for Claude Code and Codex, and
what became empty by that; everything else in the files stays as it was. A file
left with nothing in it is deleted. The recorded sessions and the lines of the
exclude list stay (they keep the sessions out of commits).
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from live_agent_review.plugin import MARKERS
from live_agent_review.store import DEBUG_MARK, STORE_DIR
from live_agent_review.turn_end import STOP_TIMEOUT_SECONDS, WAIT_SECONDS

EVENTS = ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop")
MARKER = MARKERS[0]
# The command of a hook installed under one of the project's earlier names: a new
# install takes it over, so the settings do not keep a dead entry beside ours.
LEGACY_MARKERS = MARKERS[1:]
# Ceiling of the delay one step can suffer if the relay hangs; the harness
# aborts the hook when it expires and drops its output. A calm call takes
# 0.4-0.5 s and one under heavy CPU load 0.5-0.8 s (p90), but a start-up stall
# of about 5 s outside the relay was seen once: the hooks printed at 6.1 s and
# ended at 6.4-6.6 s, past a 5 s limit, and every output was dropped.
HOOK_TIMEOUT_SECONDS = 10
# The end of a turn may wait for a running review (`turn_end`): its hook is told
# the limit and gets a harness timeout above it. The other events never wait.
WAIT_ARGS = f" --wait {WAIT_SECONDS}"
SETTINGS = Path(".claude") / "settings.local.json"
CODEX_HOOKS = Path(".codex") / "hooks.json"
EXCLUDE_LINES = ("/.live-agent-review/", "/.claude/settings.local.json")


class InstallError(Exception):
    """The settings cannot be changed safely; nothing was written."""


def hook_argv() -> list[str]:
    """The interpreter call a hook runs; `-I` keeps the worker repo's modules
    (cwd) and `PYTHONPATH` out of the hook's import path."""
    return [sys.executable, "-I", "-m", "live_agent_review.cli", "hook"]


def reviewers_hint(interpreter: str) -> str:
    """The line telling how to run `live-agent-review reviewers` with the interpreter of
    the hooks (without `-I`). PowerShell runs a quoted path only after `&`."""
    command = (
        f'& "{interpreter}" -m live_agent_review.cli'
        if " " in interpreter
        else f"{interpreter} -m live_agent_review.cli"
    )
    return f"reviewers: run {command} reviewers to see or set them up"


def timeout_of(event: str) -> int:
    return STOP_TIMEOUT_SECONDS if event == "Stop" else HOOK_TIMEOUT_SECONDS


def hook_command(event: str = "") -> str:
    """The shell command written to settings for `event`, built from `hook_argv`.

    The tail makes a failure to start the interpreter at all (a removed
    environment: exit 127) end in empty output and exit code 0 as well.
    """
    argv = hook_argv()
    argv[0] = argv[0].replace("\\", "/")
    call = " ".join(shlex.quote(arg) for arg in argv)
    return f"{call}{WAIT_ARGS if event == 'Stop' else ''} 2>/dev/null || true"


def codex_command(event: str = "") -> str:
    argv = hook_argv()
    if sys.platform == "win32":
        call = "& '" + argv[0].replace("'", "''") + "' " + " ".join(argv[1:])
    else:
        call = shlex.join(argv)
    return f"{call} --codex{WAIT_ARGS if event == 'Stop' else ''}"


def check_hook_importable() -> None:
    """Refuse to install hooks that could never import the package.

    `-I` drops `PYTHONPATH` and the user site, and the command's `|| true`
    turns an ImportError into silence: the relay would look connected and
    record nothing. So the hook's own interpreter call is tried first.
    """
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-c", "import live_agent_review.cli"],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InstallError(f"cannot run {sys.executable} -I: {exc}") from exc
    if done.returncode != 0:
        raise InstallError(
            f"{sys.executable} does not see live_agent_review with -I; the package "
            "must be installed into that environment itself, not reached through "
            "PYTHONPATH or the user site"
        )


def _merge(
    settings: dict[str, Any],
    command_of: Callable[[str], str],
    events: tuple[str, ...] = EVENTS,
) -> dict[str, str]:
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise InstallError("`hooks` in settings is not an object")
    for name in events:
        if name in hooks and not isinstance(hooks[name], list):
            raise InstallError(f"`hooks.{name}` in settings is not an array")
    result: dict[str, str] = {}
    for name in events:
        command, timeout = command_of(name), timeout_of(name)
        groups = hooks.setdefault(name, [])
        ours = None
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list):
                continue
            for handler in handlers:
                if _is_ours(handler):
                    ours = handler
                    break
            if ours is not None:
                break
        if ours is None:
            groups.append(
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": command,
                            "timeout": timeout,
                        }
                    ]
                }
            )
            result[name] = "added"
        elif ours.get("command") != command or ours.get("timeout") != timeout:
            ours["command"] = command
            ours["timeout"] = timeout
            result[name] = "updated"
        else:
            result[name] = "unchanged"
    return result


def _is_ours(handler: object) -> bool:
    command = handler.get("command") if isinstance(handler, dict) else None
    return isinstance(command, str) and any(
        mark in command for mark in (MARKER, *LEGACY_MARKERS)
    )


def _strip(settings: dict[str, Any]) -> int:
    """Take our handlers out of `settings`; how many there were. A group, an
    event or `hooks` goes only when it is our handler that made it non-empty."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return 0
    removed = 0
    for name, groups in list(hooks.items()):
        if not isinstance(groups, list):
            continue
        kept = []
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if isinstance(handlers, list):
                rest = [h for h in handlers if not _is_ours(h)]
                removed += len(handlers) - len(rest)
                if handlers and not rest:
                    continue
                group["hooks"] = rest
            kept.append(group)
        if groups and not kept:
            del hooks[name]
        else:
            hooks[name] = kept
    if removed and not hooks:
        del settings["hooks"]
    return removed


def uninstall(root: Path, stdout: TextIO, stderr: TextIO) -> int:
    done = 0
    for target in (SETTINGS, CODEX_HOOKS):
        path = root / target
        try:
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8-sig")
            if not any(mark in text for mark in (MARKER, *LEGACY_MARKERS)):
                continue
            settings = json.loads(text)
            removed = _strip(settings) if isinstance(settings, dict) else 0
            if not removed:
                continue
            if settings:
                _write_atomic(
                    path, json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
                )
            else:
                path.unlink()
                if not any(path.parent.iterdir()):
                    path.parent.rmdir()
        except ValueError as exc:
            print(
                f"live-agent-review uninstall: {path}: not valid JSON ({exc}); "
                "left as it is",
                file=stderr,
            )
            return 1
        except OSError as exc:
            print(f"live-agent-review uninstall: {exc}", file=stderr)
            return 1
        done += removed
        print(f"{path}: {removed} hooks removed", file=stdout)
    if not done:
        print(f"no hooks of Live Agent Review in {root}", file=stdout)
        return 0
    print("restart the coding agent if it is running in this project", file=stdout)
    store = root / STORE_DIR
    if store.is_dir():
        print(
            f"recorded sessions stay in {store}; delete it if you do not need them",
            file=stdout,
        )
    return 0


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text.encode("utf-8"))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except OSError:
        return None


def _is_tracked(root: Path, settings: Path = SETTINGS) -> bool:
    done = _git(root, "ls-files", "--error-unmatch", settings.as_posix())
    return done is not None and done.returncode == 0


def _update_exclude(
    root: Path, lines: tuple[str, ...] = EXCLUDE_LINES
) -> tuple[str, bool]:
    """(what was done, whether the exclude list now holds the relay's paths)."""
    done = _git(root, "rev-parse", "--git-path", "info/exclude")
    if done is None or done.returncode != 0 or not done.stdout.strip():
        return "not a git repository (or no git): exclude list not updated", False
    path = Path(done.stdout.strip())
    if not path.is_absolute():
        path = root / path
    try:
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        present = {line.strip() for line in current.splitlines()}
        missing = [line for line in lines if line not in present]
        if not missing:
            return f"{path}: already lists {', '.join(lines)}", True
        prefix = "" if not current or current.endswith("\n") else "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(current + prefix + "\n".join(missing) + "\n", encoding="utf-8")
    except OSError as exc:
        return f"exclude list not updated: {exc}", False
    return f"{path}: added {', '.join(missing)}", True


def _set_debug(root: Path, debug: bool) -> None:
    mark = root / STORE_DIR / DEBUG_MARK
    if debug:
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.touch(exist_ok=True)
    else:
        mark.unlink(missing_ok=True)


def run(
    root: Path,
    stdout: TextIO,
    stderr: TextIO,
    debug: bool = False,
    *,
    codex: bool = False,
) -> int:
    target = CODEX_HOOKS if codex else SETTINGS
    events = ("UserPromptSubmit", "PostToolUse", "Stop") if codex else EVENTS
    path = root / target
    try:
        check_hook_importable()
        if _is_tracked(root, target):
            raise InstallError(
                f"{target.as_posix()} is tracked by git; refusing to edit a "
                "tracked file (untrack it first: git rm --cached)"
            )
        original = ""
        settings: dict[str, Any] = {}
        if path.exists():
            original = path.read_text(encoding="utf-8-sig")
            try:
                loaded = json.loads(original)
            except ValueError as exc:
                raise InstallError(f"{path}: not valid JSON ({exc})") from exc
            if not isinstance(loaded, dict):
                raise InstallError(f"{path}: top level is not an object")
            settings = loaded
        result = _merge(settings, codex_command if codex else hook_command, events)
        if (
            any(status != "unchanged" for status in result.values())
            or not path.exists()
        ):
            text = json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
            _write_atomic(path, text)
    except InstallError as exc:
        print(f"live-agent-review install: {exc}", file=stderr)
        return 1
    except OSError as exc:
        print(f"live-agent-review install: {exc}", file=stderr)
        return 1
    # Exclude list first, then print: a failing print must not leave hooks
    # installed with the journal not excluded from commits.
    exclude, excluded = _update_exclude(
        root, (EXCLUDE_LINES[0], "/" + target.as_posix())
    )
    # The mark and what it makes the review keep live in the store: debug mode
    # is turned on only once the store is known to be out of commits.
    refused = debug and not excluded
    try:
        _set_debug(root, debug and not refused)
    except OSError as exc:
        print(f"live-agent-review install: debug mark not changed: {exc}", file=stderr)
        return 1
    if refused:
        print(
            "live-agent-review install: debug mode not turned on: the store is not "
            f"known to be excluded from commits ({exclude})",
            file=stderr,
        )
        return 1
    from live_agent_review.plugin import project_root, version

    interpreter = sys.executable.replace("\\", "/")
    lines = [f"live-agent-review {version()}", f"settings: {path}"]
    if project_root(root) is None:
        lines.append(
            f"warning: {root} is not in a Git repository, so there will be no diff to "
            "review. Run `git init`, or install in the root of your project"
        )
    if codex:
        from live_agent_review import codex_provider

        codex_provider.learn()
        lines.append(
            "Trust this project and review the commands in Codex /hooks before running."
        )
        if os.environ.get("LIVE_AGENT_REVIEW_REVIEWER_HARNESS") != "codex":
            lines.append(
                "reviewer: Claude Code, so your prompts, recent activity and the diff "
                "go to the provider of your `claude`. To review with Codex set "
                "LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex where Codex starts"
            )
    lines += [f"  {name}: {result[name]}" for name in events]
    lines += [
        f"git exclude: {exclude}",
        f"debug: {'on' if debug else 'off'}",
        reviewers_hint(interpreter),
        f"interpreter called by the hooks: {interpreter}",
        "warning: if this environment is removed the relay stops recording, "
        "silently; install again from a live one",
    ]
    reconfigure = getattr(stdout, "reconfigure", None)
    try:
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")
        for line in lines:
            print(line, file=stdout)
    except (OSError, ValueError):
        pass
    return 0
