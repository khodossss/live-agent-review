# Live Agent Review for Codex

A Codex plugin with the hooks of [Live Agent Review](https://github.com/khodossss/live-agent-review): a separate read-only Codex run reviews the changes while your agent is still working, and the findings reach it in the same session.

You need [uv](https://docs.astral.sh/uv/) on `PATH` and a Git project.

## Install

In Codex CLI:

```sh
codex plugin marketplace add khodossss/live-agent-review
codex plugin add live-agent-review@live-agent-review
```

In Codex Desktop: **Plugins > Add > Add a marketplace**, source `khodossss/live-agent-review`, then **Connect** on its card. Choose **Codex** in the mode menu at the top left. **ChatGPT Work** mode is not supported: no reviews run there.

Two steps are left:

1. **Trust the four hooks.** The CLI asks at its next start: look at them and choose **Trust all and continue**, or use `/hooks` later. In the desktop app: **Settings > Hooks > Live Agent Review > Trust all**. Until you trust them Codex skips them, and nothing is reviewed. When an update changes the hooks, Codex asks again.
2. **Enable each project you want reviewed**, from its directory:

   ```sh
   uvx live-agent-review@latest enable
   ```

   In an open CLI session put a `!` before it. In the desktop app use **Show tabs > Terminal**, then start a new chat.

To check, run `uvx live-agent-review@latest status` in the project after Codex has made a few edits: it should say `codex plugin: on here` and list the session with `reviews finished 1` or more.

The IDE extension does not support plugins. Use `uvx live-agent-review@latest install --harness codex` in the project there.

## Where it works

Only in the Git projects you turned on. In any other it does nothing.

| You want reviews | Run |
|---|---|
| In this project | `uvx live-agent-review@latest enable` |
| No longer in this project | `uvx live-agent-review@latest disable` |
| In every Git project | `uvx live-agent-review@latest enable --all-projects` |
| Nowhere | `uvx live-agent-review@latest disable --all-projects` |

The choice is kept in `~/.codex/live-agent-review.json`. Updating the plugin (`codex plugin marketplace upgrade live-agent-review`) or installing it again does not change it.

Sessions are recorded into `.live-agent-review/` of the project, a directory that keeps itself out of Git.

If the plugin cannot start, for example without `uv` or without a network on the first start, it says so and your session goes on without reviews.

## What it uses

- **Provider**: the one your Codex uses, also a custom one from `config.toml`. It keeps the address it had when the session started. If the provider cannot be carried over to the reviewer for certain, or its address changes during the session, no review runs and the session says why. There is no fallback to another provider. To choose another, set `LIVE_AGENT_REVIEW_CODEX_PROVIDER`.
- **Model**: with OpenAI the default model of Codex, with another provider the model of your session. `LIVE_AGENT_REVIEW_MODEL` chooses another.
- **Data**: a review request holds your prompts, recent activity and the diff. Common forms of secrets are masked in all of them; others are sent, see the [guide](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md#secrets). Files that Git ignores and files such as `.env` are left out. There is no server of ours and no telemetry.
- **Tokens**: each review is an extra model call. One starts after 3 changed files or 6 edits, after a test run, and at the end of a turn that changed code. `codex exec` waits for the last review, up to 120 seconds per turn. Recording calls no model.

A project that already has the hooks of `live-agent-review install --harness codex` keeps using those: the plugin stands down and says so when a session starts. To switch, run `uvx live-agent-review@latest uninstall` in that project.

## Settings

The variables and reviewer files of the [guide](https://github.com/khodossss/live-agent-review/blob/master/docs/guide.md) apply. The plugin only changes one default: the reviewer is Codex. Set `LIVE_AGENT_REVIEW_REVIEWER_HARNESS=claude` to use Claude Code.

`uvx live-agent-review@latest status` and `uvx live-agent-review@latest usage`, run in the project, show what was recorded and spent.

## Remove

```sh
codex plugin remove live-agent-review@live-agent-review
codex plugin marketplace remove live-agent-review
```

In Codex Desktop: **Plugins > Live Agent Review > More actions (…) > Disconnect**.

Recorded sessions stay in `.live-agent-review/` of each project, the list of enabled projects in `~/.codex/live-agent-review.json`, and fingerprints of provider addresses in `~/.codex/live-agent-review-addresses.json`. Delete them if you do not need them.
