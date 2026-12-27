from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from live_agent_review.redact import redact, redact_diff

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
        "C:/Users/u/AppData/Local/Temp/claude/s/458409271826/scratchpad/x",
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


# -- code on its way to the reviewer -------------------------------------------

# In two parts, so that a scanner of repositories does not take them for real ones.
STRIPE = "sk_" + "live_abcdefghijklmnop1234"
SLACK = "hooks." + "slack.com"
HEX = "0123456789abcdef" * 2
RANDOM = "q7Zt2LmX9vKp4RsW1yBn6HdJ3cFg8TaU5eQo0iVx"


def diff(body: str, name: str = "app.py") -> str:
    return (
        f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n{body}"
    )


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        (f'+API_KEY = "{HEX}"', HEX),
        (f'+const apiKey: string = "{HEX}";', HEX),
        (f"-  clientSecret: '{RANDOM}',", RANDOM),
        (' "password": "hunter2!"', "hunter2!"),
        ('+db_password: str = "correct1horse"', "correct1horse"),
        ('+os.environ["API_TOKEN"] = "abc123def"', "abc123def"),
        ('+    token=f"abc123def"', "abc123def"),
        ("+x = connect('postgres://app:s3cr3t@db/x')", "s3cr3t"),
        ("+headers = {'X': 'Bearer abcdef0123456789'}", "abcdef0123456789"),
        (f"+stripe.key('{STRIPE}')", STRIPE),
        ("+AWS = 'AKIAIOSFODNN7EXAMPLE'", "AKIAIOSFODNN7EXAMPLE"),
        (f"+blob = '{RANDOM}'", RANDOM),
        ("+export DB_PASSWORD=hunter22", "hunter22"),
        (
            f"+u = 'https://{SLACK}/services/T0/B0/abcdefghijklmnop'",
            "abcdefghijk",
        ),
    ],
)
def test_a_secret_in_code_is_masked(line: str, secret: str) -> None:
    masked = redact_diff(diff(line))
    assert secret not in masked and "[redacted:" in masked
    assert masked.count("\n") == diff(line).count("\n")
    assert redact_diff(masked) == masked


@pytest.mark.parametrize(
    "line",
    [
        "+token = next(tokens)",
        "+def login(user: str, password: str) -> Token:",
        '+password = os.environ["DB_PASSWORD"]',
        "+  secret: ${{ secrets.DEPLOY_KEY }}",
        '+API_KEY = "your-api-key-1"',
        '+    token = "${TOKEN_1}"',
        '+TOKEN_URL = "https://auth.test/oauth2/token"',
        '+field = {"password": "Password", "token": "csrf_token"}',
        '+cache_key = "user:42"',
        "+url = f'postgres://{user}:{password}@{host}'",
        "+  uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
        '+  "integrity": "sha512-' + RANDOM * 2 + '=="',
        "+def test_returns404WhenTheUserIsNotFoundInTheDatabase42(self): ...",
        "+<div class='sk-fading-circle-container'>",
        "+    if token == Token.STRING and keys[0] != secret:",
        "+raise ValueError('the password must have 8 characters')",
        "+max_tokens = 4096",
        "index 3d3c42e5aac5..b1b2c3d4e5f6 100644",
    ],
)
def test_ordinary_code_reaches_the_reviewer_as_it_is(line: str) -> None:
    assert redact_diff(diff(line)) == diff(line)


def test_values_without_quotes_count_in_configuration() -> None:
    line = "+  password: hunter2x"
    assert "hunter2x" not in redact_diff(diff(line, "deploy/values.yaml"))
    assert "hunter2x" in redact_diff(diff(line, "app.ts"))  # there it is a name
    both = diff(line, "a.yml") + "\n" + diff(line, "b.ts")
    assert redact_diff(both).count("hunter2x") == 1


def test_a_private_key_in_a_diff_keeps_its_lines() -> None:
    body = "\n".join(f"+{RANDOM[n:]}{RANDOM[:n]}" for n in range(3))
    key = f"+-----BEGIN RSA PRIVATE KEY-----\n{body}\n+-----END RSA PRIVATE KEY-----"
    masked = redact_diff(diff(f"{key}\n+x = 1"))
    assert masked.endswith("\n+x = 1") and RANDOM[5:20] not in masked
    assert masked.count("\n") == diff(f"{key}\n+x = 1").count("\n")
    # Without an end only what looks like a key goes, the code after it stays.
    cut = redact_diff(diff("+-----BEGIN PRIVATE KEY-----\n+MIIabc\n+x = f(1)\n+y = 2"))
    assert "MIIabc" not in cut and cut.endswith("+x = f(1)\n+y = 2")
    escaped = (
        f'+k = "-----BEGIN PRIVATE KEY-----\\nMII{RANDOM}\\n-----END PRIVATE KEY-----"'
    )
    assert RANDOM not in redact_diff(diff(escaped))


@pytest.mark.parametrize(
    ("place", "above"),
    [
        ("@@ -2,4 +2,4 @@", f' API_KEY = "{HEX}"'),
        ("@@ -12 +12,0 @@", " password: hunter2x"),
        # Git cuts the line at 80 characters: a value without its end.
        ("@@ -7,0 +8,2 @@", f' settings = connect("app", password="hunter2x{RANDOM}'),
        ("@@ -2,4 +2,4 @@", " password = hunter2x\r"),
    ],
)
def test_the_line_git_repeats_in_a_hunk_header_is_dropped(
    place: str, above: str
) -> None:
    """The numbers stay: the reviewer names lines by them."""
    text = diff(" a = 1\n-b = 1\n+b = 2").replace("@@ -1 +1 @@", place + above)
    masked = redact_diff(text)
    assert place in masked.split("\n") and above.strip() not in masked
    assert masked == text.replace(above, "")


@pytest.mark.parametrize("mark", ["-- a/", "-- /dev/null ", "++ b/"])
def test_a_changed_line_that_looks_like_a_file_header_is_masked(mark: str) -> None:
    """A removed `-- a/x` of SQL reads `--- a/x` in a diff."""
    line = f"{mark[0]}{mark}x password='hunter2x'"
    masked = redact_diff(diff(f" a = 1\n{line}\n+b = 2\n@@ -9 +9 @@\n{line}"))
    assert masked == diff(f" a = 1\n{line}\n+b = 2\n@@ -9 +9 @@\n{line}").replace(
        "hunter2x", "[redacted:secret]"
    )
    # Neither does it end a key, whose next lines would go as they are.
    key = f"+-----BEGIN PRIVATE KEY-----\n+MIIabc\n{line}\n+-----BEGIN PRIVATE KEY-----"
    assert "hunter2x" not in redact_diff(diff(f"{key}\n+MIIdef"))


def test_the_lines_git_writes_about_a_file_stay() -> None:
    name = "token=abc123def/a.py"  # masked in code, but a name of a file is not
    head = (
        f"diff --git a/{name} b/{name}\nsimilarity index 90%\nrename from {name}\n"
        f"rename to {name}\nindex 92e2d6b..66113f2 100644\n"
        f"--- a/{name}\n+++ b/{name}\n"
        "@@ -1 +1 @@\n-a = 1\n+a = 2\n\\ No newline at end of file\n"
    )
    new = f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n"
    new += f"+++ b/{name}\n"
    text = f"{head}{new}@@ -0,0 +1 @@\n+b = 1\n{head}"
    assert redact_diff(text) == text


@pytest.mark.parametrize("quote", ["", '"'])
@pytest.mark.parametrize("kind", ["RSA PRIVATE KEY", "PGP PRIVATE KEY BLOCK"])
def test_the_end_of_a_key_whose_head_is_above_the_hunk(kind: str, quote: str) -> None:
    def row(mark: str, text: str) -> str:
        return f"{mark}{quote}{text}" + (f"\\n{quote}" if quote else "")

    end = row(" ", f"-----END {kind}-----")
    body = [
        row(" ", RANDOM + RANDOM[::-1]),
        row("-", "madeUpOld70="),
        row("+", "madeUpTail71=="),
    ]
    text = diff("\n".join([" x = f(1)", *body, end, "+y = 2"]))
    masked = redact_diff(text)
    assert "madeUp" not in masked and RANDOM not in masked
    assert " x = f(1)\n" in masked and masked.endswith(f"\n{end}\n+y = 2")
    assert masked.count("\n") == text.count("\n") and redact_diff(masked) == masked


@pytest.mark.parametrize(
    "ordinary",
    [
        " total\n -----END CERTIFICATE-----",
        ' value\n+END = "-----END PRIVATE KEY-----"',
        " x = f(1)\n+-----END PRIVATE KEY-----",
    ],
)
def test_other_lines_above_an_end_of_a_key_stay(ordinary: str) -> None:
    assert redact_diff(diff(ordinary)) == diff(ordinary)


def test_the_end_of_a_key_masks_nothing_of_another_hunk_or_file() -> None:
    end = " -----END PRIVATE KEY-----"
    text = diff(f" total\n@@ -9 +9 @@\n{end}") + "\n" + diff(end, "b.py")
    assert redact_diff(text) == text


def test_code_that_looks_like_a_hunk_header_stays() -> None:
    body = " @@ -1,2 +1,2 @@ def f():\n+@@ -1 +1 @@ x = 1\n-@@ y @@ z"
    assert redact_diff(diff(body)) == diff(body)


@pytest.mark.parametrize(
    "unit",
    ["password", "password = ", "a" * 9 + "B1", "sk-", "://a:", "key: x[", "Bearer "],
)
def test_a_hostile_line_of_a_diff_is_linear(unit: str) -> None:
    def make(k: int) -> str:
        return diff("+" + unit * (32_768 * k // len(unit)))

    assert growth(make, run=redact_diff) <= GROWTH_LIMIT


@pytest.mark.parametrize("unit", [" abcd\n", " abcd\n -----END PRIVATE KEY-----\n"])
def test_many_lines_of_a_key_without_its_head_are_linear(unit: str) -> None:
    def make(k: int) -> str:
        return diff(unit * (32_768 * k // len(unit)) + " -----END PRIVATE KEY-----")

    assert growth(make, run=redact_diff) <= GROWTH_LIMIT
