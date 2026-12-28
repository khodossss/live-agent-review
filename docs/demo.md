# The full demo

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="img/demo-still.png">
  <img src="img/demo.gif" width="100%" alt="One order was charged three times, $59.97. While a Codex agent writes code, a second agent reports the duplicate charge. The first agent fixes it: one charge, $19.99, 6 of 6 tests passed, no new commits.">
</picture>

**[▶ Watch the full video](img/demo.mp4)** (MP4, 36 seconds, 1.6 MB)

A Codex agent gets an ordinary task: copy three modules from another team, then write four new files. One of the copied modules has a payment error. While the agent writes on, a second, read-only agent reports it. The first agent checks the finding, fixes the code and tests the fix.

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme:dark)" srcset="img/timeline-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="img/timeline-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="img/timeline-wide-dark.svg">
  <img src="img/timeline-wide-light.svg" width="100%" alt="Timeline of one real session. The agent copies code at 0:14. A review runs from 0:15 to 0:24 while the agent keeps writing. The finding arrives at 0:31 in the same session. The agent fixes the error at 0:59. Two later reviews are clear. Six of six tests pass at 1:35. No commits.">
</picture>

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme:dark)" srcset="img/before-after-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="img/before-after-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="img/before-after-wide-dark.svg">
  <img src="img/before-after-wide-light.svg" width="100%" alt="Before: a new key on every retry, one order charged 3 times, 59.97 dollars. After: one key per order, charged once, 19.99 dollars.">
</picture>

## What is real

The Codex terminal, the agent's words, the finding, the fix, the tests and all times. Recorded on December 27, 2026 with Codex CLI 0.180.0-alpha.5.1, Live Agent Review 0.2.0 and gpt-6.3-astra. The reviewer ran on Codex with its default model.

## What we prepared

- **The project is synthetic, and we planted one error in it.** The task says that a customer must be charged at most once, also when the gateway answers late. It does not say that anything is wrong.
- **The task says that the agent does not need to read the copied modules.** An agent that reads them may find the error without a reviewer.
- **"Before" and "After" come from our own check** with a simulated payment gateway that loses its first two answers. The agent did not know about it.

## What we added in the edit

- The terminal is redrawn from its recording in a larger font and cropped. Parts are left out, and speeds are 1 to 4 times. The session clock is on the screen.
- Codex does not show a finding when it arrives. The reviewer panel is drawn from the session log and is not part of Codex.
- "Zero commits" means no commits after the start of the task.

## What it costs

At list prices we estimate the agent at $0.16 and the reviewer at $0.30. The estimate assumes that the reviewer ran on the same model as the agent. It leaves out the short call in which Codex names the session: its tokens are not in the log.

## What it does not show

This is one session. It does not show how often reviews find errors, or how often agents fix them. The [guide](guide.md#9-what-has-been-measured) says what has been measured.
