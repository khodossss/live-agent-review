---
name: usage
description: Show the tokens and dollars the reviewer of Live Agent Review spent in this project
argument-hint: "[session id]"
disable-model-invocation: true
allowed-tools: Bash(sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" usage *)
---

What the reviewer spent, all recorded sessions of this project:

!`sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" usage --project "${CLAUDE_PROJECT_DIR}"`

This session is `${CLAUDE_SESSION_ID}`. Session asked for by the user, if any: $ARGUMENTS

Show the user the figures for this session and the total, as printed. When the user asked for one session, first run `sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" usage --project "${CLAUDE_PROJECT_DIR}" --session <the beginning of its id>` and show its details. Only the reviewer is counted, not this session's own cost. Do not start a review.
