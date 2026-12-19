# Pilot gateway inventory

Use these 92 action names to check migration coverage in #1839. The second column identifies a starting point in the pilot dispatch code or [managed client](../src/Drover.Client/). A single action can transform data, use several requests or stay local. These names are internal to the pilot. Never generate HTTP paths from them.

`createApiTransport` currently maps 56 of the 92 pilot actions, including `activity`, `addNote`, `address`, `answer`, `appearance`, `approvals`, `attach`, `bots`, `catalog`, `changeNote`, `choosePortrait`, `connections`, `definition`, `detach`, `draft`, `duplicateBot`, `forgetNote`, `grant`, `history`, `inbox`, `instructions`, `login`, `logout`, `makeBot`, `memory`, `moveBot`, `newBot`, `open`, `parts`, `pauseBot`, `picture`, `preview`, `replyStyle`, `restoreNote`, `resume`, `resumeBot`, `run`, `runs`, `saveDraft`, `saveParts`, `seen`, `send`, `setAppearance`, `setApprovals`, `setInstructions`, `setReplyStyle`, `signals`, `stop`, `themes`, `tools`, `unwatch`, `updateBot`, `usage`, `voiceOptions`, `waiting`, `watch`. It also speaks the notification actions `notifications`, `enableNotifications`, `disableNotifications`, `syncNotifications`, `rotateNotifications`, and `openNotification`, which are not pilot gateway names. Additional editor actions sit outside the pilot inventory. `removeBot` requires a keep or remove decision for descendants. `toolChange` and `acceptToolChange` review a definition for the entire space without changing individual grants. Crew uses these actions and reads the selected connection’s capabilities, screen readers and default through `modelOptions`. Every other row still belongs to `pilotRequest`.

The shared client supports per-bot speech, live voice and avatar choices, bot rules, routines and sandbox settings with staged grants outside the pilot inventory. These actions still need editor controls. Audio samples remain unmapped. Portrait selection requires host file and binary transfer ports. Production `index.js` still registers `pilotRequest` until #1844.

For each migrated action, test the input, projected result, error and authorization behavior. For subscriptions include disconnect and cleanup. For local state include logout, host and tenant changes.

| Action | Lookup |
| --- | --- |
| `activity` | ListToolEvents |
| `addNote` | AddMemoryNote |
| `address` | Host origin |
| `answer` | DecideToolCall |
| `appearance` | GetAppearance |
| `approvals` | GetSpaceApprovals |
| `attach` | ChooseFile |
| `bots` | ListBots |
| `catalog` | ListModels |
| `changeNote` | ChangeMemoryNote |
| `choose` | ChooseConversationModelAcrossConnections |
| `choosePortrait` | ChooseFile |
| `clearContext` | ClearConversationContext |
| `connectionTools` | ListConnectionTools |
| `connections` | ListModelConnections |
| `create` | CreateThread |
| `createProject` | CreateProject |
| `crewUsage` | ReadUsage |
| `definition` | GetBotDefinition |
| `deleteSide` | DeleteSideChat |
| `detach` | RemoveFile |
| `draft` | Origin, user, space and thread scoped storage |
| `duplicateBot` | DuplicateBot |
| `editProject` | UpdateProject |
| `exchanges` | ListExchangedFiles |
| `export` | ExportConversation |
| `fetchCatalog` | RefreshModels |
| `forgetNote` | ForgetMemoryNote |
| `fork` | ForkConversation |
| `getProject` | GetProject |
| `grant` | SetBotToolGrant |
| `history` | GetThread, ListMessagesAround, ListMessagePage |
| `inbox` | ListOwnedThreads |
| `instructions` | GetSpaceInstructions |
| `login` | Connect |
| `logout` | Connect |
| `makeBot` | CreateBot |
| `memory` | GetBotMemory |
| `models` | GetConversationModelsAcrossConnections |
| `move` | SetThreadProject |
| `moveBot` | MoveBot |
| `newBot` | Guid.NewGuid |
| `open` | OpenMainThread |
| `parts` | Origin, user, space and thread scoped storage |
| `pauseBot` | PauseBot |
| `picture` | Picture |
| `preview` | Preview |
| `project` | ListProjectThreads |
| `projectFiles` | ListProjectFiles |
| `projects` | ListProjects |
| `react` | Unreact, React |
| `reactions` | ListReactions |
| `regenerate` | RegenerateReply |
| `removeTurn` | DeleteMessage |
| `replyStyle` | GetOutputStyle |
| `resend` | EditMessage |
| `restoreContext` | RestoreConversationContext |
| `restoreNote` | RestoreMemoryNote |
| `resume` | Connect |
| `resumeBot` | ResumeBot |
| `retryRun` | RetryRun |
| `rewrite` | ChangeMessage |
| `run` | GetRun |
| `runs` | ListRuns |
| `saveDraft` | Origin, user, space and thread scoped storage |
| `saveParts` | Origin, user, space and thread scoped storage |
| `search` | SearchMessages |
| `seen` | MarkThreadSeen |
| `send` | SendMessage |
| `setAppearance` | SetAppearance |
| `setApprovals` | SetSpaceApprovals |
| `setInstructions` | GetSpaceInstructions, SetSpaceInstructions |
| `setReplyStyle` | GetOutputStyle, SetOutputStyle |
| `showVersion` | ShowMessageVersion |
| `sideChats` | ListSideChats |
| `signals` | WatchSignals |
| `steerQueued` | SteerMessage |
| `stop` | CancelRun |
| `summary` | GetConversationSummary |
| `themes` | Palette.Catalog |
| `thread` | GetThread |
| `toolConnections` | ListToolConnections |
| `tools` | ListBotTools |
| `typing` | ChatSettings |
| `undoTurn` | RestoreMessage |
| `unwatch` | Subscription cancellation |
| `updateBot` | SaveBot |
| `uploadProjectFile` | ChooseFile |
| `usage` | GetRunUsage |
| `voiceOptions` | GetVoiceOptions |
| `waiting` | ListWaiting |
| `watch` | WatchRun |
