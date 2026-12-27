# Start of a session, read by the shell with `.`: find the interpreter for the
# hooks and tell the user, once, when the reviews cannot run.

if [ -n "${LIVE_AGENT_REVIEW_REVIEWER:-}" ]; then exit 0; fi

. "${CLAUDE_PLUGIN_ROOT}/scripts/find-python.sh"
lar_find_python
if [ -n "$lar_python" ]; then
  "$lar_python" -I "${CLAUDE_PLUGIN_ROOT}/src/live_agent_review/__main__.py" session-start 2>/dev/null || :
else
  printf '%s\n' '{"systemMessage": "Live Agent Review: no reviews will run, Python 3.12 or newer was not found. Install it (for example with `uv python install 3.12`) and start a new session."}'
fi
exit 0
