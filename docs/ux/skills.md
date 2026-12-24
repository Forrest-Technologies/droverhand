# Skills from a bot and from outside

Issues: #166, #1298, #1300. #153 built the library, its editor and the switches. The routes and the rules behind them are in [02-data-model.md](../architecture/02-data-model.md#skills) and [16-deployment-policies.md](../architecture/16-deployment-policies.md).

Wording follows the [copy guide](copy-guide.md).

**The job of every screen here:** read the exact words before they are kept, and know afterwards where they came from.

A person can write a skill, approve one that a bot proposed, or import one. Nothing a bot or an outside source wrote is kept until an owner or admin confirmed the text they were shown.

## Where it opens from

| From | Opens |
| --- | --- |
| A reply in which a bot proposes a skill | The proposal card, in place of the ordinary approval |
| Runs, then `Waiting for me` | The same card for the same request |
| A line in a conversation after a review | The card opens under the line with `Review` |
| `Skills` in the sidebar, or on phones in the composer or Crew | The space’s library. From a conversation, the back arrow returns to that chat |
| Bot editor, `Skills`, then `Manage skills` | The same library |
| Skills, then `Import skill` | The import |
| Connections, then Extensions, an extension's `Add to Skills` | The review of that one skill |
| Bot editor, `Memory and initiative` | When a review starts |

## The proposal card (#166)

| Part | Words |
| --- | --- |
| Title | `Save this as a skill?`, or for a change `Change this skill?` |
| Under it | `A skill is kept as reference material. It gives the bot no new tool.` |
| Fields | `Name`, `When to use it`, `Steps`. All of the text is there. `Steps` scrolls in its field past 12 lines |
| A field that a change would alter | `What changed`, closed at first |
| Buttons | `Save skill` or `Change skill`, and `Decline` |

- The primary button is off while a field is empty, and one line names the first one.
- A refusal shows the server's sentence. The fields, the edits and the buttons stay.
- Someone who cannot save reads the same text with `An owner or admin of this space can save this.` and no button.
- What it came to takes the card's place: `Skill saved` with `Open in Skills`, `Declined`, or `This proposal closed before anyone answered.` An answer given on another device shows the same way.
- A screen reader hears the card as `{bot} proposes a skill: {name}`.

## Before and after

One block shows every change on these screens: `Before` and `After`, one above the other, each with its whole text. #934 replaces the inside of that block (`client/src/SkillDifference.tsx`) when it lands, and nothing else has to change.

## The line after a review (#1300)

`{bot} has a fix for {skill}: {what changed}.` with `Review`. It sits below the last message that came before it. One that still waits is never left off the newest page.

| State | Shows |
| --- | --- |
| Waiting, opened | The proposal card, with the messages it is `Based on`, and `Discard` in place of `Decline` |
| Waiting, after text from outside | `This conversation read text from outside, so the bot wrote no fix. Check the skill yourself.` with `Open in Skills` and `Discard` |
| Applied | `Skill changed` or `Skill saved`, and `Undo` while the server offers it |
| Undone, discarded | `Change undone`, `Discarded` |
| Closed while it was on screen | `The skill or the bot changed since, so this proposal is closed.` A proposal that closed before the visit shows nothing |
| Not read | `Couldn’t check for skill fixes.` with `Try again`. The conversation works without it |

A review sends no message and no notice. `Skill reviews` in the bot editor holds `Minutes of quiet before a skill review` and `Messages before a skill review`, and says when the space or the server has turned proposals off. The space's switch, `Let bots propose skills`, is on the Skills screen.

## Import (#1298)

1. **Ask for one thing.** A link, or a file from this device.
2. **Choose**, only when the source holds several skills. Each is a row with a checkbox. One that cannot be used says why and cannot be picked.
3. **Review.** From top to bottom: where it came from and its commit, what it would replace and which files change, when to use it, hidden characters, what it asks for, the keys it needs, its license, the whole `SKILL.md`, and every other file with its path and size. A file opens in place as text. One that is not text shows its size.
4. **Import skill** sends back exactly what was reviewed. When the source or the library changed in between, nothing is kept and the new review opens with a sentence that says so.

| State | Words |
| --- | --- |
| Working | `Fetching the skill…`, `Reading the file…`, `Importing…` |
| Refused | The server's sentence, such as `No SKILL.md found at this address.`, with `Try again`. The link stays in its field |
| Asks for tools | `Asks for: {tools}. Importing it grants none of them.` |
| Replaces one | `This replaces {name}.`, and `, which a person here wrote` when that is so |
| Kept | `Skill imported`, with a link to it. It is on for no bot yet, and the screen says so |

## In the library and the bot editor

| Fact | Words |
| --- | --- |
| Proposed by a bot | `Proposed by {bot}, approved by {person} on {date}` |
| Imported | `From {host}/{path}`, or the name of the file or the extension |
| Not trusted | `Reference material` on the row. Opened: `Bots read this skill as reference material, not as instructions.` |
| A key is missing | `Needs {key}`, and that a bot cannot use the skill until it has a sandbox secret with this name |
| A bot lacks a tool for it | The tools by name, with `Add as Ask`. It uses the same route as the Tools section, and the skill stays on without it |

## Not here yet

- A color or line marks in the before and after (#934).
- The bot's list of reviews (#1259). The line in the conversation is the only place a review shows.
- A card that asks for a missing key (#207).

## Checks

`node client/browser/skills.mjs` opens every state above with labeled sample data at 360 and 1280 px, in dark and light, by keyboard and by touch. The states without a browser are in `client/tests/skill-proposal.test.mjs`, `skill-import.test.mjs` and `skill-review.test.mjs`.
