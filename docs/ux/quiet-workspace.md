# Workspace verification

Use [ADR 0061](../adr/0061-quiet-workspace.md) for presentation and the [route map](../../client/src/screenRoutes.ts) for addresses. Check the same task before and after a layout change. Keep the role, space, theme and data constant for comparisons. Also check the default with no saved account preference.

## Paths to exercise

The last column identifies relevant checks in [browser](../../client/browser/) and [tests](../../client/tests/). Each covers part of the path. For example, a transport test can verify a confirmed write while the browser checks the review and cancellation. Record which actions actually ran on each platform.

| Start and task | Where to find it now | Checks |
| --- | --- | --- |
| Choose a server, check the address, change it and retry | Server choice before sign-in | `serverChoice` |
| Set up the owner, connect a model and start a conversation | Setup, first bot or Finish later, then the empty Chats view | `firstRun`, `run` |
| Register, sign in, recover access, change a password or switch spaces | Account forms, then Settings → You for passwords or This space to switch spaces | `accountAccess`, `workspaceSettings`, `live` |
| Reach the workspace destinations, follow old links, return to a draft | Chats above the inbox, other destinations below it, or the phone dock. Check the collapsed rail and Back | `screenNavigation`, `desktopReading`, `chatContinuity` |
| Find a message, page through history and return to the latest reply | Search messages above the chats, with Filters, recent searches and results that open at their message. Check earlier messages and Jump to latest | `search`, `chatContinuity`, `conversation-continuity`, `desktopReading` |
| Attach, dictate, send, queue, steer or stop | Composer. Open the model name or Chat settings when the label is hidden | `run`, `chatSpeech`, `chat-typing`, `conversation-model` |
| Read, copy, quote, react, inspect versions, edit, undo or fork | Message actions by touch, pointer, keyboard or context menu. Check the timestamp and read-aloud control | `desktopReading`, `run`, `conversation`, `richChat` |
| Inspect tools, approvals, requests for input, cards and handoffs | Expand tool history, open the decision or delegated work, or open Runs from Chats | `waiting`, `conversationCards`, `richChat`, `delegatedWork` |
| Check participants, side chats, files, memory, summary, context and export | Shared chat authors, Bot menu for Bot chats, Files and Memory, and Chat settings | `screenNavigation`, `fileExperience`, `conversation-export` |
| Open this bot’s computer, skills or editor and return to an unsent draft | Conversation header, Bot menu, then Computer, Bot skills or Edit bot. Check member access and Back to chat | `screenNavigation`, `skills` |
| Create or edit a project, start a scoped chat, manage shared files or remove the project | Projects, then Chats, Files or Details. Try leaving with unsaved edits | `projectRemoval`, `screenNavigation`, `live` |
| Call, use captions, recover from a stalled video or return to audio | Conversation header, call controls and voice preferences | `voice`, `liveAvatar`, `speech`, `run --speech` |
| Add, import, move, transfer or edit a bot, including its saved look | Crew tree and the searchable [editor sections](../../client/src/editorSections.ts). Check every entry against the [inventory](../../client/bot-editor-inventory.json) | `crewManagement`, `characterDesigner`, `bot-editor-react-audit`, `bot-editor-parity` |
| Review grants, rules, initiative and routine delivery | Crew, Edit, Tool permissions, Rules, Memory and initiative or Routines | `toolAccess`, `spaceRules`, `initiativeRoutines`, `routineDeliveries` |
| Configure the sandbox, manage secrets, use the terminal or control a screen | Crew, Sandbox and the console. Test denied access and disconnected screens | `sandboxManagement`, `sandboxLive`, `sandbox-live-screen` |
| Write or import a skill, switch it on for a bot and name it in a message | Skills in the sidebar or, on phones, in Crew and the composer. Use the bot editor’s Skills section to assign a skill and `@` to mention it | `skills` |
| Answer a skill that a bot proposes | The conversation, or Runs, then Waiting for me | `skills` |
| Configure providers and review access | Connections, then Models, Tools, Decision model, Git, Phone or Extensions | `modelManagement`, `toolServers`, `decisionModel`, `serviceConnections`, `connectionAccess` |
| Pair a computer, select bots, review changes and cancel removal | Computers, then the named machine and its access review | `screenNavigation`, `connectors`, `screen-access` |
| Choose where new files are kept, test the connection and recover from a refusal | Settings → This space → Storage, for owners and admins | `fileStorage`, `file-storage` |
| Check status, fallback models, usage, instructions, approvals, rules, routines, bot defaults, voice and reply style | Settings → This server for Status, You for My reply style and This space for shared controls. Open each panel and return to its trigger | `screenNavigation`, `workspaceSettings`, `botDefaults`, `spaceRules`, `crew-usage`, `voice-settings` |
| Change reading, time, sidebar, send shortcut, theme, accent and motion | Settings → You → Chat on this device or Appearance. Preview, discard, save and reopen | `appearance`, `desktopReading`, `workspaceSettings`, `quiet-workspace` |
| Follow a notification, share a file, install the app and read notices | System entry points, Settings → You → Notifications or About | `androidSharing`, `nativeNotifications`, `webNotifications`, `unifiedPushPreferences`, `webInstall`, `aboutPreferences` |

## Evidence to keep

1. Run the [client checks and browser proofs](../../client/browser/README.md) with labeled sample data. Run both `run.mjs` and `run.mjs --front-office`. Independent samples can supply their own saved theme. Use the standalone navigation and reading checks for the no-preference case.
2. Capture the same routes at 360, 820 and 1280 px in light and dark. Inspect long content, empty lists, pending reads, denied access, failures and retry. Check large text, black mode and reduced motion. Confirm that a smaller pane keeps every choice reachable.
3. Use touch and keyboard, including Escape, Back, context actions, returning focus and a second immediate key press. Resize with an unsent draft and an expanded tool group. Check that closing an inspector preserves the draft and reading position.
4. Check the [gateway inventory](../../client/gateway-inventory.md) and [editor audit](../../client/bot-editor-react-audit.md) for role restrictions and platform-specific paths. Record device and provider checks separately from simulated browser responses. Never use a screenshot as proof that an operation persisted.
