# Changelog

## 0.2.1

- Fixed: `codex exec` and `claude -p` could wait up to 120 seconds at the end of the turn for a review that did not exist: its hook was killed before it started one, or the review process died at its start. Now they go on after a few seconds at most, and `status` counts the review as ended without a result.
- **Fixed: a failure of git was recorded as "nothing changed".** A review whose changes could not be read ended silently, or saw only a part of them. Now a file that cannot be read is named to you, to the reviewer and in `status`, the other changes are reviewed, and the next review tries that file again. If nothing can be read, the review fails with the message of git, and the next one takes the same changes. When git cannot tell which files are ignored, nothing is sent.
- `status` also shows hook errors, commands after which changed files could not be looked for, and reviews skipped because the files are not in a git repository.
- Fixed: a hook whose input began with a byte order mark did nothing and said nothing.
- Fixed: a Codex reviewer could start sub-agents, whose model calls were in neither the limit of calls per turn nor `usage`. They are switched off.
- Fixed: a request kept by `install --debug` looked like the exact request, but is masked more than what is sent. Its first lines now say so, with the kinds and numbers of what was masked only in the copy.
- New: [PRIVACY.md](PRIVACY.md) says what is read, where it goes, what stays on your disk and how to delete it.
- New: an icon for both plugins, and links to the guide, support and privacy page in the manifest of the Claude Code plugin.
- **Codex plugin: trust the hooks again after the update** in `/hooks`. Their commands name the new version.

## 0.2.0

- Claude Code plugin: `claude plugin install live-agent-review@live-agent-review` gives the same background reviews without `install`, in the scope you choose. It carries its own copy of the reviewer, so nothing is downloaded when a session starts, and works on the project's root even when Claude Code was started in a subdirectory.
- Codex plugin: `codex plugin add live-agent-review@live-agent-review` does the same for the Codex command line and desktop app, with Codex as the reviewer. It runs this package from PyPI at the version it names, and works only in the projects you turn on with `live-agent-review enable`.
- Either plugin stands down in a project that already has the hooks of `live-agent-review install`, so no review runs twice.
- Skills `/live-agent-review:status`, `:usage`, `:review` and `:configure`. They run only when you call them.
- `review --session ID` says how the review ended. `status`, `usage`, `review` and `reviewers` take `--project DIR`.
- **Fixed: a Codex reviewer ignored the provider of your `config.toml`** and sent its request to OpenAI. In 0.1.0 this concerns `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex` together with a custom `model_provider` or `openai_base_url`. Now the reviewer goes only to the provider Codex recorded for your session. When that or its address is not certain, no review runs and you are told why. `LIVE_AGENT_REVIEW_CODEX_PROVIDER` names another one. Update with `uv tool install live-agent-review@latest`: `uv tool upgrade` keeps a version installed with `uvx live-agent-review install`.
- Fixed: on Windows a Codex review that ran into the timeout could be taken for a missing program, and did not count against the limit of calls per turn. Every call that was started counts now, whatever its result.
- A model in a reviewer file is used only by the provider it belongs to, and the sample of `reviewers --init` names none, so one file serves Claude Code and Codex.
- **Fixed: findings of the last review were lost in one-shot runs.** `claude -p` and `codex exec` ended before the review did. Now the end of the turn waits for a running review, at most 120 seconds per turn, and the agent can act on what it finds. Sessions with a person do not wait. **Hooks installed by 0.1.0 do not wait either** until you run `live-agent-review install` again in the project (for Codex with `--harness codex`, then trust the changed hook in `/hooks`).
- Fixed: a finding was dropped as outdated when its file changed while the review was running, although the problem was still there. A finding about a file the review was not started for is now shown with a note about the change; findings with line numbers also survive a change further down the file.
- `status` names what did not reach the agent: failed and lost reviews, findings that were not shown and why, their cost, changes without a review. `usage --session` lists each review with its findings.
- A Codex reviewer stays at the address the provider had when the session started. If `openai_base_url`, `base_url` or a profile changes during the session, reviews stop with a message; your agent goes on.
- Common forms of keys, tokens and passwords are masked in the diff before it is sent, for both reviewers. A Claude Code reviewer is refused files with names such as `.env`. Not every secret is found, see the guide.
- The first session in a project says that the Claude Code plugin is on. A failed review tells you the reason, once per session. `status` counts finished and failed reviews apart, says what it cannot see, and shows the recorded cost. New: `--version`.
- ChatGPT Work mode of the desktop app is not supported and says so.
- The command-line install works as before. Its old hooks keep working, but for the wait above.

## 0.1.0

First release on PyPI.

- A second, read-only agent reviews the changes of Claude Code or Codex while it works, and its findings reach the agent at the next tool call or at the end of the turn.
- `uvx live-agent-review install` adds the hooks to one project and keeps the settings already there. `uninstall` takes them out again.
- Your own reviewers as Claude Code agent files, with a schedule by rule, path and severity in `live-agent-review.toml`.
- Modes `economy`, `balanced` and `thorough` set how often reviews run.
- `status` lists the recorded sessions, `usage` shows what the reviewer spent.

Known limits:

- Measured on one test project only. Whether tasks end up better or faster than without a review has not been measured.
- All reviewers share one review window, see the guide on schedules.
- Token counts of Codex reviews and the `economy` mode are covered by tests only, not yet by live sessions.
