from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from live_agent_review.redact import redact

# Linearity is judged by growth, not by wall time: a loaded machine slows both
# sizes alike. Making the text SCALE times longer makes a linear pass about
# SCALE times slower and a quadratic one SCALE**2 times; the limit sits halfway
# between the two on a log scale, so noise up to 2x either way does not flip it.
SCALE = 4
GROWTH_LIMIT = 8.0
# Times below this are noise; the smaller run is never counted as faster.
TIMER_FLOOR = 0.005
# A shared runner can stay slow for longer than one round of interleaved runs,
# which reads as superlinear growth. Superlinear work is slower in every round,
# a slowdown of the machine is not: growth fails only if every round exceeds the
# limit, and a round within it ends the measurement.
ROUNDS = 3


def growth(
    make: Callable[[int], str],
    repeats: int = 5,
    *,
    run: Callable[[str], object] = redact,
    clock: Callable[[], float] = time.perf_counter,
) -> float:
    """Time of `run(make(SCALE))` over `run(make(1))`, best of `repeats`
    interleaved runs of each, in up to `ROUNDS` rounds: the lowest round, and
    the first one within `GROWTH_LIMIT` ends it."""
    small, large = make(1), make(SCALE)
    lowest = float("inf")
    for _ in range(ROUNDS):
        best = {1: float("inf"), SCALE: float("inf")}
        for _ in range(repeats):
            for k, text in ((1, small), (SCALE, large)):
                started = clock()
                run(text)
                best[k] = min(best[k], clock() - started)
        lowest = min(lowest, best[SCALE] / max(best[1], TIMER_FLOOR))
        if lowest <= GROWTH_LIMIT:
            break
    return lowest


class FakeWork:
    """A virtual clock and a job whose cost is set per call: the measurement
    itself is judged without wall time."""

    def __init__(self, cost: Callable[[int, int], float]) -> None:
        self.cost = cost  # (call number, text length) -> seconds
        self.now = 0.0
        self.calls = 0

    def clock(self) -> float:
        return self.now

    def run(self, text: str) -> None:
        self.now += self.cost(self.calls, len(text))
        self.calls += 1


def sized(k: int) -> str:
    return "x" * (32_768 * k)


def test_growth_rejects_quadratic_work_in_every_round() -> None:
    work = FakeWork(lambda call, n: (n / 32_768) ** 2 * 0.01)
    assert growth(sized, run=work.run, clock=work.clock) > GROWTH_LIMIT


def test_growth_outlasts_a_slowdown_of_one_whole_round() -> None:
    # The machine is slow for the first 10 calls (one round of 5 interleaved
    # pairs): every large run of that round is 3x slower. Linear work.
    def cost(call: int, n: int) -> float:
        base = n / 32_768 * 0.01
        return base * 3 if call < 10 and n > 32_768 else base

    work = FakeWork(cost)
    assert growth(sized, run=work.run, clock=work.clock) <= GROWTH_LIMIT


PEM = "-----BEGIN PRIVATE KEY-----\nMIIabc\ndef\n-----END PRIVATE KEY-----"


def test_pem_block() -> None:
    assert redact(f"a {PEM} b") == "a [redacted:pem] b"


def test_unclosed_pem_runs_to_the_end() -> None:
    text = "x -----BEGIN RSA PRIVATE KEY-----\nMIIabc\nmore"
    assert redact(text) == "x [redacted:pem]"


def test_url_password() -> None:
    assert (
        redact("clone https://bob:hunter2@example.com/r.git")
        == "clone https://bob:[redacted:url-password]@example.com/r.git"
    )


@pytest.mark.parametrize("scheme", ["Bearer", "Basic"])
def test_bearer_and_basic_tokens(scheme: str) -> None:
    out = redact(f"Authorization: {scheme} dXNlcjpwYXNz123=")
    assert out == f"Authorization: {scheme} [redacted:bearer]"


def test_name_value_pairs() -> None:
    assert redact("API_KEY=abc123 next") == "API_KEY=[redacted:secret] next"
    assert redact('password: "my pass" ok') == "password: [redacted:secret] ok"
    assert redact("db_passwd = x") == "db_passwd = [redacted:secret]"
    assert redact('{"client_secret": "abc"}') == '{"client_secret": [redacted:secret]}'
    assert redact("MY_CREDENTIAL='a b'") == "MY_CREDENTIAL=[redacted:secret]"


@pytest.mark.parametrize(
    "token",
    [
        "sk-" + "a1" * 10,
        "ghp_" + "A" * 36,
        "gho_" + "b" * 36,
        "ghs_" + "c" * 36,
        "github_pat_" + "d1" * 20,
        "glpat-" + "e1" * 10,
        "AKIA" + "ABCDEFGH12345678",
        "ASIA" + "ABCDEFGH12345678",
        "xoxb-" + "1234567890-abcdefghij",
        "AIza" + "a" * 35,
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU",
    ],
)
def test_known_token_prefixes(token: str) -> None:
    assert redact(f"use {token} now") == "use [redacted:token] now"


def test_long_hex() -> None:
    assert redact("h " + "deadbeef" * 4) == "h [redacted:hex]"
    assert redact("sha " + "0123456789abcdef" * 2 + "01234567") == "sha [redacted:hex]"


def test_long_mixed_base64() -> None:
    assert redact("b " + "xY7" * 14) == "b [redacted:base64]"


def test_plain_text_is_unchanged() -> None:
    samples = [
        "=== 1 failed, 3 passed in 0.12s ===",
        'Traceback (most recent call last):\n  File "x.py", line 3, in <module>\n'
        "    d['a']\nKeyError: 'a'",
        "commit 81d32a4 fixes it",
        "edit src/live_agent_review/store.py now",
        "C:/Users/khodo/AppData/Local/Temp/claude/s/458409271826/scratchpad/x",
        "z" * 60,
        "Basic functionality works",
        "task-abcdefghijklmnopqrstuv",
    ]
    for sample in samples:
        assert redact(sample) == sample


def test_large_text_is_processed_in_linear_time() -> None:
    pieces = [
        "key= 'a ",
        "token: ",
        "aB3" * 30,
        "-----BEGIN X",
        "https://u:p",
        "Bearer ",
        "A" * 100,
    ]
    unit = "".join(pieces) + " lorem ipsum 81d32a4 "
    assert growth(lambda k: unit * (625 * k)) <= GROWTH_LIMIT


def test_large_plain_text_is_linear() -> None:
    def make(k: int) -> str:
        return ("keyword" * 40 + " ") * (250 * k) + "x" * (31_250 * k)

    assert growth(make) <= GROWTH_LIMIT


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mysql --password hunter2 -h x", "mysql --password [redacted:secret] -h x"),
        ("run --api-key=abc123 now", "run --api-key=[redacted:secret] now"),
        ('x --token "a b" y', "x --token [redacted:secret] y"),
        (
            "curl -u admin:hunter2 https://x",
            "curl -u admin:[redacted:secret] https://x",
        ),
        ("curl --user admin:hunter2 u", "curl --user admin:[redacted:secret] u"),
    ],
)
def test_flag_secrets(text: str, expected: str) -> None:
    assert redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "--- PASS: TestX (0.00s)",
        "5 passed in 0.1s",
        "mkdir -p dir",
        "docker login -p x",
        "export PASS=hunter2",
        "ls --all --color=never",
        "curl -u admin x",
    ],
)
def test_flag_rule_leaves_ordinary_text(text: str) -> None:
    assert redact(text) == text


HOSTILE_SIZE = 256 * 1024
HOSTILE = {
    "jwt_underscore": "eyJaaaaa_",
    "jwt_long": "eyJ" + "a" * 1000 + "_",
    "sk": "sk-",
    "a": "a",
    "b64": "A1b",
    "hex": "0" * 1000 + "z",
    "key": "key",
    "key_sep": "key=",
    "pem": "-----BEGIN A-----",
    "url": "://a:b",
    "bearer": "Bearer ",
    "flag": "--token ",
    "user": "-u a:",
    "ghp": "ghp_",
    "xox": "xoxb-",
    "eyj": "eyJ",
    "slash": "a/b",
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_hostile_inputs_are_linear(name: str) -> None:
    unit = HOSTILE[name]

    def make(k: int) -> str:
        size = HOSTILE_SIZE // 8 * k
        return (unit * (size // len(unit) + 1))[:size]

    assert growth(make) <= GROWTH_LIMIT


@pytest.mark.parametrize(
    "make",
    [
        lambda k: "eyJ" + "a" * (HOSTILE_SIZE // 8 * k),
        lambda k: "a" * (HOSTILE_SIZE // 8 * k),
        lambda k: "0" * (HOSTILE_SIZE // 8 * k) + "z",
    ],
    ids=["eyj_run", "a_run", "hex_run"],
)
def test_single_huge_run_is_linear(make: Callable[[int], str]) -> None:
    assert growth(make) <= GROWTH_LIMIT
