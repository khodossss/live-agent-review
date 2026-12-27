"""Where a Codex reviewer sends its request: the provider and the model.

The reviewer runs with `--ignore-user-config`, so that no hooks, MCP servers or
tools of the user reach it. That flag also hides the user's `model_provider`, and
Codex then falls back to OpenAI: a project worked on through a company gateway
would be sent to a third party. So the provider is worked out here and given to
the reviewer on its command line, alone; the rest of the configuration stays out.

Which provider (`resolve`):
1. `LIVE_AGENT_REVIEW_CODEX_PROVIDER`, if the user names one: a review by another
   provider is always an explicit choice;
2. the one Codex recorded in the first line of the worker's session file. Codex
   binds a session to it: a session cannot be resumed with another one. Without the
   record (`--ephemeral`, a file that cannot be read) no review runs;
3. for a worker that is not Codex, the one of the configuration: the system file,
   the user's file and the profile, in this order, as Codex layers them.

The record holds a name, not an address, and the address comes from the
configuration. So everything that could make the two differ is a veto (`_usual`,
`_definition_of`), never a source:
- the command line of the worker's Codex. A prompt in it cannot be told from an
  option for certain, so a word of an address stops the review wherever it stands,
  and a provider or a profile named there has to agree with the record;
- a client that is not Codex's own: through `codex app-server` it can give a
  session any address, and nothing shows it. `CLIENTS` are those that do not, or
  do it under a provider name of their own. The TUI goes through a shared server
  only without `-c` and `-p`;
- a profile that gives the provider another address than the main file does.

The hook leaves what it knows of the worker in `worker.json` of the session
(`remember`), the review process reads it (`recall`).

A running session keeps the address it started with, whatever becomes of the
configuration. So the hook notes the address of every provider at the first event it
sees of a session (`pin`, `address.json`, written once), and a review runs only
while the provider still has that address (`resolve_session`). Only digests are
kept. Codex runs no hook before the first message: when the configuration was
written between the start of the session (the time in its id) and that event, an
address counts only if it is the one known from before (`learn`, a file beside the
configuration). Codex itself writes there too, for `/model` or a trusted hook, so
the time alone would stop ordinary sessions. An id without a time is taken as new.

Invariant: no fallback to another provider. What cannot be carried over exactly
(an override of an address, an unknown key, a provider that is not
defined, a configuration that cannot be read) is a `ConfigError` that says so, and
no review runs. Values that may be secret go through the environment of the
reviewer's process, never through its arguments, which other users can list.

The model: with plain OpenAI the reviewer keeps the default model of Codex. That
default means nothing to another endpoint, so there it is the worker's model.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tomllib
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from live_agent_review.reviewers import ConfigError

PROVIDER_ENV = "LIVE_AGENT_REVIEW_CODEX_PROVIDER"
SECRET_ENV = "LIVE_AGENT_REVIEW_PROVIDER_SECRET_"
WORKER_FILE = "worker.json"
ADDRESS_FILE = "address.json"
KNOWN_FILE = "live-agent-review-addresses.json"  # in the home of Codex
OPENAI = "openai"
BUILT_IN = frozenset(
    {
        OPENAI,
        "amazon-bedrock",
        "amazon-bedrock-runtime",
        "gcp",
        "ollama",
        "lmstudio",
    }
)
# Settings of the endpoint that live outside of the provider's own table.
URL_KEYS = ("openai_base_url", "chatgpt_base_url")
# Keys of `[model_providers.<id>]` that mean the same on the command line.
PLAIN_KEYS = frozenset(
    {
        "name",
        "base_url",
        "model_catalog_url",
        "usage_url",
        "env_key",
        "env_key_instructions",
        "env_http_headers",
        "wire_api",
        "capabilities",
        "query_params",
        "request_max_retries",
        "stream_max_retries",
        "stream_idle_timeout_ms",
        "websocket_connect_timeout_ms",
        "requires_openai_auth",
        "supports_websockets",
        "auth",
        "aws",
        "project_id",
        "location",
        "credential_file",
    }
)
# Those of them that say where a request goes; not how it is sent or signed.
ADDRESS_KEYS = (
    "base_url",
    "model_catalog_url",
    "usage_url",
    "query_params",
    "requires_openai_auth",
    "aws",
    "project_id",
    "location",
)
_ID = re.compile(r"[A-Za-z0-9_-]+")
_SECRET_NAME = re.compile(r"key|token|secret|sig|pass|auth|cred", re.IGNORECASE)
# The first line of a session file also holds the instructions of the session.
MAX_META_BYTES = 8_000_000

LOCAL = frozenset({"ollama", "lmstudio"})  # what `--oss` means
# `originator` of a session: see the module docstring. The desktop app is "Codex ...".
CLIENTS = frozenset(
    {"codex_exec", "codex-tui", "codex_cli_rs", "codex_sdk_ts", "codex_vscode"}
)
# ChatGPT Work: a client gives itself this name (`service_name` of `thread/start`),
# and nothing documented says where that mode sends its requests.
WORK = "codex_work_"
_ADDRESS = re.compile(r"model_providers|openai_base_url|chatgpt_base_url")
_VALUE = r"[\s=\\\"']*([A-Za-z0-9_-]*)"
_PROVIDER = re.compile(r"(?:\bmodel_provider\s*=|--local-provider)" + _VALUE)
_OSS = re.compile(r"--oss\b")
_PROFILE = re.compile(r"(?:^|[\s\"'])-p|profile")


@dataclass(frozen=True)
class Route:
    provider: str
    # Arguments and environment that make `codex exec` use the provider.
    args: tuple[str, ...]
    env: dict[str, str] = field(default_factory=dict, repr=False)
    host: str = ""
    # Anything but OpenAI's own endpoint: the default model of Codex does not apply.
    custom: bool = False
    # The model to use there when the user named none for the reviewer.
    model: str | None = None
    address: str = ""  # digest, see `pin`

    def describe(self) -> str:
        return f"{self.provider} ({self.host})" if self.host else self.provider


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


# -- what the hook knows about the worker --------------------------------------


def worker_info(payload: dict[str, Any], command_line: str | None) -> dict[str, Any]:
    """What `resolve` needs of a hook's input and of the command line of the Codex
    that runs it. The line itself may hold a prompt, so only its parts are kept."""
    line = command_line or ""
    info: dict[str, Any] = {}
    keys = {"transcript_path": "transcript", "model": "model", "turn_id": "turn"}
    for key, name in keys.items():
        if isinstance(payload.get(key), str) and payload[key]:
            info[name] = payload[key]
    if not line.strip():
        info["unseen"] = True
    found = {
        "overrides": set(_ADDRESS.findall(line)),
        "providers": set(_PROVIDER.findall(line)),
        "profiles": {
            name
            for name in (_profiles() if _PROFILE.search(line) else ())
            if re.search(rf"(?:-p|(?<![\w-])){re.escape(name)}(?![\w-])", line, re.I)
        },
    }
    info.update({key: sorted(names) for key, names in found.items() if names})
    if _OSS.search(line):
        info["oss"] = True
    return info


def remember(session_dir: Path, info: dict[str, Any]) -> None:
    """Leave `info` for the review process, and for a review asked for by hand."""
    path = session_dir / WORKER_FILE
    data = json.dumps(info, ensure_ascii=False).encode("utf-8")
    try:
        if path.read_bytes() == data:
            return
    except OSError:
        pass
    _replace(path, data)


def remembers(session_dir: Path, turn: Any) -> bool:
    """Whether `remember` already ran in this turn of the session."""
    try:
        info = recall(session_dir)
    except ConfigError:
        return False
    return info is not None and info.get("turn") == turn


def recall(session_dir: Path) -> dict[str, Any] | None:
    """What `remember` left; None for a session that Codex did not work in."""
    try:
        raw = (session_dir / WORKER_FILE).read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ConfigError(f"{WORKER_FILE} of the session cannot be read") from exc
    try:
        info = json.loads(raw)
    except ValueError:
        info = None
    if not isinstance(info, dict):
        raise ConfigError(f"{WORKER_FILE} of the session is damaged")
    return info


def _addresses(profiles: Iterable[str] = ()) -> dict[str, str]:
    """A digest of the address of each provider that has a certain one now."""
    configs = [_config(None), *(_config(name) for name in profiles)]
    names = set(BUILT_IN)
    for config in configs:
        tables = config.get("model_providers")
        names |= set(tables if isinstance(tables, dict) else ())
    found = {}
    for name in names:
        try:
            found[name] = _address(name, _definition_of(name, configs))
        except ConfigError:
            continue
    return found


def _address(name: str, config: dict[str, Any]) -> str:
    tables = config.get("model_providers")
    table = tables.get(name) if isinstance(tables, dict) else None
    settings = {} if table is None else _definition(name, table, {})
    parts = {key: settings[key] for key in ADDRESS_KEYS if key in settings}
    if name == OPENAI:
        parts |= {key: config[key] for key in URL_KEYS if config.get(key)}
    text = json.dumps([name, parts], sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _read_digests(path: Path) -> dict[str, str] | None:
    """None: no such file. One that cannot be used vouches for nothing."""
    try:
        found = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _replace(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def learn(found: dict[str, str] | None = None) -> None:
    """Note the present addresses as known. Best effort: without the file a session
    whose configuration was written after its start gets no review, and says so."""
    path = codex_home() / KNOWN_FILE
    try:
        old = _read_digests(path) or {}
        new = old | (_addresses() if found is None else found)
        if new != old:
            _replace(path, json.dumps(new, indent=2, sort_keys=True).encode("utf-8"))
    except (OSError, ConfigError):
        return


def _started(session_id: str) -> float | None:
    """When a session was made: Codex names them by UUIDs of version 7."""
    try:
        value = uuid.UUID(session_id)
    except ValueError:
        return None
    return (value.int >> 80) / 1000 if value.version == 7 else None


def _written() -> float:
    """When the configuration was last written."""
    last = 0.0
    for path in (_system_config(), codex_home() / "config.toml", *_profile_files()):
        try:
            last = max(last, path.stat().st_mtime)
        except OSError:
            continue
    return last


def pin(session_dir: Path, worker: dict[str, Any]) -> None:
    """Note the addresses this session started with, once; the folder has the id of
    the session as its name. An address that is not certain is left out, and then
    stays unknown for the whole session."""
    path = session_dir / ADDRESS_FILE
    if path.exists():
        return
    try:
        found = _addresses(worker.get("profiles", ()))
    except ConfigError:
        found = {}
    started = _started(session_dir.name)
    if started is not None and _written() > started:
        known = _read_digests(codex_home() / KNOWN_FILE) or {}
        found = {name: at for name, at in found.items() if known.get(name) == at}
    session_dir.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(json.dumps(found, sort_keys=True).encode("utf-8"))
    except FileExistsError:  # another hook of the same moment
        return
    learn(found)


def resolve_session(
    session_dir: Path, worker: dict[str, Any], *, starting: bool = False
) -> Route:
    """`resolve` for a session of Codex, at the address it started with. A provider
    the user named (`PROVIDER_ENV`) is not bound to the session."""
    route = resolve(worker, starting=starting)
    if os.environ.get(PROVIDER_ENV):
        return route
    then = (_read_digests(session_dir / ADDRESS_FILE) or {}).get(route.provider)
    if then is None:
        raise ConfigError(
            f"which address the provider {route.provider!r} had when this session "
            "started is not known: the configuration of Codex was changed or could "
            "not be read at that time. Start a new session to have your work reviewed"
        )
    if then != route.address:
        raise ConfigError(
            f"the address of the provider {route.provider!r} in the configuration of "
            "Codex changed after this session started, and your agent still uses the "
            "old one. Start a new session to have your work reviewed"
        )
    return route


def _record(worker: dict[str, Any]) -> tuple[str, str] | None:
    """The provider and the client Codex recorded for the worker's session."""
    try:
        with open(worker["transcript"], "rb") as handle:
            meta = json.loads(handle.readline(MAX_META_BYTES))["payload"]
        found = meta["model_provider"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(found, str) or not found:
        return None
    return found, str(meta.get("originator"))


# -- the configuration ---------------------------------------------------------


def _system_config() -> Path:
    if sys.platform == "win32":
        data = os.environ.get("ProgramData") or r"C:\ProgramData"
        return Path(data) / "OpenAI" / "Codex" / "config.toml"
    return Path("/etc/codex/config.toml")


def _read(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        # Not the text of the error: a TOML error may quote a line with a key.
        raise ConfigError(
            f"{path} cannot be read, so the provider of your Codex is not known"
        ) from exc


def _merge(low: dict[str, Any], high: dict[str, Any]) -> dict[str, Any]:
    merged = dict(low)
    for key, value in high.items():
        old = merged.get(key)
        both = isinstance(old, dict) and isinstance(value, dict)
        merged[key] = _merge(old, value) if both else value  # type: ignore[arg-type]
    return merged


def _main_config() -> dict[str, Any]:
    return _merge(_read(_system_config()), _read(codex_home() / "config.toml"))


def _profiles() -> set[str]:
    """The names of the user's profiles, of both forms."""
    names = {p.name.removesuffix(".config.toml") for p in _profile_files()}
    try:
        old_form = _main_config().get("profiles")
    except ConfigError:  # `resolve` says so
        old_form = None
    return names | set(old_form if isinstance(old_form, dict) else ())


def _profile_files() -> list[Path]:
    return list(codex_home().glob("?*.config.toml"))


def _config(profile: str | None) -> dict[str, Any]:
    config = _main_config()
    name = profile or config.get("profile")
    if isinstance(name, str) and name:
        old_form = config.get("profiles")
        if isinstance(old_form, dict) and isinstance(old_form.get(name), dict):
            config = _merge(config, old_form[name])
        for path in _profile_files():
            if path.name == f"{name}.config.toml":
                config = _merge(config, _read(path))
    return config


# -- the command line ----------------------------------------------------------


def _toml(value: Any) -> str:
    """`value` as TOML on one line. Single quotes where possible: double ones do
    not survive every way a program is started on Windows."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        if "'" not in value and value.isprintable():
            return f"'{value}'"
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ",".join(_toml(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{" + ",".join(f"{_toml_key(k)}={_toml(v)}" for k, v in value.items()) + "}"
        )
    raise ConfigError(f"a value of type {type(value).__name__} is not supported")


def _toml_key(key: str) -> str:
    return key if _ID.fullmatch(key) else _toml(key)


def _definition(name: str, table: Any, env: dict[str, str]) -> dict[str, Any]:
    """`[model_providers.<name>]` for the command line; secrets move to `env`."""
    where = f"[model_providers.{name}]"
    if not isinstance(table, dict):
        raise ConfigError(f"{where} is not a table")

    def hide(value: Any) -> str:
        if not isinstance(value, str):
            raise ConfigError(f"{where}: a header or a token is not a string")
        variable = f"{SECRET_ENV}{len(env)}"
        env[variable] = value
        return variable

    out: dict[str, Any] = {}
    for key, value in table.items():
        if key == "http_headers" and isinstance(value, dict):
            headers = {header: hide(text) for header, text in value.items()}
            out["env_http_headers"] = {**out.get("env_http_headers", {}), **headers}
        elif key == "experimental_bearer_token":
            if "env_key" not in table:  # which Codex would prefer
                out["env_key"] = hide(value)
        elif key == "env_http_headers" and isinstance(value, dict):
            out[key] = {**value, **out.get(key, {})}
        elif key in PLAIN_KEYS:
            out[key] = value
        else:
            raise ConfigError(
                f"{where}: `{key}` cannot be passed to the reviewer safely"
            )
    query = out.get("query_params")
    if isinstance(query, dict):
        for key in query:
            if _SECRET_NAME.search(key):
                raise ConfigError(
                    f"{where}: `query_params.{key}` looks like a secret and would "
                    "show in the list of processes"
                )
    for key in ("base_url", "usage_url", "model_catalog_url"):
        _host(out.get(key), f"{where}, {key}")
    auth = out.get("auth")
    folder = auth.get("cwd") if isinstance(auth, dict) else None
    if isinstance(folder, str) and not Path(folder).is_absolute():
        raise ConfigError(f"{where}: `auth.cwd` must be an absolute path")
    return out


def _host(url: Any, where: str) -> str:
    if url is None:
        return ""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except (ValueError, TypeError, AttributeError):
        host = None
    if not host:
        raise ConfigError(f"{where}: not a URL")
    if parts.username or parts.password or parts.query:
        raise ConfigError(
            f"{where}: a login or a query in it would show in the list of processes"
        )
    return f"{host}:{port}" if port else host


def _uncertain(why: str) -> ConfigError:
    return ConfigError(
        f"{why}. The reviewer runs only where your Codex sends its requests. Define "
        f"the provider in {codex_home() / 'config.toml'} and name it in {PROVIDER_ENV}"
    )


def _usual(worker: dict[str, Any], main: dict[str, Any], starting: bool) -> str:
    """The provider the worker itself uses. Raises when it is not certain."""
    if worker.get("unseen"):
        raise _uncertain("how your Codex was started cannot be seen")
    if worker.get("overrides"):
        raise _uncertain(
            f"the command line of your Codex names {', '.join(worker['overrides'])}, "
            "so the address it uses is not certain"
        )
    record = _record(worker)
    if record is None and not (starting and worker.get("transcript")):
        raise _uncertain(
            "Codex left no record of this session (as with `--ephemeral`), so its "
            "provider is not certain"
        )
    name, client = record or (None, "")
    if client.startswith(WORK):
        raise ConfigError(
            "this chat runs in the ChatGPT Work mode of the app, and where that mode "
            "sends its requests cannot be verified. Reviews work in Codex mode: choose "
            "Codex in the mode menu at the top left and start a new chat there"
        )
    if record and client not in CLIENTS and not client.startswith("Codex "):
        raise _uncertain(
            f"this session belongs to the client {client!r}, which can give it "
            "another address"
        )
    expected: set[str] = set(worker.get("providers", ()))
    if not expected and worker.get("oss"):
        local = str(main.get("oss_provider") or "ollama")
        expected = {name or local} & {local, *LOCAL}
    elif not expected:
        configs = [_config(p) for p in worker.get("profiles", ())] or [main]
        expected = {str(c.get("model_provider") or OPENAI) for c in configs}
    if len(expected) != 1 or not expected >= {name or min(expected)}:
        raise _uncertain(
            f"Codex recorded the provider {name!r} for this session, its command line "
            f"or configuration names {sorted(expected)}"
        )
    return min(expected)


def _definition_of(name: str, configs: list[dict[str, Any]]) -> dict[str, Any]:
    """The configuration to take the provider from: all that define it agree."""
    seen: list[tuple[dict[str, Any], Any]] = []
    for config in configs:
        tables = config.get("model_providers")
        table = tables.get(name) if isinstance(tables, dict) else None
        urls = [config.get(key) for key in URL_KEYS] if name == OPENAI else []
        if table is not None or name in BUILT_IN:
            seen.append((config, (table, urls)))
    if not seen:
        raise ConfigError(
            f"the provider {name!r} is not defined in {codex_home() / 'config.toml'}. "
            f"Define it there, or name another one in {PROVIDER_ENV}"
        )
    if any(definition != seen[0][1] for _, definition in seen):
        raise ConfigError(
            f"a profile gives the provider {name!r} another address, so the one in "
            "use is not certain. Give that address a provider of its own "
            f"([model_providers.<name>] in {codex_home() / 'config.toml'})"
        )
    return seen[-1][0]


def resolve(worker: dict[str, Any] | None = None, *, starting: bool = False) -> Route:
    """The route of a Codex reviewer; `worker` is what `worker_info` gave, None
    when the worker is not Codex. Raises `ConfigError` when it is not certain.
    `starting`: Codex may not have written its record yet; to tell the user what is
    wrong already, never to send anything."""
    main = _config(None)
    configs = [main]
    if worker:
        configs += [_config(name) for name in worker.get("profiles", ())]
    configured = str(main.get("model_provider") or OPENAI)
    chosen = os.environ.get(PROVIDER_ENV)

    def usual() -> str:
        return configured if worker is None else _usual(worker, main, starting)

    name = chosen or usual()
    if not _ID.fullmatch(name):
        raise ConfigError(
            f"the provider name {name!r} is not supported (letters, digits, - and _)"
        )
    config = _definition_of(name, configs)
    providers = config.get("model_providers")
    table = providers.get(name) if isinstance(providers, dict) else None
    env: dict[str, str] = {}
    args = ["-c", f"model_provider={_toml(name)}"]
    host = ""
    if table is not None:
        definition = _definition(name, table, env)
        args += ["-c", f"model_providers.{name}={_toml(definition)}"]
        host = _host(definition.get("base_url"), "base_url")
    custom = name != OPENAI
    if name == OPENAI:
        for key in URL_KEYS:
            if config.get(key):
                host = _host(config[key], key)
                args += ["-c", f"{key}={_toml(config[key])}"]
                custom = True
    # Not to be undone by hiding the configuration either: the user's refusal.
    analytics = config.get("analytics")
    if isinstance(analytics, dict) and analytics.get("enabled") is False:
        args += ["-c", "analytics.enabled=false"]
    # The worker's model belongs to the worker's provider, the configured one to
    # the configured provider.
    model = None
    if worker and worker.get("model"):
        try:
            model = worker["model"] if name == usual() else None
        except ConfigError:  # an explicit provider beside an uncertain worker
            pass
    if model is None and name == (config.get("model_provider") or OPENAI):
        model = config.get("model")
    return Route(
        provider=name,
        args=tuple(args),
        env=env,
        host=host,
        custom=custom,
        address=_address(name, config),
        model=model if isinstance(model, str) and model else None,
    )
