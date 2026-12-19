# Guide

How to install Live Reviewer, see what it does, and set up the reviewer.

## 1. Install

```sh
uv tool install git+https://github.com/khodossss/live-reviewer
cd your-project            # the root of a git repository
live-reviewer install
```

`install` writes the hooks into `.claude/settings.local.json` of the project and adds its own paths to the local git exclude list, so nothing reaches a commit. Running it again changes nothing. For Codex use `live-reviewer install --harness codex` and set `LIVE_REVIEWER_REVIEWER_HARNESS=codex`.

Then start `claude` (or `codex`) in the project and work as usual.

## 2. What happens during a session

| Step | What you see |
|---|---|
| The agent works | Nothing: the hooks record events into `.live-reviewer/` |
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

`live-reviewer status` lists the recorded sessions with the number of events, reviews and findings of each.

Everything stays in `.live-reviewer/sessions/<session id>/` of the project:

| File | Content |
|---|---|
| `events.jsonl` | The session's events, secrets redacted |
| `reviews.jsonl` | One row per reviewer call: rule, reviewer, status, duration |
| `findings.jsonl` | The findings: severity, message, evidence, file, lines |

To also keep the exact request sent to the reviewer, install with `live-reviewer install --debug`. A plain `live-reviewer install` turns it off again.

## 4. Set up the reviewer

Without any file a built-in reviewer runs on every rule. `live-reviewer reviewers` prints the reviewers in effect, with their model, skills and schedule.

### Your own reviewer

```sh
live-reviewer reviewers --init
```

This creates `.claude/agents/live-reviewer.md`, an ordinary Claude Code agent file:

```markdown
---
name: live-reviewer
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

[live-reviewer-agent](https://github.com/khodossss/live-reviewer-agent) is a reviewer profile written for this relay: what to look for in the middle of a turn, what to leave out, and how to point a finding at its lines. To use it instead of the built-in reviewer, from the project root:

```sh
mkdir -p .claude/agents
curl -fsSL -o .claude/agents/live-reviewer.md https://raw.githubusercontent.com/khodossss/live-reviewer-agent/master/src/live_reviewer_agent/live-reviewer.md
live-reviewer reviewers
```

### Several reviewers

A file named `live-reviewer-<name>.md` adds one more reviewer next to the main one, for example `live-reviewer-sql.md` or `live-reviewer-security.md`. Files in the project win over files in `~/.claude/agents/`.

### Schedule: `live-reviewer.toml`

An optional file in the project root says when each reviewer runs:

```toml
[triggers]
test_commands = ["make check"]        # commands that count as a test run for R3

[reviewers.default]                   # the built-in reviewer
rules = ["R1", "R3"]

[reviewers.live-reviewer-sql]
paths = ["**/*.sql", "migrations/*"]  # only when such a file was touched
min_severity = "warning"              # drop its remarks below this level
enabled = true
```

Severity levels: `info`, `warning`, `high`, `critical`. A mistake in this file is reported by `live-reviewer reviewers`.

### Environment variables

| Variable | Effect |
|---|---|
| `LIVE_REVIEWER_MODEL` | Reviewer model, above the agent file |
| `LIVE_REVIEWER_REVIEWER_HARNESS=codex` | Run the reviewer on Codex |
| `LIVE_REVIEWER_MAX_REVIEWS` | Cap on reviewer calls per turn (20 by default) |
| `LIVE_REVIEWER_NO_DELIVERY` | Record and review, deliver nothing to the agent |

## 5. Remove

Delete the Live Reviewer entries from `.claude/settings.local.json` (their command contains `live_reviewer.cli hook`) and the `.live-reviewer/` directory.
