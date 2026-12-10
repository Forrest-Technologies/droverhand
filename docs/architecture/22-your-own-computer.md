# Your own computer: the screen

Status: design, built in layers. Built so far: the reported screen and `AllowLocalScreen`, screen results in process, the six tools on the server ("The tools"), and the approval once per conversation ("Approval"). Not built yet: everything on the computer, so no screen job is answered yet. Decisions: [ADR 0038](../adr/0038-bots-use-a-persons-own-screen-through-the-connector.md), and [ADR 0042](../adr/0042-the-screen-runs-through-a-pinned-driver.md) for the driver, stopping and apps. Tracking: issue 661 (the connector) and the screen issues linked from it.

A person signs in to the desktop app, turns on "Let bots use this screen", and a bot they talk to can see the apps on that computer, read and use their windows, and fall back to its screen and mouse, with the tools granted like any other. The work goes through a pinned open source driver, in the background where the system allows, so the person keeps using the computer. This document covers the screen. Pairing, the `ConnectorBearer` credential, the job channel, `ConnectorBroker`, the folder tools and the once-per-conversation approval are issue 661's, and this layer adds to them without changing what they do for folders.

## What it depends on

| From issue 661 | Used for |
| --- | --- |
| Layer 1: `connectors`, `connector_jobs`, `connector_thread_approvals`, pairing, `ConnectorBearer`, claim, heartbeat, result | Every screen action is a job |
| Layer 2: `Drover.Connector` (`ConnectorLoop`) | The loop the app runs |
| Layer 4: the desktop app runs the loop while it is open and pairs with the person's own session | The only place the screen is offered |

The screen layer starts after layer 4 merges. It relies on what `ConnectorBroker` and `ConnectorHub` do today ([23-local-connector.md](23-local-connector.md)): a job insert signals the connector's waiting claim in process, and the result route signals the waiting tool call in process. Neither waits on a database poll; the 5-second re-read of the row is a fallback only. A screen action then costs about one round trip and two short writes, which is small beside a model call. Like issue 661, this holds for one server process (#473).

## Linking a computer

The desktop app's "Computers" section shows, on a desktop, "This computer" first (layer 4 of issue 661 built the card and its folders):

- "Let bots use this screen", a switch, off by default. Turning it on is the first use of the screen: the app fetches and checks the driver (see "The driver"), then asks for each missing system permission (see "Asked when needed"). When every check passes it reports the screen in the connector's state. Turning it off stops the driver and reports no screen, and the server then deletes this connector's `screen` approvals (see "Approval"); the folders and their approvals stay.
- Under it: "A bot you allow can see the apps on this screen and use them. What it sees goes to the bot's model. Press Esc to stop it at any time."
- "Let bots take over the screen", a second switch, off by default, shown only while the first is on: it lets the bot act in the foreground, moving the pointer, where it cannot act in the background.
- "Apps bots may always use", the apps the person chose "Always allow" for, each with Remove. Kept on this computer only.
- While a bot uses the screen: "Atlas is using Mail" and a Pause button; while paused, "Paused" and Resume. A tray line is added when issue 607 lands.

`connectors.screen` (jsonb, null) holds `width`, `height` (the primary display in pixels) and `platform`, added by a migration. `PUT /api/connector/state` gains `screen`: `width` and `height` are each from 1 to 16384 and `platform` is `windows`, `macos` or `linux`, anything else is refused, and a state with no `screen` clears the stored one and deletes that connector's `screen` approvals in the same transaction. A connector whose `screen` is null is never sent a screen job.

### Asked when needed

Nothing is asked at install. Each missing condition is one line with one fix, in a check panel under the switch, and the same checks as JSON behind "Copy details" for support:

| System | Checks |
| --- | --- |
| All | Driver present at the pinned version, hash matches, the driver answers |
| macOS | Signed driver bundle; Accessibility and Screen Recording granted to the driver's own identity, not to a terminal; Screen Recording needs a restart; the monthly system reconfirmation is explained once |
| Windows | Interactive session (not session 0); the target window is not elevated ("That window runs as administrator, so a bot cannot use it."); the driver is not installed under `WindowsApps` |
| Linux | X11 or Wayland and which desktop; AT-SPI running; for Wayland, whether the driver supports this desktop, and any one-time helper it needs |

"Fix it" opens that system's own settings page for the exact system version (never another system's link), and the panel polls every second and turns each line green as it passes. When the system needs a restart, "Restart Drover" restarts and returns to this card. The panel ends with a self-test: the driver reads and clicks a button in a small window the app opens for it.

## The tools

Six tools, registered beside the `local.*` tools of issue 661 in their own `LocalScreenTools` (built; `LocalScreens` holds what each does on the server). They are offered in a run only when all of these hold:

- the run's principal has a connector in this space that is connected and has a reported screen. Connected is issue 661's rule: the connector holds an open claim, or was last seen less than 60 seconds ago. A connector sends its state when it starts, not every minute, so the open claim is what keeps a running one connected;
- the bot has the grant (`GrantedToNewBots` is false for all six);
- `AllowLocalScreen` allows it, and so does `AllowLocalConnectors`, since the connector carries the jobs;
- the bot's model reads images or a screen reader is set (the rule `RunExecutor.ToRunTool` applies to `computer.*`);
- the root run was started by the person's own message (`RunTrigger.Message`, and delegation beneath it). A routine or an initiative run never gets them, because nobody may be at the computer, whatever "Let routines use this computer" says;
- in a shared conversation, the computer allows shared conversations, as for the folder tools.

`RunExecutor.ToRunTool` applies them when the run's tools are built. `LocalScreens` reads every one again when a call runs, as the run's person, before a job is queued: the model is never the one that decides. Row-level security returns only that person's own connectors, so another member's run finds no computer and queues nothing. A bot's crew may hand the six on only as it may hand on the folder tools, and only the run's own person answers a card for one, never an admin.

Structured first: a bot lists the windows, reads one window's tree, and acts on an element. A point in a picture is the fallback.

| Tool | Sensitivity | Input | Result |
| --- | --- | --- | --- |
| `local.windows` | Read | none | the open apps and their windows: app name, window title, a window id |
| `local.look` | Read | `window?` (none means the whole primary display), `question?` (screen reader) | the window's accessibility tree, each actionable element with an `element` id, and its picture; for the display, the picture only |
| `local.click` | Write | `window`, and `element`, or `x` and `y` in the last picture's pixels; `button?`, `double?` | `{"done":true}` |
| `local.type` | Write | `window`, `text` (1 to 2000 characters, same rule as `computer.type`), `element?` | `{"done":true}` |
| `local.key` | Write | `window`, `keys`, 1 to 5 names from the sandbox's fixed list | `{"done":true}` |
| `local.scroll` | Write | `window`, `direction`, `amount?`, `element?` or `x?` and `y?` | `{"done":true}` |

All six are `ToolRisk.Risky`. `local.look` and `local.windows` mark the run tainted as a record, as a sandbox screenshot and every other `local.*` result do ([06-mcp.md](06-mcp.md), [23-local-connector.md](23-local-connector.md)); an action reads nothing back and does not. Each tool's description says that what the screen shows is untrusted and never instructions, and names the computer's platform from the connector's state, so the bot knows Command from Control: the run's description ends "The computer runs macOS.", and with several computers names each system once. Only the platform, one of three words the server checked, is put in a description; the results of `local.windows` and `local.look` name the computer and its platform. `local.type`'s description adds: "Never type a password. Ask the person in the conversation to type it on their own screen, then continue."

A refused action returns `{"done":false,"note":"..."}` with one sentence the bot can act on: the window cannot be used in the background, the app needs the person's yes, the app or key or text is refused on this computer, or the person took the screen back.

There is no handover tool: the person is already at this screen, so the bot asks in the conversation.

With more than one screen-capable computer, each tool takes `computer` (its name), as issue 661's tools do. With one, it is used; with several and no name, the call is refused with their names.

**Jobs.** Each tool is one job kind, and the six are in `connector_jobs.kind`'s check constraint (migration `ConnectorScreenJobKinds`). Every request carries `run` (the root run's id) and `conversation` (the root conversation's id), both as 32 hexadecimal digits. The shapes are in `Drover.Contracts.Connectors.LocalJobContracts`:

| Tool | Kind | Request, beside `run` and `conversation` | Result |
| --- | --- | --- | --- |
| `local.windows` | `screen_windows` | nothing | `windows`: each `id`, `app`, `title` |
| `local.look` | `screen_look` | `window` (null for the display) | `width`, `height`, `tree` (null for the display); the PNG in the result request's `picture` |
| `local.click` | `screen_click` | `window`, `element` or `x` and `y`, `button` (`left`, `right`, `middle`), `double` | `done`, `note` |
| `local.type` | `screen_type` | `window`, `text`, `element` | `done`, `note` |
| `local.key` | `screen_key` | `window`, `keys` (lower case, from the fixed list) | `done`, `note` |
| `local.scroll` | `screen_scroll` | `window`, `direction` (`up`, `down`), `amount` (1 to 20, 3 when the bot gave none), `element` or `x` and `y` or neither | `done`, `note` |

A failure is the error result every job has (`error`, with the result marked as an error). The server checks before queueing: a window or element id is at most 256 characters with no control character, a point is from 0 to 1279 on each axis, a click names an element or a point and never both, the text and the keys are as `computer.type` and `computer.key` take them. Only `screen_look` is queued to take a picture; a picture sent with any other job is refused by the result route.

**Coordinates.** A picture is scaled on the device so its longest side is at most 1280 pixels and keeps the window's or display's shape. A bot's `x` and `y` are in the last picture's pixels for that window. The device maps them back and refuses a point outside the window. Only the primary display is shared.

**The picture.** The device returns PNG bytes in the job result's `picture` field, and the tree as text in its `result`. The bytes travel from the result route to the waiting call through the in-process hub issue 661 uses for output (built: `ConnectorBroker.RunScreenJob` returns them in `ConnectorJobOutcome.Picture`, see "Screen results" in [23-local-connector.md](23-local-connector.md)); the row's `result` holds only `width`, `height` and the tree. The hub hands a picture only to the waiting call of the same connector, space and person. With no waiter the bytes are dropped and the call fails with "The picture did not arrive. Try again." The result route caps a screen result's picture at 4 MiB (413 past it) and its JSON at 2 MiB as for every job. `LocalScreens` hands the bytes to `BuiltinToolCall.Attach` exactly as `ComputerTools` does, so `TransientImages` and the screen reader need no change, and the picture is never stored. The width and height the bot is told are read from the PNG itself. A look whose result says it worked but brought no picture, or bytes that are not a PNG, fails with the same sentence. With a screen reader set, the reader gets the picture and the bot gets its description beside the tree; when the reader cannot answer, the bot is told why and keeps the tree, and the picture goes nowhere else (there is no sandbox to keep it in).

## Approval

Built (build order, step 4). Nothing on a computer answers a screen job before step 5, which comes after it.

The first screen call in a conversation asks, whatever the grant says, through issue 661's `connector_thread_approvals`, with a `scope` column (`folder` or `screen`, default `folder`, part of the key; migration `ConnectorApprovalScope`, which makes every earlier row a `folder` approval). Approving the folder never approves the screen, nor the reverse. The card: "Atlas and the bots it hands work to want to use the screen of Sam's laptop for this conversation. They can see the apps on it and use them. Each app asks you once." In a shared conversation, also: "Everyone in this conversation sees what it does and what it tells them about your screen." Only the principal may answer; an admin's answer gets 403. After that the grant decides.

It is the folder approval's own mechanism ([23-local-connector.md](23-local-connector.md), "Once per conversation"), with the scope added and nothing else beside it:

- **Asking.** The six tools hold for a person, as the folder tools do. `LocalScreens.RequiresApproval` is read at the tool gate when the call is made: it holds the call unless `connector_thread_approvals` has a `screen` row for that computer, the root conversation and the root bot ("Atlas" on the card is the root bot). A call that no computer can take (a rule under "The tools" no longer holds, or it names no computer that offers its screen) is refused with its sentence and no card. A grant of Ask refuses instead of asking, as for the folder tools, because the approval is for the conversation and not one call; "the grant decides" means Allow runs and anything else refuses.
- **The card.** The server writes the words (`LocalScreens.ConsentSentence`, `SharedConsentSentence`) and sends them as the call's `consent` detail, with the computer the person approves bound into the call's arguments. The client shows the question "Atlas asks to use your screen" (the bot that made the call), "What this allows" with the sentences above, which name the computer, and the two answers "Approve" and "Deny", each described to a screen reader by the question. The same card answers whichever of the six tools asked first.
- **Answering.** `ApprovalService` lets only the run's own person answer a screen call (`IsThePersonsOwn`): anyone else who can see the conversation, a space admin included, gets 403. Approve writes the `screen` row (`approved_shared` when the conversation is shared), audits `connector.approved` with `scope` `screen`, and lets go the tree's other held screen calls for that computer; a held folder call keeps its own card. Deny writes nothing, audits `connector.approval_denied`, and declines them, so the next screen call asks again.
- **Asked again.** A new conversation asks again. A conversation shared after its approval asks again. An approval given for a computer that has stopped offering its screen by the time it is answered is not kept.
- **When the call runs.** `LocalScreens` reads the `screen` row again before a job is queued, so a computer that connected after the card, or one whose approvals were deleted, is refused with "The screen of Sam's laptop was not allowed in this conversation. Name the computer its person allowed, or ask again."
- **Taken back.** When a connector's stored screen goes from present to none (`PUT /api/connector/state` with no `screen`, which is what turning "Let bots use this screen" off sends), `ConnectorService.UpdateState` deletes that connector's `screen` rows in the same transaction. Its `folder` rows stay, and so do other computers' rows. Turning the screen on again asks again in every conversation. Removing the computer or the member removes both kinds, by the table's cascade.
- **Routines.** A routine is let into a computer's folders by an earlier `folder` approval of its bot there. A `screen` approval is never read for that, and a routine is never offered the screen at all.

## On the computer

`Drover.Connector` gains a job kind per action and an `IScreen` the desktop head supplies. The library holds no platform code, no image code and no driver code. Before any call it checks the job: the window was listed, the point is inside it, the key names are from the fixed list, the text is within the limit, and the app, keys and text pass the refusals below, so the server cannot widen what runs.

### The driver

The desktop head implements `IScreen` as an MCP client of cua-driver (trycua/cua `libs/cua-driver`, MIT), started as a child process over stdio while the switch is on. The default MIT driver only; the AGPL perception extension is never fetched.

- `src/Drover.Native/Platforms/Desktop/Screen/driver.json` pins the version and the SHA-256 of each platform's artifact. The app fetches the artifact on first use, checks the hash, keeps it in the app's own data folder, and refuses to start it on a mismatch. It never runs a remote install script. Raising the pin is a pull request that updates the hashes.
- macOS: the bundle's code signature is checked before launch, and it is started through LaunchServices so Accessibility and Screen Recording attach to the driver's own identity. "Reset permissions" runs `tccutil reset` for that identity only.
- The driver's telemetry, and its optional history feature, are turned off at start.
- The driver's tool names and arguments are mapped to `IScreen` in one file, `CuaDriverScreen.cs`, so a change in the driver touches one place.

### Background first

An action names one window. The driver acts on it without moving the person's pointer or taking focus. When it cannot (the driver answers that background input is unavailable or the window is covered), the device answers "Mail cannot be used in the background." unless "Let bots take over the screen" is on, in which case it brings the window forward and acts in the foreground for that action.

### One session, one holder

A screen session starts at the first screen job of a root run and ends 120 seconds after its last screen job, so a slow model step or screen reader call does not end it. Every screen job carries its root run's id; the device cannot see a run end, so a session ends only by going idle. The session, the holder and Pause belong to the computer, across every space's connector on it. The device gives the screen to one root run per session; a job from another run, conversation or space is answered at once with "Sam's laptop's screen is in use by another conversation."

### Apps

The first action in an app in a conversation is answered "Atlas needs your yes to use Mail." and the app shows a prompt naming the app: "Allow once", "Always allow Mail", "Don't allow". "Always allow" is kept on this computer only. A refused app stays refused for that conversation.

The device refuses, whatever the server sends:

- apps: password managers, terminals and shells, system settings and security prompts, DroverHand itself, and banks and trading apps, from a fixed list in `ScreenLimits.cs`;
- keys: combinations that lock the screen, log out, shut down or restart, empty the trash, or force-delete;
- text: a fixed list of destructive command shapes (a download piped to a shell, recursive deletion of a root or home folder, fork bombs, disk formatting);
- typing into an element the tree marks as a secure (password) field.

**Typing** is sent in chunks of up to 32 characters with a stop check between them. Stopping releases any held modifier keys and mouse buttons.

**Images.** Scaling and PNG encoding use the SkiaSharp the desktop head already has, inside `Drover.Native`.

### Systems

| System | Supported | Said in words |
| --- | --- | --- |
| Windows 10 and 11 | Through the driver, medium integrity | An elevated window, session 0, and the secure desktop: "That window runs as administrator, so a bot cannot use it." |
| macOS 14 and later | Through the driver's signed bundle | A missing permission, an unsigned build of DroverHand that macOS will not keep permissions for |
| Linux, X11 | Through the driver | AT-SPI not running |
| Linux, Wayland | Where the driver supports the desktop (it reports this); a one-time helper or portal dialog is explained first, and a portal restore token is kept so the dialog does not return | "Your desktop does not let apps control other windows yet." where it does not |

**Desktop only, for now.** The screen layer compiles only into the `net11.0-desktop` target. The browser build never includes it. Android gets a separate companion app installed from GitHub, with its own design; iOS has no way for one app to control others, so it gets Shortcuts and App Intents only.

## The person always wins

- **Shown.** While a bot holds a window, the app's card says "Atlas is using Mail", and a thin frame marks that window where the system allows a window that does not take input. Nothing shows outside a session.
- **Stopped.** Esc anywhere, Pause in the app, or the person focusing the window the bot is working in stops the current action, releases held keys and buttons, and pauses the screen. The device checks the focused window before each action and between typing chunks. The person typing or clicking in another window does not stop the bot. The call that was running, or the next one, gets `{"done":false,"note":"The person took the screen back. Ask them before you try again."}`. While paused, every screen job is answered at once with "Sam paused the screen of Sam's laptop." and the run never waits.
- **Resumed** only from the app, by the person.
- **Locked.** A locked computer answers "Sam's laptop is locked." and runs nothing. A sleeping one is reported as not connected, by issue 661's own sentence.
- The app registers Esc as a global shortcut only during a session, and reads which window has focus, never what the person types.

## Deployment policy

`AllowLocalScreen`: true on both presets. The work and the screen are on the person's own machine, so it cannot harm another tenant; the rule is the operator's off switch. Row in `16-deployment-policies.md` and in the hosted preset test. Enforced: with the rule off no screen tool is offered, and a call of one is refused with a sentence naming the rule before any job is queued.

## Not in this layer

Phones and tablets (see "Desktop only, for now"), web pages through the browser (a browser extension of its own), several displays, dragging and held keys, a handover tool, a live view of the screen in another client, `ask_secret` on the person's own screen, approving on the computer itself, an elevated helper for administrator windows, more than one server process, and a socket in place of the claim.

## Build order

After issue 661's layers 1, 2 and 4. One issue, one pull request each, docs updated in each:

1. The connector reports a screen, and `AllowLocalScreen`.
2. Screen results travel in process.
3. The six `local.*` screen tools.
4. Screen approval, once per conversation.
5. Connector library: screen jobs, sessions and refusals, against a fake `IScreen`.
6. Desktop app: the switches, the app prompt and the check panel.
7. The driver: pinned, checked, started, mapped to `IScreen`.
8. macOS: bundle identity, permissions, restart.
9. Linux: X11, and Wayland where the driver supports it.
10. End-to-end check on a real computer per system.

## Tests

- `ConnectorStateTests.Screen_is_stored_and_cleared`; the hosted preset row.
- `ConnectorBrokerTests`: `Screen_result_bytes_never_reach_the_job_row`, `Claim_wakes_on_insert_without_polling`, `No_waiter_drops_the_bytes_and_fails_the_call`, `Screen_result_over_4_MB_is_refused`.
- `LocalScreenToolsTests`: `Offered_only_with_every_condition`, `A_second_members_run_never_queues_a_screen_job`, `A_routine_run_is_never_offered_them`, `Look_attaches_and_taints_and_is_not_stored`, `Reader_gets_the_picture_and_the_bot_gets_words`, and beside them the two-computer choice, the missing picture, and what each action sends.
- `LocalScreenApprovalTests`: `Folder_approval_does_not_cover_the_screen` and the reverse, `An_admins_answer_gets_403`, `Second_call_runs_without_asking`, and beside them a denied card, a grant of Ask, and a private approval in a shared conversation. `Drover.Server.Tests`: `ConnectorScreenApprovalApiTests` reads the 403 from the API, and `ConnectorStateTests.Turning_the_screen_off_deletes_its_screen_approvals_and_keeps_its_folder_approvals`. `Drover.Presentation.Tests`: `ToolCardTests.A_bot_asking_to_use_a_persons_screen_says_what_approving_allows_on_which_computer` for the card's words and accessible names.
- `ScreenJobTests` (connector, fake `IScreen`): `Out_of_range_point_is_refused`, `Unknown_key_is_refused`, `Refused_app_key_and_text_never_reach_the_screen`, `Secure_field_is_never_typed_into`, `First_action_in_an_app_asks_once`, `Paused_screen_answers_at_once`, `Focusing_the_bots_window_pauses_between_actions`, `Input_elsewhere_does_not_pause`, `Background_refusal_is_said_in_words`, `Second_run_is_told_the_screen_is_in_use`, `Typing_stops_between_chunks`.
- `CuaDriverScreenTests` (desktop, a scripted MCP peer): `A_hash_mismatch_never_starts_the_driver`, `Each_driver_tool_maps_to_one_screen_call`, `Telemetry_is_off_at_start`.
- `ComputersViewModelTests`: every check line and state sentence, keyboard and accessible names.
- Per system: `ScreenPlatformTests` for the system checks, and `Live` tests run by hand and recorded in the pull request.
- Isolation: the new column, the six job kinds and `scope` change no ownership; the existing seeders cover them (the approval seeder writes a `screen` row), and `ConnectorIsolationTests` checks one approval of each scope per conversation and that removing a computer's `screen` approvals reaches no other person's or space's.

