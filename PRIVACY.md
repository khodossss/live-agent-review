# Privacy

## In short

- **It runs on your computer.** Live Agent Review records the session and starts reviews locally. It has no server of its own and sends no telemetry.
- **Reviews send data to a model provider.** Each review sends your prompts, recent activity and code changes to the provider of the reviewer.
- **Masking is limited.** Common forms of secrets are masked, but some get through. Personal data is not masked, and neither are files that a reviewer opens by itself.
- **Records stay on disk.** Prompts, activity and findings are kept in `.live-agent-review/` in your project until you delete them.

## What it reads

- **The prompts of your session.**
- **Recent activity:** commands and their descriptions, file names, errors of failed calls, search queries and patterns, addresses of opened web pages, to-do items, and the agent's closing message of a turn. Output of successful calls is not recorded.
- **The diff of your project,** including new files, and your own reviewer file, if you have one.
- **The session's own record on your disk,** to see whether a finding was shown to the agent and, in Codex, which provider the session uses. It is not sent.
- **For a Codex reviewer:** the provider in the Codex configuration and how your session was started.

## What is sent, and where

A review sends the prompts, the recent activity, the diff, your reviewer file and the findings of earlier reviews. The provider needs them to judge a change against what you asked for.

- **Claude Code reviewer:** they go to the provider your `claude` uses. This reviewer can also open other files of the project, including those that Git ignores, and what it opens is sent unmasked. Claude Code is instructed to deny the reviewer access to files with names such as `.env`.
- **Codex reviewer:** they go to the provider and address of your Codex session, or to the provider you name in `LIVE_AGENT_REVIEW_CODEX_PROVIDER`. When Codex reviews a Claude Code session, they go to the one in your Codex configuration. Codex leaves this reviewer a few tools of its own, such as a web search and opening an image file. An image it opens is sent unchecked. [Details](docs/guide.md#what-a-reviewer-can-open)

The provider handles the data under its own terms and your settings there.

The Codex plugin and `uvx` download this package from the Python package index. The download sends no project data.

### What is left out or masked

- **Left out of the diff:** files that Git ignores and files with names such as `.env` or `*.pem`.
- **Masked by pattern:** common forms of secrets, before a request is sent and before anything is written to `.live-agent-review/`.
- **Not masked:** secrets that match no pattern, personal data, file names and your reviewer file. [What gets through](docs/guide.md#secrets)

## What is stored on your computer

| Where | What | Why |
|---|---|---|
| `.live-agent-review/` in the project | The prompts and recent activity, findings, token counts, provider and model of the reviewer, the path of the session's own record, error logs and hashes of code lines. A finding can quote a line of code. With `install --debug` also a masked copy of each request, with the diff | The next review needs the course of the session; `status` and `usage` show it to you |
| `~/.claude/projects/` | The session of a Claude Code reviewer: the request and the files it opened | Claude Code keeps it, like any other session |
| `~/.codex/live-agent-review.json` | The projects you enabled the Codex plugin in | To run only there |
| `~/.codex/live-agent-review-addresses.json` | Fingerprints of provider addresses, no address or key | To notice that an address changed |

`CODEX_HOME` and `CLAUDE_CONFIG_DIR` move the last three. `install` also writes its hooks into the settings of the project, and the Claude Code plugin keeps the path of your Python in its own data folder.

**This table is about local files only.** The data that a review sends, described above, also reaches the provider, which may keep it under its own terms.

Live Agent Review does not delete these files automatically, and removing the plugin leaves them in place. Claude Code manages `~/.claude/projects/` by its own settings.

## Your choices

- Install the Claude Code plugin with `--scope local` to use it in one project only. The Codex plugin runs only in projects you enable.
- [Turn it off or remove it](docs/guide.md#8-turn-off-or-remove).
- Delete `.live-agent-review/` to erase the records of a project, and the other files in the table if you do not need them.

## Contact

Questions: [open an issue](https://github.com/khodossss/live-agent-review/issues), without private data. Vulnerabilities: [SECURITY.md](SECURITY.md).
