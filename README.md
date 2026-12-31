<h1 align="center"><picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme:dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/banner-dark.svg">
  <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/banner-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/banner-animated-dark.svg">
  <img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/banner-animated-light.svg" width="100%" alt="Live Agent Review: write and review code at the same time">
</picture></h1>

<p align="center"><a href="https://pypi.org/project/live-agent-review/"><img src="https://img.shields.io/pypi/v/live-agent-review?label=PyPI&amp;color=B84000" alt="PyPI version"></a>
<a href="#install"><img src="https://img.shields.io/badge/works_with-Claude_Code_%7C_Codex-B84000" alt="works with: Claude Code | Codex"></a>
<a href="https://github.com/khodossss/live-agent-review/blob/master/LICENSE"><img src="https://img.shields.io/badge/license-MIT-555555" alt="license: MIT"></a></p>

**Your AI agents can work in parallel. Why is your code review still sequential?**

Live Agent Review runs a second AI agent alongside Claude Code or Codex. While one writes code, the other reviews it and sends feedback straight into the same session.

**Catch mistakes early, before your agent builds more code on top of them.**

<p align="center"><a href="#install">Install</a> · <a href="#how-it-works">How it works</a> · <a href="#cost">Cost</a> · <a href="#privacy-and-limitations">Privacy</a> · <a href="https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md">Guide</a></p>

**One system, two parts:**

<table>
<tr>
<td align="center" width="80"><a href="https://github.com/khodossss/live-agent-review"><img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/projects/live-agent-review.svg" width="48" height="48" alt=""></a></td>
<td><b><a href="https://github.com/khodossss/live-agent-review">Live Agent Review</a></b> <img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/you-are-here.svg" width="106" height="24" align="absmiddle" alt="You are here"><br><b>When and how to review.</b><br>Works out of the box with a built-in reviewer.</td>
</tr>
<tr>
<td align="center" width="80"><a href="https://github.com/khodossss/live-agent-review-profile"><img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/projects/live-agent-review-profile.svg" width="48" height="48" alt=""></a></td>
<td><b><a href="https://github.com/khodossss/live-agent-review-profile">Live Agent Review Profile</a></b> (optional)<br><b>What to look for.</b><br>A ready-made set of instructions. Use it as is, change it or write your own.</td>
</tr>
</table>

## Demo

<p align="center"><a href="https://github.com/khodossss/live-agent-review/blob/master/docs/demo.md"><picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/demo-still.png">
  <img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/demo.gif" width="100%" alt="One order was charged three times, $59.97. While a Codex agent writes code, a second agent reports the duplicate charge. The first agent fixes it: one charge, $19.99, 6 of 6 tests passed, no new commits.">
</picture></a></p>

<p align="center"><b><a href="https://github.com/khodossss/live-agent-review/blob/master/docs/demo.md">▶ Watch the full demo</a></b><br><sub>A real Codex session, shortened and sped up. We planted the error. <a href="https://github.com/khodossss/live-agent-review/blob/master/docs/demo.md#what-is-real">What is real</a></sub></p>

## Why wait until the end?

A mistake in the first few lines can shape everything your agent writes next. With parallel review, your agent can catch it while the context is still fresh.

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme:dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/parallel-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/parallel-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/parallel-wide-dark.svg">
  <img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/parallel-wide-light.svg" width="100%" alt="Two orders of work. Sequential: the agent writes code, waits for the review, then fixes. Parallel, with Live Agent Review: the agent writes, a review runs at the same time, the agent fixes what it found and keeps writing while the next review runs.">
</picture>

> <a id="before-you-install"></a>**Good to know:** each review is an extra model call on your account ([cost](#cost)).
> Your prompts, recent activity and code changes go to the reviewer's model provider ([privacy](#privacy-and-limitations)).

## <a id="quick-start"></a>Install

Your project must be a Git repository. The commands are the same in PowerShell and bash.

### Claude Code

You need Git, Python 3.12 or newer and `claude` on your `PATH`. On Windows also [Git for Windows](https://git-scm.com/downloads/win). In the root of your project:

```sh
claude plugin marketplace add khodossss/live-agent-review
claude plugin install live-agent-review@live-agent-review --scope local
claude
```

Give Claude a coding task as usual. After it has changed three files, type `/live-agent-review:status`. You should see `reviews finished 1` or more.

<details>
<summary><b>Three tasks to try</b></summary>

Put the names of your own project in:

- “Add retries with a timeout to the payment client and cover them with tests.”
- “Refactor the session store to use a connection pool. Run the tests after each step.”
- “Fix the failing date parsing tests and explain the cause.”

Then type `/live-agent-review:status`. A reviewer may find nothing: that is a normal result.

</details>

### <a id="codex-plugin"></a>Codex

You need Git and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```sh
codex plugin marketplace add khodossss/live-agent-review
codex plugin add live-agent-review@live-agent-review
```

1. Start `codex` in the root of your project. Look at the four hooks and trust them: Codex skips hooks you do not trust.
2. Turn the reviewer on for this project:

   ```text
   !uvx live-agent-review@latest enable
   ```

3. Give Codex a coding task. After a few edits, `!uvx live-agent-review@latest status` should list the session with `reviews finished 1` or more.

<a id="turn-off-or-remove"></a>It runs only in the projects you choose. You can [pause or remove it](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#8-turn-off-or-remove) with one command.

<details>
<summary><b>Codex Desktop</b></summary>

You do not need the `codex` command, but you need Git and uv.

1. Choose **Codex** in the mode menu at the top left. In **ChatGPT Work** mode no reviews run.
2. Open **Plugins > Add > Add a marketplace**, enter `khodossss/live-agent-review` and press **Add marketplace**. Then press **Connect** on the Live Agent Review card.
3. Open **Settings > Hooks > Live Agent Review**, look at the four hooks and press **Trust all**.
4. Open your project, choose **Show tabs > Terminal** and run `uvx live-agent-review@latest enable`.
5. Start a new chat in the project and give Codex a coding task.

</details>

<details>
<summary><b>Codex IDE extension, or hooks without a plugin</b></summary>

You need Git, uv, and `claude` or `codex` on your `PATH`. In the root of your project:

```sh
uvx live-agent-review@latest install                    # for Claude Code
uvx live-agent-review@latest install --harness codex    # for Codex
```

Start a new session afterwards. In Codex, trust the project and its hooks. Installed this way, **the reviewer is Claude Code by default, also for Codex**. To let Codex review, set `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex` before you start your agent or IDE.

</details>

<details>
<summary><b>Update from 0.1.0</b></summary>

Version 0.2.0 changed a hook. If you installed hooks without a plugin, run the `install` command above again in each project, then start a new session. In Codex, trust the changed hook. Other cases: [Update](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#7-update).

</details>

## How it works

1. **Your agent works.** You give it a task as usual.
2. **A review starts by itself**, in the background: after a few edits, a test run or repeated failures, and at the end of a turn that changed code.
3. **The reviewer reads your request, the recent activity and the code changes.** It cannot edit your files.
4. **Feedback arrives in the same session**, with the agent's next tool call or at the end of its turn. The agent fixes the problem, or says why it does not apply.

**This is the session from the demo, second by second.** The review ran while the agent was writing the next file:

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme:dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/timeline-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/timeline-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/timeline-wide-dark.svg">
  <img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/timeline-wide-light.svg" width="100%" alt="Timeline of one real session. The agent copies code at 0:14. A review runs from 0:15 to 0:24 while the agent keeps writing. The finding arrives at 0:31 in the same session. The agent fixes the error at 0:59. Two later reviews are clear. Six of six tests pass at 1:35. No commits.">
</picture>

**What the two agents said**, from the session log:

> **Reviewer, 0:24** · critical · `shop/payments.py:12`
>
> A gateway timeout can cause a duplicate charge because each retry generates a new idempotency key. Use a stable key for the order across all attempts, including subsequent calls for the same order.

The coding agent answered at 0:56:

> A review flagged a duplicate-charge risk, so I checked the copied modules. Payment retries generate a fresh key each time […] I’ll fix those two files separately and add regression tests.

<details>
<summary><b>See the fix: three charges before, one after</b></summary>

<br>

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme:dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/before-after-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/before-after-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/before-after-wide-dark.svg">
  <img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/before-after-wide-light.svg" width="100%" alt="Before: a new key on every retry, one order charged 3 times, 59.97 dollars. After: one key per order, charged once, 19.99 dollars.">
</picture>

</details>

When exactly reviews start and what happens when your agent finishes first: [Guide](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#2-what-happens-during-a-session).

## Comparison

**Catch issues while your agent is still coding.** Live Agent Review understands your original request, delivers feedback directly into the active session, and discards findings when the relevant code changes.

|  | Uses your original prompt | Filters stale findings |
|---|---|---|
| **Live Agent Review** | **✓** | **✓** |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | ✓ | — |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | — | ✓ |
| [roborev](https://github.com/kenn-io/roborev) | Opt-in | Partly |

|  | Review trigger | In-session feed&shy;back |
|---|---|---|
| **Live Agent Review** | **Edits, tests, turn end** | **✓** |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | Agent steps, turn end | ✓ |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | Each edited file | ✓ |
| [roborev](https://github.com/kenn-io/roborev) | Each commit | Opt-in |

|  | Runs in | Reviews PRs |
|---|---|---|
| **Live Agent Review** | **Claude Code, Codex** | **—** |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | Claude Code, Codex | Not found |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | Claude Code, Pi, Grok Build | Not found |
| [roborev](https://github.com/kenn-io/roborev) | Any agent that commits | ✓ |

<sub>✓ yes · — no · Opt-in: off until you turn it on · Partly: with limits · Not found: we looked and found nothing</sub>

**Which one fits you?** [Detailed comparison and when to choose each tool](https://github.com/khodossss/live-agent-review/blob/master/docs/comparison.md)

**They work together.** Live Agent Review covers the time before the commit. Your team can still review the pull request.

<sub>Checked on December 30, 2026, from docs and code; we did not run the other tools. [Sources and versions](https://github.com/khodossss/live-agent-review/blob/master/docs/comparison.md#versions)</sub>

## Choose your reviewer

It works without any setup: a built-in reviewer does a general code review. To make it yours, put one file into your project, `.claude/agents/live-agent-review.md`. It works for Claude Code and for Codex:

```markdown
---
name: live-agent-review
---
Check the change against the user's request first.

- `src/domain` must not import from `src/web`.
- A public function keeps its name, arguments and defaults.
- Report a new branch that no test reaches, once the agent says it is done.
- Do not report style.
```

How often it runs is set in `live-agent-review.toml`, in the root of the project:

```toml
# Fewer reviews. "balanced" is the default, "thorough" does more.
mode = "economy"

[reviewers.default]
# Review only when such a file changed.
paths = ["src/**"]
# Drop smaller remarks.
min_severity = "warning"
```

- **Another model:** add `model: opus` to the header of the file, or set `LIVE_AGENT_REVIEW_MODEL`.
- **Claude reviews Codex, or the other way round:** set `LIVE_AGENT_REVIEW_REVIEWER_HARNESS` to `claude` or `codex`.
- **Only at the end of a turn:** add `rules = ["R1"]` under `[reviewers.default]`.
- **A ready-made starting point:** [Live Agent Review Profile](https://github.com/khodossss/live-agent-review-profile).

By default Claude Code reviews with Claude Sonnet, and Codex with its own default model or, at a provider other than OpenAI, with the model of your session. A Codex reviewer works from what it is sent and cannot read your other code. A Claude Code reviewer can also read other files of the project. All settings are in the [guide](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#4-set-up-the-reviewer).

## Cost

You pay your model provider for each review. How much depends on the models and the task. In the demo above we estimate the agent at $0.16 and the reviewer at $0.30: on a short task the reviewer can cost more than the agent.

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme:dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/cost-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/cost-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/cost-wide-dark.svg">
  <img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/cost-wide-light.svg" width="100%" alt="What reviews added to the cost of the agent, in dollars at list prices: 49 percent over 26 recorded Claude Code sessions of one test project, from 28 to 112 percent in a single session. Measured on an early version, before 0.1.0. Not a forecast for the current version.">
</picture>

Measured before version 0.1.0 on one test project, with agents on Claude Haiku or Sonnet and a reviewer on Sonnet. Your cost will differ. [How we measured](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#5-cost)

**Keep it under control**

- **See it:** `/live-agent-review:usage`, or `uvx live-agent-review@latest usage`, shows calls, tokens and dollars at list prices. For Codex it shows tokens only.
- **Review less often:** `mode = "economy"` makes about 60% fewer calls, by an estimate on the same sessions. We have not measured what it misses.
- **Set a limit:** `LIVE_AGENT_REVIEW_MAX_REVIEWS` caps the reviews per turn. The default is 20, in `economy` 5. There is no limit in dollars.
- **Use a cheaper model:** for example `LIVE_AGENT_REVIEW_MODEL=haiku`.

## Privacy and limitations

**Live Agent Review has no server and no telemetry.** The reviewer runs through your own `claude` or `codex`.

- **What is sent, and where:** the prompts of the session, recent activity (commands, file names, errors, search queries, the agent's closing message) and the code changes, including new files, go to the reviewer's model provider. A Codex reviewer uses the provider of your Codex session and never falls back to another one.
- **Left out of the code changes:** files that Git ignores, and files with a name such as `.env`, `*.pem` or `credentials*`.
- **Secrets are masked by pattern.** This lowers the risk and does not find every secret. [What is recognized](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#secrets)
- **What a reviewer can open:** a Claude Code reviewer can read other files of the project, also those that Git ignores, except names such as `.env`. What it reads is not masked. A Codex reviewer has no shell, but Codex still leaves it a few tools, such as opening an image file. [Details](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#what-a-reviewer-can-open)
- **On your disk:** session records stay in `.live-agent-review/` of the project, outside Git, until you delete them. Claude Code also keeps the session of its reviewer, like any other.
- **All of it on one page:** [Privacy](https://github.com/khodossss/live-agent-review/blob/master/PRIVACY.md)

**Before you rely on it**

- We have not measured whether tasks end up better, faster or cheaper than with one review at the end. [What we have measured](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#9-what-has-been-measured)
- **It can miss things, and your agent decides.** A clear review does not mean the code is right.
- **Tested on Windows in real sessions**, on Linux by automated tests. macOS is not tested.

## Documentation

- [Guide](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md): install, settings, records, troubleshooting, removal
- [Demo](https://github.com/khodossss/live-agent-review/blob/master/docs/demo.md): the full session, what is real in it and what we prepared
- [Changelog](https://github.com/khodossss/live-agent-review/blob/master/CHANGELOG.md): what changed in each version
- [Security](https://github.com/khodossss/live-agent-review/blob/master/SECURITY.md): how to report a vulnerability, what is protected and what is not

[MIT license](https://github.com/khodossss/live-agent-review/blob/master/LICENSE). Not affiliated with Anthropic or OpenAI.

## More from the author

Made by [Alexander Khodos](https://github.com/khodossss). Other open-source tools for AI agents:

<table>
<tr>
<td align="center" valign="top" width="50%"><a href="https://github.com/khodossss/open-ui-mcp"><img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/projects/open-ui-mcp.svg" width="64" height="64" alt=""><br><b>Open UI MCP</b></a><br>Give your AI agent better design taste. Unofficial.</td>
<td align="center" valign="top" width="50%"><a href="https://github.com/khodossss/incognito-sql"><img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/projects/incognito-sql.svg" width="64" height="64" alt=""><br><b>Incognito SQL</b></a><br>Give AI access to your database. Keep personal data private.</td>
</tr>
</table>
