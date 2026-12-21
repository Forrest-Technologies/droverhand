# 0059. Every live model hands its work to a run

- Status: Accepted
- Date: 2026-12-20
- Source: this pull request

## Context

[ADR 0025](0025-a-call-hands-its-work-to-a-run.md) said a call through a model that hands its work over could run the bot's tools and approvals, and left a model that answers by itself unchanged. That left Gemini Live, OpenAI realtime and other live models answering alone, with no tools, rules, memory or approvals. A live call should let any live model talk with the person and hand substantive work to the bot's ordinary run at the same time.

## Decision

- **Every live call hands work over.** A normal live call gives the thread's bot the request as an ordinary message and watches its run, whatever live model holds the call. `gpt-live` models keep the live protocol's native client delegation. Every other live model is offered the server tool `hand_work_over`, which takes the person's request as text; the server uses the input transcript when it has one and the request argument otherwise.
- **The voice has only that handover.** A realtime live model is not given the bot's instructions, tools or grants. Its `hand_work_over` call is answered at once with a short started acknowledgement so the conversation is not blocked. When the run waits for a person or ends, the server tells the model as labeled untrusted text and asks it to speak the update in its own first-person voice.
- **The run is still ordinary.** It has the bot's model, instructions, rules, grants, gate, approvals, limits and usage. Inline cards are shown by the run through `conversation.show`. The thread holds the request and the run's reply as its messages.

## Alternatives considered

- **Keep direct realtime calls answering alone.** Rejected: they cannot run tools or follow the bot's rules, memory or approvals, so the same bot behaves differently depending on the live model selected.
- **Give the voice model the bot's tools directly.** Rejected: every tool would bypass the run, its grant gate, rules, budgets, taint tracking and durable record.

## Consequences

- Every live model can answer small talk itself and hand substantive questions, commands and checks to the bot asynchronously while the call goes on.
- The realtime protocols receive waiting and final updates but not the live protocol's periodic progress notes.
- The existing direct inline-card tool is removed; cards come from the run, so the bot's card grant is checked where every other tool is.
- Two models are paid for on a call: the live voice by its time, and the bot by its tokens on the run.
- A realtime model that ignores its tool or lacks function calling falls back to answering alone; the tool and instructions are the generic contract.

## Reopen when

A live provider offers a native handover without function calling that is materially safer or faster than the handover tool.
