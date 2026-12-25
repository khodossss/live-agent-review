<p align="center">
  <img src="docs/banner.svg" alt="Live Agent Review" width="100%">
</p>

<h1 align="center">Catch bugs while your agent is still coding</h1>

<p align="center">A second, read-only agent reviews changes in the background and sends findings straight to Claude Code or Codex.</p>

<p align="center"><a href="#quick-start">Quick start</a> · <a href="#results">Results</a> · <a href="docs/guide.md">Setup guide</a></p>

**Example** · Your agent adds retries to checkout. While it writes the tests, the reviewer spots a risk.

> **High** · `checkout.py:42` — Each retry generates a new payment key. If the first charge succeeds but the response times out, the next attempt can charge the customer again.

The agent can move key generation outside the retry loop and test the timeout case in the same session. You don't have to copy a diff into another chat or relay the feedback yourself.

## Quick start

You need [uv](https://docs.astral.sh/uv/) and a Git project. Run in the project's root:

**Claude Code**

```sh
uvx live-agent-review install
claude
```

This installs the `live-agent-review` command with `uv tool install` and adds hooks to `.claude/settings.local.json`. Your own settings there stay as they are. If the command is not found afterwards, run `uv tool update-shell` and open a new terminal.

By default, the reviewer runs in a separate Claude Code session. Make sure `claude` is on your `PATH`.

<details>
<summary><b>Codex</b></summary>

```sh
uvx live-agent-review install --harness codex
export LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex   # PowerShell: $env:LIVE_AGENT_REVIEW_REVIEWER_HARNESS = "codex"
codex
```

Trust the project and review the hook commands in Codex `/hooks` before running. Without `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex` the reviewer stays on Claude Code. The `codex` binary is taken from `PATH`, or from `LIVE_AGENT_REVIEW_CODEX`.
</details>

Give your agent a coding task as usual. To see whether a review ran, open another terminal in the project and run `live-agent-review status`. It shows events, reviews and findings for each session.

## Sequential vs. parallel review

With an end-of-task review, the agent may build several more changes on top of a mistake. A background reviewer can flag it while the agent is still working on the affected code.

<p align="center">
  <img src="docs/img/sequential-vs-parallel.svg" alt="Sequential review makes the agent wait at the end of the task. Parallel review runs alongside the work." width="100%">
</p>

## Results

We measured 50 recorded sessions of one test project. The median time from a problem appearing in the code to a finding about it was **35.5 seconds** with Live Agent Review and **304 seconds** with a single review at the end of the task.

For **84% of the 81 findings**, the problem was still in the code when the finding was ready. **65%** reached the agent. The other 35% were dropped because the file had changed by then.

<p align="center">
  <img src="docs/img/time-to-finding.svg" alt="Median time from defect to finding: 35.5 seconds with Live Agent Review, 304.4 seconds with a review at the end of the task." width="100%">
  <img src="docs/img/findings-quality.svg" alt="Of 81 findings, an LLM judge rated 100% correct. For 84% the problem was still in the code when the finding was ready. 65% reached the agent." width="100%">
</p>

<details>
<summary><b>How this was measured, and what it does not show</b></summary>

- **Sessions.** 13 small tasks in one project: 24 sessions with a Codex agent and 26 with a Claude agent (Haiku and Sonnet). The built-in reviewer ran on the same tool as the agent.
- **Comparison.** The end-of-task review was run afterwards on the recorded result of each session, with the same reviewer. It gave 50 findings. The two medians cover different sets of findings, so they do not say how much sooner one and the same problem is found.
- **Correctness.** An LLM judge (Codex) rated all 81 findings correct. A second model (Opus) re-checked 20 of them and agreed on 19. No person labelled them.
- **Dropped findings.** Of the 28 dropped, 16 were still valid when the review finished. At the time, any change of the file dropped a finding. The current version compares the lines the finding points to. Its delivery rate has not been measured.
- **Not measured.** How many problems both reviews miss, and whether tasks end up better or faster than without a review.

</details>

## How it works

1. **Follow the task.** Hooks capture the prompt, tool calls and code changes. Your agent keeps working while the review runs.
2. **Start a review automatically.** Local rules decide when to call the reviewer, for example after a test run or a series of edits.
3. **Check the changes in context.** A separate read-only agent reviews the diff against the task and recent activity. It sends back findings with supporting evidence.
4. **Get feedback while it still applies.** Warnings and more serious findings reach your agent at its next tool call. Other findings arrive at the end of the turn. Live Agent Review drops findings if the relevant code has changed.

```mermaid
flowchart LR
    W["Worker agent<br/>Claude Code / Codex"] -->|every prompt, tool call, turn end| H[Hook]
    H --> J[("Session journal<br/>.live-agent-review/")]
    H --> T{"Trigger<br/>plain code, no LLM"}
    T -->|due| R["Reviewer<br/>separate read-only process"]
    R -->|findings| J
    J -->|next tool call: urgent findings<br/>turn end: all the rest| W
```

## Make the reviewer your own

Start with the built-in reviewer. If you often change shared APIs, try [Live Agent Review Profile](https://github.com/khodossss/live-agent-review-profile). This optional Markdown file asks the reviewer to check for broken callers first and report up to three findings per review, most severe first.

To write your own instructions, run `live-agent-review reviewers --init`.

You can assign specialists to specific files, choose a model and limit review calls per turn with `LIVE_AGENT_REVIEW_MAX_REVIEWS`. The [setup guide](docs/guide.md) covers these options and how to check which reviewers are active.

## Cost

Every review is an extra model call. On 26 recorded Claude Code sessions of our test project, the reviewer added 49% to what the agents themselves cost, from 28% to 112% in a single session. A single review at the end of each task added 22%.

- **See it.** `live-agent-review usage` shows calls, tokens and dollars per session. Codex reports tokens only.
- **Set it.** Put `mode = "economy"` at the top of `live-agent-review.toml`. By our estimate it makes about 60% fewer calls than the default `balanced`. `thorough` makes about 27% more. We have not measured how many findings a mode gains or loses.

The [guide](docs/guide.md#5-cost) has the details.

## Remove

```sh
live-agent-review uninstall        # in the project: removes the hooks, keeps your settings
uv tool uninstall live-agent-review
```

## What gets shared

Live Agent Review redacts secrets it recognizes by common patterns and stores the session journal in `.live-agent-review/`, outside Git tracking. Review requests go to your model provider. The Codex reviewer sees the supplied diff and cannot browse your repository.

## License

[MIT](LICENSE)
