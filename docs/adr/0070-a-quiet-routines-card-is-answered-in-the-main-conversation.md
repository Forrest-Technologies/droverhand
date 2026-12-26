# 0070. A quiet routine's card is answered in the main conversation

- Status: Proposed
- Date: 2026-12-26
- Source: owner request, 2026-12-26. Issue [#2151](https://github.com/Forrest-Technologies/droverhand/issues/2151).
- Amends [0069](0069-a-quiet-routine-reports-in-the-main-conversation.md), which left a check that showed a card in a conversation of its own.

## Context

A card is answered through the run and conversation that showed it, so 0069 kept a check with a card in its own conversation. A daily routine that asks a question shows a card every time. Its person still got a new side chat every day.

## Decision

**The card goes with the report.** The words and the cards are one message in the main conversation, followed by the tool message with the cards' results. Both name the check's run, and the rows of those calls move to the main conversation. Installed clients can then answer the card without a change, and the answer starts an ordinary run in the main conversation.

**A report is not regenerated.** It names a run, so a client would offer to answer again. The server refuses, and the client no longer offers it.

**What is posted during a run is read after its tool results.** A provider refuses a call that stands between another call and its result, so the history orders them before the model sees it.

A failure, a wait for a person, and a check that made a file or a page still show the check's own conversation.

## Alternatives

- **Move the whole check to the main conversation.** Its prompt would close a card the person has not answered yet, and its other tool results would fill the context.
- **Post the card without a run.** Installed clients show such a card as read only.

## Consequences

- The bot that reads the answer has the card and the report, not the check's other tool results. It may have to look them up again.
- Deleting the check's own conversation leaves the report in the main conversation. Its card can no longer be answered.
- Conversations that earlier checks opened stay where they are.
