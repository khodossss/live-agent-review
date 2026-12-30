"""Entry point the worker harness calls on its hook events.

One synchronous call per event does three things, in this order:
1. capture: turn the harness payload (stdin JSON) into an `Event`, store it.
   After a shell call (`Bash`, `PowerShell`, completed or failed) the working
   copy of the payload's `cwd` is snapshotted, and so are the linked copies of
   the same repository that the call's command (the whole `tool_input.command`)
   or an earlier command of the session named by path (`worktree.observe`: one
   `git status` per copy, a second git call only when its HEAD moved). The
   event gets `changed_files` (absolute paths), `changed_files_cut` (how many
   more) and `worktree_error`, each only when it has a value; after an Edit,
   Write or NotebookEdit the file's new stat goes into the snapshot
   (`worktree.note_edit`, no git), so the next shell call does not report it
   again. A snapshot that raises leaves `worktree_error: error:<type>` and the
   event is still stored. At a user request the snapshots are only taken
   (`worktree.baseline`: `cwd` and the named copies), so that earlier changes
   are not put on the next shell call. The index of the worker's repo is never
   changed (`GIT_OPTIONAL_LOCKS=0`), and all git calls of a snapshot share one
   second;
2. trigger: ask `triggers` whether a review is due and, if so, start
   `live-agent-review review` as a detached process, never waiting for it (the
   decision reads the review lock and `reviews.jsonl` first and the journal only
   when no review is running; see `triggers`);
   At the end of a turn in a session nobody attends the hook then waits for the
   running review, within the limit its command names (`wait`, see `turn_end`);
3. deliver: let `delivery` settle earlier printings by the session file the
   payload names (`transcript_path`: was the output shown or dropped by the
   harness?), then ask which stored findings belong to this boundary, claim
   them and print the harness output (stdout JSON, `additionalContext` of this
   hook event) when some are to be shown. Only a finished tool call and a turn
   end that was not already held (or that `turn_end` lets hold again) are
   boundaries (see `delivery`); a prompt prints nothing, except for Codex a
   line for the user when no review can run because the provider of the session
   is not certain (`_codex_warning`). A call that has nothing for the agent may
   tell the user, once per reason, that the last review failed (`notices`).

Invariants:
- the hook never breaks or slows the worker: any failure ends in exit code 0
  with empty stderr, and the call returns in well under a second, but for the
  bounded wait of `turn_end`, where no person is delayed; stdout holds
  one JSON object only when delivery printed it, and nothing on a failure
  before that point;
  one `try/except Exception` wraps the whole body, so steps added later are
  covered without their own guard;
- a refusal is not lost silently: one line (time, event name, exception type,
  redacted message of at most `ERROR_MESSAGE_CHARS`) is appended to
  `<root>/.live-agent-review/hook-errors.log`; that attempt is itself guarded and
  silent. No part of the input beyond that message goes there. The root is
  known from `CLAUDE_PROJECT_DIR` or, once the input parsed, from its `cwd`;
  input that does not parse, with no `CLAUDE_PROJECT_DIR`, leaves no trace;
- a slow call is not lost silently either: when the work inside the process
  took `SLOW_HOOK_SECONDS` or more, the wait of `turn_end` left out, one line
  (time, event name, tool or `-`, `total=<s>s`, `snapshot=<s>s`) is appended to
  `<root>/.live-agent-review/hook-slow.log`, guarded and silent like the error
  line; no part of the input goes there. A process the harness kills on its
  timeout writes nothing: the lines show how near the calls come to that limit,
  not the killed ones;
- inside a reviewer session the hook does nothing (`REVIEWER_ENV` is set), so a
  Claude Code reviewer cannot review itself recursively;
- as the plugin's hook (`as_plugin`) it works at the top of the git working copy,
  and does nothing outside of one or beside living hooks of `install` (see
  `plugin`);
- imports stay light: process start-up is part of the hook's call time.

Edge of observation: a tool call denied by permissions is shown by the harness
through no event, so the journal cannot see it; the assistant's text arrives
only on Stop.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, TextIO

from live_agent_review import (
    capture,
    delivery,
    models,
    notices,
    plugin,
    redact,
    triggers,
    turn_end,
    worktree,
)
from live_agent_review.store import STORE_DIR, Store, append_bytes

REVIEWER_ENV = models.REVIEWER_ENV
PROJECT_DIR_ENV = "CLAUDE_PROJECT_DIR"
ERROR_LOG = "hook-errors.log"
# One or two lines of exception text are enough to tell what went wrong.
ERROR_MESSAGE_CHARS = 500
SLOW_LOG = "hook-slow.log"
# In-process seconds past which a call leaves a line in `SLOW_LOG`. The harness
# kills the hook at `install.HOOK_TIMEOUT_SECONDS` (10 s) counted from process
# start, and the interpreter's start-up (0.2 s calm, near 1 s under load) is not
# seen from inside; a calm call takes about 0.15 s in process. One second is the
# whole snapshot budget: a call past it has spent its margin, and the spread of
# such lines shows how near the hook comes to being killed.
SLOW_HOOK_SECONDS = 1.0


def _utf8(stream: TextIO) -> None:
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="replace")


def _repo_root(payload: dict[str, Any]) -> Path:
    """The worker repo: env var, else the nearest `.git` above `cwd`, else `cwd`."""
    project = os.environ.get(PROJECT_DIR_ENV)
    if project:
        return Path(project)
    cwd = payload.get("cwd")
    start = Path(cwd) if isinstance(cwd, str) and cwd else Path.cwd()
    for candidate in (start, *start.parents):
        if (candidate / ".git").exists():
            return candidate
    return start


def _log_failure(root: Path | None, event_name: str | None, exc: Exception) -> None:
    try:
        if root is None:
            return
        from datetime import UTC, datetime  # only on failure: keep start-up light

        message = redact.redact(" ".join(str(exc).split()))[:ERROR_MESSAGE_CHARS]
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        line = f"{stamp} {event_name or '-'} {type(exc).__name__}: {message}\n"
        log = root / STORE_DIR / ERROR_LOG
        log.parent.mkdir(parents=True, exist_ok=True)
        append_bytes(log, line.encode("utf-8"))
    except Exception:
        return


def _log_slow(
    root: Path | None,
    event_name: str | None,
    tool: str | None,
    total: float,
    snapshot: float,
) -> None:
    try:
        if root is None or total < SLOW_HOOK_SECONDS:
            return
        from datetime import UTC, datetime  # only when slow: keep start-up light

        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        line = (
            f"{stamp} {event_name or '-'} {tool or '-'} "
            f"total={total:.3f}s snapshot={snapshot:.3f}s\n"
        )
        log = root / STORE_DIR / SLOW_LOG
        log.parent.mkdir(parents=True, exist_ok=True)
        append_bytes(log, line.encode("utf-8"))
    except Exception:
        return


def _snapshot(
    store: Store, root: Path, payload: dict[str, Any], event: models.Event
) -> None:
    """Working-copy snapshot for this event (see the module docstring); fills
    `event.data` for a shell call."""
    kind = event.type
    if kind is models.EventType.PROMPT_SUBMITTED:
        worktree.baseline(store, event.session_id, _cwd(payload, root), now=event.ts)
        return
    if (
        kind is models.EventType.TOOL_COMPLETED
        and event.data.get("tool") in triggers.CODE_EDIT_TOOLS
    ):
        named = triggers.edited_path(event)
        if named:
            path = Path(named)
            cwd = _cwd(payload, root)
            worktree.note_edit(
                store, event.session_id, path if path.is_absolute() else cwd / path
            )
        return
    if (
        kind not in (models.EventType.TOOL_COMPLETED, models.EventType.TOOL_FAILED)
        or event.data.get("tool") not in triggers.SHELL_TOOLS
    ):
        return
    duration = payload.get("duration_ms")
    seconds = (
        duration / 1000
        if isinstance(duration, int | float) and not isinstance(duration, bool)
        else None
    )
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    seen = worktree.observe(
        store,
        event.session_id,
        _cwd(payload, root),
        now=event.ts,
        call_seconds=seconds,
        command=command if isinstance(command, str) else None,
    )
    if seen is None:
        return
    if seen.changed:
        event.data["changed_files"] = [str(p) for p in seen.changed]
    if seen.cut > 0:
        event.data["changed_files_cut"] = seen.cut
    if seen.error:
        event.data["worktree_error"] = seen.error


def _cwd(payload: dict[str, Any], root: Path) -> Path:
    cwd = payload.get("cwd")
    return Path(cwd) if isinstance(cwd, str) and cwd else root


def _codex_input(payload: dict[str, Any]) -> None:
    """Allow only command text from Codex tools. Never retain patch or MCP data."""
    payload["prompt_id"] = payload.get("turn_id")
    payload.pop("tool_response", None)
    raw = payload.pop("tool_input", None)
    if payload.get("tool_name") == "Bash":
        if sys.platform == "win32":
            payload["tool_name"] = "PowerShell"
        if isinstance(raw, dict) and isinstance(raw.get("command"), str):
            payload["tool_input"] = {"command": raw["command"]}


def _remember_worker(store: Store, session_id: str, payload: dict[str, Any]) -> None:
    """Which model and provider this session of Codex uses, for the reviewer (see
    `codex_provider`). Once per turn, because it asks the system about the parent:
    at the prompt, or at the first event seen of a turn, when the plugin was turned
    on in the middle of it."""
    from live_agent_review import codex, codex_provider

    folder = store.session_dir(session_id)
    if payload.get("hook_event_name") == "UserPromptSubmit" or (
        not codex_provider.remembers(folder, payload.get("turn_id"))
    ):
        worker = codex.worker_info(payload)
        codex_provider.remember(folder, worker)
        codex_provider.pin(folder, worker)


def _codex_warning(store: Store, session_id: str) -> str | None:
    """Why this session of Codex gets no review, when that is about its provider.
    Said at a prompt, once: the start of the session cannot know all of it yet."""
    from live_agent_review import codex, codex_provider, reviewers

    if os.environ.get(codex.HARNESS_ENV) != "codex":
        return None
    folder = store.session_dir(session_id)
    try:
        worker = codex_provider.recall(folder)
        codex_provider.resolve_session(folder, worker or {}, starting=True)
    except reviewers.ConfigError as exc:
        reason = notices.brief(exc)
        if notices.first_time(folder, reason):
            return f"Live Agent Review: no reviews will run: {reason}"
    return None


def run(
    stdin: TextIO,
    stdout: TextIO,
    *,
    codex: bool = False,
    as_plugin: bool = False,
    wait: float | None = None,
) -> int:
    started = time.perf_counter()
    root: Path | None = None
    event_name: str | None = None
    tool: str | None = None
    snapshot_seconds = 0.0
    waited = 0.0
    try:
        if os.environ.get(REVIEWER_ENV):
            return 0
        _utf8(stdin)
        _utf8(stdout)
        project = os.environ.get(PROJECT_DIR_ENV)
        if not as_plugin:
            root = Path(project) if project else None
        payload = plugin.read_input(stdin)
        if not isinstance(payload, dict):
            raise ValueError("hook input is not a JSON object")
        if as_plugin:
            start = plugin.start_dir(payload.get("cwd"), codex=codex)
            root = plugin.active_root(start, codex=codex)
            if root is None:
                return 0
            if codex:
                from live_agent_review import codex as codex_harness

                codex_harness.prepare_reviewer()
            plugin.keep_out_of_git(root)
        name = payload.get("hook_event_name")
        event_name = name if isinstance(name, str) else None
        if codex:
            _codex_input(payload)
        event = capture.event_from_payload(payload)
        if event is None:
            return 0
        if codex and event_name == "PostToolUse":
            event.data["outcome_unknown"] = True
        named_tool = event.data.get("tool")
        tool = named_tool if isinstance(named_tool, str) else None
        if root is None or not as_plugin:
            root = _repo_root(payload)
        store = Store(root)
        if codex:
            _remember_worker(store, event.session_id, payload)
        snapshot_start = time.perf_counter()
        try:
            _snapshot(store, root, payload, event)
        except Exception as exc:  # a failed snapshot never costs the event
            event.data["worktree_error"] = f"error:{type(exc).__name__}"
        snapshot_seconds = time.perf_counter() - snapshot_start
        store.append_event(event)
        # Next steps go here, in this order, each inside this one guard:
        #   1. trigger: decide whether a review is due and start it;
        named = payload.get("transcript_path")
        transcript = Path(named) if isinstance(named, str) and named else None
        ending: turn_end.Wait | None = None
        if (
            wait is not None
            and event_name == "Stop"
            and not os.environ.get(delivery.NO_DELIVERY_ENV)
            and turn_end.unattended(transcript, codex)
        ):
            ending = turn_end.wait(store, event, wait, started)
            waited = ending.waited
            if ending.error is not None:
                _log_failure(root, event_name, ending.error)
        elif not turn_end.spent(store, event):
            triggers.maybe_start_review(store, event.session_id, event)
        #   2. deliver: judge and claim the findings of this boundary and print
        #      the harness output (see `delivery`).
        output = delivery.deliver(
            store,
            root,
            event,
            event_name or "",
            transcript,
            again=ending is not None and ending.boundary,
        )
        if ending is not None:
            turn_end.record(store, event, ending, held=output is not None)
        if codex and event.type is models.EventType.PROMPT_SUBMITTED and output is None:
            warning = _codex_warning(store, event.session_id)
            output = {"systemMessage": warning} if warning else None
        if output is None:
            failed = notices.failure(store, event)
            output = {"systemMessage": failed} if failed else None
        if output is not None:
            if codex and event_name == "Stop" and "hookSpecificOutput" in output:
                output = {
                    "decision": "block",
                    "reason": output["hookSpecificOutput"]["additionalContext"],
                }
            stdout.write(json.dumps(output, ensure_ascii=False))
            stdout.flush()
        return 0
    except Exception as exc:
        _log_failure(root, event_name, exc)
        return 0
    finally:
        _log_slow(
            root,
            event_name,
            tool,
            time.perf_counter() - started - waited,
            snapshot_seconds,
        )
