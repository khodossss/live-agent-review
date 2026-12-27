#!/bin/sh
# The command line of Live Agent Review for the plugin's skills:
#   sh cli.sh status|usage|review|reviewers [options]
CLAUDE_PLUGIN_ROOT=$(cd "$(dirname "$0")/.." && { pwd -W 2>/dev/null || pwd; })
. "${CLAUDE_PLUGIN_ROOT}/scripts/find-python.sh"
lar_find_python
if [ -z "$lar_python" ]; then
  echo "Live Agent Review needs Python 3.12 or newer, and none was found." >&2
  exit 1
fi
PYTHONIOENCODING=utf-8 exec "$lar_python" -X utf8 "${CLAUDE_PLUGIN_ROOT}/src/live_agent_review/__main__.py" "$@"
