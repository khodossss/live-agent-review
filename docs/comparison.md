# Live Agent Review and other tools

Checked on December 30, 2026 against Live Agent Review 0.2.1, from docs and code. We did not run the other tools, and we make Live Agent Review.

✓ yes · — no · **Opt-in:** off until you turn it on · **Partly:** with limits · **Not found:** we looked and found nothing

**What sets Live Agent Review apart:** it reviews while the agent keeps working, knows your request, and drops findings about code that has already changed. Among the eight tools we examined, we found no other tool that combines all three capabilities by default.

## When it checks

|  | Review trigger | Agent keeps working |
|---|---|---|
| **Live Agent Review** | **A few edits, tests, repeated failures, turn end** | **✓** |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | [Each edited file, after 15 s](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/apps/docs/advanced/codex-pair.md#L119) | [✓](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/apps/docs/advanced/codex-pair.md#L160) |
| [jev-lint](https://github.com/ckorhonen/jev-lint) | [Each edit](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/README.md#L455) | [Waits about 0.3 s](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/README.md#L351) |
| [Gadfly](https://github.com/Touchpoint-Labs/Gadfly) | [Before each edit](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/gadfly/adapters/claudecode/install.py#L44) | [—](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/gadfly/config.py#L59) |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | [Steps of a turn, turn end](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/docs/adr/0006-advisor.md#L21) | [✓](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/harness/hooks/advisor.py#L9) |
| [roborev](https://github.com/kenn-io/roborev) | [Each commit](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/README.md#L71) | [✓](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/docs/automation/post-commit-reviews.md#L10) |
| [codex-plugin-cc](https://github.com/openai/codex-plugin-cc) | [Your command](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/README.md#L12) | [In the background](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/plugins/codex/scripts/stop-review-gate-hook.mjs#L105) |
| [agent-review-bridge](https://github.com/tolgaertunc/agent-review-bridge) | [Key moments](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/docs/configuration.md#L33) | [—](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/README.md#L241) |
| [claude-review-loop](https://github.com/hamelsmu/claude-review-loop) | [End of a task you started with a command](https://github.com/hamelsmu/claude-review-loop/blob/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12/README.md#L7) | [—](https://github.com/hamelsmu/claude-review-loop/blob/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12/plugins/review-loop/hooks/stop-hook.sh#L373) |

## What the reviewer knows

|  | Reads | Uses your original prompt |
|---|---|---|
| **Live Agent Review** | **Diff; Claude can open more** | **✓** |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | [One file](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/apps/docs/advanced/codex-pair.md#L187) | [—](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/packages/llm-mcp/scripts/lib/prompt.mts#L40) |
| [jev-lint](https://github.com/ckorhonen/jev-lint) | [Added code](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/src/lint.ts#L219) | [—](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/src/lint.ts#L219) |
| [Gadfly](https://github.com/Touchpoint-Labs/Gadfly) | [One change](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/gadfly/context.py#L8) | [✓](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/gadfly/context.py#L81) |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | [The agent's work](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/harness/hooks/advisor.py#L48) | [✓](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/harness/hooks/advisor.py#L215) |
| [roborev](https://github.com/kenn-io/roborev) | [Commit or branch](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/docs/configuration.md#L594) | [Opt-in](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/docs/configuration.md#L595) |
| [codex-plugin-cc](https://github.com/openai/codex-plugin-cc) | [Changes or branch](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/README.md#L86) | [—](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/plugins/codex/scripts/stop-review-gate-hook.mjs#L55) |
| [agent-review-bridge](https://github.com/tolgaertunc/agent-review-bridge) | [Chosen files or the turn](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/README.md#L115) | [✓](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/README.md#L247) |
| [claude-review-loop](https://github.com/hamelsmu/claude-review-loop) | [Changes and 5 commits](https://github.com/hamelsmu/claude-review-loop/blob/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12/plugins/review-loop/hooks/stop-hook.sh#L95) | [—](https://github.com/hamelsmu/claude-review-loop/blob/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12/plugins/review-loop/hooks/stop-hook.sh#L292) |

## What happens to findings

|  | In-session feed&shy;back | Filters stale findings |
|---|---|---|
| **Live Agent Review** | **✓** | **✓ if that code changed** |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | [✓](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/apps/docs/advanced/codex-pair.md#L11) | [✓](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/packages/llm-mcp/scripts/lib/debounce-state.mts#L184) |
| [jev-lint](https://github.com/ckorhonen/jev-lint) | [✓](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/src/hook.ts#L141) | [At turn end](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/README.md#L414) |
| [Gadfly](https://github.com/Touchpoint-Labs/Gadfly) | [✓](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/README.md#L63) | [Not needed](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/README.md#L58) |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | [✓](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/docs/adr/0006-advisor.md#L41) | [—](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/harness/hooks/deliver.py#L42) |
| [roborev](https://github.com/kenn-io/roborev) | [Opt-in](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/docs/agent-hook.md#L8) | [Partly](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/docs/agent-hook.md#L141) |
| [codex-plugin-cc](https://github.com/openai/codex-plugin-cc) | [Partly](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/plugins/codex/scripts/stop-review-gate-hook.mjs#L87) | Not found |
| [agent-review-bridge](https://github.com/tolgaertunc/agent-review-bridge) | [✓](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/README.md#L39) | [Labelled as late](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/docs/reference.md#L109) |
| [claude-review-loop](https://github.com/hamelsmu/claude-review-loop) | [✓](https://github.com/hamelsmu/claude-review-loop/blob/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12/plugins/review-loop/hooks/stop-hook.sh#L376) | Not found |

## Model and control

|  | Other vendor | Can stop the agent |
|---|---|---|
| **Live Agent Review** | **Opt-in** | **Can extend a turn** |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | [✓](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/apps/docs/advanced/codex-pair.md#L35) | [Opt-in](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/apps/docs/advanced/codex-pair.md#L246) |
| [jev-lint](https://github.com/ckorhonen/jev-lint) | [✓](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/README.md#L84) | [Opt-in](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/src/hook.ts#L29) |
| [Gadfly](https://github.com/Touchpoint-Labs/Gadfly) | [—](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/README.md#L236) | [✓](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/gadfly/adapters/claudecode/verdict.py#L61) |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | [—](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/harness/hooks/advisor.py#L44) | [Once, at the end](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/harness/hooks/deliver.py#L54) |
| [roborev](https://github.com/kenn-io/roborev) | [You choose](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/docs/agents/index.md#L50) | [Opt-in](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/docs/agent-hook.md#L209) |
| [codex-plugin-cc](https://github.com/openai/codex-plugin-cc) | [✓](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/README.md#L3) | [Opt-in](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/README.md#L234) |
| [agent-review-bridge](https://github.com/tolgaertunc/agent-review-bridge) | [✓](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/README.md#L3) | [Once, at the end](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/README.md#L135) |
| [claude-review-loop](https://github.com/hamelsmu/claude-review-loop) | [✓](https://github.com/hamelsmu/claude-review-loop/blob/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12/README.md#L19) | [Until the review is ready](https://github.com/hamelsmu/claude-review-loop/blob/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12/plugins/review-loop/hooks/stop-hook.sh#L410) |

## Where it runs

|  | Claude Code | Codex |
|---|---|---|
| **Live Agent Review** | **✓** | **✓ after you turn it on** |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | [✓ after you turn it on](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/apps/docs/compatibility/hosts.md#L16) | [On demand only](https://github.com/Lykhoyda/ask-llm/blob/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3/apps/docs/compatibility/hosts.md#L16) |
| [jev-lint](https://github.com/ckorhonen/jev-lint) | [✓](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/README.md#L135) | [✓](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/README.md#L345) |
| [Gadfly](https://github.com/Touchpoint-Labs/Gadfly) | [✓](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/README.md#L157) | [—](https://github.com/Touchpoint-Labs/Gadfly/blob/2798406b5d27a87de29ca8e6d1b86cc7f25d6408/README.md#L157) |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | [✓](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/docs/adr/0007-hooks-on-more-than-one-host.md#L6) | [✓](https://github.com/AndrewNgo-ini/memoose/blob/cef964f83b7e683e6a9646f32cba0b96fc9d45c7/docs/adr/0007-hooks-on-more-than-one-host.md#L6) |
| [roborev](https://github.com/kenn-io/roborev) | [✓](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/README.md#L87) | [✓](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/README.md#L87) |
| [codex-plugin-cc](https://github.com/openai/codex-plugin-cc) | [On command](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/README.md#L234) | [—](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/README.md#L5) |
| [agent-review-bridge](https://github.com/tolgaertunc/agent-review-bridge) | [✓](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/README.md#L256) | [✓](https://github.com/tolgaertunc/agent-review-bridge/blob/02248b236b85659cd421c2d2b6124f351fdff49c/README.md#L256) |
| [claude-review-loop](https://github.com/hamelsmu/claude-review-loop) | [✓](https://github.com/hamelsmu/claude-review-loop/blob/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12/README.md#L3) | [—](https://github.com/hamelsmu/claude-review-loop/blob/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12/README.md#L3) |

|  | PRs |
|---|---|
| **Live Agent Review** | **—** |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | Not found |
| [jev-lint](https://github.com/ckorhonen/jev-lint) | [—](https://github.com/ckorhonen/jev-lint/blob/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9/README.md#L349) |
| [Gadfly](https://github.com/Touchpoint-Labs/Gadfly) | Not found |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | Not found |
| [roborev](https://github.com/kenn-io/roborev) | [✓](https://github.com/kenn-io/roborev/blob/1d4074b223bdf77bd784522c18a4a9426c4b0a6e/docs/integrations/github.md#L6) |
| [codex-plugin-cc](https://github.com/openai/codex-plugin-cc) | [Local branch only](https://github.com/openai/codex-plugin-cc/blob/db52e28f4d9ded852ab3942cea316258ae4ef346/README.md#L87) |
| [agent-review-bridge](https://github.com/tolgaertunc/agent-review-bridge) | Not found |
| [claude-review-loop](https://github.com/hamelsmu/claude-review-loop) | Not found |

## Which tool to choose

| Choose | When |
|---|---|
| **Live Agent Review** | You want findings while Claude Code or Codex is still working, from a reviewer that knows your request |
| [roborev](https://github.com/kenn-io/roborev) | You review commits and pull requests, or use many different agents |
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | Another vendor's model should see every file Claude Code edits |
| [Gadfly](https://github.com/Touchpoint-Labs/Gadfly) | A change must be checked before it is written |
| [jev-lint](https://github.com/ckorhonen/jev-lint) | You have exact rules to check on every edit |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | You want advice based on the project's memory |
| [codex-plugin-cc](https://github.com/openai/codex-plugin-cc) | You want Codex to review Claude's work when you ask |
| [agent-review-bridge](https://github.com/tolgaertunc/agent-review-bridge) | You want to see the reviewer as a chat and steer it |
| [claude-review-loop](https://github.com/hamelsmu/claude-review-loop) | You want several Codex reviewers at the end of a big task |
| `/code-review` in Claude Code, `/review` in Codex | One review at the end is enough, or you want fewer model calls |
| [Code Review](https://code.claude.com/docs/en/code-review) | Your team wants reviews on GitHub pull requests from Anthropic |

## Cost and limitations

- **Cost:** reviews are extra model calls on your account. In 26 recorded sessions of one test project they added 49% to the agent's cost, from 28% to 112% in a single session, measured before version 0.1.0. The number of reviews per turn is capped, dollars are not. [How to spend less](https://github.com/khodossss/live-agent-review#cost)
- **Results:** we have not measured whether tasks end up better, faster or cheaper.
- **Systems:** real sessions ran on Windows; automated tests also pass on Linux. macOS is not tested.

## Versions

|  | Code we read | License |
|---|---|---|
| [codex-pair](https://github.com/Lykhoyda/ask-llm) | [d0ff9af](https://github.com/Lykhoyda/ask-llm/tree/d0ff9afddd992524df2e8560ec6cbc51f6e5a8c3), states 1.13.0 | MIT |
| [roborev](https://github.com/kenn-io/roborev) | [1d4074b](https://github.com/kenn-io/roborev/tree/1d4074b223bdf77bd784522c18a4a9426c4b0a6e), states 0.80.0 | MIT |
| [jev-lint](https://github.com/ckorhonen/jev-lint) | [6de2b0f](https://github.com/ckorhonen/jev-lint/tree/6de2b0f7e9b009c2d7b01d4d7495d6f2e50e35c9), states 0.1.0 | MIT |
| [Gadfly](https://github.com/Touchpoint-Labs/Gadfly) | [2798406](https://github.com/Touchpoint-Labs/Gadfly/tree/2798406b5d27a87de29ca8e6d1b86cc7f25d6408), states 0.1.0 | MIT |
| [memoose](https://github.com/AndrewNgo-ini/memoose) | [cef964f](https://github.com/AndrewNgo-ini/memoose/tree/cef964f83b7e683e6a9646f32cba0b96fc9d45c7), states 0.6.0 | Apache-2.0 |
| [codex-plugin-cc](https://github.com/openai/codex-plugin-cc) | [db52e28](https://github.com/openai/codex-plugin-cc/tree/db52e28f4d9ded852ab3942cea316258ae4ef346), states 1.0.6 | Apache-2.0 |
| [agent-review-bridge](https://github.com/tolgaertunc/agent-review-bridge) | [02248b2](https://github.com/tolgaertunc/agent-review-bridge/tree/02248b236b85659cd421c2d2b6124f351fdff49c), states 0.1.0 | MIT |
| [claude-review-loop](https://github.com/hamelsmu/claude-review-loop) | [244f4c7](https://github.com/hamelsmu/claude-review-loop/tree/244f4c7bc15e98552af7cc5a67e70dfcdea9ab12), states 1.8.0 | MIT |
