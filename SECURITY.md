# Security

## Report a vulnerability

Please report it in private, not in a public issue:

1. Open the [Security tab](https://github.com/khodossss/live-agent-review/security) of this repository.
2. Choose **Report a vulnerability** and describe what happens, the version (`live-agent-review --version`), your client (Claude Code or Codex) and your system.

Only the maintainer sees the report. **Leave out real keys, tokens and private code**: a made-up example is enough. If the button is missing, open an issue that only asks for a private contact, without details.

This is a small project without a guaranteed response time or a bounty. A fix comes out as a new version with a note in the [changelog](CHANGELOG.md).

## Supported versions

Fixes go into the newest version only.

## What counts as a vulnerability

- A review request goes to another provider or address than this documentation says.
- A review runs in a project where you did not turn it on.
- A repository you open makes the relay run a command, or sends its data somewhere, without your consent.
- A Codex reviewer changes files or runs commands, or a Claude Code reviewer does so with the tools the relay gives it.
- Text that the [guide](docs/guide.md#secrets) says is masked is sent or stored in the clear.

A secret of a form that the guide does not list is a known limit. A new pattern is welcome as an ordinary issue, with a made-up value.

## What the tool does

- **It sends code to a model provider.** Your prompts, recent activity and the diff go to the provider of the reviewer. There is no server of this project and no telemetry.
- **It keeps to one provider.** A Codex reviewer uses the provider and address your session started with. When they are not certain, no review runs.
- **It masks common forms of secrets** in the request and in its records, before they are sent or written.
- **It leaves out** files that Git ignores and files with names such as `.env` or `*.pem`.
- **The reviewer only reads.** A Claude Code reviewer has the tools Read, Grep and Glob. A Codex reviewer runs without a shell, without your hooks, apps and MCP servers, and in a read-only sandbox. It is not without tools: Codex itself leaves it a few, such as opening an image file or starting a sub-agent. The [guide](docs/guide.md#what-a-reviewer-can-open) names them.

## What it does not do

- **It does not find every secret.** Masking works by pattern. In code, for example, a password of digits only, with spaces, or inside a connection string is sent as it is. The guide has [the list](docs/guide.md#secrets). Do not rely on masking to make a repository with secrets safe to send.
- **It does not check what a reviewer opens by itself.** A Claude Code reviewer can read other files, and their content goes to Claude unmasked. Only files with certain names are refused to it. An image that a Codex reviewer opens goes to its provider unchecked as well.
- **It does not limit your coding agent**, which sends code to its own provider as before.
- **It does not judge the provider.** How your data is kept there is between you and them.
- **It does not guard its records from other programs of your user.** `.live-agent-review/` holds prompts, commands and findings as ordinary files.
- **It does not vouch for the findings.** They come from a model, and text in the reviewed code can influence it. Your agent decides what to do with them.
