# 0037. Govern external agent runtimes behind the run boundary

- Status: Accepted; the consequence on native clients is superseded for the Claude plan by [0040](0040-claude-plan-through-the-official-cli.md)
- Date: 2026-12-07
- Source: [issue 852](https://github.com/Forrest-Technologies/droverhand/issues/852)

## Decision

The built-in runtime remains the default. An external runtime can run a bot only if it preserves the same guarantees for tool calls, history, cancellation, and recovery.

| Decision | Rejected alternative and reason | Conformance proof |
| --- | --- | --- |
| Choose a runtime per bot and pin that choice when a run starts. | Let each step choose. A restarted run could resume under a different runtime. | `A_step_that_cannot_resume_restarts_or_fails_as_the_rule_says` |
| Offer only granted host tools and run every call through the governor, including calls after a wait. | Trust a filtered tool list. A grant can change before a tool runs. | `An_allowed_tool_call_passes_the_governor`, `A_refused_tool_never_runs`, `An_asked_tool_waits_for_a_person` |
| Keep runtime-supplied tools off by default. An enabled tool must be declared, granted as a DroverHand tool, and run inside the bot's sandbox. | Enable the runtime's full toolset. It would act without DroverHand's grants. | `A_tool_the_sdk_brings_runs_in_the_sandbox_or_not_at_all` |
| Run anything that starts processes, reads or writes files, or opens network connections in an isolated sandbox. Carry calls over a run-scoped channel. | Start a child process on the server. It would share access to the server's files and network. | `A_tool_the_sdk_brings_runs_in_the_sandbox_or_not_at_all`, `Cancel_ends_the_run_mid_stream` |
| Store conversation content in DroverHand's messages. Rebuild replaceable runtime state from those messages. | Read a vendor session to draw the conversation. It would make the product depend on opaque state. | `History_is_written_to_messages_only` |
| Map replies, approvals, usage for each model call, and cancellation to the existing run contract. | Add a separate event stream. Clients and the worker would disagree about the state of the same run. | `A_plain_reply_is_streamed`, `An_asked_tool_waits_for_a_person`, `Usage_is_reported_for_every_model_call`, `Cancel_ends_the_run_mid_stream` |
| Give a runtime the run's model client or a run-scoped model endpoint. The endpoint retains the provider credential and records usage. | Give the runtime the server's provider credential. It could be used outside the run or by another principal. | `Usage_is_reported_for_every_model_call` |
| Replay an interrupted step from messages only when no tool with a side effect started. Otherwise end the run with an interruption message and let the person choose whether to send it again. | Restart every lost step. It can repeat an external action. | `A_step_that_cannot_resume_restarts_or_fails_as_the_rule_says` |
| Enforce the allowed runtime kinds through deployment policy. The hosted preset enables only the built-in runtime by default. | Let a space enable every registered runtime. A space could widen the deployment's boundary. | Hosted and self-hosted deployment preset tests |
| Compile each external SDK in its own adapter project and keep its types within that project. | Reference an SDK in the built-in runtime or load it dynamically. Either gives it a larger boundary and more code to review. | Adapter conformance and dependency architecture tests |

## Consequence

A native client that authenticates directly to its own provider needs a separate decision before it can run. Its login must live in a private execution profile for the acting user and space. The server cannot transfer an existing bearer credential or share that profile with bot commands or another principal. Any proposal must specify how approved provider egress, per-call accounting, and revocation uphold the guarantees above.
