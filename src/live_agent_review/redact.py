"""Masking of secret-looking text before it is stored or sent to a reviewer.

`redact(text)` replaces what the patterns recognise with `[redacted:<kind>]` and
leaves everything else untouched. Applied to all free text the journal keeps
(prompt, command, descriptions, errors, final message); never to paths.

Patterns run in a fixed order: PEM blocks, URL passwords, Bearer/Basic tokens,
`name = value` pairs whose name holds KEY/TOKEN/SECRET/PASSWORD/PASSWD/
CREDENTIAL, long flags with such a name (`--password x`) and `-u/--user
name:password`, known token prefixes, long hex, long mixed-case base64.

Invariants:
- every pattern is linear in the text length: it is anchored on a fixed marker
  or, for prefixed tokens, hex and base64, only starts where the preceding
  character is outside the whole character class of its run (so a run is
  scanned once, not once per position), and repeats that can fail after a long
  scan are bounded. Tests feed hostile 256 KB inputs for each pattern family;
- ordinary text (test summaries, tracebacks, short SHAs, paths) is not changed.

Known costs, accepted: full 40-char commit SHAs and `key=...` in ordinary code
are masked too (so is `docker run -u 1000:1000`); a secret in an unusual shape
is not caught. Short `-p` and the name `PASS` are left alone on purpose: too many
false hits (`PASSED`, `--- PASS:`). Two narrowings keep
prose and paths intact: `Basic <word>` is masked only when the word has a digit
or one of `+/=`, and a base64 candidate with more than two `/` is a path.

`redact_diff(diff)` is for code on its way to the reviewer. `redact` would mask
`token = next(tokens)` or a commit SHA there and leave nothing to review, so this
one is narrow: private keys, tokens of a known form, passwords in URLs, `Bearer` and
`Basic` literals, a literal given to a name that ends in password, secret, token or
the like, and long random base64. Code that reads a secret from somewhere, a
placeholder and a plain word are left alone. In configuration files, by the name in
the `diff --git` line, and for `NAME=value` a value without quotes counts too.
It works line by line and keeps every line, so line numbers still hold.
Not caught, among others: a password that is a plain word, a secret split over
lines or given to a harmless name, hex without a telling name (it looks like a hash).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from re import Match

_PEM = re.compile(
    r"-----BEGIN [A-Z0-9 ]{1,64}-----.*?(?:-----END [A-Z0-9 ]{1,64}-----|\Z)",
    re.DOTALL,
)
_URL_PASSWORD = re.compile(r"(?<=://)([^\s:/@]{1,256}):([^\s@/]{1,512})(?=@)")
_BEARER = re.compile(r"\b(Bearer|Basic|bearer)([ \t]+)([A-Za-z0-9._~+/=-]{8,})")
_PAIR = re.compile(
    r"(?i:key|token|secret|password|passwd|credential)(?!Error|Exception)"
    r"[A-Za-z0-9_.-]{0,64}([\"']?[ \t]*[:=][ \t]*)"
    r"(\"[^\"\n]{0,1000}\"|'[^'\n]{0,1000}'|[^\s\"']{1,1000})"
)
_PREFIXED = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    r"sk-[A-Za-z0-9_-]{16,}"
    r"|[rs]k_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|whsec_[A-Za-z0-9+/=]{16,}"
    r"|hf_[A-Za-z0-9]{30,}"
    r"|npm_[A-Za-z0-9]{36}"
    r"|pypi-[A-Za-z0-9_-]{50,}"
    r"|GOCSPX-[A-Za-z0-9_-]{20,}"
    r"|SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"
    r"|xapp-[A-Za-z0-9-]{10,}"
    r"|gh[pousr]_[A-Za-z0-9]{16,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|AIza[A-Za-z0-9_-]{35}"
    r"|eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"
    r")"
)
# `--password hunter2`, `--api-key=abc`: long flags whose name says "secret".
_FLAG = re.compile(
    r"(?<![\w-])--[A-Za-z0-9-]{0,64}"
    r"(?i:key|token|secret|password|passwd|credential)[A-Za-z0-9-]{0,64}"
    r"(?:[ \t]+|=)(?!--)"
    r"(\"[^\"\n]{0,1000}\"|'[^'\n]{0,1000}'|[^\s\"']{1,1000})"
)
# `-u name:password`, `--user name:password`: only the part after the colon.
_USER = re.compile(r"(?<![\w-])(?:-u|--user)(?:[ \t]+|=)[^\s:]{1,256}:([^\s]{1,512})")
_HEX = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{32,}(?![0-9A-Za-z])")
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{40,}={0,2}")


_MARK = re.compile(r"\[redacted:[a-z0-9-]+\]")
_ESCAPED = re.compile(r"\\[nrt]")


def _mask(kind: str) -> str:
    return f"[redacted:{kind}]"


def _is_bearer(m: Match[str]) -> bool:
    token = m.group(3)
    return m.group(1) != "Basic" or any(c.isdigit() or c in "+/=" for c in token)


def _is_base64(s: str) -> bool:
    mixed = (
        any(c.islower() for c in s)
        and any(c.isupper() for c in s)
        and any(c.isdigit() for c in s)
    )
    return mixed and s.count("/") <= 2


def redact(text: str) -> str:
    return redact_counted(text)[0]


def redact_counted(text: str) -> tuple[str, Counter[str]]:
    """`redact`, and how many places of each kind it hid, never too few. A value that
    is nothing but marks of an earlier masking, such as `token=[redacted:token]`, may
    get another mark and is not counted; `token: Bearer x` counts twice."""
    found: Counter[str] = Counter()

    def mask(kind: str, m: Match[str], group: int = 0) -> str:
        """The match with `group`, its last part, replaced by a mark."""
        hidden = m.group(group)
        rest = _MARK.sub("", hidden)
        # In JSON a line end is `\\n` in letters.
        if rest == hidden or _ESCAPED.sub("", rest).strip("\"' \t.,;:)}]\\"):
            found[kind] += 1
        return m.group(0)[: m.start(group) - m.start(0)] + _mask(kind)

    text = _PEM.sub(lambda m: mask("pem", m), text)
    text = _URL_PASSWORD.sub(lambda m: mask("url-password", m, 2), text)
    text = _BEARER.sub(
        lambda m: mask("bearer", m, 3) if _is_bearer(m) else m.group(0), text
    )
    text = _FLAG.sub(lambda m: mask("secret", m, 1), text)
    text = _USER.sub(lambda m: mask("secret", m, 1), text)
    text = _PAIR.sub(lambda m: mask("secret", m, 2), text)
    text = _PREFIXED.sub(lambda m: mask("token", m), text)
    text = _HEX.sub(lambda m: mask("hex", m), text)
    text = _BASE64.sub(
        lambda m: mask("base64", m) if _is_base64(m.group(0)) else m.group(0), text
    )
    return text, found


# -- code on its way to the reviewer -------------------------------------------

# With what may stand in one line of JSON or a string: the whole key, `\\n` escaped.
_KEY_LINE = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY[A-Z ]{0,10}-----"
    r"(?:[^-\n]{0,20000}-----END [A-Z0-9 ]{1,60}-----)?"
)
_KEY_END = re.compile(r"-----END [A-Z0-9 ]{1,60}-----")
# A line of the body of a key, or of its headers, with the mark of the diff.
_KEY_BODY = re.compile(
    r"([ +-]?\s*[\"']?)(?:[A-Za-z0-9+/=]+|[A-Z][A-Za-z-]+: [^\n]*)?"
    r"((?:\\n)?[\"',;+\s\\]*)"
)
# The same above an end whose head is not in the hunk; long lines are masked by then.
_KEY_TAIL = re.compile(
    r"([ +-]\s*[\"']?)(?:[A-Za-z0-9+/=]|\[redacted:[a-z0-9-]+\])+"
    r"((?:\\n)?[\"']?[ \t]*[,;+\\]?\s*)"
)
_KEY_TAIL_END = re.compile(
    r"[ +-]\s*[\"']?-----END [A-Z0-9 ]{0,40}PRIVATE KEY[A-Z ]{0,10}-----"
)
_HOOK_URL = re.compile(
    r"(hooks\.slack\.com/services/|discord(?:app)?\.com/api/webhooks/)[A-Za-z0-9/_-]{20,}"
)
_CODE_BEARER = re.compile(r"\b(Bearer|Basic|bearer|basic) ([A-Za-z0-9._~+/=-]{16,})")
_NAME = (
    r"(?:password|passwd|pwd|passphrase|secret|token|credentials?|api[_-]?key"
    r"|(?:access|private|secret|signing|encryption|account|auth|master)[_-]?key)"
)
_HINTS = ("pass", "pwd", "secret", "token", "credential", "key")  # of `_NAME`
_LITERAL = re.compile(
    rf"(?i:{_NAME})[\"']?\]?"
    # A type between the name and the value: `: str = `, `: string = `.
    r"(?:[ \t]{0,8}:[ \t]{0,8}[A-Za-z][\w.\[\]| ]{0,40}(?==))?"
    r"[ \t]{0,40}(?::=|=>|[:=(,])[ \t]{0,40}[a-zA-Z]{0,2}"
    r"(?:\"([^\"\n]{6,1000})\"|'([^'\n]{6,1000})'|`([^`\n]{6,1000})`)"
)
_BARE = re.compile(
    rf"(?i:{_NAME})[\"']?[ \t]{{0,40}}[:=][ \t]{{0,40}}([^\s\"'`#,;]{{6,1000}})"
)
_SHELL = re.compile(
    r"\b[A-Z][A-Z0-9_]{0,60}(?:PASSWORD|PASSWD|PWD|SECRET|TOKEN|KEY|PASSPHRASE)"
    r"=([^\s\"'`#,;]{6,1000})"
)
_CONFIG_FILE = re.compile(
    r"(?i)(?:\.(?:ya?ml|ini|cfg|conf|config|properties|toml|env|envrc|tfvars|sh|bash"
    r"|zsh|ps1|cmd|bat|example|sample|template)|dockerfile[\w.-]*|\.env[\w.-]*)$"
)
# Values that only point at a secret, or stand for one.
_REFERENCE = re.compile(
    r"[$%{<\[(?]|\*{3}|\.{3}|(?i:env|process|config|settings|args|self|this|vault|os)[.:\[]"
    r"|(?i:your|change|example|placeholder|redacted|dummy|fake|xxx|todo|none\b|null\b)"
)
_RUN = re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9_-])")
_DIGEST = re.compile(r"(?i:sha\d{1,3}[-:=]|integrity|base64,)[\"' ]{0,4}$")
RUN_ENTROPY = 4.6  # bits a character: random base64 of 40 has about 4.9, names 4.2


def _entropy(text: str) -> float:
    size = len(text)
    return -sum(n / size * math.log2(n / size) for n in Counter(text).values())


def _secret_value(value: str) -> bool:
    """Whether a literal given to a telling name looks like the secret itself."""
    if any(c.isspace() for c in value) or _REFERENCE.match(value):
        return False
    if "://" in value or not any(c.isalpha() for c in value):
        return False
    if "/" in value and _entropy(value) < 4:  # a path
        return False
    # `csrf_token`, `Password`, `api.key.name`: a word, not a secret.
    return any(not c.isalpha() and c not in "_-./:" for c in value)


def _named(m: Match[str]) -> str:
    group = next(n for n in range(1, m.re.groups + 1) if m.group(n) is not None)
    if not _secret_value(m.group(group)):
        return m.group(0)
    start, end = m.start(group) - m.start(), m.end(group) - m.start()
    return m.group(0)[:start] + _mask("secret") + m.group(0)[end:]


def _bare(m: Match[str]) -> str:
    # A call, an index or an attribute is code, also in a script.
    if re.search(r"[()\[\]{}]|^[A-Za-z_]\w*\.[A-Za-z_]", m.group(1)):
        return m.group(0)
    return _named(m)


def _token(m: Match[str]) -> str:
    # `sk-` also begins names of CSS classes.
    return _mask("token") if any(c.isdigit() for c in m.group(0)) else m.group(0)


def _code_bearer(m: Match[str]) -> str:
    if not any(c.isdigit() for c in m.group(2)):
        return m.group(0)
    return f"{m.group(1)} {_mask('bearer')}"


def _url_password(m: Match[str]) -> str:
    if _REFERENCE.match(m.group(2)):
        return m.group(0)
    return f"{m.group(1)}:{_mask('url-password')}"


def _run(m: Match[str]) -> str:
    text = m.group(0)
    kinds = (str.islower, str.isupper, str.isdigit)
    random = (
        all(any(kind(c) for c in text) for kind in kinds)
        and _entropy(text) >= RUN_ENTROPY
        and not _DIGEST.search(m.string, max(0, m.start() - 20), m.start())
    )
    return _mask("base64") if random else text


def _code_line(line: str, config: bool) -> str:
    line = _KEY_LINE.sub(_mask("private-key"), line)
    if "://" in line:
        line = _URL_PASSWORD.sub(_url_password, line)
        line = _HOOK_URL.sub(lambda m: m.group(1) + _mask("token"), line)
    line = _PREFIXED.sub(_token, line)
    lower = line.lower()
    if "bearer " in lower or "basic " in lower:
        line = _CODE_BEARER.sub(_code_bearer, line)
    if any(hint in lower for hint in _HINTS):
        line = _LITERAL.sub(_named, line)
        line = (_BARE if config else _SHELL).sub(_bare, line)
    return _RUN.sub(_run, line)


# Git repeats a line of the file after the second `@@`, cut at 80 characters: a value
# without its end is not recognised, so the whole rest goes.
_HUNK = re.compile(r"^(@@ -\S+ \+\S+ @@).*")
_FILE_LINES = ("--- a/", "+++ b/", "--- /dev/null", "rename ", "copy ")


def _mask_key_tail(out: list[str]) -> None:
    """Mask the lines of a key at the end of `out`: its end came without its head."""
    for n in range(len(out) - 1, -1, -1):
        body = _KEY_TAIL.fullmatch(out[n])
        if body is None:
            return
        out[n] = f"{body.group(1)}{_mask('private-key')}{body.group(2)}"


def redact_diff(diff: str) -> str:
    """`diff` with recognised secrets masked, line for line.

    Names of files stand only between `diff --git` and the first `@@` (`head`). Below
    it `--- a/x` is a removed `-- a/x`: code like any other. No line of code begins
    with `diff --git` or `@@`, there is always the mark of the diff before it."""
    out: list[str] = []
    config = in_key = False
    head = True
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            config, in_key = _CONFIG_FILE.search(line.rstrip()) is not None, False
            head = True
        elif line.startswith("@@ "):
            in_key = head = False
            line = _HUNK.sub(r"\1", line)
        elif head and line.startswith(_FILE_LINES):
            pass
        elif in_key:
            body = _KEY_BODY.fullmatch(line)
            if _KEY_END.search(line) or body is None:
                in_key = False
            if body is not None:
                line = f"{body.group(1)}{_mask('private-key')}{body.group(2)}"
            else:
                line = _code_line(line, config)
        else:
            if _KEY_TAIL_END.match(line):
                _mask_key_tail(out)
            begun = _KEY_LINE.search(line)
            in_key = begun is not None and not _KEY_END.search(line)
            line = _code_line(line, config)
        out.append(line)
    return "\n".join(out)
