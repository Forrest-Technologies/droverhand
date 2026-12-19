# Editing a bot

Help a person recognize their bot, find the setting they want, and save one draft.

In the shared pilot, Pause and Duplicate came before the instructions. On a short screen the model, permissions and inherited settings were out of sight. Crew now opens an illustrated profile with the bot’s purpose, searchable section summaries and a single Save action once there are edits. Choose the portrait to change identity. Search includes field names such as “temperature” even when the summary says “Model defaults”.

On a narrow pane, Back from a section keeps the draft. Leaving the profile asks before discarding changes. When the pane has room for both columns, the index stays beside the selected fields. The pane measures its own width, including when the app’s navigation occupies part of a larger window. The draft includes model capabilities, both voice slots and the live avatar. Direct tool grants have their own Save action. Sandbox stages new grants with the bot, then retries only unapplied grants if a write fails. Rule and routine changes require a clean draft and a separate confirmation.

The illustrated replies are labeled examples. Choosing a style previews wording locally. **Add to instructions** appends the displayed sentence to the editable text. Saving uses the ordinary instructions field. Neither previewing nor adding a sentence changes a voice, a model, a permission or a person’s account preferences.

## Reconciliation with #1841

The first review found the profile easy to recognize but the Voice and Live avatar routes stopped at summaries. Model exposed an identifier without its capabilities. Each section now answers which setting applies to this bot and how to return to a default. The [audit](bot-editor-react-audit.md) distinguishes live transport coverage from sample verification.

| Inventory | Where to look in the slice | Remaining design and integration work |
| --- | --- | --- |
| S1 | Profile, Instructions, Team and availability. Removal reviews descendants and blocks a changed team. | Show inherited instructions and handle preview. Reconcile creation, maker metadata and onboarding. |
| S2 | Model shows supported effort, search, structured output and vision readers. Fallback models shows the effective order and edits a bot’s own list. Response limits checks the catalog maximum. | Copying the space default selects the current connection and model. Space-wide fallback administration is separate. |
| S3 | Tool permissions groups tools by source, previews bulk changes within each ceiling and compares changed definitions before a space-wide confirmation. | Add an ancestor approval summary. |
| S4 | Look shows the draft picture, symbol or drawing. Live avatar chooses a face independently, keeping the still portrait visible. | Add generation and interactive cropping. Keep saved animations intact. |
| S5 | Memory and initiative holds personal notes and requests. Compaction shortens model history independently. Team sets build limits and Run limits includes judged checks. | The server verifies note and judged-check ceilings that the editor cannot read. |
| S6 | Voice expands one slot at a time. Each slot offers the space default, connected models and named or supported custom voices. | Add real audio samples when playback is available. Keep dictation in space settings. |
| S7 | Sandbox shows policy, sharing, network, idle timeout, desktop, available status and Git access. New tool grants are staged until Save. | Preserve custom sizing until size controls ship. Add console access. |
| S8 | Rules shows inherited checks, local status and allowed space opt-outs. Suggest rules stays under Memory and initiative. | Add rule creation, editing, removal and trial. |
| S9 | Routines reviews schedules and incoming calls, starts new routines off and guards one-time secrets. | Add advanced call settings, delivery history and bot export. Keep import in Crew. |

## Memory and limits

A person can see what the bot inherits and save tighter limits with the rest of its profile. The original memory switch gave no way to size notes. Response limits only described one answer. Search now distinguishes personal notes, conversation compaction, limits for a whole run and how far a bot may build its team.

Personal memory reveals the two note sizes. Compaction stays available with personal memory off. Its default starts halfway through the available context or at 64,000 tokens, whichever comes first. An explicit percentage has no such cap. Selecting Default clears both threshold fields. Only the selected unit is saved. Empty numeric limits inherit, while zero is an explicit value where allowed. A bad entry stays editable, and Review takes the person back to its section.

## Review

Mount [the offline fixture](tests/fixtures/Editor.tsx) inside the shared Theme provider in a review host. Keep a visible sample label outside Crew. The fixture holds changes in memory. It has a drawn character, a bot with a video face configured, and a paused bot. It supports empty connections, pending load and one-shot load and save failures. The file picker demonstrates recovery through a symbol or the original drawing.

[The interaction check](tests/fixtures/check-editor.mjs) accepts a touch-enabled browser page and a mount callback taking fixture props. It exercises recovery, inherited defaults, keyboard and touch, resizing with focus and draft retention, local preview, save, discard, and separate voice and avatar routes. The [search tests](tests/editorSections.test.mjs) run in the standard client check. The browser fixture requires a review host and stays outside the app entry point.
