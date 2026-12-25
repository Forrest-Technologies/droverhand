# What a person's bots remember

Issues: #498, #602, #1054, #1258, #1312, and what #453 shows. The rows and rules behind these screens are in [02-data-model.md](../architecture/02-data-model.md).

Wording follows the [copy guide](copy-guide.md).

**The job of every screen here:** say what a bot is given about the person, and let the person change it.

## The Memory list of a bot

Opened from the bot's records, at `/talk/{bot}/memory`. Two groups, one above the other.

### About you

`You and your chats save these notes for every bot of yours in this space.` The plus is `Add a note about you`. Each note has a pencil and a bin.

| State | Shows |
| --- | --- |
| Loading | `Loading your notes.` |
| Not read | The server's sentence with `Try again` |
| None | `No notes about you yet` with `Add a note` |
| Changed since it was opened | The server's sentence, `The note now says` with its text, and the words the person typed still in the field |
| Memory off for this bot | `Memory is off for {bot}, so it is not given these.` |
| Every memory tool off for this bot | `Every memory tool is off for {bot}, so it is given no notes.` |

`About you` in Settings opens the same notes without a bot. A chat's note says where it came from, offers `Show in chat` while the source exists and says when the chat read outside text. The switch `Save notes from my chats without asking` changes this person's choice for this space.

A personal chat shows what it saved, changed or removed and offers `Undo`. The server keeps the previous note and the expected revision with the tool call. A later edit wins. After a chat reads outside text, the person sees the proposed note and any text it replaces. They can save or decline once, or choose `Always allow`. Removing a note offers `Remove` and `Keep it` instead.

### Your notes with {bot}

What this bot keeps about the person, newest change first.

- **What fits.** Nothing is said while everything fits. When it does not: `{bot} is given 14 of 19 notes on each run. The 5 oldest do not fit.` Each note left out has the badge `Not given`. The server works out which ones, by the rule a run uses. A person who cannot read the bot's tools gets a sentence about size only, `14 of 19 notes fit in what {bot} can be given on a run.`, because the screen cannot know whether a memory tool is on.
- **Search.** The field `Search these notes` shows when there are more than 12. Every word must appear, in any order. One line says how many are left, `4 of 19 notes`. Escape clears it. With no match: `No note says “{words}”.` and `Show all notes`. A note added or changed meanwhile stays in view. The words stay on the device and go in no request, address or log.
- **Save.** `Save {bot}’s notes` writes every note to a Markdown file, whatever the search shows. The name is `{handle}-memory-{date}.md`.
- **Removing** happens at once, with `Undo removal` in the place of the note. For a bot's note the undo ends with the server's receipt. A removed note about you is written again, so it comes back as the newest.

One note is edited at a time.

## Bring notes in

`Bring notes in` is behind `More` beside the bot's heading, and below the notes in Settings.

1. **The text.** Paste it, or `Choose a file` with text or Markdown. `Keep them` says whose notes they become: the bot this was opened from, `For every bot`, or another bot.
2. **The review.** One line for each fact the server found, none ticked. `Select all` and `Clear`. A press on a line changes it in place. A line that is too long says `Too long by 6 characters.` and can be ticked once it is shorter.

`{n} chosen, {m} of {l} characters` and `Save notes` stay at the bottom, on a phone too. What the server refuses stays in the list with its reason, under `5 saved. 1 did not fit.` A text with nothing in it says `Nothing in this text can be kept as a note.` The text and the ticks are kept nowhere. Leaving with either asks first.

## What a bot tidied overnight (#1258)

At night a bot may merge, reword or retire notes and plan entries, and add an open loop or an upcoming entry. What it proposes is one quiet line in the person's main conversation with it: `{bot} tidied its notes overnight: 2 merged, 1 retired.` It sends no message and no notice.

`Review` opens the card in place. It groups the changes under `Retired`, `Merged`, `Reworded` and `New`, each with where the entry is kept and its text before and after. A new entry has `Go to message`. The card says how many entries stay as they are. `Apply` is the one primary button, beside `Discard`.

| State | Shows |
| --- | --- |
| Waiting | `Review` |
| The bot read text from outside | `Some of what {bot} read came from outside, so check these changes closely.` |
| An entry was edited since | `1 change left out, because the entry was edited since.` The rest can be applied |
| Applied, by the person or automatically | `Applied`, `Show changes`, and `Undo` for 7 days |
| Undone | `Changes undone`, and `1 change stayed, because the entry was edited since.` when one did |
| Discarded | `Discarded` |
| Closed while it was on screen | `The notes or the plan changed since.` and `Closed`. One that closed before the visit shows nothing |
| Refused | The server's sentence, and the card stays open |
| Not read | `Couldn’t check for overnight changes.` with `Try again`. The conversation works without it |

`Proposed memory changes`, in the bot's initiative settings, chooses `Review first` or `Apply automatically`. Under it: `Once a night, after quiet hours start, the bot tidies its notes and plan if something changed. You can undo it for 7 days.` Without quiet hours: `Set quiet hours to let the bot tidy its notes and plan at night.`

## The memory service (#1054)

In the bot editor, under `Memory and initiative`. The switch `Learn from conversations with {service}` shows only when the server has a service and the bot's memory is on. The name is the server's. Under it: `Your messages and this bot’s replies in private conversations are sent to {service}. Deleting a conversation removes it there too.` When the last call in the past hour failed: `{service} isn’t answering right now. This bot still works and still keeps its own notes.`

## What fills the context (#1312)

A ring beside the model below the composer shows how full the bot's context was on the last run. It has no number. A screen reader hears `Context 22% full`. It is read when the conversation opens and when a run ends. It is not there when the size of the model's context is not known, when the numbers cannot be read, or when `Show how full the context is` is off in Settings on this device.

Pressed, it shows the total against the size, then one line for each part with its tokens and its share. The parts add up to the total. A part this client does not know is counted under `Everything else`.

| Action | Shown |
| --- | --- |
| `Shorten now` | In the main conversation with a bot |
| `Memory settings for {bot}` | To an owner or admin. Everyone else gets `What {bot} remembers`, which opens the Memory list |

Shortening can take minutes, and says so. It is asked for once per press. When the server could do only a part: `This conversation is shortened in part. Press Shorten now again to go on from there.` The numbers are of the last run, so they change with the next reply.

## The conversation summary (#453)

In the conversation's settings, under `Context`, closed at first. It is asked for only when a person opens it, because opening it tells the server that somebody reads it. Before there is one: `No summary yet. DroverHand writes one when this conversation is long enough to need it, and rewrites it as the conversation goes on.`
