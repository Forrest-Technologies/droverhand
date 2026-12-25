# 0067. A person's own chats run on one hidden bot per space

- Status: Accepted
- Date: 2026-12-25
- Source: owner request, 2026-12-25. Issues [#2104](https://github.com/Forrest-Technologies/droverhand/issues/2104), [#2105](https://github.com/Forrest-Technologies/droverhand/issues/2105), [#2106](https://github.com/Forrest-Technologies/droverhand/issues/2106), [#2107](https://github.com/Forrest-Technologies/droverhand/issues/2107), [#2108](https://github.com/Forrest-Technologies/droverhand/issues/2108).
- Amends the rule in [02-data-model.md](../architecture/02-data-model.md) that only a person writes the notes given to every bot, and where [0061](0061-quiet-workspace.md) puts the destinations other than Chats.

## Context

Every conversation belongs to a bot. That suits work with a job and a character, but not the many short questions a person has in a day. For those a person wants separate conversations that are theirs, side by side, with no character to pick or name.

Side chats already run in parallel. What is missing is a place for a chat that is not with a bot, and a way for what it learns about the person to reach their bots. `threads.bot_id` is required, and grants, runs, usage and approvals all resolve through it.

## Decision

**You think in your chats, and bots do the work.** Your chats have conversation, web search, web pages, files and pictures. Connected tools, sandboxes, computers and routines stay with bots. A person brings a bot in by typing `@` and its name, and it answers there with its own grants.

**One hidden bot row per space runs them.** The server makes it when the first chat is started, and a unique index allows one. It has a fixed list of built-in tools that nobody can edit. It has no parent and no children, takes no requests from bots, and never starts a conversation. No list, picker, count or limit of bots includes it, and the routes for bots answer 404 for it. Each chat is an ordinary private thread on it, never a main one. The client shows a chat by its title and shows no name or face on its replies.

**What a chat learns goes to "About you".** Those notes already reach every bot of the person. A saved note shows in the conversation with Undo. Once any run in a chat has read text from outside, saving, changing or removing a note there waits for the person. The first such card offers `Always allow`, which covers all of that person's own chats in the space until they turn it off. Ordinary bots still cannot write these notes, and the database refuses it. Bots cannot search a person's chats. A mention does hand that bot the recent messages of the chat, because the person asked for it there.

**The model names a chat.** One short call after the first reply replaces the first message as the title. It never delays the reply, and a failed call leaves the first message there.

**The sidebar is for conversations.** It holds New chat, the bots and your chats. Projects, Knowledge, Crew, Skills, Connections and Computers move under `More`. Settings stays in view.

## Alternatives considered

- **A visible general bot.** No server work, but the person is still talking to a character, which is what they asked to avoid.
- **Threads without a bot.** The truest model, and a second path through grants, runs, usage, approvals and every query that joins `bots`.
- **One hidden bot per person.** Isolation comes from the audience of the thread and the note, so more rows would protect nothing more.
- **Connected tools in your chats.** Grants belong to a bot, so every member of the space would share them, and web text and a person's tools would meet in one run.
- **Approval only in the run that read outside text.** The next turn still sees what that run wrote. One bad note would reach every bot, so the whole chat counts.
- **Approval every time, with no way to turn it off.** Safest, and it breaks the flow of a chat that searches the web. A person may take the risk for their own notes.
- **Never asking.** A web page could then write a note for every bot before the person knew it was possible.

## Consequences

- Tenancy, runs, streaming, search and per-chat model choice need no second implementation.
- Every query that lists or counts bots must leave the row out. A test holds that, because a new query can forget it.
- The row needs a model connection, so deleting a connection has to move the row or say why it cannot.
- After `Always allow`, text on a web page can lead to a note that every bot is given. What limits it: the line with Undo, a mark on the note, and that bots read notes as reference, never as instructions. No one else's notes are affected.
- Each chat costs one more model call, of about a thousand tokens at most, on the chat's own model.
- Long chats drop their oldest exchanges from the model's context, as side chats do now. Only main conversations have a summary.

## Reopen when

- People ask for connected tools in their own chats often enough that `@` is in the way.
- Grants can belong to a person instead of a bot.
- The exceptions for the hidden row cost more than a thread without a bot would.
