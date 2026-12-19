# Guide

How to install Live Agent Review, see what it does, and set up the reviewer.

## 1. Install

```sh
uv tool install git+https://github.com/khodossss/live-agent-review
cd your-project            # the root of a git repository
live-agent-review install
```

`install` writes the hooks into `.claude/settings.local.json` of the project and adds its own paths to the local git exclude list, so nothing reaches a commit. Running it again changes nothing. For Codex use `live-agent-review install --harness codex` and set `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex`.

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

Severity levels: `info`, `warning`, `high`, `critical`. A mistake in this file is reported by `live-agent-review reviewers`.

### Environment variables

| Variable | Effect |
|---|---|
| `LIVE_AGENT_REVIEW_MODEL` | Reviewer model, above the agent file |
| `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex` | Run the reviewer on Codex |
| `LIVE_AGENT_REVIEW_MAX_REVIEWS` | Cap on reviewer calls per turn (20 by default) |
| `LIVE_AGENT_REVIEW_NO_DELIVERY` | Record and review, deliver nothing to the agent |

## 5. Remove

Delete the Live Agent Review entries from `.claude/settings.local.json` (their command contains `live_agent_review.cli hook`) and the `.live-agent-review/` directory.
