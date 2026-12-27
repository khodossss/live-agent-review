---
name: configure
description: Show or change how Live Agent Review works in this project - mode, reviewers, schedule
argument-hint: "[what to change]"
disable-model-invocation: true
allowed-tools: Bash(sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" reviewers *)
---

Current reviewers of this project and the settings they accept:

!`sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" reviewers --project "${CLAUDE_PROJECT_DIR}"`

The user asked for: $ARGUMENTS

Without a request, sum up the settings in effect, name the options below, and change nothing.

With a request, make the smallest edit that does it, in the project root shown above:

- `live-agent-review.toml`: `mode = "economy"`, `"balanced"` (default) or `"thorough"` at the top, above any table. `economy` starts fewer reviews and costs less, `thorough` starts more. Schedules go into `[reviewers.<name>]` with `rules`, `paths`, `min_severity`, `enabled`; the built-in reviewer is `default`.
- `.claude/agents/live-agent-review.md`: the user's own reviewer instead of the built-in one. `sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" reviewers --init --project "${CLAUDE_PROJECT_DIR}"` creates a sample. Its header takes `name`, `model` and `skills`, the text below holds the review rules. More reviewers go into `.claude/agents/live-agent-review-<name>.md`.
- Limits by environment, such as `LIVE_AGENT_REVIEW_MAX_REVIEWS` (reviewer calls per turn) and `LIVE_AGENT_REVIEW_MODEL`, are read when Claude Code starts. Tell the user how to set them; do not edit settings files for that.

After an edit run `sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" reviewers --project "${CLAUDE_PROJECT_DIR}"` again and report any mistake it names. Do not start a review.
