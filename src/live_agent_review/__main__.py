"""The relay's command line as a file: `python -I <this file> <command>`.

One call for both ways the package reaches a machine: installed into an
environment, and carried as source by the Claude Code plugin, where nothing is
installed. The package is imported from the directory this file lies in, so an
installed copy of another version cannot take the place of the plugin's own; the
directory leaves `sys.path` at once, so nothing in it can shadow the standard
library.
"""

import sys

if not __package__:
    from pathlib import Path

    _source = str(Path(__file__).resolve().parent.parent)
    sys.path.insert(0, _source)
    import live_agent_review  # noqa: F401

    sys.path.remove(_source)

from live_agent_review.cli import main

if __name__ == "__main__":
    sys.exit(main())
