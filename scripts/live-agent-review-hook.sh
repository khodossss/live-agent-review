# One hook event, read by the shell with `.`: nothing is installed or downloaded
# here, and no failure reaches the session. The interpreter found at the start of
# a session is remembered in the plugin's data directory, so that a call costs
# one Python start.

# Inside a reviewer's own session: a reviewer is not reviewed.
if [ -n "${LIVE_AGENT_REVIEW_REVIEWER:-}" ]; then exit 0; fi

lar_python=
lar_saved="${CLAUDE_PLUGIN_DATA:-/nonexistent}/python"
if [ -f "$lar_saved" ]; then
  IFS= read -r lar_python < "$lar_saved" || :
  # Remembered as absent: the start of the session has said so.
  if [ "$lar_python" = none ]; then exit 0; fi
fi
if [ ! -x "$lar_python" ]; then
  . "${CLAUDE_PLUGIN_ROOT}/scripts/find-python.sh"
  lar_find_python
fi
# Set by the command of the Stop hook, the only one that may wait for a review.
set --
if [ -n "${lar_wait:-}" ]; then set -- --wait "$lar_wait"; fi
if [ -n "$lar_python" ]; then
  "$lar_python" -I "${CLAUDE_PLUGIN_ROOT}/src/live_agent_review/__main__.py" hook --plugin "$@" 2>/dev/null || :
fi
exit 0
