# 0069. A quiet routine reports in the main conversation

- Status: Proposed
- Date: 2026-12-25
- Source: owner request, 2026-12-25. Issue [#2140](https://github.com/Forrest-Technologies/droverhand/issues/2140).
- Amends [0035](0035-chat-interruptions-and-routine-destinations.md), which kept quiet checks and daily reviews in conversations of their own.

## Context

A quiet routine runs in a hidden conversation, so a check with nothing to say leaves no trace. Until now that conversation was shown whenever there was a report. A daily check that often reports left a list of side chats under the bot, each titled with the start of its prompt, while an ordinary routine posted in the main conversation.

## Decision

**The check stays hidden and the report is a message.** When a quiet routine or daily review completes with something to say, the words and sources of its final reply are posted as the bot's message in the main conversation of the person it ran for.

**What belongs to the check stays with it.** A failure, a wait for a person, and a check that made a file, a card or a page show the check's own conversation, as before.

**The report keeps its taint.** It has no run in the main conversation, so the message itself carries the mark, and a run that reads it is tainted.

## Alternatives

- **Run the check in the main conversation.** It would hold up a person's own messages while it ran, and its prompt and tool results would fill the context even when it had nothing to say.
- **Link the message to the check's run.** The client would offer to regenerate it, which answers the person's previous message again.

## Consequences

- The bot reads its report in the main conversation, not the steps behind it. Asked for more, it may have to check again. The routine's instructions say that the reply must make sense alone.
- Conversations that earlier checks opened stay where they are.
