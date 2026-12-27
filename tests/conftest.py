from __future__ import annotations

import sys
from pathlib import Path

import pytest

# tools/ is not a package: its scripts are imported by module name in tests.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))


@pytest.fixture(autouse=True)
def isolated_home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """The reviewers are looked for in `~/.claude/agents` too: no test may see the
    real one. `Path.home()` reads USERPROFILE on Windows and HOME elsewhere."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("CODEX_HOME", raising=False)  # the hook of Codex writes there
    return home
