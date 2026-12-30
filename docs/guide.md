# Guide

The details behind the [README](../README.md): how to install Live Agent Review, see what it does, and set up the reviewer.

`live-agent-review ...` in this guide is the command of the [command-line install](#from-the-command-line). Neither plugin adds it to your `PATH`: with a plugin write `uvx live-agent-review@latest ...` instead, in the project. The commands are the same in PowerShell and bash unless two versions are shown.

## 1. Install

### As a Claude Code plugin

```sh
cd your-project                  # the root of a git repository
claude plugin marketplace add khodossss/live-agent-review
claude plugin install live-agent-review@live-agent-review --scope local
```

Start `claude` in the project, or run `/reload-plugins` in an open session.

| Scope | Where the reviewer runs |
|---|---|
| `local` (recommended) | For you, in this project |
| `project` | For everyone who works on the project: the choice goes into `.claude/settings.json`, which is usually committed. Each of them pays for their own reviews |
| `user` | For you, in every git repository you open. Each one adds the cost of its reviews |

- Start Claude Code in the directory where you installed the plugin. On Windows, a session started in a subdirectory or in a linked worktree does not see a plugin installed at local scope. Install it there too, or use the `user` scope.
- The plugin works at the root of the git repository, also when the session started below it. Outside a git repository it does nothing.
- Updates: `claude plugin marketplace update live-agent-review`, then `claude plugin update live-agent-review@live-agent-review --scope local`, then a new session.

At the start of a session the plugin looks for Python 3.12 or newer: first the one `uv` knows, then `python3` and `python` on `PATH`. Set `LIVE_AGENT_REVIEW_PYTHON` to a path to choose one yourself.

### As a Codex plugin

```sh
codex plugin marketplace add khodossss/live-agent-review
codex plugin add live-agent-review@live-agent-review
```

In the desktop app: **Plugins > Add > Add a marketplace**, source `khodossss/live-agent-review`, then **Connect** on its card. The `codex` command is not needed. Choose **Codex** in the mode menu at the top left. [ChatGPT Work](#chatgpt-work) mode is not supported.

Two steps are left, in any order:

| Step | Codex CLI | Codex Desktop |
|---|---|---|
| Trust the four hooks, once | Codex asks at its next start: **Trust all and continue**. Later: `/hooks` | **Settings > Hooks > Live Agent Review > Trust all** |
| Enable the project | `uvx live-agent-review@latest enable` in the project, or with a `!` before it in an open session | The same command in **Show tabs > Terminal** |

Until you trust the hooks Codex skips them without a word. After an update of the plugin (`codex plugin marketplace upgrade live-agent-review`) Codex asks again when the hooks changed.

- You need `uv` on `PATH`: the hooks run this package with `uvx`, at the version the plugin names. The start of a session downloads it if `uv` does not have it yet. The other hooks never use the network for it.
- When the package cannot be started (no `uv`, no network on the first start), the session goes on without reviews and says so.
- It works at the root of the Git repository you are in, and does nothing outside of one.
- The reviewer is Codex, at the provider your session uses: see [Model and provider](#model-and-provider). Set `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=claude` to use Claude Code. If `codex` is not on `PATH`, the plugin takes the program that started its hooks.
- The Codex IDE extension does not support plugins. Use the [command-line install](#from-the-command-line) there.

#### In which projects

Only in those you turn on. Codex itself enables an installed plugin for every directory at once, so the plugin keeps its own list.

| You want reviews | Run |
|---|---|
| In this project | `uvx live-agent-review@latest enable` |
| No longer in this project | `uvx live-agent-review@latest disable` |
| In every Git project | `uvx live-agent-review@latest enable --all-projects`, then `disable` in those you want left out |
| Nowhere | `uvx live-agent-review@latest disable --all-projects` |

- The list is `live-agent-review.json` in `~/.codex` (or `CODEX_HOME`). It is yours, not the project's: a repository you clone cannot turn the plugin on.
- `codex plugin add`, `remove` and `marketplace upgrade` do not touch it.
- Linked worktrees follow their main working copy.
- `enable` prints which reviewer, provider and model will be used. `uvx live-agent-review@latest status` says whether the plugin is on in the project.
- `enabled = false` for the plugin in Codex's own settings still turns it off as a whole.

#### ChatGPT Work

The desktop app has two modes, and only **Codex** is supported. In **ChatGPT Work** no reviews run, and the chat says so once per session. Two things are missing there:

- The documentation of the app does not say which provider and address a Work session uses, or whether your `config.toml` applies. A Work task can also run in the cloud.
- All that a hook sees of the mode is a name that the program gives itself. A name is no proof of where your code would go.

Your agent works as usual. To get reviews, start a chat in **Codex** mode, or name the provider yourself with `LIVE_AGENT_REVIEW_CODEX_PROVIDER`.

### From the command line

```sh
cd your-project                                         # the root of a git repository
uvx live-agent-review@latest install                    # for Claude Code
uvx live-agent-review@latest install --harness codex    # for Codex
```

From `uvx`, `install` first puts the command into a lasting environment with `uv tool install`, because the hooks need one that stays. Without `@latest` it keeps a version that is already installed. Without `uvx` the same is `uv tool install live-agent-review`, then `live-agent-review install`; `pipx install live-agent-review` works as well. If the command is not found, run `uv tool update-shell` and open a new terminal, or write `uvx live-agent-review@latest` instead of `live-agent-review`.

`install` writes the hooks into `.claude/settings.local.json` of the project and adds its own paths to the local git exclude list, so nothing reaches a commit. Other entries in that file stay as they are. Running it again with the same version changes nothing. Outside a Git repository it installs the hooks and warns you that no review runs there.

For Codex the hooks go into `.codex/hooks.json`. Trust the project and its hooks in `/hooks`. The reviewer is Claude Code there too, unless you [choose Codex](#model-and-provider).

Then start `claude` (or `codex`) in the project and work as usual.

### Both at once

When a session has the hooks of `live-agent-review install`, the plugin, of Claude Code or of Codex, stands down and says so when the session starts. To move a project to the plugin, run `live-agent-review uninstall` in it. Settings, reviewers and recorded sessions stay valid: both ways use the same files.

### Commands

The skills of the Claude Code plugin and the command line do the same work. The skills of the plugin run only when you type them, and each one takes a turn of your agent's model. The command line calls no model, except for `review`.

| In a session with the Claude Code plugin | In a terminal |
|---|---|
| `/live-agent-review:status` | `live-agent-review status` |
| `/live-agent-review:usage` | `live-agent-review usage` |
| `/live-agent-review:review` | `live-agent-review review --session ID` |
| `/live-agent-review:configure`, with a request if you want a change | `live-agent-review reviewers`, then edit the files of section 4 |

A review asked for by hand covers what the agent changed since the last review. It is not held back by the limit of reviews per turn.

## 2. What happens during a session

| Step | What you see |
|---|---|
| The first session in a project starts | With a plugin, one line: "Live Agent Review: on in this project" |
| The agent works | Nothing: the hooks record events into `.live-agent-review/` |
| A trigger fires | A reviewer starts in the background; the agent keeps working |
| The reviewer finds something | The finding appears in the agent's context at its next tool call, or at the end of its turn |
| The agent acts on it | It fixes the code or explains why the finding does not apply |
| A review fails | One line with the reason, at a later step of the agent. The same reason is told once per session |

A review starts on one of four rules:

| Rule | When |
|---|---|
| R1 | The agent's turn ended after a code change |
| R2 | Enough files or edits piled up: 3 files or 6 edits in the default [mode](#modes) |
| R3 | The agent ran its tests after a code change |
| R4 | Three tool calls in a row failed |

### One-shot runs

`claude -p` and `codex exec` have no next turn, so there the end of the turn waits for the review that is still running, at most 120 seconds per turn in all. If the review has findings, the agent goes on and can act on them. What it then changes is reviewed once more, and then the run ends. A turn that changed no code does not wait. A reviewer that fails, or whose process dies, ends the wait at once.

A review that takes longer than the limit is not shown in that run. `live-agent-review status` counts it, and its findings are shown if you go on with the session (`claude --resume`, `codex exec resume`).

If you cancel the run with Ctrl+C while it waits, the review is stopped too (seen on Windows). `status` then counts it under `ended without a result`.

This works with both plugins and with the hooks of `install`. Hooks installed by 0.1.0 do not wait: see [Update](#7-update).

### Sessions with a person

In the terminal, the desktop app or an IDE the agent never waits for a review. When a review ends after the agent's turn:

- **You see nothing by yourself**, and the agent is not woken up.
- **The agent gets the findings with your next message:** warnings and more serious ones after its first tool call, all others at the end of that turn. They go into its context; neither client prints them in the chat.
- **They are kept** when you close the session, also while the review is still running, and reach the agent after `claude --resume` or `codex resume` and a message.
- **Findings about the way the agent works** (category `process`), not about code, are dropped when you send another message.

To look yourself, run `live-agent-review status` and then `live-agent-review usage --session <the beginning of its id>`, which prints the findings.

### Long commands in Codex

Codex reports a command that runs longer than about 10 seconds only when it has ended and the agent has asked for its result. Agents normally do, and then its changes are reviewed as usual. If the agent ends its turn without asking, changes made by that command after the last reported one get no review.

### Changes that are not seen

- **Inside a submodule or another repository within the project:** a change made by a command gets no review, and `status` does not say so. Changes made with the edit tools are reviewed.
- **On Windows, when Git is very slow:** if it needs about 10 seconds or more to list the changed files, the client stops the hook, and that step of the agent is not recorded.

## 3. Look at what was recorded

`live-agent-review status`, or `/live-agent-review:status` in a session, first describes the state of this project:

| Line | Meaning |
|---|---|
| `version` | The version that answers. `live-agent-review --version` prints only that |
| `codex plugin: on here` or `off here` | Whether you enabled the Codex plugin in this project |
| `hooks for ...` | The settings file with the hooks of `install` |
| `hook trust` | Codex does not tell other programs whether you trust the hooks, so `status` cannot say it either. Look in `/hooks` of Codex CLI, or in **Settings > Hooks** of the desktop app |
| `hook errors` | How often a hook broke in this project, and the file with the messages. What the agent did at that moment is not recorded |
| `reviewer` | Which client reviews and, for Codex, at which provider. `warning: no reviews will run` says what is missing. No request is made to find out, so a missing login shows only when a review fails |

The terminal command does not see the Claude Code plugin. Ask with `/live-agent-review:status` there.

Then it lists the recorded sessions: `events 41, reviews finished 3, failed 1, findings 2, shown 2`. A finished review got an answer, also when it found nothing. Below a session it names what went wrong and what was spent:

| Line | Meaning |
|---|---|
| `1 review is running` | Its result is still to come |
| `reviews failed`, `ended without a result` | The changes could not be read, the reviewer gave no answer, or its process died |
| `last failure` | The reason in words |
| `skipped at the limit of reviews per turn` | How often the limit stopped a review |
| `skipped, the files are not in a git repository` | Only such files were changed, and a review needs git |
| `looking for changed files after a command failed` | `timeout`, `git_failed` or another cause. Files that command changed are found after a later command; if none follows, they are not reviewed |
| `findings not shown to the agent` | `waiting`: the session ended or has not reached a point to show them. `outdated`: the code changed (at the `place` or in the `file`), or you sent another `prompt`. `repeated`: the same finding was already shown |
| `reviews with none of their findings shown` | How many, and what they cost |
| `changed files waiting for the next review` | How many could not be read, and the first one with the reason, such as a file another program holds. The next review takes them again |
| `changes without a review` | Changes no successful review has seen |
| `waited for reviews at the end of a turn` | How long one-shot runs were held |
| `recorded cost` | Calls, tokens and dollars at list prices. Codex reports tokens only |

`live-agent-review usage --session <the beginning of its id>` lists every review with its findings and what became of each.

Everything stays in `.live-agent-review/sessions/<session id>/` of the project:

| File | Content |
|---|---|
| `events.jsonl` | The session's events: prompts, commands, file names, outcomes, search queries, addresses of opened web pages, to-do items, and the agent's closing message of a turn. No output of tools and no content of files. Text that looks like a key or a password is masked |
| `reviews.jsonl` | One row per reviewer call: rule, reviewer, status, duration |
| `findings.jsonl` | The findings: severity, message, evidence, file, lines |
| `turn_ends.jsonl` | One row per turn end of a one-shot run: how long it waited and why it stopped |

To also keep the requests sent to the reviewer, install with `live-agent-review install --debug`. A plain `live-agent-review install` turns it off again. **A copy is not the exact request:** it is masked once more, more widely than the diff that is sent. So a secret that is hidden in the copy may have been sent as it is. The first lines of each copy say in how many places at most, and of which kind, something was masked only there. Live Agent Review never writes the request to disk as it was sent. Claude Code does, see below.

Nothing here is deleted automatically. Delete `.live-agent-review/` when you do not need it.

A Claude Code reviewer is a session of Claude Code, which keeps it in `~/.claude/projects/` like any other: the request and the files the reviewer opened. A Codex reviewer leaves no session behind.

### What a request holds

- The prompts of the session, the recent events (what `events.jsonl` holds) and the findings already reported.
- The diff of the changed files, with new files in whole, up to 200,000 characters.
- The names of the changed files, and your reviewer file. They are sent as they are.
- Not in the diff: files that Git ignores, lock files, and files with a name such as `.env`, `*.pem`, `*.key`, `*.tfvars`, `.npmrc`, `credentials*` or `secrets*`.

### What a reviewer can open

- **A Claude Code reviewer** has the tools Read, Grep and Glob, so it can also open other files of the project.
- **A Codex reviewer** works from the request. It runs in a temporary directory and a read-only sandbox, without a shell and without your hooks, apps and MCP servers. Codex itself still leaves it a few tools, and which ones depends on its version. In 0.180.0-alpha.5.1 the model could open an image file by its path and search the web through a cache. It could not start sub-agents: the relay switches them off (`--disable multi_agent`), because their model calls would be in neither the limit of calls per turn nor `usage`. It could not run a command, change a file or read a text file such as `.env`.

### Secrets

Text that looks like a secret is replaced with `[redacted:...]` before a request leaves your computer, for both reviewers, and before anything is written to `.live-agent-review/`. **This lowers the risk of an accident. It does not find every secret.**

| Part | What is masked |
|---|---|
| Prompts, commands, errors of failed calls, findings | Known forms of tokens, private keys, passwords in URLs, and values after names such as `password` or `api_key`. This is broad: a harmless value can go too |
| The diff | Private keys, tokens with a known prefix (OpenAI, Anthropic, AWS, GitHub, GitLab, Google, Slack, Stripe, npm, PyPI, Hugging Face and others), passwords in URLs, webhook addresses, `Bearer` and `Basic` values, text in quotes given to a name such as `password` or `api_key`, such values without quotes in configuration files, and long random strings. This is narrow, so that code stays readable: `token = next(tokens)` or `os.environ["DB_PASSWORD"]` are not touched |
| The line of code that Git repeats after the position of a change (`@@ -2,4 +2,4 @@ ...`) | Left out in whole. The line numbers stay |
| Output of tools | Not recorded and not sent, except for the error of a failed call |

What gets through:

- a secret without a known form and without a telling name next to it, such as `x = "blue-horse-42"`, or a short one in a comment;
- in the diff, a value next to a name such as `password` that looks like a label, a number or a placeholder: a plain word (`"sunshine"`), digits only, text with spaces, fewer than 6 characters, or a beginning such as `$`, `<`, `your`, `change` or `example`;
- in the diff, a password inside a longer text, such as the connection string `"Server=x;Password=..."` in code, or between XML tags. Passwords in URLs are masked;
- in the diff, a short last line of a private key, when neither the first nor the last line of the key block (`-----BEGIN`, `-----END`) is in the same part of the diff;
- a secret that is split, encoded or built by code;
- personal data and other confidential text. Only secrets are looked for;
- file names, and the text of your reviewer file;
- **whatever a Claude Code reviewer opens by itself.** The relay does not see those files before the model does. Claude Code is told to refuse it files with the names left out of the diff, and only by name: a key in `settings.py` can be read.

Your coding agent sends code to its own provider without any of this. Keep secrets out of the source, and replace a key that got there.

## 4. Set up the reviewer

Without any file a built-in reviewer runs on every rule: Claude Sonnet, or the default model of Codex when Codex reviews. The model of your own session does not matter. `live-agent-review reviewers` prints the reviewers in effect, with their model, skills and schedule.

### Your own reviewer

```sh
live-agent-review reviewers --init
```

This creates `.claude/agents/live-agent-review.md`, an ordinary Claude Code agent file:

```markdown
---
name: live-agent-review
skills: [my-review-skill]
---
- Check that every change has a test that fails without it.
- Flag anything that touches authentication or payments.
```

- The text under the header is added to the review request: put your review rules there. A few general rules stay in front of it: only read, give evidence, do not repeat a finding.
- An example with real rules is in the [README](../README.md#choose-your-reviewer).
- Without `model` the file works with both reviewers, Claude Code and Codex. See [Model and provider](#model-and-provider) before you add one.
- Only `name`, `model`, `skills` and the text are used. `tools` and other fields are not applied: a reviewer only reads.
- A skill that needs a shell will not load, for the same reason.
- Since it is an agent file, you can ask your coding agent to write or change it.

### Model and provider

| Reviewer | Model | Where the request goes |
|---|---|---|
| Claude Code | Claude Sonnet | Where your `claude` sends its own requests |
| Codex with OpenAI | The default model of Codex, not the one in `config.toml` | OpenAI, through your `codex` login |
| Codex with another provider, or with `openai_base_url` | The model of your session, else `model` of `config.toml` | The same provider |

`LIVE_AGENT_REVIEW_MODEL` sets another model. `model` in a reviewer file comes after it.

**A model goes only to the provider it belongs to.** `sonnet` in a reviewer file is not used when Codex reviews, and `gpt-...` is not used when Claude Code reviews: the default model takes its place. `live-agent-review reviewers` shows this as a `note`. The same mistake in `LIVE_AGENT_REVIEW_MODEL` stops the reviews with a message. A custom provider gets any full model name, but not the short names of Claude Code such as `sonnet`.

**The provider of a Codex reviewer** is the one Codex recorded for your session, at the address your `config.toml` gives it. The reviewer runs without your `config.toml`, so that no hooks, MCP servers or tools of yours reach it, and gets only the provider from there. Tokens and headers are passed through the environment, not on the command line. **There is no fallback to another provider.** No review runs, and the session says why, when:

- Codex keeps no record of the session (`--ephemeral`), or how it was started cannot be seen;
- the command line of Codex names `model_providers`, `openai_base_url` or `chatgpt_base_url`, or another provider or profile than the session has. A prompt given there counts too: `codex exec "explain -c model_provider=x"` gets no review;
- a profile gives the provider another address than `config.toml` does. Give that address a provider of its own;
- the session belongs to another program that drives Codex through `codex app-server`. It can choose an address that nobody sees;
- the provider is not defined in `config.toml`, the file cannot be read, or it names another provider than Codex recorded;
- the provider has a setting that cannot be passed on safely, such as a key in `query_params` or in the URL.

**The address stays the one the session started with.** Codex keeps using it when you edit `config.toml` in the middle of a session, and other programs may edit the file too. So the relay notes a fingerprint of the address at the first event of a session. If the address in the file is another one later, or gone, reviews stop with "the address of the provider ... changed after this session started". Your agent goes on. Start a new session, or put the old address back. The same holds for a session you continue with `codex resume`: it counts with the address of its first start.

Codex runs its first hook with your first message, not when the window opens. If `config.toml` was written in between, the relay cannot see what the session took. It then accepts only an address that `enable`, `install` or an earlier session has noted, and else says that the address "is not known". A new session settles it. The fingerprints are kept in `~/.codex/live-agent-review-addresses.json`. They hold no address, key or token.

To review in such a session, or with another provider on purpose, name the provider yourself:

```sh
# bash; my-gateway is [model_providers.my-gateway] in ~/.codex/config.toml, or write openai
export LIVE_AGENT_REVIEW_CODEX_PROVIDER=my-gateway
export LIVE_AGENT_REVIEW_MODEL=some-model
```

```powershell
# PowerShell
$env:LIVE_AGENT_REVIEW_CODEX_PROVIDER = "my-gateway"
$env:LIVE_AGENT_REVIEW_MODEL = "some-model"
```

**One client writes, the other reviews.** Set `LIVE_AGENT_REVIEW_REVIEWER_HARNESS` to `claude` or `codex` before you start the agent. The reviewing client must be installed and signed in.

### A ready reviewer

[live-agent-review-profile](https://github.com/khodossss/live-agent-review-profile) is a reviewer profile written for this relay: what to look for in the middle of a turn, what to leave out, and how to point a finding at its lines. It is a starting point, not a proven improvement: in our small comparison the difference to the built-in reviewer could not be told from chance. To use it, from the project root (this replaces a file of that name):

```sh
# bash
curl -fsSL --create-dirs -o .claude/agents/live-agent-review.md https://raw.githubusercontent.com/khodossss/live-agent-review-profile/master/src/live_agent_review_profile/live-agent-review.md
```

```powershell
# PowerShell
New-Item -ItemType Directory -Force .claude\agents | Out-Null
Invoke-WebRequest -UseBasicParsing -OutFile .claude\agents\live-agent-review.md https://raw.githubusercontent.com/khodossss/live-agent-review-profile/master/src/live_agent_review_profile/live-agent-review.md
```

`uvx live-agent-review@latest reviewers` then names the file. Delete it to go back to the built-in reviewer.

### Several reviewers

A file named `live-agent-review-<name>.md` adds one more reviewer next to the main one, for example `live-agent-review-sql.md` or `live-agent-review-security.md`. Files in the project win over files in `~/.claude/agents/`.

### Schedule: `live-agent-review.toml`

An optional file in the project root says when each reviewer runs:

```toml
[triggers]
test_commands = ["make check"]        # commands that count as a test run for R3

[reviewers.default]                   # the main reviewer: built-in, or your live-agent-review.md
rules = ["R1", "R3"]

[reviewers.live-agent-review-sql]
paths = ["**/*.sql", "migrations/*"]  # only when such a file was touched
min_severity = "warning"              # drop its remarks below this level
enabled = true
```

A review covers the changes since the last one that any reviewer did. If several reviewers have different `rules`, one that runs only at the end of a turn (`R1`) gets what the others have not reviewed yet, not the whole turn. If no reviewer fits a rule or the files, the changes wait for the next review.

Severity levels: `info`, `warning`, `high`, `critical`. A mistake in this file is reported by `live-agent-review reviewers`.

### Environment variables

They are read when the agent starts: set them before, in the shell or for the IDE. In bash `export NAME=value`, in PowerShell `$env:NAME = "value"`.

| Variable | Effect |
|---|---|
| `LIVE_AGENT_REVIEW_MODEL` | Reviewer model, above the agent file |
| `LIVE_AGENT_REVIEW_REVIEWER_HARNESS` | `claude` or `codex`: which one reviews |
| `LIVE_AGENT_REVIEW_CODEX_PROVIDER` | The provider of a Codex reviewer, by its name in `~/.codex/config.toml`, when it should not be the one your Codex uses |
| `LIVE_AGENT_REVIEW_MODE` | `economy`, `balanced` or `thorough`, above `mode` in the file (see [Cost](#5-cost)) |
| `LIVE_AGENT_REVIEW_MAX_REVIEWS` | Cap on reviewer calls per turn, above the mode's own |
| `LIVE_AGENT_REVIEW_NO_DELIVERY` | Record and review, deliver nothing to the agent |
| `LIVE_AGENT_REVIEW_CLAUDE`, `LIVE_AGENT_REVIEW_CODEX` | Path of the reviewer's binary, when it is not on `PATH` |
| `LIVE_AGENT_REVIEW_PYTHON` | Python 3.12 or newer for the hooks of the Claude Code plugin |

## 5. Cost

Every review is a separate model call, so the reviewer adds to what the agent itself spends.

**Measured** on 26 Claude Code sessions of one test project (agent on Haiku or Sonnet, reviewer on Sonnet, default mode), at list prices:

| | Live Agent Review | One review at the end of the task |
|---|---|---|
| Added to the agent's own cost, all sessions | 49% | 22% |
| Next to an agent on Haiku / on Sonnet | 71% / 39% | 34% / 16% |
| Added in a single session, lowest to highest | 28% to 112% | — |
| Per session, median | $0.51 in 10 calls | $0.24 in 1 call |

The review at the end was run afterwards on the recorded result. Its cost does not include the work of fixing what it found, while the agents next to Live Agent Review did that work in the session. So the columns do not say which way is cheaper overall.

### Modes

```toml
# live-agent-review.toml, above any [table]
mode = "economy"
```

| Mode | A review starts after | Tests start a review | Calls per turn, at most | Calls against `balanced` |
|---|---|---|---|---|
| `economy` | 6 files or 12 edits | no | 5 | about 60% fewer |
| `balanced` (default) | 3 files or 6 edits | yes | 20 | — |
| `thorough` | 2 files or 3 edits | yes | 40 | about 30% more |

The end of a turn with a code change and three failed calls in a row start a review in every mode. The last column is an estimate: the same 26 recorded sessions were replayed through the rules of each mode. How many findings a mode gains or loses has not been measured.

`LIVE_AGENT_REVIEW_MODE` sets the mode for one run, above the file. A cheaper reviewer model (`LIVE_AGENT_REVIEW_MODEL=haiku`) works with any mode. `LIVE_AGENT_REVIEW_MAX_REVIEWS` caps the calls per turn; there is no limit in dollars.

### What a session spent

```sh
live-agent-review usage                    # every session and the total
live-agent-review usage --session 1f3a     # one session, by trigger and reviewer, with each review and finding
```

It shows calls, tokens (input, cache write, cache read, output) and dollars at list prices. Codex reports tokens only. Calls whose tokens or price are not known are counted apart. Only the reviewer is counted, not the agent.

## 6. Troubleshooting

`/live-agent-review:status` names most of these by itself.

| What you see | Why, and what to do |
|---|---|
| "Python 3.12 or newer was not found" | Install one, for example `uv python install 3.12`, and start a new session. Until then the hooks do nothing |
| "`claude` is not on PATH" | The reviewer is started from the command line, also when you work in an IDE extension. Install the CLI, or set `LIVE_AGENT_REVIEW_CLAUDE` to the path of the binary |
| "the plugin stands down" | The hooks of `live-agent-review install` do the work in this project. Nothing is wrong. Run `live-agent-review uninstall` to use the plugin instead |
| The Codex plugin records nothing | Turn it on in the project: `uvx live-agent-review@latest enable`; `status` shows whether it is on. Then trust its hooks: `/hooks`, or **Settings > Hooks** in the desktop app |
| "its package could not be started" | `uvx` is not on `PATH`, or the package is not in the cache of `uv` and the package index did not answer. Check `uvx live-agent-review@latest --help`, then start a new session. Your work is not affected |
| "no reviews will run" with the name of a provider | The provider of your Codex could not be carried over to the reviewer: see [Model and provider](#model-and-provider) |
| "this session belongs to the client 'codex_work_desktop'" | The desktop app is in **ChatGPT Work** mode. Choose **Codex** in the mode menu at the top left and start a new chat. See [ChatGPT Work](#chatgpt-work) |
| "the address of the provider ... changed after this session started" | Somebody edited `openai_base_url`, `base_url` or a profile in `config.toml`. Start a new session: see [Model and provider](#model-and-provider) |
| "its hooks need Git Bash" | Install [Git for Windows](https://git-scm.com/downloads/win) and start a new session. Until then the hooks do nothing |
| `status` says `codex plugin: on here`, then `no sessions recorded` | You have not given Codex a task since, or its hooks are not trusted: `/hooks`, or **Settings > Hooks** in the desktop app |
| `live-agent-review` is not found | The plugins do not add it. Use `uvx live-agent-review@latest`. After the command-line install run `uv tool update-shell` and open a new terminal |
| "is not in a git repository" | Run `git init`, or start Claude Code inside the repository |
| No sessions are recorded | Check `claude plugin list`: the plugin must be enabled for the directory you started in. After an install run `/reload-plugins` or start a new session. On Windows the hooks need Git Bash |
| Sessions, but no reviews | A review starts on the rules of section 2, so a turn without code changes has none |
| "the last review failed" | The line names the reason. `status` counts such reviews and names the last one. In `reviews.jsonl`: `no_claude`, `no_codex`: the reviewer's command did not start. `config`: a mistake in the settings, named in `.live-agent-review/review-errors.log`. `no_diff`: none of the changes could be read, the line says why; the next review takes these changes again. `timeout`, `exit_code`: the reviewer ran and gave no answer; such a call counts against the limit of calls per turn |
| Reviews, but no findings | The reviewer found nothing, or its findings were not shown: `status` says why |

## 7. Update

Nothing updates by itself: an installed version stays until you update it.

| Installed as | Update |
|---|---|
| Command line (`install`), with `uvx` or `uv` | `uv tool install live-agent-review@latest` |
| Command line, with `pipx` | `pipx upgrade live-agent-review` |
| Command line, with `pip` | `python -m pip install -U live-agent-review` in the same environment |
| Claude Code plugin | `claude plugin marketplace update live-agent-review`, then `claude plugin update live-agent-review@live-agent-review --scope local` in the project |
| Codex plugin | `codex plugin marketplace upgrade live-agent-review`, then trust the changed hooks in `/hooks`, or **Settings > Hooks** in the desktop app |

`uv tool upgrade live-agent-review` does **not** update a version that `uvx live-agent-review install` put there: it is pinned, and `uv` answers "Nothing to upgrade".

Update the command line once, not in every project: the hooks there run the new version. Then start a new session of your agent. When a release changes the hooks themselves, as 0.2.0 does, install them again too.

### From 0.1.0 to 0.2.0

If you installed with `uvx`, one command in each project updates the package and the hooks: `uvx live-agent-review@latest install`, for Codex with `--harness codex`. `uvx live-agent-review install` without `@latest` keeps 0.1.0 and says nothing about it.

With `pip` or `pipx`, update the package as in the table above, then install the hooks again.

Hooks written by 0.1.0 go on working with the new version, but they do not wait at the end of [one-shot runs](#one-shot-runs) (`claude -p`, `codex exec`), so the findings of the last review can still be lost. In each project:

| Hooks for | Run in the project | Then |
|---|---|---|
| Claude Code | `live-agent-review install` | Nothing |
| Codex | `live-agent-review install --harness codex` | Trust the changed `Stop` hook in `/hooks`: until then Codex does not run it |

This changes only the `Stop` hook: its command gets `--wait 120` and its timeout becomes 140 seconds.

To move a project to a plugin instead, run `uvx live-agent-review@latest uninstall` in it, then install the [plugin](#1-install). Your reviewer files, settings and records stay valid.

### The installed version

`live-agent-review --version` or `uv tool list` for the command line, `claude plugin list` for the Claude Code plugin, `codex plugin list` for the Codex plugin.

## 8. Turn off or remove

The Claude Code plugin:

```sh
claude plugin disable live-agent-review@live-agent-review --scope local     # "enable" turns it on again
claude plugin uninstall live-agent-review@live-agent-review --scope local   # the scope you installed it with
claude plugin marketplace remove live-agent-review
```

The Codex plugin. To pause it in one project, run `uvx live-agent-review@latest disable` there (`enable` turns it on again). To remove it:

```sh
codex plugin remove live-agent-review@live-agent-review
codex plugin marketplace remove live-agent-review
```

The command-line install:

```sh
live-agent-review uninstall           # in each project
uv tool uninstall live-agent-review   # then the command itself
```

`live-agent-review uninstall` takes the hooks out of `.claude/settings.local.json` and `.codex/hooks.json` and leaves everything else in them. Either way the recorded sessions stay in `.live-agent-review/`: delete the directory if you do not need them.

In Codex Desktop: **Plugins > Live Agent Review > More actions (…) > Disconnect**. This keeps the marketplace in the list of sources.

The Codex plugin also leaves its list of enabled projects, `~/.codex/live-agent-review.json`, the fingerprints of provider addresses, `~/.codex/live-agent-review-addresses.json`, and the trust you gave its hooks in `~/.codex/config.toml`. If you install it again, both still apply.

## 9. What has been measured

One project, 13 of its tasks in a row, December 2026, with a version before 0.1.0. **Whether tasks end up better, faster or cheaper with Live Agent Review was not measured.**

**The sessions.** 50 finished runs: 24 with a Codex agent on tasks 1 to 6, 26 with a Claude agent (Haiku or Sonnet) on tasks 7 to 13. So Codex and Claude cannot be compared. 30 more runs did not finish and are left out. The built-in reviewer ran on the same client as the agent. It made 81 findings.

| Question | Result | Codex | Claude |
|---|---|---|---|
| Was the problem still in the code when the finding was ready? | 84% of the 81 findings | 98% | 60% |
| Did the finding reach the agent? | 65% | 80% | 40% |

- **How fast.** The median time from the edit that brought in the problem, as far as the records show it, to the finding was 35.5 seconds. Half of the findings took between 18 and 143 seconds.
- **Why findings did not arrive.** 28 were dropped, most of them because their file had changed. 16 of these were still valid when the review ended. The rule has changed since: only a change at the place of the finding drops it. The new delivery rate has not been measured.
- **Were they correct?** An LLM judge (Codex) called all 81 correct. It could see which kind of review a finding came from. A second model (Opus) checked 20 of them and agreed on 19. No person checked them, and the importance of the findings was not rated.

**Next to one review at the end.** The same reviewer was run once on the recorded result of 49 of the sessions and made 50 findings. **The two sets cannot be compared by number**: the review at the end saw code in which the agent had already fixed what it heard about during the session. The two kinds of review named the same problem 9 times, all in Codex sessions. There the finding during the session came earlier by a median of 189 seconds, which has to be so, because the other review starts after the session.

**What both miss.** In an earlier sample of 10 sessions, a separate check by another agent found 35 problems. 28 of them were named by neither kind of review.

The costs are in [section 5](#5-cost).
