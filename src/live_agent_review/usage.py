"""What the reviewer spent: tokens and dollars, per call and per session.

The review process puts `usage` into the `reviews.jsonl` row of a call
(`from_claude`, `from_codex`); `live-agent-review usage` adds the rows up
(`report`). The hook never imports this module.

- The four counters (`KEYS`) do not overlap: `input` is what was neither read
  from the prompt cache nor written to it. Codex counts cached tokens inside its
  input, so they are taken out.
- Claude Code: `modelUsage`, summed over its models. It holds the small helper
  model as well and adds up to `total_cost_usd`; `usage` has the main model only.
- Codex names no price: its calls have tokens and no dollars.
- Unknown is not zero. A call that was killed, gave no readable answer or was
  recorded before tokens were kept has no `usage`; the report counts such calls
  apart and says its sums do not hold them.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from live_agent_review.triggers import counts_against_cap

Row = dict[str, Any]
KEYS = ("input", "cache_write", "cache_read", "output")
_CLAUDE = ("inputTokens", "cacheCreationInputTokens", "cacheReadInputTokens")


def _count(source: Row, key: str) -> int:
    value = source.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def from_claude(answer: Row) -> dict[str, int] | None:
    models = answer.get("modelUsage")
    if not isinstance(models, dict):
        return None
    used = [m for m in models.values() if isinstance(m, dict)]
    if not used:
        return None
    counters = zip(KEYS, (*_CLAUDE, "outputTokens"), strict=True)
    return {ours: sum(_count(m, theirs) for m in used) for ours, theirs in counters}


def from_codex(stdout: str) -> dict[str, int] | None:
    """The last `turn.completed` event of `codex exec --json`."""
    for line in reversed(stdout.splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "turn.completed":
            continue
        used = event.get("usage")
        if not isinstance(used, dict):
            return None
        read = _count(used, "cached_input_tokens")
        write = _count(used, "cache_write_input_tokens")
        return {
            "input": max(0, _count(used, "input_tokens") - read - write),
            "cache_write": write,
            "cache_read": read,
            "output": _count(used, "output_tokens"),
        }
    return None


def _line(rows: Sequence[Row]) -> str:
    """One line about the calls in `rows`."""
    used = [r["usage"] for r in rows if isinstance(r.get("usage"), dict)]
    prices = [
        r["cost_usd"]
        for r in rows
        if isinstance(r.get("cost_usd"), int | float)
        and not isinstance(r["cost_usd"], bool)
    ]
    parts = [f"calls {len(rows)}"]
    if used:
        parts += [
            f"{key.replace('_', ' ')} {sum(_count(u, key) for u in used):,}"
            for key in KEYS
        ]
    if prices:
        parts.append(f"${sum(prices):.2f}")
    text = ", ".join(parts)
    unknown = [
        f"{what} unknown for {len(rows) - len(known)}"
        for what, known in (("tokens", used), ("price", prices))
        if len(known) < len(rows)
    ]
    return f"{text} ({'; '.join(unknown)})" if unknown else text


def _groups(calls: Sequence[Row], key: str) -> list[str]:
    names = sorted({str(r.get(key)) for r in calls})
    return [
        f"  {name}: {_line([r for r in calls if str(r.get(key)) == name])}"
        for name in names
    ]


def report(sessions: Sequence[tuple[str, Sequence[Row]]], details: bool) -> list[str]:
    """Lines for the sessions, given as (id, rows of `reviews.jsonl`). Only rows
    that reached the model count. `details` adds each trigger and reviewer."""
    lines: list[str] = []
    total: list[Row] = []
    for name, rows in sessions:
        calls = [r for r in rows if counts_against_cap(r)]
        total += calls
        lines.append(f"{name}: {_line(calls)}")
        if details and calls:
            lines += ["by trigger:", *_groups(calls, "trigger_rule")]
            lines += ["by reviewer:", *_groups(calls, "reviewer")]
    if len(sessions) > 1:
        lines.append(f"total: {_line(total)}")
    return lines
