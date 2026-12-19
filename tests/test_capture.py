from __future__ import annotations

import json
from typing import Any

import pytest

from live_agent_review.capture import event_from_payload
from live_agent_review.models import EventType

SENT = "ZZSENTINELZZ"


def payload(name: str, **fields: Any) -> dict[str, Any]:
    return {
        "hook_event_name": name,
        "session_id": "sess-1",
        "transcript_path": f"C:/t/{SENT}.jsonl",
        "cwd": "C:/repo",
        **fields,
    }


def data_of(name: str, **fields: Any) -> dict[str, Any]:
    event = event_from_payload(payload(name, **fields))
    assert event is not None
    return event.data


def tool_completed(
    tool: str, tool_input: dict[str, Any], response: Any = None
) -> dict[str, Any]:
    return data_of(
        "PostToolUse",
        tool_name=tool,
        tool_use_id="tu1",
        tool_input=tool_input,
        tool_response=response,
        duration_ms=12,
    )


def test_prompt_submitted() -> None:
    event = event_from_payload(
        payload(
            "UserPromptSubmit",
            prompt="сделай это",
            prompt_id="p1",
            agent_id="a1",
            agent_type="main",
            permission_mode="plan",
            model="x",
        )
    )
    assert event is not None
    assert event.type is EventType.PROMPT_SUBMITTED
    assert event.session_id == "sess-1"
    assert len(event.id) == 32 and event.ts > 0
    assert event.data == {
        "prompt": "сделай это",
        "prompt_id": "p1",
        "agent_id": "a1",
        "agent_type": "main",
    }


def test_prompt_is_redacted_but_not_cut() -> None:
    long_tail = "слово " * 5000
    data = data_of("UserPromptSubmit", prompt=f"API_TOKEN=abc123 start {long_tail}")
    assert data["prompt"] == f"API_TOKEN=[redacted:secret] start {long_tail}"


def test_tool_completed_fields() -> None:
    event = event_from_payload(
        payload(
            "PostToolUse",
            tool_name="Bash",
            tool_use_id="tu1",
            duration_ms=40,
            tool_input={"command": "ls", "description": "list", "timeout": 5},
            tool_response={"stdout": SENT, "stderr": SENT, "interrupted": True},
        )
    )
    assert event is not None
    assert event.type is EventType.TOOL_COMPLETED
    assert event.data == {
        "tool": "Bash",
        "tool_use_id": "tu1",
        "duration_ms": 40,
        "interrupted": True,
        "input": {"command": "ls", "description": "list"},
    }


def test_tool_failed_fields() -> None:
    event = event_from_payload(
        payload(
            "PostToolUseFailure",
            tool_name="Bash",
            tool_use_id="tu2",
            duration_ms=7,
            is_interrupt=False,
            error="Exit code 3\nboom",
            tool_input={"command": "false"},
        )
    )
    assert event is not None
    assert event.type is EventType.TOOL_FAILED
    assert event.data == {
        "tool": "Bash",
        "tool_use_id": "tu2",
        "duration_ms": 7,
        "is_interrupt": False,
        "exit_code": 3,
        "error": "Exit code 3\nboom",
        "input": {"command": "false"},
    }


def test_turn_finished_fields() -> None:
    event = event_from_payload(
        payload(
            "Stop",
            stop_hook_active=False,
            last_assistant_message="done, key=abc",
            prompt_id="p1",
        )
    )
    assert event is not None
    assert event.type is EventType.TURN_FINISHED
    assert event.data == {
        "stop_hook_active": False,
        "message": "done, key=[redacted:secret]",
        "prompt_id": "p1",
    }
    assert "message" not in data_of("Stop", last_assistant_message="")
    assert "message" not in data_of("Stop")


def test_unknown_event_and_bad_session_give_none() -> None:
    assert event_from_payload(payload("PreToolUse")) is None
    assert event_from_payload({"session_id": "s"}) is None
    assert event_from_payload({"hook_event_name": "Stop", "session_id": 5}) is None
    assert event_from_payload({"hook_event_name": "Stop"}) is None


def test_unknown_and_missing_fields_are_tolerated() -> None:
    event = event_from_payload(
        {"hook_event_name": "PostToolUse", "session_id": "s", "context_window": {}}
    )
    assert event is not None
    assert event.data == {"input": {}}
    data = data_of("PostToolUse", tool_name=5, tool_input="oops", duration_ms="x")
    assert data == {"input": {}}


def test_bash_and_powershell_are_equal() -> None:
    inp = {"command": "echo 1", "description": "d", "run_in_background": False}
    resp = {"interrupted": False, "stdout": SENT}
    a = tool_completed("Bash", inp, resp)
    b = tool_completed("PowerShell", inp, resp)
    assert {**a, "tool": "x"} == {**b, "tool": "x"}
    fail = {"error": "Exit code 2\nx", "tool_input": inp, "tool_name": "Bash"}
    assert data_of("PostToolUseFailure", **fail)["exit_code"] == 2
    fail["tool_name"] = "PowerShell"
    assert data_of("PostToolUseFailure", **fail)["exit_code"] == 2


def test_input_by_tool() -> None:
    assert tool_completed(
        "Read", {"file_path": "C:\\a\\b.py", "offset": 3, "limit": 9, "x": 1}
    )["input"] == {"file_path": "C:\\a\\b.py", "offset": 3, "limit": 9}
    assert tool_completed(
        "Edit",
        {
            "file_path": "a.py",
            "old_string": "1\n2\n3",
            "new_string": "x",
            "replace_all": True,
        },
    )["input"] == {
        "file_path": "a.py",
        "replace_all": True,
        "old_lines": 3,
        "new_lines": 1,
    }
    assert tool_completed("Write", {"file_path": "a", "content": "ab\ncd\n"})[
        "input"
    ] == {"file_path": "a", "lines": 3, "chars": 6}
    assert tool_completed(
        "NotebookEdit",
        {
            "notebook_path": "n.ipynb",
            "cell_id": "c1",
            "edit_mode": "replace",
            "new_source": "a\nb",
        },
    )["input"] == {
        "notebook_path": "n.ipynb",
        "cell_id": "c1",
        "edit_mode": "replace",
        "lines": 2,
    }
    assert tool_completed(
        "Grep",
        {"pattern": "foo", "path": "src", "glob": "*.py", "-n": True},
        {"numFiles": 2, "numLines": 5, "numMatches": True, "filenames": ["x"]},
    )["input"] == {
        "pattern": "foo",
        "path": "src",
        "glob": "*.py",
        "result": {"numFiles": 2, "numLines": 5},
    }
    assert tool_completed(
        "Glob", {"pattern": "**/*.py"}, {"numFiles": 4, "filenames": []}
    )["input"] == {"pattern": "**/*.py", "result": {"numFiles": 4}}
    assert tool_completed("WebFetch", {"url": "https://a.b/c?q=1#f", "prompt": "p"})[
        "input"
    ] == {"url": "https://a.b/c"}
    assert tool_completed("WebSearch", {"query": "how to"})["input"] == {
        "query": "how to"
    }
    assert tool_completed(
        "Agent", {"subagent_type": "worker", "description": "d", "prompt": "p"}
    )["input"] == {"subagent_type": "worker", "description": "d"}
    todos = [{"content": f"t{i}", "status": "pending", "id": i} for i in range(60)]
    got = tool_completed("TodoWrite", {"todos": todos})["input"]["todos"]
    assert len(got) == 50 and got[0] == {"content": "t0", "status": "pending"}
    assert tool_completed("mcp__x__y", {"a": 1})["input"] == {}


def test_content_guard() -> None:
    inputs: list[tuple[str, dict[str, Any]]] = [
        ("Read", {"file_path": "a", "extra": SENT}),
        ("Edit", {"file_path": "a", "old_string": SENT, "new_string": SENT}),
        ("Write", {"file_path": "a", "content": SENT}),
        ("NotebookEdit", {"notebook_path": "n", "new_source": SENT}),
        ("Bash", {"command": "ls", "stdin": SENT}),
        ("PowerShell", {"command": "ls", "stdin": SENT}),
        ("Grep", {"pattern": "p", "output_mode": SENT}),
        ("Glob", {"pattern": "p", "extra": SENT}),
        (
            "WebFetch",
            {
                "url": f"https://user:{SENT}@e.com/p?token={SENT}#{SENT}",
                "prompt": SENT,
            },
        ),
        ("WebSearch", {"query": "q", "allowed_domains": [SENT]}),
        ("Agent", {"subagent_type": "w", "prompt": SENT}),
        ("Task", {"subagent_type": "w", "prompt": SENT}),
        ("TodoWrite", {"todos": [{"content": "c", "status": "s", "activeForm": SENT}]}),
        ("mcp__srv__tool", {"secret_arg": SENT}),
    ]
    response = {
        "stdout": SENT,
        "stderr": SENT,
        "content": SENT,
        "filenames": [SENT],
        "file": {"content": SENT},
        "numFiles": 1,
        "mode": SENT,
        "interrupted": False,
    }
    for tool, tool_input in inputs:
        event = event_from_payload(
            payload(
                "PostToolUse",
                tool_name=tool,
                tool_input=tool_input,
                tool_response=response,
                tool_use_id="t",
            )
        )
        assert event is not None
        assert SENT not in json.dumps(event.to_dict(), ensure_ascii=False), tool


def test_error_tail_is_limited_and_marked() -> None:
    error = "Exit code 3\n" + "x" * 10_000 + "TAILEND"
    data = data_of(
        "PostToolUseFailure",
        tool_name="Bash",
        tool_input={"command": "pytest"},
        error=error,
    )
    assert data["exit_code"] == 3
    assert len(data["error"]) <= 4000
    assert "…cut" in data["error"] and data["error"].endswith("TAILEND")


def test_command_head_is_limited_and_redacted() -> None:
    command = "echo TOKEN=abc123 " + "y" * 9000
    got = tool_completed("Bash", {"command": command})["input"]["command"]
    assert len(got) <= 4000 and got.startswith("echo TOKEN=[redacted:secret] yy")
    assert "…cut" in got


def test_intent_texts_are_short_and_redacted() -> None:
    desc = "password=hunter2 " + "z" * 2000
    got = tool_completed("Agent", {"description": desc})["input"]["description"]
    assert len(got) <= 500 and got.startswith("password=[redacted:secret]")


def test_paths_are_kept_whole() -> None:
    path = "C:/" + "dir/" * 300 + "key=abc.py"
    assert tool_completed("Read", {"file_path": path})["input"]["file_path"] == path


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Bash", {"command": "cat .env"}),
        ("PowerShell", {"command": "type secrets.json"}),
        ("PowerShell", {"command": "Get-Content C:\\x\\id_rsa"}),
        ("Bash", {"command": "printenv"}),
        ("Bash", {"command": "cat '/home/u/.ssh/server.PEM' | head"}),
        ("Read", {"file_path": "C:\\repo\\.env.local"}),
        ("Edit", {"file_path": "/r/credentials.json"}),
    ],
)
def test_secret_file_hides_error_text(tool: str, tool_input: dict[str, Any]) -> None:
    data = data_of(
        "PostToolUseFailure", tool_name=tool, tool_input=tool_input, error="BOOM-TEXT"
    )
    assert "error" not in data
    assert data["error_omitted"] == "sensitive_path"
    assert "BOOM-TEXT" not in json.dumps(data)


@pytest.mark.parametrize(
    "tool_input",
    [
        {"command": "cat .env.example"},
        {"file_path": "/r/.env.sample"},
        {"path": "x.py"},
    ],
)
def test_example_env_is_not_secret(tool_input: dict[str, Any]) -> None:
    data = data_of(
        "PostToolUseFailure", tool_name="Bash", tool_input=tool_input, error="BOOM"
    )
    assert data["error"] == "BOOM"
    assert "error_omitted" not in data


def test_webfetch_url_is_redacted_and_short() -> None:
    got = tool_completed("WebFetch", {"url": "https://bob:hunter2@example.com/p?x=1"})
    assert got["input"] == {"url": "https://bob:[redacted:url-password]@example.com/p"}
    long = tool_completed("WebFetch", {"url": "https://e.com/" + "p" * 2000})
    assert len(long["input"]["url"]) <= 500


@pytest.mark.parametrize(
    "command",
    [
        "printenv",
        "env",
        "set",
        "cd x && printenv HOME",
        "echo a; env",
        "echo a\nenv",
        "ls | env",
        "Get-ChildItem Env:",
        "dir ENV:",
        "gci env:\\PATH",
        "ls env:*",
    ],
)
def test_env_dump_hides_error_text(command: str) -> None:
    data = data_of(
        "PostToolUseFailure",
        tool_name="Bash",
        tool_input={"command": command},
        error="BOOM-TEXT",
    )
    assert data["error_omitted"] == "sensitive_path"
    assert "error" not in data


@pytest.mark.parametrize(
    "command", ["env FOO=1 pytest", "echo env", "pytest -k set", "environment x"]
)
def test_env_word_inside_other_commands_is_fine(command: str) -> None:
    data = data_of(
        "PostToolUseFailure",
        tool_name="Bash",
        tool_input={"command": command},
        error="BOOM-TEXT",
    )
    assert data["error"] == "BOOM-TEXT"


@pytest.mark.parametrize(
    "command",
    [
        "$env:CI='1'; uv run pytest",
        "echo $env:PATH",
        "echo ${env:PATH}",
    ],
)
def test_single_env_variable_use_keeps_error_text(command: str) -> None:
    data = data_of(
        "PostToolUseFailure",
        tool_name="PowerShell",
        tool_input={"command": command},
        error="BOOM-TEXT",
    )
    assert data["error"] == "BOOM-TEXT"
    assert "error_omitted" not in data


# -- bodies of heredocs and long literals are not journaled -------------------

BODY = "SECRETBODY line one\nSECRETBODY line two\nSECRETBODY line three"


def command_of(command: str, tool: str = "Bash") -> str:
    got = tool_completed(tool, {"command": command})["input"]["command"]
    assert isinstance(got, str)
    return got


def test_heredoc_body_is_replaced_by_a_label_with_its_size() -> None:
    got = command_of(f"cat > f.py <<EOF\n{BODY}\nEOF\npytest -q")
    assert "SECRETBODY" not in got
    assert "[heredoc body: 3 lines, " in got
    assert got.startswith("cat > f.py <<EOF\n") and "\nEOF\npytest -q" in got


def test_words_after_a_heredoc_still_open_r3() -> None:
    from live_agent_review import triggers
    from live_agent_review.models import Event, EventType

    got = command_of(f"cat > f.py <<'EOF'\n{BODY}\nEOF\npytest -q")
    run = Event(
        id="r",
        session_id="s",
        type=EventType.TOOL_COMPLETED,
        ts=2.0,
        data={"tool": "Bash", "input": {"command": got}},
    )
    edit = Event(
        id="e",
        session_id="s",
        type=EventType.TOOL_COMPLETED,
        ts=1.0,
        data={"tool": "Edit", "input": {"file_path": "a.py"}},
    )
    assert triggers.due_rule([edit, run]) == "R3"


def test_heredoc_delimiter_forms() -> None:
    for head, end in (
        ("<<-EOF", "\tEOF"),
        ("<<'EOF'", "EOF"),
        ('<<"EOF"', "EOF"),
        ("<<\\EOF", "EOF"),
        ("<< EOF", "EOF"),
    ):
        got = command_of(f"cat {head}\n{BODY}\n{end}\necho done")
        assert "SECRETBODY" not in got, head
        assert got.endswith(f"{end}\necho done"), head


def test_here_string_operator_is_left_alone() -> None:
    command = "grep x <<< 'SECRETBODY'\nwc -l <<<abc\npytest"
    assert command_of(command) == command


def test_an_unclosed_heredoc_loses_its_body_to_the_end() -> None:
    got = command_of(f"cat <<EOF\n{BODY}")
    assert "SECRETBODY" not in got
    assert got.startswith("cat <<EOF\n[heredoc body: 3 lines")


def test_two_heredocs_on_one_line_both_lose_their_bodies() -> None:
    got = command_of("cat <<A <<B\nSECRETONE\nA\nSECRETTWO\nSECRETTHREE\nB\necho end")
    assert "SECRET" not in got
    assert got.count("[heredoc body:") == 2
    assert "[heredoc body: 1 lines" in got and "[heredoc body: 2 lines" in got
    assert got.endswith("\nB\necho end")


def test_powershell_here_string_body_is_replaced() -> None:
    got = command_of(
        "$t = @'\nSECRETBODY one\nSECRETBODY two\n'@\nSet-Content f.txt $t\npytest",
        tool="PowerShell",
    )
    assert "SECRETBODY" not in got
    assert "[here-string body: 2 lines, " in got
    assert got.endswith("'@\nSet-Content f.txt $t\npytest")
    expanding = command_of('$t = @"\nSECRETBODY $x\n"@\nls', tool="PowerShell")
    assert "SECRETBODY" not in expanding and expanding.endswith('"@\nls')


def test_a_long_multiline_quoted_literal_is_replaced() -> None:
    body = "\n".join(f"SECRETBODY line {n} " + "x" * 20 for n in range(10))
    for quote in ('"', "'"):
        got = command_of(f"node -e {quote}{body}{quote} && pytest")
        assert "SECRETBODY" not in got, quote
        assert f"{quote}[quoted text: 10 lines, " in got
        assert got.endswith(f"{quote} && pytest")
    got = command_of(f"printf '{body}' > out.txt")
    assert "SECRETBODY" not in got and got.endswith("' > out.txt")


def test_escaped_quote_inside_a_double_quoted_literal() -> None:
    body = "\n".join(['say \\"SECRETBODY\\" ' + "y" * 30] * 8)
    got = command_of(f'python -c "{body}"\npytest')
    assert "SECRETBODY" not in got and got.endswith("\npytest")


def test_short_or_one_line_literals_are_left_alone() -> None:
    short = "echo 'a\nb'"
    assert command_of(short) == short
    one_line = "echo '" + "z" * 300 + "' > f"
    assert command_of(one_line) == one_line
    mixed = 'echo "it\'s" && echo "x"\nls'
    assert command_of(mixed) == mixed


# -- the scanner: quotes, comments, shifts ------------------------------------


def test_signature_names_the_shell() -> None:
    from live_agent_review.capture import strip_bodies

    assert strip_bodies("echo 1", "bash") == "echo 1"
    assert strip_bodies("echo 1", "powershell") == "echo 1"


def test_a_comment_with_an_apostrophe_does_not_open_a_quote() -> None:
    body = "\n".join(f"SECRETBODY k{n} " + "k" * 20 for n in range(15))
    got = command_of(f'# write the agent\'s helper\npython -c "{body}"')
    assert "SECRETBODY" not in got
    assert got.startswith("# write the agent's helper\npython -c \"[quoted text:")


def test_powershell_path_ending_in_a_backslash_does_not_hide_the_value() -> None:
    body = "\n".join(f"SECRETBODY line {n} " + "x" * 20 for n in range(10))
    got = command_of(
        f'Set-Content -Path "C:\\tmp\\" -Value "{body}"', tool="PowerShell"
    )
    assert "SECRETBODY" not in got
    assert got.startswith('Set-Content -Path "C:\\tmp\\" -Value "[quoted text:')


def test_a_shift_inside_a_quoted_literal_is_not_a_heredoc() -> None:
    from live_agent_review import triggers
    from live_agent_review.models import Event, EventType

    pad = "\n".join(f"line_{n} = {n} + 1000000" for n in range(12))
    got = command_of(f'python -c "\nx = 1 << n\n{pad}\n"\npytest -q')
    assert "heredoc" not in got and "line_5" not in got
    assert got.endswith('"\npytest -q')
    events = [
        Event("e", "s", EventType.TOOL_COMPLETED, 1.0, {"tool": "Edit", "input": {}}),
        Event(
            "r",
            "s",
            EventType.TOOL_COMPLETED,
            2.0,
            {"tool": "Bash", "input": {"command": got}},
        ),
    ]
    assert triggers.due_rule(events) == "R3"


def test_an_arithmetic_shift_is_not_a_heredoc() -> None:
    command = "echo $((1 << 3))\npytest"
    assert command_of(command) == command


def test_powershell_comments_hide_quotes() -> None:
    body = "\n".join(f"SECRETBODY k{n} " + "k" * 20 for n in range(15))
    got = command_of(
        f"# it's mine\n<# don't #>\nSet-Content f \"{body}\"", tool="PowerShell"
    )
    assert "SECRETBODY" not in got and got.startswith("# it's mine\n<# don't #>\n")


def test_an_unclosed_quote_runs_to_the_end() -> None:
    body = "\n".join(f"SECRETBODY k{n} " + "k" * 20 for n in range(15))
    got = command_of(f'node -e "{body}')
    assert "SECRETBODY" not in got and "[quoted text:" in got


def test_a_heredoc_after_a_quoted_newline_starts_at_the_real_line_end() -> None:
    got = command_of('cat <<EOF "a\nb"\nSECRETBODY\nEOF')
    assert "SECRETBODY" not in got and got.endswith("\nEOF")


def test_a_very_long_command_is_scanned_in_linear_time() -> None:
    import time as _time

    command = "echo 'x' " * 200_000
    started = _time.perf_counter()
    command_of(command)
    assert _time.perf_counter() - started < 2.0
