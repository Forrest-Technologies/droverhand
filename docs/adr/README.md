# Architecture decision records

One short file per decision that would be expensive to reverse or that an agent would otherwise re-litigate. The design itself lives in [`docs/architecture`](../architecture/README.md); an ADR records that a choice was made, what the alternatives were, and what would reopen it.

## Rules

- File name: `NNNN-short-title.md`, numbered in order. Copy [`0000-template.md`](0000-template.md).
- Status is `Accepted` or `Superseded by NNNN`. There is no draft status: the pull request is the proposal, and merging it is the decision.
- An ADR is never edited to change its decision. Write a new one and mark the old one superseded.
- Keep it under a page. Link to the architecture section for detail.
- Implementation progress does not belong here. That is what issues are for.
- A pull request that goes against an accepted ADR must add the ADR that supersedes it.

## Index

| # | Decision | Status |
| --- | --- | --- |
| [0001](0001-build-on-agent-framework-in-one-project.md) | Build on Microsoft Agent Framework fully, inside one project | Superseded by 0055 and 0058 |
| [0002](0002-isolation-in-postgresql.md) | Isolate users and groups with PostgreSQL row-level security | Accepted; mechanism in 0056 |
| [0003](0003-one-data-path-for-all-clients.md) | One data path for every client: JSON API and Server-Sent Events | Accepted |
| [0004](0004-runs-are-durable-jobs.md) | A run is a durable job with a gapless event log | Accepted |
| [0005](0005-grants-narrow-down-the-tree.md) | Tool grants are per bot and per tool, narrow down the bot tree, and are enforced outside the model | Accepted |
| [0006](0006-credentials-belong-to-users-or-spaces.md) | Tool and model credentials belong to a user or a space, never to a bot | Accepted |
| [0007](0007-mcp-both-generations-stateless-preferred.md) | Support both MCP protocol generations and prefer stateless | Accepted |
| [0008](0008-own-ui-components.md) | DroverHand's own UI components on plain CSS tokens | Accepted |
| [0009](0009-build-from-source-no-images.md) | Deploy with compose files that build from source; publish no images | Accepted |
| [0010](0010-issues-are-the-source-of-truth.md) | GitHub Issues are the source of truth for work | Accepted |
| [0011](0011-repositories-and-services.md) | Repositories store and retrieve; services hold business logic | Superseded by 0056 and 0058 |
| [0012](0012-deployment-policy-presets.md) | Hosted-service behavior is a deployment policy preset, not a fork | Accepted |
| [0013](0013-track-the-newest-generally-available-dotnet.md) | Track the newest generally available .NET once MAUI supports it | Superseded by 0055 and 0058 |
| [0014](0014-android-preview-session.md) | Use the existing server session in the Android preview | Accepted for the initial preview |
| [0015](0015-one-native-client.md) | One native client for web, Android, and desktop | Superseded by 0053 and 0058 |
| [0016](0016-projects-group-conversations-and-share-context.md) | Projects group conversations and share instructions and files | Accepted |
| [0017](0017-preview-untrusted-files-by-type.md) | Preview untrusted files by type | Accepted |
| [0018](0018-chat-channel-trust-boundaries.md) | Trust boundaries for chat channels | Accepted |
| [0019](0019-rooms-are-the-leads-conversation.md) | A room is the lead's conversation | Accepted |
| [0020](0020-a-family-of-themes.md) | The look is a family of themes, with Night Yard as the default | Proposed in its pull request; superseded in part by 0021 |
| [0021](0021-front-office-black-and-accents.md) | Front Office is the default, every theme has a black mode, and a person chooses their accent | Proposed in its pull request; superseded in part by 0022 |
| [0022](0022-live-line-goes-around-the-frame-in-the-accent.md) | The line of live work goes around its frame, in the person's accent | Proposed in its pull request; superseded by 0030 |
| [0023](0023-extensions-add-what-a-space-can-pick-up.md) | An extension adds what a space can pick up; a bot is shared as its own file | Proposed in its pull request |
| [0024](0024-providers-are-compiled-in-adapters.md) | Providers are compiled-in adapters, never loaded at run time | Superseded in part by 0055 and 0058 |
| [0025](0025-a-call-hands-its-work-to-a-run.md) | A live call hands its work to a run: the bot answers, the voice speaks | Proposed in its pull request; superseded in part by 0059 |
| [0026](0026-a-decision-model-may-judge-a-rule.md) | A decision model may judge a rule written as a sentence, and the judgment only narrows | Proposed in its pull request |
| [0027](0027-bot-messages-return-replies.md) | Bots can request replies within a space | Accepted |
| [0028](0028-admins-grant-connected-tools-directly.md) | Space admins can grant connected tools directly | Accepted |
| [0029](0029-copilot-registered-oauth-model-client.md) | Copilot sign-in uses a registered GitHub OAuth app; chat stays a DroverHand model client | Proposed in its pull request |
| [0030](0030-liveness-is-a-trail-a-ticker-and-a-live-edge.md) | A working bot shows its work as a trail, a ticker and a live edge, as a person chooses | Proposed in its pull request; supersedes 0022 |
| [0031](0031-git-access-through-a-host-app-and-per-command-tokens.md) | Bots reach git through the operator's host app, with a narrowed token per command | Proposed in its pull request; a token is added as an option by 0032 |
| [0032](0032-git-accounts-may-use-a-personal-access-token.md) | A git account may be reached with a personal access token | Proposed in its pull request; extends 0031; amended by 0033 |
| [0033](0033-a-git-token-is-private-to-its-person-on-a-shared-server.md) | A git token is private to its person on a shared server | Proposed in its pull request; amends 0032 |
| [0034](0034-front-office-control-corners.md) | Front Office uses smaller control corners | Superseded by 0036 |
| [0035](0035-chat-interruptions-and-routine-destinations.md) | Chat waits for three kinds of human input | Proposed |
| [0036](0036-surfaces-by-fill-and-a-derived-control-edge.md) | Surfaces are told apart by fill, and controls get a derived edge | Proposed in its pull request; supersedes the control radius of 0034 |
| [0037](0037-external-agent-runtime-boundaries.md) | Govern external agent runtimes behind the run boundary | Accepted |
| [0038](0038-bots-use-a-persons-own-screen-through-the-connector.md) | Bots use a person's own screen through the desktop app's connector | Proposed; driver, stopping and apps superseded by 0042 |
| [0039](0039-a-connector-on-a-persons-own-computer.md) | A connector on a person's own computer uses outbound polling and its own bearer scheme | Accepted |
| [0040](0040-claude-plan-through-the-official-cli.md) | The Claude plan runs the official Claude Code command line tool in a separate runner | Proposed in its pull request; supersedes part of 0037 |
| [0041](0041-focus-and-running-frames-take-no-accent.md) | Focus and running frames take no accent color | Proposed in its pull request; supersedes part of 0030 |
| [0042](0042-the-screen-runs-through-a-pinned-driver.md) | The screen runs through a pinned open source driver, structured first, in the background | Proposed in its pull request; supersedes part of 0038 |
| [0043](0043-a-person-may-loosen-the-screens-safeguards.md) | A person may loosen the screen's safeguards on their own computer | Proposed in its pull request; supersedes part of 0042 |
| [0044](0044-an-android-companion-offers-the-phones-screen.md) | An Android companion app offers the phone's screen, as a connector of its own | Proposed in its pull request; supersedes, for Android, the "phones never" line of 0038 |
| [0045](0045-share-the-android-release-signing-key.md) | The main app and companion share the Android release signing key | Proposed in its pull request; supersedes the signing-key choice in 0044 |
| [0046](0046-a-phone-asks-once-before-a-bot-takes-it-over.md) | A phone asks once per conversation before a bot takes it over, and a screen is held by a conversation | Accepted; supersedes the per-app question on a phone in 0044 and the root-run holder in 0038 |
| [0047](0047-a-phone-offers-one-folder-chosen-in-the-system-picker.md) | A phone offers one folder, chosen in Android's own folder picker, and no shell | Proposed in its pull request; amends 0044 ("no folders") |
| [0048](0048-optional-workspace-textures.md) | Optional workspace textures can move gently on this device | Proposed, amends 0020 |
| [0049](0049-a-browser-pairs-as-a-connector.md) | A browser profile pairs as a connector | Proposed in its pull request, extends 0039 |
| [0050](0050-a-decision-model-may-pick-screen-actions-from-a-plan.md) | A decision model may pick screen actions from a bot's plan, and every action still passes the tool gate | Proposed in its pull request; amends 0026 |
| [0051](0051-a-batch-of-screen-actions-is-gated-before-it-is-sent.md) | A batch of screen actions is gated before it is sent, and the device runs it without asking again | Proposed in its pull request; amends 0050 |
| [0052](0052-a-decision-model-may-choose-which-screen-lines-go-back-to-the-bot.md) | A decision model may choose which screen lines go back to the bot | Proposed in its pull request; amends 0050 |
| [0053](0053-shared-react-client.md) | Shared React client and versioned HTTP contract | Accepted; Uno coexistence clause superseded by 0058 |
| [0054](0054-expo-push-is-an-opt-in-channel-for-independent-servers.md) | Expo push is an opt-in channel for independent servers | Accepted |
| [0055](0055-the-server-is-written-in-python.md) | The server is written in Python, on the same wire contract, schema and agent framework | Accepted; coexistence clause superseded by 0058 |
| [0056](0056-the-python-server-writes-its-own-sql-in-the-tenant-scope.md) | The Python server writes its own SQL in the tenant scope, on the schema Drover.Data made | Accepted |
| [0057](0057-compose-runs-the-python-server-and-upgrades-dotnet-installs.md) | compose.yaml runs the Python server and upgrades a .NET install in place | Accepted |
| [0058](0058-droverhand-is-react-clients-and-a-python-server.md) | DroverHand is React clients and a Python server | Accepted; supersedes 0001, 0011, 0013, 0015, 0024, and coexistence clauses of 0053 and 0055 |
| [0059](0059-every-live-model-hands-its-work-to-a-run.md) | Every live model hands its work to a run | Accepted; supersedes in part 0025 |
| [0060](0060-the-fast-lane-may-try-its-best-guess.md) | The fast lane may try its best guess before it goes back to the bot | Proposed in its pull request; amends 0050 |
| [0061](0061-quiet-workspace.md) | Front Office opens on conversations | Proposed for review. Supersedes the presentation choices in parts of 0021 and 0036 |
| [0062](0062-a-skill-is-a-skill-md-file.md) | A skill is a SKILL.md file, loaded through DroverHand's own tool | Proposed in its pull request; amends 0023 |
| [0063](0063-windows-gets-a-native-app-with-desktop-control.md) | Windows gets a native app with desktop control inside it | Accepted; amends 0058, extends 0038, 0042 and 0053 |
| [0064](0064-the-mac-app-controls-the-computer-itself.md) | The Mac app controls the computer itself | Accepted; amends 0042, extends 0063 |
| [0065](0065-linux-gets-a-native-app-with-desktop-control.md) | Linux gets a native app with desktop control inside it | Accepted; amends 0058, extends 0053, 0063 and 0064 |
| [0067](0067-your-chats-run-on-a-hidden-bot.md) | A person's own chats run on one hidden bot per space | Accepted; amends 0061 |
| [0068](0068-one-lead-for-each-person.md) | One bot leads for each person, and their bots share what they know | Accepted in the Wave 67 plan |
| [0069](0069-a-quiet-routine-reports-in-the-main-conversation.md) | A quiet routine reports in the main conversation | Proposed in its pull request, amends 0035 |
| [0070](0070-a-quiet-routines-card-is-answered-in-the-main-conversation.md) | A quiet routine's card is answered in the main conversation | Proposed in its pull request, amends 0069 |
| [0071](0071-an-approval-for-fifteen-minutes-outlasts-the-screen-it-was-given-for.md) | An approval for fifteen minutes outlasts the screen it was given for | Accepted; extends 0063 and 0064 |
| [0072](0072-mem0-is-the-memory-service-that-ships.md) | Mem0 is the memory service that ships | Accepted in the Wave 67 plan |
| [0073](0073-optional-project-boards.md) | A project can have one shared board | Superseded by 0077 |
| [0074](0074-board-run-ownership.md) | Board work uses ordinary runs | Accepted |
| [0075](0075-repository-events.md) | Compiled forge adapters supply repository events | Accepted |
| [0076](0076-the-direct-android-apk-is-signed-with-the-play-upload-key.md) | The direct Android APK is signed with the Play upload key | Accepted; supplements 0045 |
| [0077](0077-project-board-is-the-four-column-plan.md) | The project board is the four-column plan | Accepted; extends 0016; supersedes 0073; upholds 0010 |
| [0078](0078-dedicated-project-book-repo-identity-and-async-proposals.md) | A project owns a dedicated Book, repository identity stays separate from event binding, and crew proposals stay private until accepted | Accepted; amends 0016 narrowly for member-editable Book pages; extends 0074 and 0075; upholds 0032 and 0033 |
| [0079](0079-external-build-agents-protocol-and-boundaries.md) | External build agents run behind DroverHand's protocol, outside the bot-runtime boundary | Accepted; delineates from 0037; upholds 0002, 0006, 0040, 0056, and 0074 |
| [0080](0080-cross-space-focus-and-client-merged-portfolio.md) | Cross-space focus is user-owned, and All-spaces Portfolio is merged in the client | Accepted; upholds 0002, 0003, and 0056 |
| [0081](0081-projects-hub-visual-departures-from-design-md.md) | Projects may use two narrow visual departures from DESIGN.md | Accepted; narrow exception to DESIGN.md and 0061 |
