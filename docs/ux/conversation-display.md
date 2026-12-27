# Conversation display: the status line, a bot's work, and message times

Issues: #862 (the status line), #863 (how much of a bot's work shows), #594 (which model answers, and how long a run has taken), #598 (message times and day separators), #600 (the Settings screen these switches live on), #1277 and #1278 (the model picker, and the effort the chip names).

Wording follows the [copy guide](copy-guide.md).

## Shared client

[Front Office](../adr/0061-quiet-workspace.md) opens with the bot in the header. In the default layout a direct reply reads on the page. The sender’s own message has a neutral background. In shared chats the transcript identifies the bot by name and distinguishes **You** from **Member**. The current message contract provides no other member display name. The inbox uses the selected chat’s visible, settled text when available. Opening the inbox never reads other histories for previews.

Open **Chat settings** inside the composer. When the status preference allows it and space permits, this control names the current model. The **Chat on this device** settings retain layout, width, scroll, time and sending choices. Time and actions stay visible on touch. On a fine pointer, hover the message or tab to an action. A context click, Shift+F10 or **Message actions** opens the inspector. It gives the precise time and the actions available on this message. Closing it returns to the conversation.

Expand a tool count to revisit the individual messages and repeated calls. Grouping stops at a new local day, a different run or a message containing other work. Search and quoted-message destinations open on the original row. See the [workspace checks](quiet-workspace.md) for paths and proofs.

## Earlier status line proposal

The sections below describe the original proposal, including capabilities tracked separately in the issues above. For current placement and behavior use the shared client section.

**The principle:** the conversation holds what was said and what a person must act on. Facts about a reply (which model, how long, how many tokens, what it cost) are extras. They never appear as cards or rows between messages. By default the newest figures sit under the composer. In Settings → Appearance → Chat on this device, **Show tokens, speed and cost on replies** moves them into each visible finished reply. Its caption keeps input and output totals together with the average output rate and the full cost when known. The time and controls move below as a group when space runs out. The rate uses this bot's output tokens divided by the combined duration of its timed model steps, from request through usage reporting. It includes prompt processing and network time, excludes gaps between calls and delegated runs, and disappears when timing is unavailable. Counts and cost include delegated work as in the detailed view. Partial prices stay in the details. Older replies load figures only when visible and eligible. The detail button shares that request. The status bar has a separate switch so the model and live state can stay in view.

## What moves out of the conversation

| Today, inside the conversation | Where it goes |
| --- | --- |
| Under each reply: `Written by {model}, {tokens} tokens, {cost}` and `Show what this reply used` (`ReplyFooter`, `ReplyUsageViewModel`) | The status bar shows the newest reply’s usage; its usage popup names the model that wrote it. For an older reply it is one action on that reply, `Usage for this reply` |
| Planned by #594: a caption under the bot's name with the model, and a run line with elapsed time and model calls beside the thinking head | The status line. The thinking head keeps its one state word |
| Planned by #598: the time of day on each message | Off by default. Day separators stay. The exact time is in each message's tooltip and menu |
| A card for every tool call and a disclosure for the bot's reasoning, in line | One line per reply by default (#863). The Activity panel beside the conversation holds every step |

What stays in the conversation: messages, a card that waits for the person (an approval, a takeover request, a question), a file a bot shared, a failure line, and the sources of a reply.

## 1. Conversation status bar

The bar spans the conversation under the composer or the read-only notice. The current model sits on the
left. Input tokens, output tokens, and cost each occupy their own segment. While the bot works, the bar
shows the current state alongside the model when the live strip above the composer has no matching state text. Usage comes from the newest completed reply and includes any
runs it handed to other bots, including replies that contain only a card or tool call. Token counts stay
visible when cost is unknown; only the unknown cost is omitted. A run with no recorded usage shows no cost.

Choose the model name to open the model picker, where the bot's default is a separate action. The picker
shows favorites first, then recently selected models, then the models from every connection the person may use,
each under the connection's name, in one list that grows as the person scrolls in either direction, with a rail
of the connections beside it and the options of the highlighted model. Search matches the model's name, id,
connection and kind of connection, and the current choice has a checkmark. The picker, its options and its strings
are specified in [model-picker.md](model-picker.md).

The model name is the chip. When an effort is in effect and the model takes it, the chip names it:
`{model name} · {Level}`, for example `Sample model · High`. Otherwise it is the model name alone. With the
bot's own model and the bot's effort, it shows the bot's effort. The name is cut short before the effort is, so
`High` is always readable. The chip's accessible name is `Model for this conversation: {model}, reasoning effort {Level}`.

The composer's plus button opens Add photo or video and Attach file in a popup above the button. Opening it leaves the composer
in place. Selecting an action closes its popup. Escape and a press outside dismiss it as well.

Selecting a usage segment opens **Usage for this reply**, which identifies the model that wrote the reply.
It shows the reading state and offers **Try again** if the usage request fails.

Elapsed time and model call count (#594), reconnect and offline status, and individual status bar switches (#862)
are planned separately.

### A reply's own usage

Each reply gains one action, `Usage for this reply`: an item in the reply's menu where it has one, and otherwise an `IconButton` with that label beside `Copy reply`. It opens the same popover, anchored to the reply. No text is drawn under the reply for it. The reply's footer keeps `Copy reply` and the other action icons, and loses the model, the tokens and the cost.

## 2. How much of a bot's work shows (#863)

| Choice | What the conversation shows for one reply |
| --- | --- |
| `One line per reply` (default) | One line above the reply: `{n} steps` with the kinds in words (`Read a file, ran a command, searched the web`), cut to one line. It opens the Activity panel at that reply. A step that waits for the person is always drawn in full |
| `Every step` | A card for each tool call and a disclosure for reasoning, as today |
| `Nothing` | No line and no cards. A step that waits for the person is still drawn in full, and a failure line still shows |

A card that needs an answer (an approval, a takeover request, a question from the bot) is never hidden by this setting.

### Built so far

On 2026-11-25 the owner asked to see a bot's work where it happened, between the things it said, as one short line that opens to the detail. Built, with no setting yet (the Settings group is not built):

- The work between two things a bot said in one run (its reasoning and the calls that fold) stands between those words: above the words it led to, or under the last words when the bot worked after them. Work before the turn's first words stands under the bot's head. Nothing is gathered at the top of the turn any more.
- Closed, the work is one line: what was done, in order, a kind repeated counted once ("Searched the web 3 times, read a page"), then the number of steps, the time they took and how many failed, or `running` in the bot-activity color while a step runs. The chevron opens it to a row per step, and a row opens to the call, its arguments, output and result.
- Work of one step is its row alone, with no line above it.
- The work never opens or closes by itself. It opens when the person opens it, or when they are taken to a call in it, and stays as they left it. (Until 2026-12-10 it opened while a call ran and closed when the call ended, on trial; the owner did not like it, so it went.) A row never opens by itself either: it opens when the person opens it, or when they just answered the call in it, so the page keeps its height when the answer's card becomes the row. The row then stays open.
- Opening and closing ease over 220 ms (`Fold`), and what is under the work moves with it. With reduced motion it is simply open or closed.
- The line that sums up a turn's work has a copy icon at its right, which copies every step in order. An open row has a copy icon at its top right, and so does a closed row that is all of a turn's work; it copies the whole step: its label, its command or what it was asked, what it printed, its exit code and its result. A tool call's card and a reply's reasoning carry the same icon in their top right corner, open or closed.
- The fill under the pointer follows the frame's corner and leaves its edge showing.
- While a step runs, the work's frame takes a still edge in the theme's own color, and the step's tick on the trail at the live edge is lit.

The line's accessible name is `{bot}'s activity, {n} steps. Opens the Activity panel.`

### Tool call details on a message

**Chat on this device → Chat tool call details** sets how much of each named tool call a message shows. Simple, the default, shows the name alone. Verbose puts a chevron before the name. The chevron opens the call to what the bot sent (`Arguments`) and what came back (`Result`, or `Error` with a `Failed` badge on the line). Each is a code block. Its language is at the top left and an icon-only copy button is at the top right. The button's accessible name is `Copy arguments`, `Copy result` or `Copy error`. A call whose result is not in the loaded conversation says `No result is shown for this call.` The line's accessible name is `Show details of {call}` or `Hide details of {call}`, with `, failed` added for a failed call, and it carries the expanded state.

### Code blocks

Every code block in a conversation names its language at the top left, in words a person reads (`TypeScript`, `JSON`), from the first word of the fence's info string. Without a language, it says `Code`. An icon-only copy button sits at the top right. Once its fence closes, JSON is laid out one value per line, two spaces a level. Only the space between values changes: every key, string and number stays exactly as written, so a large id is never rounded. Comments, strings, numbers, keys and keywords take the theme's own text colors. While find marks a place in a block, the marks are drawn in place of those colors.

## 3. Message times (#598)

- Day separators are always shown: a 1 px `line` with the day centered in `text-3`. `Today`, `Yesterday`, the weekday within the week, then the date.
- The time of day on messages is off by default. With it on, the time shows in `text-3` on the line that names who is speaking, on the first message of a run of messages from the same side within 5 minutes.
- With it off or on, the exact date and time is the tooltip of the speaker's name and an item in the message's menu: `Sent {full date and time}`.

## Settings and defaults

**Appearance → Chat on this device → Show conversation status bar** is on by default and applies immediately. The device keeps the
preference. With the bar hidden, the same model picker opens from the plus menu, and the bar stops fetching
reply usage. A missing or unrecognized stored value uses the default.

The same group controls message layout, chat width, scrolling through long replies, the send shortcut on
desktop, and message timestamps. See [chat preferences](../architecture/18-native-client.md#chat-preferences-on-this-device)
for the defaults and how they work.

The planned **Conversation** group on the Settings screen (#600) will also hold the individual display switches.

| Setting (stored name) | Location | Control and label | Default |
| --- | --- | --- | --- |
| `drover.conversation.reply-metrics` | Appearance | `Switch` for tokens and cost on replies | Off |
| `drover.conversation.status-line` | Appearance | `Switch`: `Show conversation status bar` | On |
| `drover.conversation.status-line.model` | Settings, Conversation, under the switch above, shown when it is on | `Switch`: `Model` | On |
| `drover.conversation.status-line.time` | the same | `Switch`: `Time and model calls` | On |
| `drover.conversation.status-line.usage` | the same | `Switch`: `Tokens and cost` | On |
| `contextRing`, with the other chat choices of the device | Settings, Chat on this device | `Switch`: `Show how full the context is` ([memory.md](memory.md#what-fills-the-context-1312)) | On |
| `drover.conversation.work` | Settings, Conversation | `Select`: `A bot's work in the conversation`, with `One line per reply`, `Every step`, `Nothing` | `One line per reply` |
| `drover.conversation.times` | Settings, Conversation | `Switch`: `Show the time on messages` | Off |
| `toolCalls`, with the other chat choices of the device | Settings, Chat on this device | Choices: `Chat tool call details`, with `Simple` and `Verbose` | `Simple` |

## Layout at each width

The status bar stays on one line and the model name truncates first, never the effort. On a wide window the picker is
a flyout above the chip, at most 720 px wide and the smaller of 520 px and half the window high. On a phone it is a
sheet from below. Either way it draws a page of the list and loads more models as the person scrolls toward either
end; there is no cap on how many models it offers. The popups use the same theme tokens as the conversation.

## Accessibility

- The model and usage buttons have distinct accessible names. The model button exposes the full name and the effort when the name is truncated.
- Working state remains available in the conversation's announcements.
- The keyboard reaches all actions and can dismiss the popups with Escape.
- The switch has the same visible and accessible name.

## Acceptance checks

- [ ] No model name, token count, cost or elapsed time is drawn between or under messages, in any setting.
- [ ] With the status line off, the composer has the same height and focus order as today.
- [ ] Each row of the Settings table exists with its exact label, default and stored name (`tests/Drover.Presentation.Tests`, one case per row).
- [ ] The line is one line at 360 px with a 60 character model name, and the effort stays whole.
- [ ] The picker opens from the chip and from the plus menu, in a flyout at 1280 px and in a sheet at 360 px (`conversation-model-picker` in `scripts/check-native-browser.mjs`).
- [ ] Nothing in the line animates, and the elapsed time is not announced.
- [ ] A card that waits for the person shows in full under every value of `A bot's work in the conversation`.
- [ ] Every sentence in this file appears exactly as written.

## Reply quotes

Reply is first in the message menu of a stored message, reached by long press, right-click or Shift+F10. It puts the author and a two-line preview above the message field with Remove quote. Choosing another message replaces it. Escape in an empty field removes it. Sending clears it; a failed send keeps it with the words. Opening another conversation clears it. Reply is unavailable on a streaming, pending or withheld message, in handed work, and while editing.

The sent reply shows the quote above its bubble, with the same hook as a card answer. Pressing a reachable quote goes to the source. A source no longer shown keeps its author and text and says From an earlier version or Not in this conversation any more. The preview is bounded to 280 characters on a grapheme boundary, with whitespace collapsed, and a files-only source uses its first file name. This is a preview, not a limit on which message can be replied to. The bot reads the quote as reference text before the person's words. There is no extra setting or new default limit.
