---
name: review
description: Review the changes of this session now, without waiting for the next automatic review (one or more extra model calls)
disable-model-invocation: true
allowed-tools: Bash(sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" review *)
---

The user asked for one review now, of what you changed in this session since the last review. Run this command once, in the foreground, with a timeout of 600000 ms:

```sh
sh "${CLAUDE_PLUGIN_ROOT}/scripts/cli.sh" review --project "${CLAUDE_PROJECT_DIR}" --session "${CLAUDE_SESSION_ID}"
```

It prints how the review ended. Warnings and more serious findings then arrive in your context together with the result of the command, lesser ones at the end of your turn.

Tell the user the outcome and the findings. Check each finding against the code before you act on it, and fix only what belongs to the task the user gave you. If the command says that nothing changed, that a review is already running or that it failed, say so and do not run it again.
