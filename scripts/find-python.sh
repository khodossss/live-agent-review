# Defines lar_find_python: sets lar_python to a Python 3.12+ of this machine, or
# to nothing, and remembers the answer in the plugin's data directory. It only
# looks: nothing is downloaded or installed.

lar_try() {
  # A candidate counts only when it runs: Windows has a `python3` that opens the
  # Store instead. The script prints the interpreter's path if it is new enough.
  lar_python=$("$@" -I "${CLAUDE_PLUGIN_ROOT}/scripts/python_path.py" 2>/dev/null </dev/null) || lar_python=
  [ -n "$lar_python" ]
}

lar_search() {
  if [ -n "${LIVE_AGENT_REVIEW_PYTHON:-}" ]; then
    lar_try "$LIVE_AGENT_REVIEW_PYTHON"
    return
  fi
  if command -v uv >/dev/null 2>&1; then
    lar_found=$(uv python find --no-project --system --no-python-downloads '>=3.12' 2>/dev/null </dev/null) || lar_found=
    if [ -n "$lar_found" ] && lar_try "$lar_found"; then return; fi
  fi
  for lar_name in python3 python python3.14 python3.13 python3.12; do
    lar_found=$(command -v "$lar_name" 2>/dev/null) || continue
    # The system stub of macOS is too old, and may open an installer window.
    if [ "$lar_found" = /usr/bin/python3 ] && [ "$(uname -s)" = Darwin ]; then continue; fi
    if lar_try "$lar_found"; then return; fi
  done
  if command -v py >/dev/null 2>&1; then lar_try py -3; fi
}

lar_find_python() {
  lar_python=
  lar_search || lar_python=
  if [ -n "${CLAUDE_PLUGIN_DATA:-}" ]; then
    # Written aside and renamed: another session may read it at this moment.
    lar_new="$CLAUDE_PLUGIN_DATA/python.$$"
    {
      mkdir -p "$CLAUDE_PLUGIN_DATA" &&
        printf '%s\n' "${lar_python:-none}" > "$lar_new" &&
        mv -f "$lar_new" "$CLAUDE_PLUGIN_DATA/python"
    } 2>/dev/null || :
  fi
}
