"""Turn a harness hook payload into a journal `Event`.

Rule (owner's decision): the journal keeps references and outcomes, not
content. Whatever is not listed here never reaches the event: no tool output,
no file bodies, no edited strings, no subagent prompts, no URL query strings.
Free text that is kept (prompt, command, intent texts, errors, final message)
passes `redact` first; the user's prompt is redacted but kept whole.

A shell command is kept from its start, up to `TAIL_CHARS`, with the bodies cut
out first (`strip_bodies`): a heredoc or PowerShell here-string body and a
multi-line quoted literal of `QUOTED_BODY_CHARS` or more characters (`node -e
"..."`, `printf '...' > f`) become a label with the line and character count,
so the text of a file the command creates is not journaled. What stays: the
words around the body (`EOF`, `&& pytest`), short literals, and a long text on
one line (`echo 'long line' > f` is kept up to the limit).

Invariants:
- unknown payload fields are ignored and any missing field except
  `hook_event_name` and `session_id` is tolerated; a value of an unexpected
  type is skipped, never an error;
- redaction runs before the final cut, so a secret cannot survive as half a
  token at the cut; before redaction a very long text is pre-trimmed to
  `PRETRIM_CHARS` from the kept end, so call time does not grow with the size
  of tool output;
- a cut is marked in the text itself: `[…cut N chars…]`;
- nothing here prints or touches the disk.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Mapping
from typing import Any

from live_agent_review.models import Event, EventType
from live_agent_review.redact import redact

# The tail of an error or message must hold a failed-test summary and the last
# traceback.
TAIL_CHARS = 4000
# An intent text is one or two sentences.
INTENT_CHARS = 500
# Ceiling of regex work per text: call time must not depend on output size.
PRETRIM_CHARS = 64_000
# A multi-line quoted literal at least this long is a body, not an argument.
QUOTED_BODY_CHARS = 200
# A plan longer than this is not worth journaling item by item.
MAX_TODOS = 50

_EVENT_TYPES = {
    "UserPromptSubmit": EventType.PROMPT_SUBMITTED,
    "PostToolUse": EventType.TOOL_COMPLETED,
    "PostToolUseFailure": EventType.TOOL_FAILED,
    "Stop": EventType.TURN_FINISHED,
}
_SHELL_TOOLS = frozenset({"Bash", "PowerShell"})
_EXIT_CODE = re.compile(r"Exit code (-?\d+)")
_COUNTERS = {
    "Grep": ("numFiles", "numLines", "numMatches"),
    "Glob": ("numFiles",),
}
SECRET_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "*.env",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    "credentials*",
    "secrets*",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".pgpass",
    ".git-credentials",
    ".htpasswd",
    "*.jks",
    "*.keystore",
    "*.tfvars",
)
_SECRET_RE: re.Pattern[str] | None = None  # built on first use
_NOT_SECRET_FILES = frozenset({".env.example", ".env.sample", ".env.template"})
_WORD_SPLIT = re.compile(r"[\s\"'=<>|;&()]+")
_SEGMENT_SPLIT = re.compile(r"[;&|\n]+")
# PowerShell's environment drive as a listing: `Get-ChildItem Env:`, `dir env:`,
# `ls env:*`. `$env:NAME` and `${env:NAME}` (one variable, often an assignment
# before a command) do not match: `$` and `{` before `env:` exclude them.
_ENV_DRIVE = re.compile(r"(?<![\w${])env:", re.IGNORECASE)


def _cut_marker(count: int) -> str:
    return f"[…cut {count} chars…]"


def _limit(text: str, limit: int, *, keep_end: bool) -> str:
    """Redact, then cut to `limit` chars (marker included) keeping an end."""
    pre = max(0, len(text) - PRETRIM_CHARS)
    if pre:
        text = text[-PRETRIM_CHARS:] if keep_end else text[:PRETRIM_CHARS]
    text = redact(text)
    if not pre and len(text) <= limit:
        return text
    # Reserve room for the marker at its widest, so the result fits `limit`.
    keep = min(len(text), max(0, limit - len(_cut_marker(pre + len(text)))))
    marker = _cut_marker(pre + len(text) - keep)
    if keep_end:
        return marker + text[len(text) - keep :]
    return text[:keep] + marker


class _Edit:
    """Output of one scan: the text with some spans replaced, built once."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.parts: list[str] = []
        self.done = 0  # text before this index is already in `parts`

    def replace(self, start: int, end: int, label: str) -> None:
        self.parts.append(self.text[self.done : start])
        self.parts.append(label)
        self.done = end

    def result(self) -> str:
        return "".join(self.parts) + self.text[self.done :]


def _body_label(kind: str, body: str) -> str:
    return f"[{kind} body: {body.count(chr(10)) + 1} lines, {len(body)} chars]"


def _quoted(edit: _Edit, start: int, opened: int, end: int, closed: bool) -> None:
    """The literal `text[start:end]` (its opening mark is `opened` chars long):
    long and multi-line, it becomes a label."""
    literal = edit.text[start:end]
    if len(literal) < QUOTED_BODY_CHARS or "\n" not in literal:
        return
    inner = edit.text[start + opened : end - 1 if closed else end]
    label = f"[quoted text: {inner.count(chr(10)) + 1} lines, {len(inner)} chars]"
    edit.replace(start + opened, end - 1 if closed else end, label)


def _heredoc_delimiter(text: str, at: int) -> tuple[bool, str, int] | None:
    """(strip tabs, delimiter, end) of the operator `<<` at `at`, or None."""
    n = len(text)
    i = at + 2
    dash = i < n and text[i] == "-"
    i += dash
    while i < n and text[i] in " \t":
        i += 1
    if i >= n:
        return None
    if text[i] in "'\"":
        close = text.find(text[i], i + 1)
        if close < 0 or "\n" in text[i:close]:
            return None
        return dash, text[i + 1 : close], close + 1
    if text[i] == "\\":
        i += 1
    start = i
    while i < n and (text[i].isalnum() or text[i] == "_"):
        i += 1
    return (dash, text[start:i], i) if i > start else None


def _heredoc_bodies(edit: _Edit, pending: list[tuple[bool, str]], at: int) -> int:
    """Cut the bodies of `pending` heredocs that start at `at`, the first
    character after a line end; return where scanning goes on."""
    text, n = edit.text, len(edit.text)
    for dash, delimiter in pending:
        start = at
        closed = False
        while at < n:
            stop = text.find("\n", at)
            line = text[at : n if stop < 0 else stop].rstrip("\r")
            if (line.lstrip("\t") if dash else line) == delimiter:
                closed = True
                break
            at = n if stop < 0 else stop + 1
        body = text[start : at - 1 if closed and at > start else at]
        if body:
            edit.replace(
                start, at, _body_label("heredoc", body) + ("\n" if closed else "")
            )
        if closed:
            stop = text.find("\n", at)
            at = n if stop < 0 else stop + 1
    return at


def _scan_bash(text: str) -> str:
    edit = _Edit(text)
    n = len(text)
    pending: list[tuple[bool, str]] = []
    word_start = True
    i = 0
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            word_start = False
        elif c == "#" and word_start:
            stop = text.find("\n", i)
            i = n if stop < 0 else stop
        elif c == "'" or (c == "$" and text.startswith("$'", i)):
            opened = 1 if c == "'" else 2
            j = i + opened
            if opened == 2:  # `$'...'` takes backslash escapes
                while j < n and text[j] != "'":
                    j += 2 if text[j] == "\\" else 1
            else:
                close = text.find("'", j)
                j = n if close < 0 else close
            closed = j < n
            end = min(j + 1, n)
            _quoted(edit, i, opened, end, closed)
            i, word_start = end, False
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            closed = j < n
            end = min(j + 1, n)
            _quoted(edit, i, 1, end, closed)
            i, word_start = end, False
        elif text.startswith("$((", i):
            close = text.find("))", i + 3)
            i = n if close < 0 else close + 2
            word_start = False
        elif text.startswith("<<<", i):
            i += 3
            word_start = False
        elif text.startswith("<<", i):
            found = _heredoc_delimiter(text, i)
            if found is None:
                i += 2
            else:
                pending.append((found[0], found[1]))
                i = found[2]
            word_start = False
        elif c == "\n":
            i += 1
            word_start = True
            if pending:
                i = _heredoc_bodies(edit, pending, i)
                pending = []
        else:
            word_start = c in " \t;&|("
            i += 1
    return edit.result()


def _scan_powershell(text: str) -> str:
    edit = _Edit(text)
    n = len(text)
    word_start = True
    i = 0
    while i < n:
        c = text[i]
        if c == "#" and word_start:
            stop = text.find("\n", i)
            i = n if stop < 0 else stop
        elif text.startswith("<#", i):
            close = text.find("#>", i + 2)
            i = n if close < 0 else close + 2
            word_start = True
        elif c == "@" and i + 1 < n and text[i + 1] in "'\"" and _here_open(text, i):
            i = _here_string(edit, i)
            word_start = False
        elif c == "'":
            j = i + 1
            while j < n:
                if text[j] == "'":
                    if text.startswith("''", j):
                        j += 2
                        continue
                    break
                j += 1
            end = min(j + 1, n)
            _quoted(edit, i, 1, end, j < n)
            i, word_start = end, False
        elif c == '"':
            j = i + 1
            while j < n:
                if text[j] == "`":
                    j += 2
                    continue
                if text[j] == '"':
                    if text.startswith('""', j):
                        j += 2
                        continue
                    break
                j += 1
            end = min(j + 1, n)
            _quoted(edit, i, 1, end, j < n)
            i, word_start = end, False
        elif c == "`":
            i += 2
            word_start = False
        else:
            word_start = c in " \t\r\n;&|({"
            i += 1
    return edit.result()


def _here_open(text: str, at: int) -> bool:
    """`@'` or `@"` followed by the end of its line."""
    rest = text[at + 2 : at + 4]
    return rest.startswith("\n") or rest.startswith("\r\n") or at + 2 >= len(text)


def _here_string(edit: _Edit, at: int) -> int:
    """Cut the body of the here-string opened at `at`; return the next index."""
    text, n = edit.text, len(edit.text)
    mark = text[at + 1] + "@"
    stop = text.find("\n", at)
    if stop < 0:
        return n
    start = stop + 1
    # The closing mark is at the start of a line: search from the line end before.
    close = text.find("\n" + mark, stop)
    if close < 0:
        if start < n:
            edit.replace(start, n, _body_label("here-string", text[start:]))
        return n
    if close >= start:
        edit.replace(start, close, _body_label("here-string", text[start:close]))
    return close + 1 + len(mark)


def strip_bodies(command: str, shell: str = "bash") -> str:
    """The command without the text of files it creates: heredoc bodies,
    PowerShell here-string bodies (the delimiter lines stay) and long
    multi-line quoted literals are replaced by a label with their size.

    One left-to-right scan that knows the quoting of `shell` (`bash` or
    `powershell`), so an apostrophe in a comment, a `<<` inside quotes or in
    `$(( ))`, or a backslash before a closing quote do not move a body's edge.
    Linear in the text (cut to `PRETRIM_CHARS` first)."""
    text = command[:PRETRIM_CHARS]
    return _scan_powershell(text) if shell == "powershell" else _scan_bash(text)


def _tail(text: str) -> str:
    return _limit(text, TAIL_CHARS, keep_end=True)


def _head(text: str, limit: int) -> str:
    return _limit(text, limit, keep_end=False)


def _intent(text: str) -> str:
    return _head(text, INTENT_CHARS)


def _str(source: Mapping[str, Any], key: str) -> str | None:
    value = source.get(key)
    return value if isinstance(value, str) else None


def _num(source: Mapping[str, Any], key: str) -> int | float | None:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


def _flag(source: Mapping[str, Any], key: str) -> bool | None:
    value = source.get(key)
    return value if isinstance(value, bool) else None


def _lines(text: str) -> int:
    return text.count("\n") + 1 if text else 0


def _put(target: dict[str, Any], key: str, value: Any) -> None:
    if value is not None:
        target[key] = value


def _keep(
    out: dict[str, Any],
    source: Mapping[str, Any],
    strs: tuple[str, ...] = (),
    nums: tuple[str, ...] = (),
    flags: tuple[str, ...] = (),
) -> None:
    for key in strs:
        _put(out, key, _str(source, key))
    for key in nums:
        _put(out, key, _num(source, key))
    for key in flags:
        _put(out, key, _flag(source, key))


def _tool_input(
    tool: str, tool_input: Mapping[str, Any], response: Any
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if tool == "Read":
        _keep(out, tool_input, strs=("file_path",), nums=("offset", "limit"))
    elif tool == "Edit":
        _keep(out, tool_input, strs=("file_path",), flags=("replace_all",))
        for src, key in (("old_string", "old_lines"), ("new_string", "new_lines")):
            text = _str(tool_input, src)
            if text is not None:
                out[key] = _lines(text)
    elif tool == "Write":
        _keep(out, tool_input, strs=("file_path",))
        content = _str(tool_input, "content")
        if content is not None:
            out["lines"], out["chars"] = _lines(content), len(content)
    elif tool == "NotebookEdit":
        _keep(out, tool_input, strs=("notebook_path", "cell_id", "edit_mode"))
        source = _str(tool_input, "new_source")
        if source is not None:
            out["lines"] = _lines(source)
    elif tool in _SHELL_TOOLS:
        command = _str(tool_input, "command")
        if command is not None:
            shell = "powershell" if tool == "PowerShell" else "bash"
            out["command"] = _head(strip_bodies(command, shell), TAIL_CHARS)
        description = _str(tool_input, "description")
        if description is not None:
            out["description"] = _intent(description)
        _keep(out, tool_input, flags=("run_in_background",))
    elif tool in _COUNTERS:
        pattern = _str(tool_input, "pattern")
        if pattern is not None:
            out["pattern"] = _intent(pattern)
        _keep(out, tool_input, strs=("path", "glob") if tool == "Grep" else ("path",))
        if isinstance(response, Mapping):
            result = {
                key: response[key]
                for key in _COUNTERS[tool]
                if isinstance(response.get(key), int)
                and not isinstance(response.get(key), bool)
            }
            if result:
                out["result"] = result
    elif tool == "WebFetch":
        url = _str(tool_input, "url")
        if url is not None:
            out["url"] = _intent(re.split(r"[?#]", url, maxsplit=1)[0])
    elif tool == "WebSearch":
        query = _str(tool_input, "query")
        if query is not None:
            out["query"] = _intent(query)
    elif tool in ("Agent", "Task"):
        _keep(out, tool_input, strs=("subagent_type",))
        description = _str(tool_input, "description")
        if description is not None:
            out["description"] = _intent(description)
    elif tool == "TodoWrite":
        todos = tool_input.get("todos")
        if isinstance(todos, list):
            items: list[dict[str, Any]] = []
            for todo in todos[:MAX_TODOS]:
                if not isinstance(todo, Mapping):
                    continue
                item: dict[str, Any] = {}
                content = _str(todo, "content")
                if content is not None:
                    item["content"] = _intent(content)
                _put(item, "status", _str(todo, "status"))
                items.append(item)
            out["todos"] = items
    return out


def is_secret_file(name: str) -> bool:
    """Whether a file name (last path component) looks like a secrets file.

    Public: review keeps such files out of the diff, the fingerprints and the
    reader list, and does not let the reviewer open them.
    """
    global _SECRET_RE
    name = name.lower()
    if not name or name in _NOT_SECRET_FILES:
        return False
    if _SECRET_RE is None:
        import fnmatch  # only on failure paths: keep it off the hot start-up path

        _SECRET_RE = re.compile(
            "|".join(fnmatch.translate(p) for p in SECRET_FILE_PATTERNS)
        )
    return _SECRET_RE.match(name) is not None


def _last_component(path: str) -> str:
    return re.split(r"[/\\]", path)[-1]


def _points_at_secret_file(tool: str, tool_input: Mapping[str, Any]) -> bool:
    for key in ("file_path", "path", "notebook_path"):
        value = _str(tool_input, key)
        if value is not None and is_secret_file(_last_component(value)):
            return True
    command = _str(tool_input, "command")
    if tool in _SHELL_TOOLS and command is not None:
        for word in _WORD_SPLIT.split(command):
            name = _last_component(word).lower()
            if name == "printenv" or is_secret_file(name):
                return True
        # Environment dumps. Residual risk, named and accepted: shell patterns
        # (`cat .e?v`, `cat {.env,}`, `cat \`echo .env\``) are not recognised,
        # and neither is reading one variable (`echo $env:TOKEN`).
        if _ENV_DRIVE.search(command):
            return True
        for segment in _SEGMENT_SPLIT.split(command):
            if segment.strip().lower() in ("env", "set"):
                return True
    return False


def event_from_payload(payload: Mapping[str, Any]) -> Event | None:
    """Journal event for a hook payload, or None if it is not one we record."""
    name = payload.get("hook_event_name")
    session_id = payload.get("session_id")
    event_type = _EVENT_TYPES.get(name) if isinstance(name, str) else None
    if event_type is None or not isinstance(session_id, str):
        return None

    data: dict[str, Any] = {}
    _keep(data, payload, strs=("prompt_id", "agent_id", "agent_type"))
    raw_input = payload.get("tool_input")
    tool_input: Mapping[str, Any] = raw_input if isinstance(raw_input, Mapping) else {}
    tool = _str(payload, "tool_name") or ""

    if event_type is EventType.PROMPT_SUBMITTED:
        prompt = _str(payload, "prompt")
        if prompt is not None:
            data["prompt"] = redact(prompt)
    elif event_type in (EventType.TOOL_COMPLETED, EventType.TOOL_FAILED):
        _put(data, "tool", _str(payload, "tool_name"))
        _keep(data, payload, strs=("tool_use_id",), nums=("duration_ms",))
        response = payload.get("tool_response")
        if event_type is EventType.TOOL_COMPLETED:
            if tool in _SHELL_TOOLS and isinstance(response, Mapping):
                _put(data, "interrupted", _flag(response, "interrupted"))
        else:
            _put(data, "is_interrupt", _flag(payload, "is_interrupt"))
            error = _str(payload, "error")
            if error is not None:
                match = _EXIT_CODE.match(error)
                if tool in _SHELL_TOOLS and match:
                    data["exit_code"] = int(match.group(1))
                if _points_at_secret_file(tool, tool_input):
                    data["error_omitted"] = "sensitive_path"
                elif error:
                    data["error"] = _tail(error)
        data["input"] = _tool_input(
            tool,
            tool_input,
            response if event_type is EventType.TOOL_COMPLETED else None,
        )
    else:
        _put(data, "stop_hook_active", _flag(payload, "stop_hook_active"))
        message = _str(payload, "last_assistant_message")
        if message is not None and message.strip():
            data["message"] = _tail(message)

    return Event(
        id=uuid.uuid4().hex,
        session_id=session_id,
        type=event_type,
        ts=time.time(),
        data=data,
    )
