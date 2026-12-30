"""The relay as a plugin of Claude Code or Codex: what differs from hooks in
settings.

The hooks of both plugins run the same `hook.run`; this module answers the
questions that only arise there. `codex=True` means a session of Codex; what is
particular to it is in `codex`.

- Where is the project? A plugin can be on for every directory, so the hook
  works only inside a git working copy (`project_root`), at its top even when
  the session was started below it.
- Is the relay already here? A project may still hold the hooks that
  `live-agent-review install` wrote. Two sets would record every event twice and
  pay for two reviews, so the plugin's hooks stand down while those are alive
  (`cli_hooks`). Hooks whose interpreter is gone do nothing and do not count.
- How does the journal stay out of commits? The plugin changes neither the
  project's settings nor its git exclude list: the store ignores itself
  (`keep_out_of_git`).
- What does the user learn at the start of a session? One line when the relay
  cannot work or stands down (`session_start`). When all is well, the first session
  of a project hears that it is reviewed, and how to stop that; later ones nothing.
  The Codex plugin works only in the projects the user chose (`codex.enabled_in`):
  before the first choice it says how to make one.

Invariant: imports stay light, the hook path runs through here on every event.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, TextIO

from live_agent_review.models import REVIEWER_ENV
from live_agent_review.store import STORE_DIR

# In the command of a hook that `install` wrote, now and under earlier names.
MARKERS = (
    "live_agent_review.cli hook",
    "agent_relay.cli hook",
    "live_reviewer.cli hook",
)
WINDOWS = sys.platform == "win32"
IGNORE_ALL = b"# Session data of Live Agent Review stays out of commits.\n*\n"


def project_root(start: Path) -> Path | None:
    """The top of the git working copy holding `start`; None outside of one."""
    for candidate in (start, *start.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _main_checkout(root: Path) -> Path | None:
    """The main working copy when `root` is a linked worktree."""
    try:
        text = (root / ".git").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # a directory: `root` is the main one
        return None
    if not text.startswith("gitdir:"):
        return None
    gitdir = root / text.removeprefix("gitdir:").strip()
    # <main>/.git/worktrees/<name>
    if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
        return gitdir.parent.parent.parent
    return None


def _settings_files(root: Path, start: Path) -> list[Path]:
    """The settings Claude Code takes hooks from in a session started in `start`,
    and no others: standing down for hooks it does not read would leave the
    session without any review. The shared file is read where the session
    started. So is the local one on Windows; elsewhere it is read at the top of
    the main working copy too, unless that is the home directory."""
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    user = Path(config) if config else Path.home() / ".claude"
    files = [
        start / ".claude" / "settings.local.json",
        start / ".claude" / "settings.json",
        user / "settings.json",
    ]
    top = _main_checkout(root) or root
    if not WINDOWS and top not in (start, Path.home()):
        files.append(top / ".claude" / "settings.local.json")
    return files


def _alive(command: str) -> bool:
    """Whether the interpreter a hook command names is still there. A command
    that cannot be read counts as alive: one missed review costs less than
    paying for each of them twice."""
    import shlex

    # PowerShell, as `install --harness codex` writes it on Windows.
    quoted = re.match(r"& '((?:[^']|'')+)'", command)
    if quoted:
        return os.path.exists(quoted[1].replace("''", "'"))
    try:
        program = shlex.split(command)[0]
    except (ValueError, IndexError):
        return True
    return not os.path.isabs(program) or os.path.exists(program)


def _commands(path: Path, text: str) -> list[str]:
    """The hook commands of a settings file. Raises on one the harness itself
    could not take hooks from."""
    if path.suffix == ".toml":
        import tomllib

        groups = tomllib.loads(text)["hooks"].values()
    else:
        groups = json.loads(text)["hooks"].values()
    return [
        handler["command"]
        for event in groups
        if isinstance(event, list)  # Codex keeps its trust table beside them
        for group in event
        for handler in group["hooks"]
        if "command" in handler
    ]


def cli_hooks(root: Path, start: Path, *, codex: bool = False) -> Path | None:
    """The settings file holding living hooks of `live-agent-review install`."""
    if codex:
        from live_agent_review import codex as codex_harness

        files = codex_harness.config_files(root, start, _main_checkout(root))
    else:
        files = _settings_files(root, start)
    for path in files:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        if not any(mark in text for mark in MARKERS):
            continue
        try:
            commands = _commands(path, text)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if any(
            mark in command and _alive(command)
            for command in commands
            for mark in MARKERS
        ):
            return path
    return None


def keep_out_of_git(root: Path) -> None:
    """Make the store ignore itself, before anything else is written there."""
    store = root / STORE_DIR
    ignore = store / ".gitignore"
    if not ignore.exists():
        store.mkdir(exist_ok=True)
        ignore.write_bytes(IGNORE_ALL)


def start_dir(cwd: object = None, *, codex: bool = False) -> Path:
    """Where the session was started: Claude Code's variable, else `cwd`. In a
    Codex session that variable is a leftover of the Claude Code session Codex was
    started from, and names another project."""
    named = None if codex else os.environ.get("CLAUDE_PROJECT_DIR")
    if named:
        return Path(named)
    return Path(cwd) if isinstance(cwd, str) and cwd else Path.cwd()


def active_root(start: Path, *, codex: bool = False) -> Path | None:
    """The project the plugin's hooks work in now; None: they do nothing."""
    root = project_root(start)
    if root is None or (codex and not codex_enabled(root)):
        return None
    if cli_hooks(root, start, codex=codex) is not None:
        return None
    return root


def codex_enabled(root: Path) -> bool:
    """Whether the user turned the Codex plugin on for this project."""
    from live_agent_review import codex as codex_harness

    return codex_harness.enabled_in(_main_checkout(root) or root)


def choose_codex(start: Path | None, on: bool) -> tuple[Path | None, Path]:
    """`enable` and `disable`: (the project, or None for all of them; the file the
    choice is in). `ValueError` outside of a git working copy."""
    from live_agent_review import codex as codex_harness

    if start is None:
        return None, codex_harness.choose(None, on)
    root = project_root(start)
    if root is None:
        raise ValueError(f"{start} is not in a git repository")
    project = _main_checkout(root) or root
    return project, codex_harness.choose(project, on)


def version() -> str:
    """The version in the manifest beside the bundled source, else of the package."""
    manifest = Path(__file__).resolve().parents[2] / ".claude-plugin" / "plugin.json"
    try:
        found = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError, TypeError):
        from importlib.metadata import PackageNotFoundError
        from importlib.metadata import version as installed

        try:
            return installed("live-agent-review")
        except PackageNotFoundError:
            return "unknown"
    return str(found)


def problem(
    start: Path, *, codex: bool = False, payload: dict[str, Any] | None = None
) -> str | None:
    """What keeps the relay from working in this project, in one line. `payload` is
    the hook's input."""
    root = project_root(start)
    if root is None:
        return None
    settings = cli_hooks(root, start, codex=codex)
    if settings is not None:
        return (
            f"the hooks in {settings} are in use, the plugin stands down. To move "
            "to the plugin, run `live-agent-review uninstall` in the project."
        )
    worker = None
    if codex:
        from live_agent_review import codex as codex_harness

        if not codex_enabled(root):
            return codex_harness.not_chosen()
        codex_harness.prepare_reviewer()
        worker = codex_harness.worker_info(payload or {})
    from live_agent_review import review, reviewers  # heavy: once per session

    try:
        missing = review.missing_reviewer(worker, root, starting=True)
    except reviewers.ConfigError as exc:
        missing = str(exc)
    if missing:
        return f"no reviews will run: {missing}"
    return None


def notice(
    start: Path, *, codex: bool = False, payload: dict[str, Any] | None = None
) -> str | None:
    """What the user hears at the start of a session: the `problem`, or once in a
    project that it is on."""
    text = problem(start, codex=codex, payload=payload)
    root = project_root(start)
    if text is not None or root is None or (root / STORE_DIR).exists():
        return text
    from live_agent_review import codex as codex_harness

    if codex:
        # Silent about a project the user has not chosen.
        return codex_harness.first_session() if codex_enabled(root) else None
    reviewer = (
        "Codex" if os.environ.get(codex_harness.HARNESS_ENV) == "codex" else "Claude"
    )
    return (
        f"on in this project. After enough changes a separate read-only {reviewer} "
        "run reviews them; each review is an extra model call. What it did: "
        "/live-agent-review:status. To turn it off: /plugin."
    )


def read_input(stdin: TextIO) -> Any:
    """The JSON a harness gives a hook. A byte order mark before it is dropped:
    PowerShell puts one there under code page 65001."""
    return json.loads(stdin.read().removeprefix("\ufeff"))


def session_start(
    stdout: TextIO, stdin: TextIO | None = None, *, codex: bool = False
) -> int:
    """The SessionStart hook: a line for the user, or nothing. Codex names the
    directory of the session only in the hook's input (`stdin`)."""
    try:
        if os.environ.get(REVIEWER_ENV):
            return 0
        payload = read_input(stdin) if stdin is not None else {}
        start = start_dir(payload.get("cwd"), codex=codex)
        text = notice(start, codex=codex, payload=payload)
        if text is not None:
            json.dump({"systemMessage": f"Live Agent Review: {text}"}, stdout)
    except Exception:
        return 0
    return 0


def describe(start: Path) -> list[str]:
    """The plugin's own lines of `status`."""
    lines = [f"plugin: {version()}", f"python: {sys.executable}"]
    root = project_root(start)
    if root is None:
        lines.append(f"hooks: off, {start} is not in a git repository")
        return lines
    found = problem(start)
    settings = cli_hooks(root, start)
    lines.append(
        f"hooks: from {settings}, the plugin stands down"
        if settings is not None
        else "hooks: from the plugin"
    )
    if found is not None and settings is None:
        lines.append(f"warning: {found}")
    return lines
