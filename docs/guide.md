# Guide

How to install Live Agent Review, see what it does, and set up the reviewer.

## 1. Install

```sh
cd your-project                  # the root of a git repository
uvx live-agent-review install
```

From `uvx`, `install` first puts the command into a lasting environment with `uv tool install`, because the hooks need one that stays. Without `uvx` the same is `uv tool install live-agent-review`, then `live-agent-review install`; `pipx install live-agent-review` works as well. If the command is not found, run `uv tool update-shell` and open a new terminal.

`install` writes the hooks into `.claude/settings.local.json` of the project and adds its own paths to the local git exclude list, so nothing reaches a commit. Other entries in that file stay as they are. Running it again changes nothing. For Codex use `uvx live-agent-review install --harness codex` and set `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex`.

Then start `claude` (or `codex`) in the project and work as usual.

## 2. What happens during a session

| Step | What you see |
|---|---|
| The agent works | Nothing: the hooks record events into `.live-agent-review/` |
| A trigger fires | A reviewer starts in the background; the agent keeps working |
| The reviewer finds something | The finding appears in the agent's context at its next tool call, or at the end of its turn |
| The agent acts on it | It fixes the code or explains why the finding does not apply |

A review starts on one of four rules:

| Rule | When |
|---|---|
| R1 | The agent's turn ended after a code change |
| R2 | Enough files or edits piled up |
| R3 | The agent ran its tests |
| R4 | Three tool calls in a row failed |

## 3. Look at what was recorded

`live-agent-review status` lists the recorded sessions with the number of events, reviews and findings of each.

Everything stays in `.live-agent-review/sessions/<session id>/` of the project:

| File | Content |
|---|---|
| `events.jsonl` | The session's events, secrets redacted |
| `reviews.jsonl` | One row per reviewer call: rule, reviewer, status, duration |
| `findings.jsonl` | The findings: severity, message, evidence, file, lines |

To also keep the exact request sent to the reviewer, install with `live-agent-review install --debug`. A plain `live-agent-review install` turns it off again.

## 4. Set up the reviewer

Without any file a built-in reviewer runs on every rule. `live-agent-review reviewers` prints the reviewers in effect, with their model, skills and schedule.

### Your own reviewer

```sh
live-agent-review reviewers --init
```

This creates `.claude/agents/live-agent-review.md`, an ordinary Claude Code agent file:

```markdown
---
name: live-agent-review
model: sonnet
skills: [my-review-skill]
---
- Check that every change has a test that fails without it.
- Flag anything that touches authentication or payments.
```

- The text under the header is added to the review request: put your review rules there.
- Only `name`, `model`, `skills` and the text are used. `tools` and other fields are not applied: a reviewer only reads.
- A skill that needs a shell will not load, for the same reason.
- Since it is an agent file, you can ask your coding agent to write or change it.

### A ready reviewer

[live-agent-review-profile](https://github.com/khodossss/live-agent-review-profile) is a reviewer profile written for this relay: what to look for in the middle of a turn, what to leave out, and how to point a finding at its lines. To use it instead of the built-in reviewer, from the project root:

```sh
mkdir -p .claude/agents
curl -fsSL -o .claude/agents/live-agent-review.md https://raw.githubusercontent.com/khodossss/live-agent-review-profile/master/src/live_agent_review_profile/live-agent-review.md
live-agent-review reviewers
```

### Several reviewers

A file named `live-agent-review-<name>.md` adds one more reviewer next to the main one, for example `live-agent-review-sql.md` or `live-agent-review-security.md`. Files in the project win over files in `~/.claude/agents/`.

### Schedule: `live-agent-review.toml`

An optional file in the project root says when each reviewer runs:

```toml
[triggers]
test_commands = ["make check"]        # commands that count as a test run for R3

[reviewers.default]                   # the built-in reviewer
rules = ["R1", "R3"]

[reviewers.live-agent-review-sql]
paths = ["**/*.sql", "migrations/*"]  # only when such a file was touched
min_severity = "warning"              # drop its remarks below this level
enabled = true
```

A review covers the changes since the last one that any reviewer did. If several reviewers have different `rules`, one that runs only at the end of a turn (`R1`) gets what the others have not reviewed yet, not the whole turn. If no reviewer fits a rule or the files, the changes wait for the next review.

Severity levels: `info`, `warning`, `high`, `critical`. A mistake in this file is reported by `live-agent-review reviewers`.

### Environment variables

| Variable | Effect |
|---|---|
| `LIVE_AGENT_REVIEW_MODEL` | Reviewer model, above the agent file |
| `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex` | Run the reviewer on Codex |
| `LIVE_AGENT_REVIEW_MODE` | `economy`, `balanced` or `thorough`, above `mode` in the file (see [Cost](#5-cost)) |
| `LIVE_AGENT_REVIEW_MAX_REVIEWS` | Cap on reviewer calls per turn, above the mode's own |
| `LIVE_AGENT_REVIEW_NO_DELIVERY` | Record and review, deliver nothing to the agent |

## 5. Cost

Every review is a separate model call, so the reviewer adds to what the agent itself spends.

**Measured** on 26 Claude Code sessions of one test project (agent on Haiku or Sonnet, reviewer on Sonnet, default mode), at list prices:

| | Live Agent Review | One review at the end of the task |
|---|---|---|
| Added to the agent's own cost, all sessions | 49 % | 22 % |
| Added in a single session, lowest to highest | 28 % to 112 % | — |
| Per session, median | $0.51 in 10 calls | $0.24 in 1 call |

The share depends on the models: the same reviewer next to a more expensive agent adds less.

### Modes

```toml
# live-agent-review.toml, above any [table]
mode = "economy"
```

| Mode | A review starts after | Tests start a review | Calls per turn, at most | Calls against `balanced` |
|---|---|---|---|---|
| `economy` | 6 files or 12 edits | no | 5 | about 60 % fewer |
| `balanced` (default) | 3 files or 6 edits | yes | 20 | — |
| `thorough` | 2 files or 3 edits | yes | 40 | about 27 % more |

The end of a turn with a code change and three failed calls in a row start a review in every mode. The last column is an estimate: the recorded sessions were replayed through the rules of each mode. How many findings a mode gains or loses has not been measured.

`LIVE_AGENT_REVIEW_MODE` sets the mode for one run, above the file. A cheaper reviewer model (`LIVE_AGENT_REVIEW_MODEL=haiku`) works with any mode.

### What a session spent

```sh
live-agent-review usage                    # every session and the total
live-agent-review usage --session 1f3a     # one session, by trigger and reviewer
```

It shows calls, tokens (input, cache write, cache read, output) and dollars at list prices. Codex reports tokens only. Calls whose tokens or price are not known are counted apart. Only the reviewer is counted, not the agent.

## 6. Remove

```sh
live-agent-review uninstall           # in each project
uv tool uninstall live-agent-review   # then the command itself
```

`uninstall` takes the hooks out of `.claude/settings.local.json` and `.codex/hooks.json` and leaves everything else in them. The recorded sessions stay in `.live-agent-review/`: delete the directory if you do not need them.
