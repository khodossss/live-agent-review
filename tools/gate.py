"""Quality gate: the one call for local runs, pre-push and CI.

Usage: uv run python tools/gate.py [paths ...]
Without paths it checks the whole repo; with paths, lint, format and types run
on those paths only, tests always run in full.
"""

from __future__ import annotations

import subprocess
import sys

DEFAULT_PATHS = ["src", "scripts", "tests", "tools"]


def run_steps(paths: list[str]) -> list[str]:
    steps = [
        ("ruff check", ["ruff", "check", *paths]),
        ("ruff format", ["ruff", "format", "--check", *paths]),
        ("mypy", ["mypy", *paths]),
        ("pytest", ["pytest"]),
    ]
    failed: list[str] = []
    for name, args in steps:
        print(f"$ python -m {' '.join(args)}", flush=True)
        result = subprocess.run([sys.executable, "-m", *args], check=False)
        if result.returncode != 0:
            failed.append(name)
    return failed


def main(argv: list[str]) -> int:
    failed = run_steps(argv or DEFAULT_PATHS)
    if failed:
        print(f"GATE FAILED: {', '.join(failed)}", flush=True)
        return 1
    print("GATE OK", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
