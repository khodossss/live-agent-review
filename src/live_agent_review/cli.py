"""Command line: `live-agent-review <command>`."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse


def build_parser() -> argparse.ArgumentParser:
    # Imported here: the `hook` path never builds a parser, and a module of the
    # worker's repo named like a stdlib one must not be reachable from it.
    import argparse

    parser = argparse.ArgumentParser(prog="live-agent-review", description=__doc__)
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
        help="keep the redacted request of each review in .live-agent-review "
        "(a plain install turns it off)",
    )
    commands.add_parser(
        "uninstall", help="take the hooks out of this repo, keep everything else"
    )
    commands.add_parser("status", help="show sessions, events and findings")
    usage_cmd = commands.add_parser(
        "usage", help="show the tokens and dollars the reviewer spent"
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
    return parser


def _run_hook(codex: bool = False) -> int:
    """The hook path: any failure, imports included, ends in exit code 0."""
    try:
        from live_agent_review import hook

        return hook.run(sys.stdin, sys.stdout, codex=codex)
    except Exception:
        return 0


def _relay_root(cwd: Path) -> Path:
    """The working copy the relay is installed in: the nearest ancestor of `cwd`
    (itself included) whose `.claude/settings.local.json` holds our hook command;
    `cwd` when there is none. The review reads the files of that root."""
    from live_agent_review.install import MARKER

    for directory in (cwd, *cwd.parents):
        for path in (".claude/settings.local.json", ".codex/hooks.json"):
            try:
                text = (directory / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if MARKER in text:
                return directory
    return cwd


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
    for line in [*lines, *reviewers.help_text(root)]:
        print(line)
    for warning in warnings:
        print(f"warning: {warning}")
    if problem is not None:
        print(f"live-agent-review reviewers: {problem}", file=sys.stderr)
        return 1
    return 0


def _run_status(cwd: Path) -> int:
    """One line per recorded session, newest last: counts only, no content."""
    from live_agent_review.store import Store

    root = _relay_root(cwd)
    store = Store(root)
    print(f"relay root: {root}")
    try:
        sessions = sorted(
            (p for p in (store.root / "sessions").iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
        )
    except OSError:
        sessions = []
    if not sessions:
        print("no sessions recorded")
        return 0
    for path in sessions:
        name = path.name
        try:
            findings = store.findings(name)
            line = (
                f"{name}: events {len(store.events(name))}, "
                f"reviews {len(store.reviews(name))}, findings {len(findings)}, "
                f"with an outcome {len(store.delivery_ids(name))}"
            )
        except (OSError, ValueError, KeyError) as exc:
            line = f"{name}: unreadable ({exc.__class__.__name__})"
        print(line)
    return 0


def _run_usage(cwd: Path, wanted: str | None) -> int:
    from live_agent_review import triggers, usage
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
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    words = sys.argv[1:] if argv is None else list(argv)
    if words[:1] == ["hook"]:
        # Before argparse and with light imports: start-up time is hook time.
        return _run_hook("--codex" in words)
    args = build_parser().parse_args(words)
    if args.command == "review":
        from live_agent_review import review

        return review.run(Path.cwd(), args.session, args.review_id)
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
    if args.command == "reviewers":
        return _run_reviewers(Path.cwd(), args.init)
    if args.command == "usage":
        return _run_usage(Path.cwd(), args.session)
    return _run_status(Path.cwd())


if __name__ == "__main__":
    sys.exit(main())
