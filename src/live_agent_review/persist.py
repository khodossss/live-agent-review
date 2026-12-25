"""`uvx live-agent-review install`: move into an environment that stays.

The hooks call the interpreter `install` ran in. Under `uvx` that one lives in
uv's cache, and cleaning the cache would stop the relay without a word (the hook
command ends in `|| true`). So from such an environment `install` first runs `uv
tool install` for the very same package (`requirement`) and hands over to the
command installed there; nothing is written into the repo from here.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from importlib import metadata
from pathlib import Path
from typing import TextIO

PACKAGE = "live-agent-review"
# Buckets of uv's cache that hold environments.
_CACHED = re.compile(r"[/\\](?:archive|environments|builds)-v\d+(?:[/\\]|$)")


def temporary(prefix: str) -> bool:
    return _CACHED.search(prefix) is not None


def requirement(version: str, direct_url: str | None) -> str:
    """What to install to get this same package: the version from the index, or
    the place it came from (`direct_url.json`, PEP 610)."""
    if not direct_url:
        return f"{PACKAGE}=={version}"
    source = json.loads(direct_url)
    url = str(source["url"])
    vcs = source.get("vcs_info")
    if vcs:
        url = f"{vcs['vcs']}+{url}@{vcs['commit_id']}"
    return f"{PACKAGE} @ {url}"


def install(words: Sequence[str], stdout: TextIO, stderr: TextIO) -> int:
    """`uv tool install` this package, then run its `live-agent-review <words>`."""
    uv = os.environ.get("UV") or shutil.which("uv")
    try:
        if not uv:
            raise OSError("uv not found")
        found = metadata.distribution(PACKAGE)
        wanted = requirement(found.version, found.read_text("direct_url.json"))
        print(
            f"uvx keeps this environment in a cache; installing {wanted}", file=stdout
        )
        stdout.flush()
        subprocess.run([uv, "tool", "install", wanted], check=True)
        folder = subprocess.run(
            [uv, "tool", "dir", "--bin"], check=True, capture_output=True, text=True
        ).stdout.strip()
        name = PACKAGE + (".exe" if sys.platform == "win32" else "")
        return subprocess.run([str(Path(folder) / name), *words]).returncode
    except (OSError, subprocess.CalledProcessError) as exc:
        print(
            f"live-agent-review install: {exc}; nothing was written into the project. "
            f"Run `uv tool install {PACKAGE}`, then `live-agent-review install`",
            file=stderr,
        )
        return 1
