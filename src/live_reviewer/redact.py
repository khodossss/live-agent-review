"""Masking of secret-looking text before it is stored in the journal.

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
"""

from __future__ import annotations

import re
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


def _mask(kind: str) -> str:
    return f"[redacted:{kind}]"


def _bearer(m: Match[str]) -> str:
    token = m.group(3)
    if m.group(1) == "Basic" and not any(c.isdigit() or c in "+/=" for c in token):
        return m.group(0)
    return f"{m.group(1)}{m.group(2)}{_mask('bearer')}"


def _base64(m: Match[str]) -> str:
    s = m.group(0)
    mixed = (
        any(c.islower() for c in s)
        and any(c.isupper() for c in s)
        and any(c.isdigit() for c in s)
    )
    if not mixed or s.count("/") > 2:
        return s
    return _mask("base64")


def redact(text: str) -> str:
    text = _PEM.sub(_mask("pem"), text)
    text = _URL_PASSWORD.sub(lambda m: f"{m.group(1)}:{_mask('url-password')}", text)
    text = _BEARER.sub(_bearer, text)
    text = _FLAG.sub(
        lambda m: m.group(0)[: m.start(1) - m.start(0)] + _mask("secret"), text
    )
    text = _USER.sub(
        lambda m: m.group(0)[: m.start(1) - m.start(0)] + _mask("secret"), text
    )
    text = _PAIR.sub(
        lambda m: m.group(0)[: m.start(2) - m.start(0)] + _mask("secret"), text
    )
    text = _PREFIXED.sub(_mask("token"), text)
    text = _HEX.sub(_mask("hex"), text)
    text = _BASE64.sub(_base64, text)
    return text
