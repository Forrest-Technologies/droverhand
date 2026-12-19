# Pilot gateway inventory

Use these 92 action names to check migration coverage in #1839. The second column identifies a starting point in the pilot dispatch code or [managed client](../src/Drover.Client/). A single action can transform data, use several requests or stay local. These names are internal to the pilot. Never generate HTTP paths from them.

`createApiTransport` registers all 92 pilot actions. The [inventory test](tests/api-client.test.mjs) checks for missing or duplicate registrations and rejects unknown actions before network access. The count includes local operations such as typing preferences. File selection, uploads and exports also depend on host file and binary transfer support.

Additional editor and notification actions sit outside this inventory. The [editor audit](bot-editor-react-audit.md) tracks which controls a person can reach. Registration alone does not verify a screen, device or live server round trip. Default native bundles use the Apple and Android live entries. `index.js` remains the rollback pilot entry and still uses `pilotRequest`.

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
