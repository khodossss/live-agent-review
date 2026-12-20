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

Install with [uv](https://docs.astral.sh/uv/) and open your Git project.

```sh
uv tool install git+https://github.com/khodossss/live-agent-review
cd your-project
```

**Claude Code**

```sh
live-agent-review install
claude
```

By default, the reviewer runs in a separate Claude Code session. Make sure `claude` is on your `PATH`.

<details>
<summary><b>Codex</b></summary>

```sh
live-agent-review install --harness codex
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

In our benchmark with the built-in reviewer, the median time from introducing a bug to flagging it fell from **just over five minutes to 35.5 seconds**. The agent received **84% of findings** before it fixed the issue on its own.

<p align="center">
  <img src="docs/img/time-to-finding.svg" alt="Median time to flag a bug was 35.5 seconds with Live Agent Review and 304.4 seconds with end-of-task review." width="100%">
  <img src="docs/img/findings-quality.svg" alt="Codex rated 100% of findings correct. 84% arrived before the agent fixed the issue on its own." width="100%">
</p>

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

## What gets shared

Live Agent Review redacts secrets and stores the session journal in `.live-agent-review/`, outside Git tracking. Review requests go to your model provider and may incur additional costs. The Codex reviewer sees the supplied diff and cannot browse your repository.

## License

[MIT](LICENSE)
