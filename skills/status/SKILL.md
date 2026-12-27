---
name: status
description: Show whether Live Agent Review is active in this project and what it has recorded
disable-model-invocation: true
allowed-tools: Bash(sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" status *)
---

Output of the status command of Live Agent Review:

!`sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" status --plugin --project "${CLAUDE_PROJECT_DIR}"`

This session is `${CLAUDE_SESSION_ID}`.

Tell the user in a few lines whether the reviewer is active here, what it did in this session, and any warning with what to do about it. Do not start a review and do not change files.
