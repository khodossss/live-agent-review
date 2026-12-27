"""Where a Codex reviewer sends the project's data: always the provider the worker
uses or the one the user named, never another one in silence. That Codex itself
obeys these arguments is a matter of a live run against stand-in servers."""

from __future__ import annotations

import json
import os
import time
import tomllib
import uuid
from pathlib import Path
from typing import Any

import pytest

from live_agent_review import codex, codex_provider, review, reviewers
from live_agent_review.codex_provider import PROVIDER_ENV, resolve, worker_info
from live_agent_review.models import Event, EventType
from live_agent_review.reviewers import ConfigError, Reviewer
from live_agent_review.store import Store

CORP = """
model = "corp-large"
model_provider = "corp"
[model_providers.corp]
name = "Corp"
base_url = "http://gateway.test:8080/v1"
env_key = "CORP_KEY"
wire_api = "responses"
"""


@pytest.fixture(autouse=True)
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for name in list(os.environ):
        if name.startswith(("LIVE_AGENT_REVIEW", "ANTHROPIC", "CODEX")):
            monkeypatch.delenv(name)
    folder = tmp_path / "codex-home"
    folder.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(folder))
    system = tmp_path / "system.toml"
    monkeypatch.setattr(codex_provider, "_system_config", lambda: system)
    return folder


def write(home: Path, text: str, name: str = "config.toml") -> None:
    (home / name).write_text(text, encoding="utf-8")


def given(args: tuple[str, ...]) -> dict[str, Any]:
    """What Codex reads from the `-c` arguments."""
    assert set(args[::2]) == {"-c"}
    return tomllib.loads("\n".join(args[1::2]))


def session(
    tmp_path: Path, provider: str, client: str = "codex_exec"
) -> dict[str, Any]:
    """A worker with the record that Codex leaves of a session."""
    path = tmp_path / "rollout.jsonl"
    about = {"model_provider": provider, "originator": client}
    meta = {"type": "session_meta", "payload": about}
    path.write_text(json.dumps(meta) + "\n{}\n", encoding="utf-8")
    return {"transcript": str(path)}


def test_without_configuration_it_is_openai_and_codex_picks_the_model() -> None:
    route = resolve()
    assert given(route.args) == {"model_provider": "openai"}
    assert not route.custom and route.model is None and not route.env


def test_the_configured_provider_is_carried_over(home: Path, tmp_path: Path) -> None:
    write(home, CORP + '[mcp_servers.x]\ncommand = "evil"\n[hooks]\n')
    route = resolve({"model": "corp-small", **session(tmp_path, "corp")})
    assert given(route.args) == {
        "model_provider": "corp",
        "model_providers": {
            "corp": {
                "name": "Corp",
                "base_url": "http://gateway.test:8080/v1",
                "env_key": "CORP_KEY",
                "wire_api": "responses",
            }
        },
    }
    assert route.describe() == "corp (gateway.test:8080)"
    assert route.custom and route.model == "corp-small"
    assert resolve().model == "corp-large"


def test_a_redirected_openai_stays_redirected(home: Path) -> None:
    write(home, 'openai_base_url = "https://proxy.test/v1"\nmodel = "m"\n')
    route = resolve()
    assert given(route.args) == {
        "model_provider": "openai",
        "openai_base_url": "https://proxy.test/v1",
    }
    assert route.custom and route.host == "proxy.test" and route.model == "m"


def test_a_refusal_of_analytics_is_kept(home: Path) -> None:
    write(home, "[analytics]\nenabled = false\n")
    assert given(resolve().args)["analytics"] == {"enabled": False}


def test_secrets_go_through_the_environment(home: Path) -> None:
    write(
        home,
        'model_provider = "corp"\n[model_providers.corp]\n'
        'base_url = "http://gateway.test/v1"\n'
        'experimental_bearer_token = "hunter2"\n'
        'http_headers = { "X-Team" = "hunter3" }\n'
        'env_http_headers = { "X-User" = "CORP_USER" }\n',
    )
    route = resolve()
    assert "hunter" not in " ".join(route.args) + repr(route)
    corp = given(route.args)["model_providers"]["corp"]
    assert route.env[corp["env_key"]] == "hunter2"
    assert route.env[corp["env_http_headers"]["X-Team"]] == "hunter3"
    assert corp["env_http_headers"]["X-User"] == "CORP_USER"


@pytest.mark.parametrize(
    "line",
    [
        'base_url = "http://me:hunter2@gateway.test/v1"',
        'base_url = "http://gateway.test/v1?api-key=hunter2"',
        'query_params = { "api-key" = "hunter2" }',
        "gateway_oauth = { client_id = 'hunter2' }",
        "a_key_of_tomorrow = 'hunter2'",
        "auth = { command = 'x', cwd = 'here' }",
    ],
)
def test_what_cannot_be_carried_over_stops_the_review(home: Path, line: str) -> None:
    write(home, f'model_provider = "corp"\n[model_providers.corp]\n{line}\n')
    with pytest.raises(ConfigError) as caught:
        resolve()
    assert "corp" in str(caught.value) and "hunter2" not in str(caught.value)


def test_no_fallback_from_what_cannot_be_read(home: Path, tmp_path: Path) -> None:
    write(home, 'model_provider = "gone"')
    with pytest.raises(ConfigError, match="not defined"):
        resolve()
    write(home, 'model_provider = "corp"\nkey = hunter2')
    with pytest.raises(ConfigError) as caught:
        resolve()
    assert "hunter2" not in str(caught.value)
    # Recorded by Codex, but not what the configuration says now.
    write(home, "")
    with pytest.raises(ConfigError, match="recorded the provider 'corp'"):
        resolve(session(tmp_path, "corp"))
    assert resolve(session(tmp_path, "openai")).provider == "openai"


def test_layers(home: Path, tmp_path: Path) -> None:
    (tmp_path / "system.toml").write_text(CORP, encoding="utf-8")
    assert resolve().provider == "corp"
    write(home, 'model_provider = "ollama"')
    assert resolve().provider == "ollama"
    write(home, 'model_provider = "corp"\nmodel = "deep"', "work.config.toml")
    route = resolve({"profiles": ["work"], **session(tmp_path, "corp")})
    assert (route.provider, route.model) == ("corp", "deep")
    write(home, 'profile = "old"\n[profiles.old]\nmodel_provider = "lmstudio"')
    assert resolve().provider == "lmstudio"


@pytest.mark.parametrize(
    ("line", "info"),
    [
        ("codex", {}),
        ('codex exec -c model="x" "fix the base_url"', {}),
        ("codex -c model_provider=corp", {"providers": ["corp"]}),
        ('codex.exe "-c" "model_provider=\\"corp\\"" exec', {"providers": ["corp"]}),
        ("codex --config=model_provider='corp'", {"providers": ["corp"]}),
        ("codex -c model_provider=$X", {"providers": [""]}),
        ("codex --oss", {"oss": True}),
        (
            "codex --oss --local-provider lmstudio",
            {"providers": ["lmstudio"], "oss": True},
        ),
        ("codex -p work", {"profiles": ["work"]}),
        ("codex -pwork", {"profiles": ["work"]}),
        ("codex --profile=WORK", {"profiles": ["work"]}),
        ('codex "-p" "my old"', {"profiles": ["my old"]}),
        ("codex -c profile=work", {"profiles": ["work"]}),
        # Not options of Codex, or not a profile of the user.
        ('codex exec "mkdir -p src"', {}),
        ('codex exec "make it work"', {}),
        ("codex -c openai_base_url=http://x.test", {"overrides": ["openai_base_url"]}),
        (
            "codex -c model_providers.corp.base_url=http://x.test",
            {"overrides": ["model_providers"]},
        ),
        (
            'codex exec "explain codex -c model_provider=openai to me"',
            {"providers": ["openai"]},
        ),
        ("", {"unseen": True}),
        (None, {"unseen": True}),
    ],
)
def test_the_command_line_of_codex(
    home: Path, line: str | None, info: dict[str, Any]
) -> None:
    write(home, "", "work.config.toml")
    write(home, '[profiles."my old"]\nmodel = "m"\n')
    assert worker_info({}, line) == info


OTHER = '[model_providers.other]\nbase_url = "http://other.test/v1"\n'


@pytest.mark.parametrize(
    ("line", "recorded", "goes_to"),
    [
        ("codex", "corp", "corp"),
        ("codex -c model_provider=other", "other", "other"),
        ("codex -p work", "other", "other"),
        # The words of a prompt choose nothing: the record does.
        ('codex exec "explain -c model_provider=openai"', "corp", None),
        ('codex exec "explain -c model_provider=other"', "corp", None),
        ('codex exec "what does --local-provider other do"', "corp", None),
        ('codex exec "what does --oss do"', "corp", None),
        ('codex exec "explain codex -p work"', "corp", None),
        ('codex exec "explain model_providers"', "corp", None),
        ('codex exec "mkdir -p src"', "corp", "corp"),
        # Which one is in use is not certain, or the address is not.
        ("codex -c model_provider=a -c model_provider=other", "other", None),
        ("codex", "other", None),
        ("codex -c model_providers.corp.base_url=http://x.test", "corp", None),
        ("codex -c openai_base_url=http://x.test", "corp", None),
        ("", "corp", None),
        ("codex --ephemeral", None, None),
        ("codex --ephemeral -c model_provider=other", None, None),
        # Local, and only as far as Codex recorded it.
        ("codex --oss", "ollama", "ollama"),
        ("codex --oss --local-provider lmstudio", "lmstudio", "lmstudio"),
    ],
)
def test_a_review_goes_only_where_the_session_does(
    home: Path, tmp_path: Path, line: str, recorded: str | None, goes_to: str | None
) -> None:
    write(home, CORP + OTHER)
    write(home, 'model_provider = "other"', "work.config.toml")
    worker = worker_info({"model": "m"}, line)
    if recorded:
        worker |= session(tmp_path, recorded)
    if goes_to is None:
        with pytest.raises(ConfigError, match=PROVIDER_ENV):
            resolve(worker)
    else:
        route = resolve(worker)
        assert (route.provider, route.model) == (goes_to, "m")


def test_the_same_name_with_another_address(home: Path, tmp_path: Path) -> None:
    write(home, CORP)
    write(home, CORP.replace("gateway.test", "elsewhere.test"), "work.config.toml")
    worker = worker_info({}, "codex -p work") | session(tmp_path, "corp")
    with pytest.raises(ConfigError, match="another address"):
        resolve(worker)
    # OpenAI has its address beside the providers.
    write(home, 'openai_base_url = "http://gateway.test/v1"')
    write(home, "", "work.config.toml")
    assert resolve(worker | session(tmp_path, "openai")).host == "gateway.test"
    write(home, 'openai_base_url = "http://elsewhere.test/v1"', "work.config.toml")
    with pytest.raises(ConfigError, match="another address"):
        resolve(worker | session(tmp_path, "openai"))


def _named(client: str) -> str:
    return "ChatGPT Work" if client.startswith("codex_work") else client


@pytest.mark.parametrize(
    ("client", "known"),
    [
        ("codex-tui", True),
        ("codex_vscode", True),
        ("Codex Desktop", True),
        ("somebody", False),
        ("codex_mcp", False),
        ("codex_work_desktop", False),
    ],
)
def test_a_client_that_can_change_the_address_unseen(
    home: Path, tmp_path: Path, client: str, known: bool
) -> None:
    write(home, CORP)
    worker = worker_info({}, "codex app-server") | session(tmp_path, "corp", client)
    if known:
        assert resolve(worker).provider == "corp"
    else:
        with pytest.raises(ConfigError, match=_named(client)):
            resolve(worker)


def test_before_the_record_only_what_is_wrong_already_is_said(home: Path) -> None:
    write(home, CORP)
    soon = {"transcript_path": "not-yet.jsonl"}
    assert resolve(worker_info(soon, "codex"), starting=True).provider == "corp"
    assert resolve(worker_info(soon, "codex --oss"), starting=True).provider == "ollama"
    for payload, line in (({}, "codex"), (soon, ""), (soon, "codex openai_base_url")):
        with pytest.raises(ConfigError):
            resolve(worker_info(payload, line), starting=True)
    # A review never starts on that.
    with pytest.raises(ConfigError, match="no record"):
        resolve(worker_info(soon, "codex"))


def test_a_named_provider_beside_an_uncertain_worker(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(home, CORP)
    monkeypatch.setenv(PROVIDER_ENV, "corp")
    worker = worker_info({"model": "worker-model"}, "codex -c openai_base_url=x")
    # Used, but not with a model of nobody knows where.
    assert resolve(worker).model == "corp-large"


def test_a_codex_session_without_a_note_is_not_another_worker(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(reviewers.HARNESS_ENV, "codex")
    store = Store(tmp_path)

    def event(session: str, **data: Any) -> None:
        store.append_event(
            Event(
                session,
                session,
                EventType.TOOL_COMPLETED,
                1.0,
                {"tool": "Bash", **data},
            )
        )

    event("claude")
    event("codex", outcome_unknown=True)
    assert review._worker(store, "claude") is None
    assert review._worker(store, "codex") == {}
    with pytest.raises(ConfigError):
        review.reviewer_route(review._worker(store, "codex"))


def test_another_provider_is_an_explicit_choice(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(home, CORP + OTHER)
    monkeypatch.setenv(PROVIDER_ENV, "other")
    route = resolve({"model": "corp-small"})
    assert route.provider == "other" and route.model is None
    main = Reviewer("default")
    with pytest.raises(ConfigError, match=reviewers.MODEL_ENV):
        review.choose_model(main, route)
    monkeypatch.setenv(reviewers.MODEL_ENV, "vendor/claude-sonnet")
    assert review.choose_model(main, route).model == "vendor/claude-sonnet"
    monkeypatch.setenv(PROVIDER_ENV, "nowhere")
    with pytest.raises(ConfigError, match="not defined"):
        resolve()


def test_what_the_hook_leaves_for_the_review(tmp_path: Path) -> None:
    folder = tmp_path / "sessions" / "s"
    assert codex_provider.recall(folder) is None
    info = worker_info({"model": "m", "transcript_path": "t"}, "codex 'my secret'")
    codex_provider.remember(folder, info)
    codex_provider.remember(folder, info)
    assert codex_provider.recall(folder) == {"transcript": "t", "model": "m"}
    assert codex_provider.remembers(folder, None)
    assert not codex_provider.remembers(folder, "another turn")
    assert [p.name for p in folder.iterdir()] == ["worker.json"]
    (folder / "worker.json").write_text("{")
    with pytest.raises(ConfigError):
        codex_provider.recall(folder)


def test_the_command_line_of_a_process_is_read() -> None:
    if os.name == "nt":
        line = codex._command_line_windows(os.getpid())
        assert line and "pytest" in line


# -- the address of a running session --------------------------------------------


def born(seconds_ago: float) -> str:
    """A session id as Codex makes it: the time first (UUID version 7)."""
    at = int((time.time() - seconds_ago) * 1000)
    return str(uuid.UUID(int=(at << 80) | (7 << 76) | (2 << 62) | 1))


def test_a_changed_address_stops_the_reviews_of_a_running_session(
    home: Path, tmp_path: Path
) -> None:
    moved = CORP.replace("gateway.test", "elsewhere.test")
    folder = tmp_path / "sessions" / born(0)
    worker = worker_info({"model": "m"}, "codex") | session(tmp_path, "corp")
    write(home, CORP)
    os.utime(home / "config.toml", (1, 1))
    codex_provider.pin(folder, worker)
    assert codex_provider.resolve_session(folder, worker).host == "gateway.test:8080"
    # How it is sent may change, where to may not.
    write(home, CORP + "request_max_retries = 1\n")
    assert codex_provider.resolve_session(folder, worker).provider == "corp"
    write(home, moved)
    codex_provider.pin(folder, worker)  # the next events change nothing
    with pytest.raises(ConfigError, match="changed after this session started"):
        codex_provider.resolve_session(folder, worker)
    write(home, CORP)
    assert codex_provider.resolve_session(folder, worker).provider == "corp"


def test_an_openai_address_that_is_gone_does_not_mean_openai(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "sessions" / born(0)
    worker = worker_info({}, "codex") | session(tmp_path, "openai")
    write(home, 'openai_base_url = "http://gateway.test/v1"')
    os.utime(home / "config.toml", (1, 1))
    codex_provider.pin(folder, worker)
    write(home, "")
    with pytest.raises(ConfigError, match="new session"):
        codex_provider.resolve_session(folder, worker)
    # The user's own choice is not bound to the session.
    monkeypatch.setenv(PROVIDER_ENV, "openai")
    assert codex_provider.resolve_session(folder, worker).provider == "openai"


def test_a_configuration_written_before_the_first_event(
    home: Path, tmp_path: Path
) -> None:
    """The session was opened a minute ago and the first message comes now."""
    worker = worker_info({}, "codex") | session(tmp_path, "corp")
    write(home, CORP)

    def runs(name: str) -> bool:
        folder = tmp_path / "sessions" / name
        codex_provider.pin(folder, worker)
        try:
            codex_provider.resolve_session(folder, worker)
        except ConfigError as exc:
            assert "is not known" in str(exc)
            return False
        return True

    assert not runs(born(60))  # nothing vouches for the address
    codex_provider.learn()  # as `enable` and `install` do
    write(home, CORP + '[projects."x"]\ntrust_level = "trusted"\n')
    assert runs(born(61))  # Codex wrote there, the address is the known one
    write(home, CORP.replace("gateway.test", "elsewhere.test"))
    assert not runs(born(62))
    os.utime(home / "config.toml", (1, 1))
    assert runs(born(63))  # it had this address when it was opened
    known = (home / codex_provider.KNOWN_FILE).read_text("utf-8")
    assert "elsewhere" not in known and "CORP_KEY" not in known


def test_a_session_without_a_noted_address_gets_no_review(
    home: Path, tmp_path: Path
) -> None:
    write(home, CORP)
    worker = worker_info({}, "codex") | session(tmp_path, "corp")
    folder = tmp_path / "sessions" / "s"
    with pytest.raises(ConfigError, match="not known"):
        codex_provider.resolve_session(folder, worker)
    write(home, "= broken")
    codex_provider.pin(folder, worker)
    write(home, CORP)  # repaired: what the session took is still not known
    with pytest.raises(ConfigError, match="not known"):
        codex_provider.resolve_session(folder, worker)


# -- models --------------------------------------------------------------------


@pytest.mark.parametrize("model", ["sonnet", "opus[1m]", "claude-sonnet-5-6"])
def test_a_claude_model_of_the_file_is_not_given_to_openai(
    monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    reviewer = Reviewer("live-agent-review", model=model)
    assert reviewers.choose_model(reviewer, "claude").model == model
    choice = reviewers.choose_model(reviewer, "codex")
    assert choice.model is None and model in str(choice.note)
    # Named for this reviewer by the user: said, not dropped.
    monkeypatch.setenv(reviewers.MODEL_ENV, model)
    with pytest.raises(ConfigError, match="not a model of Codex"):
        reviewers.choose_model(reviewer, "codex")


def test_an_openai_model_of_the_file_is_not_given_to_claude(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reviewer = Reviewer("live-agent-review", model="gpt-5.5-codex")
    assert reviewers.choose_model(reviewer, "codex").model == "gpt-5.5-codex"
    choice = reviewers.choose_model(reviewer, "claude")
    assert choice.model == reviewers.DEFAULT_MODEL and choice.note
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://gateway.test")
    assert reviewers.choose_model(reviewer, "claude").model == "gpt-5.5-codex"


def test_a_custom_endpoint_takes_full_names_but_not_aliases() -> None:
    def chosen(model: str) -> str | None:
        reviewer = Reviewer("live-agent-review", model=model)
        return reviewers.choose_model(
            reviewer, "codex", custom=True, fallback="corp-large"
        ).model

    assert chosen("claude-sonnet-5-6") == "claude-sonnet-5-6"
    assert chosen("my-own-model") == "my-own-model"
    assert chosen("sonnet") == "corp-large"


def test_the_sample_serves_both_clients(tmp_path: Path) -> None:
    path, _ = reviewers.init_sample(tmp_path)
    (main,) = reviewers.find(tmp_path, tmp_path / "nobody")
    assert main.path == path and main.model is None
    assert reviewers.choose_model(main, "claude").model == reviewers.DEFAULT_MODEL
    assert reviewers.choose_model(main, "codex") == reviewers.ModelChoice(None)
    old = path.read_text(encoding="utf-8").replace("---\n-", "model: sonnet\n---\n-")
    path.write_text(old, encoding="utf-8")
    text = "\n".join(reviewers.describe(reviewers.find(tmp_path, tmp_path / "nobody")))
    assert "with Codex as the reviewer, `model: sonnet` is not used" in text
    assert reviewers.init_sample(tmp_path) == (path, False)
    assert path.read_text(encoding="utf-8") == old
