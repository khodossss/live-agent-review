<p align="center">
  <img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/banner.svg" alt="Live Agent Review" width="100%">
</p>

<h1 align="center">A configurable code reviewer that works alongside your agent</h1>

<p align="center">Live Agent Review reads the changes while Claude Code or Codex is still working and can hand its findings to the agent before the task is done. You decide what it looks for, which model it uses and how often it runs.</p>

<p align="center"><a href="#quick-start">Quick start</a> · <a href="#choose-your-reviewer">Your reviewer</a> · <a href="#cost">Cost</a> · <a href="#your-data">Your data</a> · <a href="#turn-off-or-remove">Remove</a> · <a href="https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md">Guide</a></p>

**Why, if you already review at the end?** A review at the end sees a mistake after the agent has built on it. This one starts after a few edits or a test run, so the agent can hear about a problem while it is still on that part of the task. You can keep your final review as well.

**Works with** Claude Code, Codex CLI and Codex Desktop as a plugin, and with the Codex IDE extension through [hooks](#cli-and-ide).

## An example

You ask your agent to add retries to checkout.

| | Agent | Reviewer, at the same time |
|---|---|---|
| 1 | Adds the retry loop, goes on to the tests | Reads the change |
| 2 | Writes tests | Finds a problem in the loop |
| 3 | Gets the finding after its next tool call | |
| 4 | Moves the key out of the loop, adds a test for it, finishes the task | Reads the new changes |

The finding in step 3 could look like this:

> **High** · `checkout.py:42` — Each retry generates a new payment key. If the first charge succeeds but the response times out, the next attempt can charge the customer again.

This is an illustration, not a recorded session. The agent decides what to do with a finding: fix the code, or say why it does not apply.

<p align="center">
  <img src="https://raw.githubusercontent.com/khodossss/live-agent-review/master/docs/img/sequential-vs-parallel.svg" alt="With a review at the end, the agent builds on a mistake, waits for the review and then goes back. With Live Agent Review, small reviews run alongside and the agent fixes the mistake on the way. It may still wait for the last review." width="100%">
</p>

## Before you install

- **Every review is an extra model call on your account.** One starts after 3 changed files or 6 edits, after a test run, after 3 failed tool calls in a row, and at the end of a turn that changed code. [Cost](#cost)
- **What is sent:** your prompts, recent activity and the diff, to the model provider of the reviewer. Live Agent Review has no server and no telemetry. [Your data](#your-data)
- **Where it runs:** only in the projects you choose.
- **You can pause or remove it** with a command. Its records stay in the project until you delete them. [Turn off or remove](#turn-off-or-remove)

## Quick start

| You use | You need |
|---|---|
| [Claude Code](#claude-code-plugin) | Git, `claude` on your `PATH`, Python 3.12 or newer. On Windows also [Git for Windows](https://git-scm.com/downloads/win) |
| [Codex CLI](#codex-cli) | Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) |
| [Codex Desktop](#codex-desktop) | Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) |
| [Codex IDE extension, or hooks without a plugin](#cli-and-ide) | Git, [uv](https://docs.astral.sh/uv/getting-started/installation/), and `claude` or `codex` on your `PATH` |
| [Version 0.1.0 already](#update-from-010) | |

The project must be a Git repository. The commands are the same in PowerShell and bash unless two versions are shown.

### Claude Code plugin

In the root of your project:

```sh
claude plugin marketplace add khodossss/live-agent-review
claude plugin install live-agent-review@live-agent-review --scope local
claude
```

Give Claude a coding task as usual. `--scope local` turns the plugin on for you, in this project only. Start `claude` in this same folder: from a subfolder the plugin may not load.

**Check that it works.** The first session in a project says "Live Agent Review: on in this project". After Claude has changed three files, type `/live-agent-review:status`. It should list this session with `reviews finished 1` or more. Reviews run without a message on the screen. If one fails, you see the reason, once per session.

### Codex plugin

Two things are needed before anything is reviewed: you **trust the hooks** once, and you **enable** each project.

#### Codex CLI

```sh
codex plugin marketplace add khodossss/live-agent-review
codex plugin add live-agent-review@live-agent-review
```

1. Start `codex` in the root of your project. It says that four hooks need review: look at them, then choose **Trust all and continue**. Codex skips hooks you do not trust.
2. Turn the reviewer on for this project. The `!` runs the command from inside the session:

   ```text
   !uvx live-agent-review@latest enable
   ```

3. Give Codex a coding task. The first one shows "Live Agent Review: on in this project".

**Check that it works.** `!uvx live-agent-review@latest status` should say `codex plugin: on here` and, after a few edits, list the session with `reviews finished 1` or more. If it says `no sessions recorded` after a task, the hooks are not trusted: type `/hooks`.

#### Codex Desktop

You do not need the `codex` command.

1. **Switch to Codex mode.** Choose **Codex** in the mode menu at the top left. **ChatGPT Work** mode is not supported: no reviews run there, and the chat says so.
2. **Add the plugin.** Open **Plugins > Add > Add a marketplace**, enter `khodossss/live-agent-review` as the source and press **Add marketplace**. Then press **Connect** on the Live Agent Review card.
3. **Trust the hooks.** Open **Settings > Hooks > Live Agent Review**, look at the four hooks and press **Trust all**.
4. **Enable your project.** Open it, choose **Show tabs > Terminal** and run:

   ```sh
   uvx live-agent-review@latest enable
   ```

5. Start a new chat in the project and give Codex a coding task.

**Check that it works.** Run `uvx live-agent-review@latest status` in the same terminal. After a few edits it should list the chat with `reviews finished 1` or more. A failed review is counted apart, with its reason.

### CLI and IDE

This way puts hooks into the settings of one project, without a plugin. Use it for the Codex IDE extension, which does not support plugins. In the root of your project:

```sh
uvx live-agent-review@latest install                    # for Claude Code
uvx live-agent-review@latest install --harness codex    # for Codex
```

Your own hooks and settings stay. Start a new session afterwards. In Codex, trust the project and its hooks: `/hooks` in the CLI.

**The reviewer is Claude Code by default, also for Codex.** To let Codex review, set this where you start your agent or IDE:

```sh
export LIVE_AGENT_REVIEW_REVIEWER_HARNESS=codex         # bash
$env:LIVE_AGENT_REVIEW_REVIEWER_HARNESS = "codex"       # PowerShell
```

**Check that it works.** After a few edits run `uvx live-agent-review@latest status` in the project. It should list the session with `reviews finished 1` or more.

### Update from 0.1.0

Run the install command again in each project, now with `@latest`:

```sh
uvx live-agent-review@latest install                    # for Claude Code
uvx live-agent-review@latest install --harness codex    # for Codex
```

It updates the package and writes the changed `Stop` hook. Without this step `claude -p` and `codex exec` can still lose the findings of the last review. In Codex, trust the changed hook in `/hooks`: until then Codex does not run it. Then start a new session.

**Check that it worked.** `uv tool list` should show `live-agent-review v0.2.0`. If you installed with `pip` or `pipx`, or want to move to a plugin, see the [guide](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#7-update).

### Everyday commands

| | Claude Code plugin | Codex plugin, CLI and IDE |
|---|---|---|
| Is it on, what did it do | `/live-agent-review:status` | `uvx live-agent-review@latest status` |
| What did it spend | `/live-agent-review:usage` | `uvx live-agent-review@latest usage` |
| Which reviewer runs | `/live-agent-review:configure` | `uvx live-agent-review@latest reviewers` |
| Review now | `/live-agent-review:review` | `uvx live-agent-review@latest review --session ID` |

Run the `uvx` commands in the project. They also work next to the Claude Code plugin, and there they do not use a turn of your agent. The plugins do not add a `live-agent-review` command to your `PATH`.

## Choose your reviewer

Without any setup a built-in reviewer does a general code review. To make it yours, put one Markdown file into your project: `.claude/agents/live-agent-review.md`. It works for Claude Code and for Codex.

```markdown
---
name: live-agent-review
---
Check the change against the user's request first.

- Quote the part of the request that the change contradicts.
- `src/domain` must not import from `src/web`.
- A public function keeps its name, arguments and defaults. If one changes,
  name the caller that breaks.
- Report a new branch that no test reaches, once the agent says it is done.
- Do not report style.
```

Save it, then run `uvx live-agent-review@latest reviewers` to see that it was found. The next review uses it. To go back to the built-in reviewer, delete the file.

Some ideas for what to put there:

| You want it to check | For example |
|---|---|
| **General code review** | No file needed, the built-in reviewer does this |
| **The original request** | "Compare the change with the request. Quote what it contradicts." |
| **Rules of your architecture** | "Database access goes through `src/store` only." |
| **Backward compatibility** | "An API field or a config key must not disappear or change its type." |
| **Missing tests** | "Name the error path that no test covers." |
| **Scope** | "Report edits to files that the request does not need." |

**A starting point: [Live Agent Review Profile](https://github.com/khodossss/live-agent-review-profile).** This ready-made file asks the reviewer to look for broken callers first, then for contradictions with the request, and to report at most three findings. Use it as it is or as an example for your own. We have not shown that it finds more than the built-in reviewer. The command replaces an existing file of that name:

```sh
# bash
curl -fsSL --create-dirs -o .claude/agents/live-agent-review.md https://raw.githubusercontent.com/khodossss/live-agent-review-profile/master/src/live_agent_review_profile/live-agent-review.md
```

```powershell
# PowerShell
New-Item -ItemType Directory -Force .claude\agents | Out-Null
Invoke-WebRequest -UseBasicParsing -OutFile .claude\agents\live-agent-review.md https://raw.githubusercontent.com/khodossss/live-agent-review-profile/master/src/live_agent_review_profile/live-agent-review.md
```

**What a reviewer can see.** A Claude Code reviewer can also read other files of the project. A Codex reviewer sees only the diff, so rules about callers or architecture give it less to go on.

### Use another model for the review

| You want | Do this |
|---|---|
| Another model of the same client | Add `model: opus` (or a Codex model when Codex reviews) to the header of the file, or set `LIVE_AGENT_REVIEW_MODEL` |
| Claude reviews what Codex writes | Set `LIVE_AGENT_REVIEW_REVIEWER_HARNESS` to `claude` |
| Codex reviews what Claude writes | Set `LIVE_AGENT_REVIEW_REVIEWER_HARNESS` to `codex` |

Without this, Claude Code reviews with Claude Sonnet, whatever model your session uses. Codex reviews with its own default model, or, with a provider other than OpenAI, with the model of your session. Set variables before you start your agent. The reviewing client must be installed and signed in.

### Set how often it runs

Put `live-agent-review.toml` into the root of your project:

```toml
mode = "economy"             # fewer reviews; "balanced" is the default, "thorough" does more

[reviewers.default]
paths = ["src/**"]           # review only when such a file changed
min_severity = "warning"     # drop smaller remarks
```

To run it only at the end of a turn, add `rules = ["R1"]`. You can also add specialists that watch only certain files, such as SQL migrations. The [guide](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#4-set-up-the-reviewer) has all settings.

## When findings arrive

Warnings and more serious findings reach the agent after its next tool call, small remarks at the end of its turn. A finding is dropped if the agent has changed that place in the meantime. A review can also finish after the agent does. What happens then depends on how you work:

| | Interactive session | One-shot run (`claude -p`, `codex exec`) |
|---|---|---|
| Does the agent wait for the last review? | No | Yes, up to 120 seconds per turn in all |
| A finding arrives in time | The agent gets it in the same turn | The agent goes on and can act on it. Its fix is reviewed once more |
| A finding arrives late | The agent gets it with your next message. Until then nothing appears on the screen | It is not shown in that run. It is kept, and shown if you resume the session |
| See it yourself | `status`, then `usage --session ID` | The same |

[More about both](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#2-what-happens-during-a-session)

## Cost

Every review adds to what your agent spends. How much depends on both models and on the task. On 26 recorded Claude Code sessions of one test project the reviews added **49%** to the cost of the agents, between 28% and 112% in a single session. The reviewer was Sonnet, the agents Haiku or Sonnet. A single review of each finished session, run afterwards for comparison, cost 22%, without the work of fixing what it found.

- **See it.** `usage` shows calls, tokens and dollars at list prices for each session. Codex reports tokens only.
- **Review less often.** `mode = "economy"` makes about 60% fewer calls, by an estimate on the same sessions. We have not measured what it misses.
- **Set a limit.** `LIVE_AGENT_REVIEW_MAX_REVIEWS` caps the calls per turn. The default is 20, in `economy` 5. There is no limit in dollars.
- **Use a cheaper model.** For example `LIVE_AGENT_REVIEW_MODEL=haiku`.

## Your data

- **Sent to a model provider:** the prompts of the session, recent activity (commands, file names, results) and the diff, including new files. A Claude Code reviewer uses your `claude` login. A Codex reviewer uses the provider of your Codex session, at the address it had when the session started. If that is not certain, or you change the address in the meantime, no review runs and you are told why. It never falls back to another provider.
- **Left out of the diff:** files that Git ignores and files with a name such as `.env`, `*.pem` or `credentials*`.
- **Secrets are masked by pattern, not reliably.** Common forms of keys, tokens and passwords are replaced in your prompts, in commands, in the diff and in the records on disk. A secret of another form is sent. [What is recognized](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#secrets)
- **A Claude Code reviewer reads files itself.** It can open other files of the project, and what it opens is not masked. Files with names such as `.env` are closed to it. A Codex reviewer works from the request, without a shell, but Codex still lets it open image files.
- **Kept on your computer:** the records of each session in `.live-agent-review/` of the project, outside Git. They hold prompts, commands, file names, findings and token counts, no copies of your files. A finding can quote a line of code. Nothing deletes them automatically.
- **Nowhere else.** The Codex plugin and the CLI are downloaded from PyPI by `uv`. The Claude Code plugin downloads nothing after its installation.

## Turn off or remove

| | Pause in this project | Turn on again |
|---|---|---|
| **Claude Code plugin** | `claude plugin disable live-agent-review@live-agent-review --scope local` | The same with `enable` |
| **Codex plugin** | `uvx live-agent-review@latest disable` | The same with `enable` |
| **CLI and IDE** | `uvx live-agent-review@latest uninstall` | `uvx live-agent-review@latest install` |

Start a new session afterwards. To remove it completely:

```sh
# Claude Code plugin, in the project
claude plugin uninstall live-agent-review@live-agent-review --scope local
claude plugin marketplace remove live-agent-review

# Codex plugin
codex plugin remove live-agent-review@live-agent-review
codex plugin marketplace remove live-agent-review

# CLI and IDE, the first command in each project
uvx live-agent-review@latest uninstall
uv tool uninstall live-agent-review
```

In Codex Desktop open **Plugins > Live Agent Review**, then **More actions (…) > Disconnect**. Your own hooks and settings stay. You can delete what is left: `.live-agent-review/` in the project with the recorded sessions, `~/.codex/live-agent-review.json` with the list of enabled projects, and `~/.codex/live-agent-review-addresses.json` with fingerprints of your provider addresses.

## What we do not know yet

We have not measured whether tasks end up better, faster or cheaper with a review alongside than with one at the end, or without any. The numbers we do have come from one project. The [guide](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#9-what-has-been-measured) says what was measured and what it does not show.

Sessions with real clients were run on Windows. Linux is covered by automated tests, macOS is not tested.

## Security

Please report a vulnerability in private: [SECURITY.md](https://github.com/khodossss/live-agent-review/blob/master/SECURITY.md) says how, and what this tool does and does not protect.

## License

[MIT](https://github.com/khodossss/live-agent-review/blob/master/LICENSE)
