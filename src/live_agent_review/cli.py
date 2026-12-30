"""Command line: `live-agent-review <command>`."""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import argparse


HOOK_TRUST = "`/hooks` in Codex CLI, Settings > Hooks in Codex Desktop"


def build_parser() -> argparse.ArgumentParser:
    # Imported here: the `hook` path never builds a parser, and a module of the
    # worker's repo named like a stdlib one must not be reachable from it.
    import argparse

    from live_agent_review import plugin

    parser = argparse.ArgumentParser(prog="live-agent-review", description=__doc__)
    parser.add_argument(
        "--version", action="version", version=f"live-agent-review {plugin.version()}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("hook", help="handle one worker hook event (stdin JSON)")
    review_cmd = commands.add_parser("review", help="run one review of a session")
    review_cmd.add_argument("--session", required=True, help="worker session id")
    review_cmd.add_argument(
        "--review-id", help="the review whose lock the hook took (set by the hook)"
    )
    install_cmd = commands.add_parser(
        "install", help="add the hooks to this repo's worker"
    )
    install_cmd.add_argument("--harness", choices=("claude", "codex"), default="claude")
    install_cmd.add_argument(
        "--debug",
        action="store_true",
        help="keep a copy of each review request in .live-agent-review, masked more "
        "than the request itself (a plain install turns it off)",
    )
    commands.add_parser(
        "uninstall", help="take the hooks out of this repo, keep everything else"
    )
    status_cmd = commands.add_parser(
        "status", help="show sessions, events and findings"
    )
    status_cmd.add_argument("--plugin", action="store_true", help=argparse.SUPPRESS)
    usage_cmd = commands.add_parser(
        "usage", help="show what the reviewer spent and what came of it"
    )
    usage_cmd.add_argument(
        "--session", help="one session, by the beginning of its id, in detail"
    )
    listing = commands.add_parser(
        "reviewers", help="show the reviewers found and how to set them up"
    )
    listing.add_argument(
        "--init",
        action="store_true",
        help="put a sample .claude/agents/live-agent-review.md here, if absent",
    )
    on_cmd = commands.add_parser(
        "enable", help="let the Codex plugin work in this project"
    )
    off_cmd = commands.add_parser(
        "disable", help="stop the Codex plugin in this project"
    )
    for command in (on_cmd, off_cmd):
        command.add_argument(
            "--all-projects",
            action="store_true",
            help="in every Git project instead of this one",
        )
    for command in (review_cmd, status_cmd, usage_cmd, listing, on_cmd, off_cmd):
        command.add_argument(
            "--project",
            type=Path,
            metavar="DIR",
            help="the project, or a directory in it (default: the current one)",
        )
    return parser


def _run_hook(words: list[str]) -> int:
    """The hook path: any failure, imports included, ends in exit code 0."""
    try:
        from live_agent_review import hook, turn_end

        return hook.run(
            sys.stdin,
            sys.stdout,
            codex="--codex" in words,
            as_plugin="--plugin" in words,
            wait=turn_end.parse_limit(words),
        )
    except Exception:
        return 0


def _relay_root(cwd: Path) -> Path:
    """The working copy the relay is installed in: the nearest ancestor of `cwd`
    (itself included) whose `.claude/settings.local.json` holds our hook command;
    without one, the nearest that holds recorded sessions (the plugin leaves no
    entry in settings), else `cwd`. The review reads the files of that root."""
    from live_agent_review.install import MARKER
    from live_agent_review.store import STORE_DIR

    for directory in (cwd, *cwd.parents):
        for path in (".claude/settings.local.json", ".codex/hooks.json"):
            try:
                text = (directory / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if MARKER in text:
                return directory
    for directory in (cwd, *cwd.parents):
        if (directory / STORE_DIR / "sessions").is_dir():
            return directory
    return cwd


def _start(project: Path | None) -> Path:
    """Where a command looks from: `--project` means the top of its git working
    copy, which is where the plugin's hooks work."""
    if project is None:
        return Path.cwd()
    from live_agent_review.plugin import project_root

    return project_root(project.resolve()) or project.resolve()


def _run_review(root: Path, session: str, review_id: str | None) -> int:
    """One review. Asked for by hand it says how it ended: the process the hook
    starts has no one to tell."""
    from live_agent_review import notices, review
    from live_agent_review.store import Store

    if review_id is not None:
        return review.run(root, session, review_id)
    store = Store(root)
    before = len(store.reviews(session))
    code = review.run(root, session)
    if not store.events(session):
        print("nothing recorded for this session, no review was made")
        return code
    mine = [r for r in store.reviews(session)[before:] if r.get("source") == "cli"]
    if not mine:
        print("a review of this session is already running" if code else "no review")
        return code
    for row in mine:
        outcome = row.get("outcome")
        name = row.get("reviewer") or "review"
        if outcome == "ok":
            print(f"{name}: finished, findings: {row.get('findings')}")
        else:
            print(f"{name}: {outcome}, {notices.why(row)}")
    return code


def _run_reviewers(cwd: Path, init: bool) -> int:
    from live_agent_review import reviewers

    root = _relay_root(cwd)
    if init:
        path, created = reviewers.init_sample(root)
        if not created:
            print(f"{path}: already there, left as it is")
            return 0
        print(path)
        for line in reviewers.SAMPLE_NOTES:
            print(line)
        return 0
    problem: str | None = None
    lines: list[str] = []
    warnings: list[str] = []
    try:
        reviewers.check_env()
        found, warnings = reviewers.load_with_warnings(root)
        lines = reviewers.describe(found)
    except reviewers.ConfigError as exc:
        problem = str(exc)
    except OSError as exc:
        problem = f"{exc}"
    print(f"relay root: {root}")
    if root != cwd:
        print(
            f"(taken from the relay install in {root}, not the current directory {cwd})"
        )
    for line in [f"reviewer: {_reviewer_line()}", *lines, *reviewers.help_text(root)]:
        print(line)
    for warning in warnings:
        print(f"warning: {warning}")
    if problem is not None:
        print(f"live-agent-review reviewers: {problem}", file=sys.stderr)
        return 1
    return 0


def _run_choice(start: Path | None, on: bool) -> int:
    """`enable` and `disable` of the Codex plugin; says what follows from it."""
    from live_agent_review import codex, codex_provider, plugin

    try:
        project, path = plugin.choose_codex(start, on)
    except (OSError, ValueError) as exc:
        print(f"live-agent-review: {exc}", file=sys.stderr)
        return 1
    where = f"in {project}" if project else "in every Git project"
    print(f"Codex plugin: {'on' if on else 'off'} {where} (kept in {path})")
    if not on:
        return 0
    codex.prepare_reviewer()
    codex_provider.learn()
    print(f"reviewer: {_reviewer_line()}")
    print(
        "A review sends your prompts, recent activity and the diff there, and is an "
        "extra model call."
    )
    print(f"The plugin must be installed, and its hooks trusted: {HOOK_TRUST}.")
    return 0


def _reviewer_line() -> str:
    """The reviewer's client and, for Codex, where its requests go."""
    from live_agent_review import review, reviewers

    try:
        route = review.reviewer_route()
    except reviewers.ConfigError as exc:
        return f"none can run: {exc}"
    if route is None:
        return "Claude Code, with the account of your `claude`"
    model = f", model {route.model}" if route.custom and route.model else ""
    return f"Codex, provider {route.describe()}{model}"


def _state(root: Path) -> list[str]:
    """What this command can tell about the relay here, and what it cannot."""
    from live_agent_review import codex, plugin, review

    lines = [f"version: {plugin.version()}"]
    chosen = _codex_line(root)
    if chosen:
        lines.append(chosen)
    installed = {
        client: plugin.cli_hooks(root, root, codex=client == "Codex")
        for client in ("Claude Code", "Codex")
    }
    lines += [
        f"hooks for {client}: {path}" for client, path in installed.items() if path
    ]
    by_plugin = chosen is not None and chosen.endswith(" on here")
    if by_plugin or installed["Codex"]:
        lines.append(
            "hook trust: Codex does not tell it to this command. Look there: "
            f"{HOOK_TRUST}"
        )
    elif not installed["Claude Code"]:
        lines.append(
            "hooks: none found here. The Claude Code plugin is not visible to this "
            "command, type /live-agent-review:status in its session"
        )
    if by_plugin and not any(installed.values()):
        # The hook finds the program among its parents, this command cannot.
        os.environ.setdefault(codex.HARNESS_ENV, "codex")
        return [*lines, f"reviewer: {_reviewer_line()}"]
    return [*lines, f"reviewer: {_reviewer_line()}", *_missing(review)]


def _missing(review: Any) -> list[str]:
    from live_agent_review.reviewers import ConfigError

    try:
        missing = review.missing_reviewer()
    except ConfigError:  # `_reviewer_line` says it
        return []
    return [f"warning: no reviews will run: {missing}"] if missing else []


def _codex_line(root: Path) -> str | None:
    """The state of the Codex plugin here, once the user has made a choice."""
    from live_agent_review import codex, plugin

    top = plugin.project_root(root)
    try:
        if top is None or codex.read_scope() is None:
            return None
    except (OSError, ValueError) as exc:
        return f"codex plugin: off, {exc}"
    return f"codex plugin: {'on' if plugin.codex_enabled(top) else 'off'} here"


def _hook_errors(folder: Path) -> list[str]:
    """How often a hook broke in this project: what it saw then is not recorded."""
    from live_agent_review.hook import ERROR_LOG

    try:
        text = (folder / ERROR_LOG).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return []
    except OSError as exc:
        return [f"hook errors: unknown ({exc.__class__.__name__})"]
    lines = text.splitlines()
    if not lines:
        return []
    last = lines[-1].split(" ", 1)[0]
    return [f"hook errors: {len(lines)}, last {last}, see {folder / ERROR_LOG}"]


def _run_status(cwd: Path, by_plugin: bool = False) -> int:
    """The state here, then each recorded session, newest last: its reviews, what
    of them did not reach the worker and what they cost. No text of a finding."""
    from live_agent_review import outcomes
    from live_agent_review.store import Store

    root = _relay_root(cwd)
    store = Store(root)
    print(f"relay root: {root}")
    # The Claude Code plugin has its own lines (`plugin.describe`).
    for line in [f"reviewer: {_reviewer_line()}"] if by_plugin else _state(root):
        print(line)
    for line in _hook_errors(store.root):
        print(line)
    try:
        sessions = sorted(
            (p for p in (store.root / "sessions").iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
        )
    except FileNotFoundError:
        sessions = []
    except OSError as exc:
        print(f"sessions unreadable ({exc.__class__.__name__})")
        return 1
    if not sessions:
        print("no sessions recorded")
        return 0
    for path in sessions:
        name = path.name
        try:
            line = f"{name}: {outcomes.headline(store, name)}"
        except (OSError, ValueError, KeyError) as exc:
            line = f"{name}: unreadable ({exc.__class__.__name__})"
        print(line)
        try:
            for more in outcomes.summary(store, name):
                print(f"  {more}")
        except (OSError, ValueError, KeyError) as exc:
            print(f"  outcomes unreadable ({exc.__class__.__name__})")
    return 0


def _run_usage(cwd: Path, wanted: str | None) -> int:
    from live_agent_review import outcomes, triggers, usage
    from live_agent_review.store import Store

    root = _relay_root(cwd)
    store = Store(root)
    print(f"relay root: {root}")
    print(f"mode: {triggers.load_mode(root).name}")
    try:
        folders = sorted(
            (p for p in (store.root / "sessions").iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
        )
    except OSError:
        folders = []
    names = [p.name for p in folders if p.name.startswith(wanted or "")]
    if not names:
        print("no such session" if wanted else "no sessions recorded")
        return 1 if wanted else 0
    sessions = [(name, store.reviews(name)) for name in names]
    for line in usage.report(sessions, details=wanted is not None):
        print(line)
    if wanted is not None:
        for name in names:
            for line in outcomes.details(store, name):
                print(line)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    words = sys.argv[1:] if argv is None else list(argv)
    if words[:1] == ["hook"]:
        # Before argparse and with light imports: start-up time is hook time.
        return _run_hook(words)
    if words[:1] == ["session-start"]:  # the plugins' hook, not for people
        from live_agent_review import plugin

        if "--codex" in words:
            sys.stdin.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
            return plugin.session_start(sys.stdout, sys.stdin, codex=True)
        return plugin.session_start(sys.stdout)
    args = build_parser().parse_args(words)
    if args.command == "review":
        return _run_review(_start(args.project), args.session, args.review_id)
    if args.command == "install":
        from live_agent_review import install, persist

        if persist.temporary(sys.prefix):
            return persist.install(words, sys.stdout, sys.stderr)
        return install.run(
            Path.cwd(),
            sys.stdout,
            sys.stderr,
            debug=args.debug,
            codex=args.harness == "codex",
        )
    if args.command == "uninstall":
        from live_agent_review import install

        return install.uninstall(Path.cwd(), sys.stdout, sys.stderr)
    if args.command in ("enable", "disable"):
        start = None if args.all_projects else args.project or Path.cwd()
        return _run_choice(start and start.resolve(), args.command == "enable")
    if args.command == "reviewers":
        return _run_reviewers(_start(args.project), args.init)
    if args.command == "usage":
        return _run_usage(_start(args.project), args.session)
    start = _start(args.project)
    if args.plugin:
        from live_agent_review import plugin

        for line in plugin.describe(args.project or start):
            print(line)
    return _run_status(start, args.plugin)


if __name__ == "__main__":
    sys.exit(main())
