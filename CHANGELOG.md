# Changelog

## 0.1.0

First release on PyPI.

- A second, read-only agent reviews the changes of Claude Code or Codex while it works, and its findings reach the agent at the next tool call or at the end of the turn.
- `uvx live-agent-review install` adds the hooks to one project and keeps the settings already there. `uninstall` takes them out again.
- Your own reviewers as Claude Code agent files, with a schedule by rule, path and severity in `live-agent-review.toml`.
- Modes `economy`, `balanced` and `thorough` set how often reviews run.
- `status` lists the recorded sessions, `usage` shows what the reviewer spent.

Known limits:

- Measured on one test project only. Whether tasks end up better or faster than without a review has not been measured.
- All reviewers share one review window, see the guide on schedules.
- Token counts of Codex reviews and the `economy` mode are covered by tests only, not yet by live sessions.
