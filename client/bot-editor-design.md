# Editing a bot

Help a person recognize their bot, find the setting they want, and save one draft.

In the shared pilot, Pause and Duplicate came before the instructions. On a short screen the model, permissions and inherited settings were out of sight. Crew now opens an illustrated profile with the bot’s purpose, searchable section summaries and a single Save action once there are edits. Choose the portrait to change identity. Search includes field names such as “temperature” even when the summary says “Model defaults”.

On a narrow pane, Back from a section keeps the draft. Leaving the profile asks before discarding changes. When the pane has room for both columns, the index stays beside the selected fields. The pane measures its own width, including when the app’s navigation occupies part of a larger window. Model selection, tool access and space voice settings use the existing screens. Tool grants take effect independently of the definition draft.

The illustrated replies are labeled examples. Choosing a style previews wording locally. **Add to instructions** appends the displayed sentence to the editable text. Saving uses the ordinary instructions field. Neither previewing nor adding a sentence changes a voice, a model, a permission or a person’s account preferences.

## Reconciliation with #1841

This is a placement proposal against the draft inventory. Confirm field semantics and permissions against the reviewed inventory before expanding the controls.

| Inventory | Where to look in the slice | Remaining design and integration work |
| --- | --- | --- |
| S1 | Profile, Instructions, Team and availability. New bot and Move start in Crew. | Show inherited blocks and handle preview, reconcile creation, metadata, removal and round-trip preservation. |
| S2 | Model and Response limits. Clear a value to return to the model default. | Surface capability-dependent reasoning, search, output format and screen reading under Model. Distinguish space defaults from model defaults and preserve fallback chains. |
| S3 | Approvals shows the effective level. Tool permissions opens the existing grant editor. | Show ancestor limits, bulk changes and definition review in the grant editor. |
| S4 | Look previews the draft picture, symbol or drawing. Live avatar identifies video separately. | Add crop, generation and video face selection. Preserve saved animation and the still fallback. |
| S5 | Memory and initiative includes requests from bots. Team and availability identifies the manager. | Put compaction under Memory, build limits under Team and per-run ceilings under Run limits. Retain noneditable note and rule limits. |
| S6 | Voice opens the space’s read-aloud and live-call settings for review. | Give each of those two uses its own bot override, sample and return to the space default. Keep dictation in space settings. |
| S7 | Team and availability shows the sandbox policy. | Add a Sandbox row for sharing, network, desktop, idle limits and staged grants. Keep live status, console and access links distinct from draft edits. |
| S8 | Suggest rules is in Memory and initiative. | Move it into Rules alongside inherited checks, trial and rule editing. Mark separately saved operations at the point of change. |
| S9 | The profile stays scoped to one bot. | Add Routines and bot export here. Keep import in Crew and preserve the separate onboarding, personal, conversation, project, connection and space administration paths. |

## Review

Mount [the offline fixture](tests/fixtures/Editor.tsx) inside the shared Theme provider in a review host. Keep a visible sample label outside Crew. The fixture holds changes in memory. It has a drawn character, a bot with a video face configured, and a paused bot. It supports empty connections, pending load and one-shot load and save failures. The file picker demonstrates recovery through a symbol or the original drawing.

[The interaction check](tests/fixtures/check-editor.mjs) accepts a touch-enabled browser page and a mount callback taking fixture props. It exercises recovery, inherited defaults, keyboard and touch, resizing with focus and draft retention, local preview, save, discard, and separate voice and avatar routes. The [search tests](tests/editorSections.test.mjs) run in the standard client check. The browser fixture requires a review host and stays outside the app entry point.
