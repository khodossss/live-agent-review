<p align="center">
  <img src="docs/banner.svg" alt="Live Agent Review" width="100%">
</p>

<!-- Tagline: the title and subtitle below are the only place it lives. -->
<h1 align="center">Code review that happens while your agent is still coding.</h1>

<p align="center"><b>A second agent reviews your coding agent in real time. Your agent never waits.</b></p>

<p align="center">
  <a href="https://github.com/khodossss/live-agent-review/actions/workflows/gate.yml"><img src="https://github.com/khodossss/live-agent-review/actions/workflows/gate.yml/badge.svg" alt="gate"></a>
  <img src="https://img.shields.io/badge/python-3.12-3776ab" alt="Python 3.12">
  <img src="https://img.shields.io/badge/version-0.1.0-informational" alt="version 0.1.0">
  <img src="https://img.shields.io/badge/works%20with-Claude%20Code%20%7C%20Codex-6e40c9" alt="Claude Code | Codex">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

| Part of Live Agent Review | |
|---|---|
| **[live-agent-review](https://github.com/khodossss/live-agent-review)**: the relay. It watches the agent's session, runs the reviewer and delivers findings mid-task | ← you are here |
| **[live-agent-review-profile](https://github.com/khodossss/live-agent-review-profile)**: a ready reviewer profile for the relay | optional, one file |

<p align="center">
  <b>35 s</b> from defect to finding (vs. 304 s) · <b>3</b> agent events built on a defect before it is flagged (vs. 8) ·
  <b>0 %</b> noise by LLM judge, ~5 % in a 20-case control<br>
  <sub>50 sessions on one test project, compared with a review at the end of the task — see <a href="#results">Results</a>.</sub>
</p>

**Live Agent Review** watches a Claude Code or Codex session through its hooks. When the work is worth a look, it starts a separate read-only reviewer, and the reviewer's findings reach the working agent at its next tool call or at the end of its turn: before the task is done.

## Quick start

```sh
uv tool install git+https://github.com/khodossss/live-agent-review
cd your-project            # the root of a git repository
live-agent-review install
claude                     # work as usual: findings arrive on their own
```

The reviewer is a headless `claude` session, so the Claude Code CLI must be on `PATH`.

Optional: replace the built-in reviewer with the ready one from [live-agent-review-profile](https://github.com/khodossss/live-agent-review-profile): one file, one command.

<details>
<summary><b>Codex</b></summary>

```sh
live-agent-review install --harness codex
export LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex   # PowerShell: $env:LIVE_AGENT_REVIEW_REVIEWER_HARNESS = "codex"
codex
```

Trust the project and review the hook commands in Codex `/hooks` before running. Without `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex` the reviewer stays on Claude Code. The `codex` binary is taken from `PATH`, or from `LIVE_AGENT_REVIEW_CODEX`.
</details>

The hooks call the Python of the environment you installed from. If that environment is removed, the relay stops recording without an error: run `live-agent-review install` again.

## Sequential vs. parallel review

<p align="center">
  <img src="docs/img/sequential-vs-parallel.svg" alt="End-of-task review makes the agent stop and wait; Live Agent Review reviews alongside the work" width="100%">
</p>

A review at the end of the task finds a mistake only after the agent has built on top of it, and the agent sits idle while the review runs. Live Agent Review reviews slices of the work as they happen, and the agent never stops for it.

## How it works

```mermaid
flowchart LR
    W["Worker agent<br/>Claude Code / Codex"] -->|every prompt, tool call, turn end| H[Hook]
    H --> J[("Session journal<br/>.live-agent-review/")]
    H --> T{"Trigger<br/>plain code, no LLM"}
    T -->|due| R["Reviewer<br/>separate read-only process"]
    R -->|findings| J
    J -->|next tool call: urgent findings<br/>turn end: all the rest| W
```

1. **Hook.** The harness calls `live-agent-review hook` on each prompt, tool call and turn end. The hook records the event, with secrets redacted, and returns at once.
2. **Trigger.** Plain code decides whether a review is worth a model call: the turn ended after a code change, enough files or edits piled up, the agent ran its tests, or three tool calls in a row failed.
3. **Reviewer.** A separate headless agent session with read-only tools gets the task goal, the recent events and the diff, and returns findings with evidence. The worker does not wait for it.
4. **Delivery.** Warnings and more serious findings go into the worker's context next to its next tool result. The rest wait for the end of the turn, which the relay holds once so the agent can act on them. A finding is dropped as stale when the lines it points at changed in the meantime, or, for a finding without lines, when its file changed at all.

## Results

Measured on real sessions: does a parallel reviewer catch problems earlier than a review at the end of the task, and is it right?

<p align="center"><img src="docs/img/time-to-finding.svg" alt="Time from defect to finding, median: Live Agent Review 35.5 s, end-of-task review 304.4 s" width="100%"></p>
<p align="center"><img src="docs/img/findings-quality.svg" alt="Correct 100 % by judge and 95 % in control; arrived before the agent fixed it itself 84 %; noise 0 % by judge and 5 % in control" width="100%"></p>

| | Live Agent Review | End-of-task review |
|---|---|---|
| Findings | 81 | 50 |
| Share of the 121 defects found by either approach | 67 % | 40 % |
| Agent events built on a defect before the finding, median | 3 | 8 |
| Agent waiting for review, per session, median | 0 s | 9.6 s on these small tasks |
| Findings delivered / dropped as stale / lost | 53 / 28 / 0 | — |

The wait for a review at the end of the task depends on the size of the change, the codebase and the reviewer; the tasks here were small. The relay keeps it at zero by design: the worker never stops for a review.

The relay calls the reviewer more often than a single review at the end of the task, in smaller slices; what that costs depends on the reviewer and its model.

**Conditions.** 50 sessions of a single test project, 13 tasks: 24 sessions with a Codex worker (tasks 1–6) and 26 with a Claude worker (tasks 7–13, Haiku and Sonnet); the reviewer ran on the same harness as the worker. The end-of-task review was replayed on the same sessions with the same reviewer. Harness and task are confounded, so Codex and Claude results are not comparable with each other. Findings were labelled by an LLM judge (Codex) and checked on a 20-case control sample (Opus): 19 of 20 correct. Recall is not measured: the pool of 121 defects holds only the defects at least one approach found.

## How it compares

| Approach | When feedback arrives | Does the agent wait | What the reviewer sees | Evidence |
|---|---|---|---|---|
| **Live Agent Review** | During the task, at the next tool call or turn end | No | Task goal, recent agent events, diff | Measured |
| Review at the end of the task | After the task | Yes | The finished diff | Measured, same sessions and reviewer |
| Review bot on the pull request | After the work is pushed | The agent has already finished | The pull request diff | By design, not measured |
| Reviewer subagent inside the session | When the worker decides to call it | Depends on how it is called | What the worker passes it | By design, not measured; an open question for this project |
| Linters and pre-commit hooks | On save or commit | Briefly | Code against fixed rules | By design, not measured |

Live Agent Review complements linters and pull request review; it does not replace them.

## Configure the reviewer

The full walkthrough, from install to several reviewers, is in the [guide](docs/guide.md).

Without any configuration a built-in reviewer runs on every trigger. `live-agent-review reviewers` shows what is in effect; `live-agent-review reviewers --init` puts a sample reviewer file into the project.

| Where | What it sets |
|---|---|
| `.claude/agents/live-agent-review.md` | Replaces the built-in reviewer: an ordinary Claude Code agent file (`name`, `model`, `skills`, instructions). A ready one: [live-agent-review-profile](https://github.com/khodossss/live-agent-review-profile) |
| `.claude/agents/live-agent-review-*.md` | Adds more reviewers, for example one for SQL or one for security |
| `live-agent-review.toml` | Which triggers each reviewer runs on, which paths it covers, its minimum severity, extra test commands |
| `LIVE_AGENT_REVIEW_MODEL` | Reviewer model, above the agent file |
| `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex` | Run the reviewer on Codex |
| `LIVE_AGENT_REVIEW_MAX_REVIEWS` | Cap on reviewer calls per turn |
| `LIVE_AGENT_REVIEW_NO_DELIVERY` | Record and review, but deliver nothing to the worker |

Project files win over `~/.claude/agents/`.

## Scope and limitations

- **Harnesses:** Claude Code and Codex only.
- **Not included:** no background daemon, no MCP server, no interrupting the worker; delivery happens at two points only, the next tool call and the end of the turn.
- **High-severity findings were poorly delivered in the measurement:** 2 of 16 reached the worker, the rest went stale first. Since then the stale rule judges a finding by its own lines instead of the whole file; that rule has not been measured yet.
- **Codex reviewer** sees only the diff in its request, not the repository.
- **Codex worker:** a failed command does not trigger a review yet.
- **Data:** the session journal stays in `.live-agent-review/` of your project, kept out of git, with secrets redacted. The review request goes to your model provider.
- **Status:** version 0.1.0, an MVP.

## Development

```sh
uv sync
uv run pre-commit install
uv run python tools/gate.py     # ruff, format, mypy strict, pytest; prints GATE OK
```

The same gate runs in CI.

## License

[MIT](LICENSE)
