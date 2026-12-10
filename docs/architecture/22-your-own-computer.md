# Your own computer: the screen

Status: design, built in layers. Built so far: the reported screen and `AllowLocalScreen`, screen results in process, the six tools on the server ("The tools"), the approval once per conversation ("Approval"), and the connector library's screen jobs against an `IScreen` ("On the computer": the checks, the session and its holder, Pause, background first, typing in pieces, and "Apps": the per-app yes and the device's own refusals of apps, keys and text), and the desktop app's side ("In the desktop app": the two switches, Pause and Resume, the apps always allowed, the prompt for an app, and each state's sentence), and the driver on Windows ("The driver": the pin, the fetch and the check before every start, the child process and its environment, the one file that maps its tools, Esc as the stop key, and the Windows checks), and the check panel ("Asked when needed": one line a check, one fix for a line the app can put right, "Copy details", the watch that asks again every second, "Restart Drover", and the self-test). Not built yet: the macOS and Linux checks, so on those two systems the product still shows nothing about the screen in the card, no connector reports a screen, and each screen job is answered "This computer does not offer its screen. Its person can turn on "Let bots use this screen" in the desktop app there." The driver has not been run against a real Windows desktop from this repository's tests: they run a stand-in child that speaks the same protocol, and step 10 of the build order is the check on a real computer. Decisions: [ADR 0038](../adr/0038-bots-use-a-persons-own-screen-through-the-connector.md), and [ADR 0042](../adr/0042-the-screen-runs-through-a-pinned-driver.md) for the driver, stopping and apps. Tracking: issue 661 (the connector) and the screen issues linked from it.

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
- Under it: "A bot you allow can see the apps on this screen and use them. What it sees goes to the bot's model. To stop it, press Esc, press Pause here, or click into the window it is using."
- "Let bots take over the screen", a second switch, off by default, shown only while the first is on: it lets the bot act in the foreground, moving the pointer, where it cannot act in the background.
- "Apps bots may always use", the apps the person chose "Always allow" for, each with Remove. Kept on this computer only.
- "Advanced", closed until opened, shown while "Let bots use this screen" is on. Closed, it says "Every safeguard is on" or how many are off ("2 safeguards are off"). Open, it holds four switches, each off by default, each with one sentence of what it risks ([ADR 0043](../adr/0043-a-person-may-loosen-the-screens-safeguards.md)).
- While a bot uses the screen: "Atlas is using Mail" and a Pause button; while paused, "Paused" and Resume. A tray line is added when issue 607 lands.

### In the desktop app (built)

The card's screen part has one job: turn your computer's screen on for bots, see when a bot is using it, and stop it. `ComputersViewModel` renders what `IThisComputer.Screen` reports (`ThisScreenState`) and sends the person's intent back; `ComputersPage` draws it under the folders and their two switches, and only while the computer is paired in the space on the screen.

- **The seam.** `IScreenSource` (`Drover.Native/Platforms/Desktop/Screen`) is what the driver implements (`DriverScreenSource`): `Check` answers a `ScreenReport`, the list of check lines the system came to (`ScreenCheck`: which check, and what it found), from which `ScreenReadiness` is worked out and never kept beside it (ready, a missing permission, a restart needed, an unsigned build, a desktop that is not supported, a session with no desktop, a folder Windows will not start the driver from, or no screen in this build); `Request` is the one call that may make the system ask the person for something, and it is made only when the person turns the switch on; `Fix` does the one thing the app can do about a line (open the system's settings page for it); `Start` gives the `IScreen` and is handed the function a stop key calls, `EscStops` says whether Esc can be registered, and `Hold` is told when a bot holds the screen, which is the only time the key is registered. On macOS and Linux, whose checks are not built, the source answers "not in this build", and the card then shows no screen switch at all, because a switch that could never be turned would be a control that does nothing. A sample screen exists only in the tests and in the check build of the app (`SampleScreenSource`).
- **One screen for the computer.** `DesktopScreen` owns the switches, the apps always allowed, the questions waiting for an answer, and the one `ScreenJobs` of the process. `DesktopConnector` hands that same `ScreenJobs` to every space's `ConnectorLoop`, so one bot holds the screen at a time across spaces and Pause stops them all. A change of what is offered (the switch, or what the system says) starts every running connector again, so each sends its state with the screen or without it; turning the switch off does that before the screen is let go, and the server then deletes the `screen` approvals.
- **Where the switches are kept.** Both switches belong to the computer, not to one space. They are kept in the app's `ISecureStorage` under `drover.connector.screen` with the id of the person who set them, so another person who signs in on the same computer starts with both off. They are read when that person signs in and when the app opens. "Apps bots may always use" is the `AllowedApps` file `Drover/Screen/allowed-apps.json` in the app's own data folder.
- **The states and their sentences.**

| State | What the card shows |
| --- | --- |
| No screen in this build | Nothing about the screen |
| Off | The switch, off, and the sentence under it |
| On | The switch, on, the sentence, and "Let bots take over the screen" with "A bot can then act in the foreground, moving the pointer, where it cannot act in the background." |
| On, a check has not passed | The switch stays on, no screen is reported, and "Checks" opens on the lines: each says what it found and, where the app can put it right, has one button ("Asked when needed") |
| An unsigned build on macOS | The switch cannot be turned, and "Checks" says why: "This is an unsigned build of Drover, and macOS will not keep the screen's permissions for it. Install a signed build to let bots use this screen." |
| A desktop that is not supported | The switch cannot be turned, and "Checks" says why: "Your desktop does not let apps control other windows yet." |
| Windows shows this session no desktop | The switch cannot be turned, and "Checks" says why: "Drover is running where Windows shows no desktop, as a service does, so there is no screen for a bot to use. Open Drover from your own desktop." |
| The driver's folder is under `WindowsApps` | The switch cannot be turned, and "Checks" says why: "Windows will not start Drover's screen driver from the folder this install keeps it in. Install Drover with its own installer to let bots use this screen." |
| The screen is being made ready | The driver's line of "Checks" says "Getting this screen ready. The first time, Drover downloads its screen driver." with "Checking", until the driver answers |
| The driver could not be downloaded | The driver's line: "The screen driver could not be downloaded. Check this computer's connection, then try again." and "Try again" |
| The driver here is not the pinned file | The driver's line: "The screen driver on this computer is not the file Drover expects, so it was not started and the file was removed. Try again to fetch it." and "Try again" |
| The screen did not start | The driver's line: "This computer's screen could not be started." and "Try again". What the driver said goes to the log as its kind only. A start that failed is not tried again until the person asks. |
| A bot holds it | "Atlas is using Mail" ("Atlas is using this screen" before it acts in an app) and Pause |
| Paused | "Paused" and Resume, in the place Pause was |

  The system is asked again each time the Computers screen opens, each time the switch is turned, and every second while the card is open and a line has not passed. "Apps bots may always use" and its rows show whenever the list has an app, with the switch on or off, so an app can be removed at any time.
- **The sentence under the switch** ends "To stop it, press Esc, press Pause here, or click into the window it is using." only when the screen source can register Esc (`EscStops`). Otherwise it ends "To stop it, press Pause here or click into the window it is using.", which is what the check build shows and what a computer shows where the system would not give the app the key (see "The person always wins").
- **The prompt.** `ScreenAppPrompt` is a dialog the shell holds over every screen, so the question reaches the person wherever they are in the app: "Atlas needs your yes to use Mail." as its title, then "Allow once lasts for this conversation until you close Drover. Always allow is kept on this computer, and you can remove it under Computers.", then "Don't allow", "Always allow Mail" and "Allow once", one to a line. The focus starts on "Don't allow". Closing it (Close, Escape, Back) answers nothing: nothing is allowed and the bot's next action in that app asks again. Questions wait in the order they were asked, one shown at a time, and turning the screen off drops them.
- **Whose name.** A screen job carries `bot`, and the server fills it with the name of the root run's bot: the bot the person talks to, whichever bot beneath it made the call. That is the bot the conversation's approval and each app's yes are given to ("Atlas and the bots it hands work to"), and the run that holds the session is the root run, so the card, the prompt and the bot's own sentence all say the same name. The approval card's question ("Atlas asks to use your screen") is the one place that names the bot that made the call, as every approval card does; its sentence under "What this allows" names the root bot. On the device the name is display text and nothing else: control and format characters are dropped, white space is collapsed, it is cut at 80 characters, and a job with none says "A bot".

`connectors.screen` (jsonb, null) holds `width`, `height` (the primary display in pixels) and `platform`, added by a migration. `PUT /api/connector/state` gains `screen`: `width` and `height` are each from 1 to 16384 and `platform` is `windows`, `macos` or `linux`, anything else is refused, and a state with no `screen` clears the stored one and deletes that connector's `screen` approvals in the same transaction. A connector whose `screen` is null is never sent a screen job.

### Asked when needed

Nothing is asked at install. Each missing condition is one line with one fix, in a check panel under the switch, and the same checks as JSON behind "Copy details" for support:

| System | Checks |
| --- | --- |
| All | Driver present at the pinned version, hash matches, the driver answers |
| macOS | Signed driver bundle; Accessibility and Screen Recording granted to the driver's own identity, not to a terminal; Screen Recording needs a restart; the monthly system reconfirmation is explained once |
| Windows | Interactive session (not session 0); the target window is not elevated ("That window runs as administrator, so a bot cannot use it."); the driver is not installed under `WindowsApps` |
| Linux | X11 or Wayland and which desktop; AT-SPI running; for Wayland, whether the driver supports this desktop, and any one-time helper it needs |

A line's button opens that system's own settings page for the exact system version (never another system's link), and the panel polls every second and marks each line "Passed" as it passes. When the system needs a restart, "Restart Drover" restarts and returns to this card. The panel ends with a self-test: the driver reads and clicks a button in a small window the app opens for it.

**As built.** The panel is the fold "Checks" under the switch (`ScreenCheckPanel` in `Drover.Presentation`, drawn by `ComputersPage`). It is listed once the person turned the switch on, and where the switch cannot be turned, to say why; before that nothing is listed and nothing is asked of the system's permission prompts, because `IScreenSource.Request` is called only from the switch.

- **One list, two faces.** `ThisScreenState.Checks` is the list: the system's lines from `IScreenSource.Check`, then the driver's line, which `DesktopScreen` works out from its own state ("Not checked yet" until the other lines pass, "Checking" while the driver is fetched, hashed and started, "Passed" once it answers, "Not passed" with the reason). The rows a person reads and the JSON behind "Copy details" are both made from that list by `ScreenCheckPanel`, so they cannot disagree. The JSON holds `status` (`ok`, `degraded`, or `driver_unreachable`), `system`, `allowed`, one entry for each line (`check`, `result`, `passed`, and `says`, the sentence the person saw) and `selfTest`. It holds no path, no name of an app and nothing the driver wrote.
- **A line.** One sentence, its state in words in a `Badge` ("Passed", "Not passed", "Checking", "Not checked yet"), and under it at most one button, named for what it does: "Try again", "Restart Drover", "Open Accessibility settings", "Open Screen Recording settings", "Turn on accessibility". A finding only the person can change (an unsigned build, a desktop that is not supported) has a sentence and no button.
- **Closed and open.** Closed, the fold says "Every check passes", how many have not ("2 checks have not passed"), or "Checking" while the driver is being made ready, so a failing line is never out of sight. A line that waits for the others is not counted as failed. The page opens it when a line stops passing; a person may close it again.
- **The settings page.** `ScreenFixLinks` holds the table of system, version and page. A fix with no row opens nothing, and the line's sentence names the place in words. Windows has no row: none of its checks is put right in a settings page.
- **Polling.** While the card is open and a line has not passed, `ComputersViewModel` asks `CheckScreen` every second (`ScreenCheckEvery`); it asks nothing while every line passed, while no line is shown, or after the card was left. A check reads the system and starts nothing; `DesktopScreen.Check` changes nothing and tells nobody when the lines came out the same.
- **Restart.** `AppRestart` leaves a marker file beside the app's own screen data, starts the app again (on macOS a new instance of its bundle, elsewhere the program with the arguments it was given) through `LocalProcess.StartDetached`, and closes the window. At start the marker is read once and the app opens on Computers.
- **The self-test.** "Test this screen" is offered once every line passed and no bot holds the screen. `ScreenTest` runs against the `IScreen` directly, because the screen jobs never let a bot into the app's own windows: the app opens a 320 by 320 window ("DroverHand screen test") whose one button fills it, the screen lists the windows until it finds that title, captures it, clicks the button by its element where the window's tree names one and in the middle of the picture where it does not, in the background first and in the foreground if the driver says it must, and waits for the click to arrive. Twenty seconds without it is a failed test. The result is one sentence under the button; the picture and the tree are dropped, and nothing is sent anywhere.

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

**Jobs.** Each tool is one job kind, and the six are in `connector_jobs.kind`'s check constraint (migration `ConnectorScreenJobKinds`). Every request carries `run` (the root run's id) and `conversation` (the root conversation's id), both as 32 hexadecimal digits, and `bot` (the root bot's name, optional, shown to the person on the computer and never read for a decision; see "In the desktop app"). The shapes are in `Drover.Contracts.Connectors.LocalJobContracts`:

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

### The library (built)

`ScreenJobs` does every screen job on a computer. The host makes one and hands it to each space's `ConnectorLoop`; a loop given none reports no screen and answers each screen job with the sentence in the status line above. A loop given one reports `IScreen.Size` and its own system as `screen` in its state. A screen job marked unattended is refused whatever "Let routines use this computer" says: "A routine cannot use this computer's screen, because nobody may be at the computer."

`IScreen` is what the desktop head implements:

| Member | What it does |
| --- | --- |
| `Size` | The primary display in pixels, for the reported state |
| `Locked` | True while the computer is locked |
| `Windows` | The open windows: id, app, title, and what the system calls the app (see "Apps") |
| `Focused` | The id of the window that has focus, never what is typed |
| `Capture(window)` | A PNG of the window with its tree as text, or of the display with no tree; with the picture's width and height |
| `Field(window, element)` | Whether typing would land in an open field, a secure one, or one the system cannot describe: the element named, or with none the one that has the keyboard. Read from the system now, not from an earlier tree |
| `Click`, `Type`, `Key`, `Scroll` | One action on one window, each told whether to act in the background or the foreground, each answering done or "not in the background" |
| `Release` | Lets go of every held modifier key and mouse button |

A point handed to `IScreen` is in the pixels of the last picture it returned of that window; mapping it to the window is the head's, beside its scaling.

**Checked before `IScreen` is touched**, in this order, each refused with one sentence:

- the job has its `run` and `conversation`, each 32 hexadecimal digits;
- the screen is not paused, and the session is this run's (below);
- the job is of the shape its kind has, and the window is in the last list `screen_windows` returned in this session. A look at the whole display names none;
- the window's app is not one no bot is let into ("Apps"). This holds for a look at the window as for an action;
- an element or window id is at most 256 characters with no control character; a click names an element or a point and never both; a scroll may name neither;
- a point is inside the last picture this session returned of that window. With no picture of it yet: "Look at that window first: x and y are in the pixels of its last picture.";
- 1 to 5 keys, each in `ScreenKeys.Names` exactly as written (`Drover.Contracts`; a test holds it equal to the sandbox's list);
- the keys hold no refused combination, and the text has no refused shape ("Apps");
- text of 1 to 2000 characters with no control character but a new line or a tab; a button of `left`, `right` or `middle`; a direction of `up` or `down`; 1 to 20 wheel clicks.

Then `Locked` is asked, and a locked computer runs nothing. Then an action is held to the person's yes for its app ("Apps"), so nobody is asked about a job that would not run. Last, before each piece of text and before a key that types, `Field` is asked.

**What comes back.** An action the computer refuses is `{"done":false,"note":"..."}` and not an error. A refused `screen_windows` or `screen_look`, and anything that fails, is the error result every job has. A failure says "The screen could not do that." and nothing of the exception, whose message could quote what was typed or shown; the log keeps the kind of failure only. A look's picture leaves in the result request's `picture` and is kept nowhere on the computer: only its width and height are remembered, for the point check. A picture that is not a PNG, is over 4 MiB, or has a side over 1280 is an error and is not sent. A tree over 200,000 characters is cut there and ends "(The rest of the tree was left out.)", so the result stays within what the result route takes. One screen job runs at a time on a computer.

### The driver

The desktop head implements `IScreen` as an MCP client of cua-driver (trycua/cua `libs/cua-driver`, MIT), started as a child process over stdio while the switch is on. The default MIT driver only; the AGPL perception extension is never fetched. Built for Windows; everything in `Platforms/Desktop/Screen` beside the two pieces of Windows interop is the same code on every system.

- **The pin (`driver.json`, `DriverPin`).** `src/Drover.Native/Platforms/Desktop/Screen/driver.json` holds the version (0.73.1), and for each system the address of its package on the Python package index, the package's SHA-256 and size, and the path, SHA-256 and size of each program file in it (on Windows two: the driver and the helper it starts for accessibility). The file is compiled into the app. Raising the pin is a pull request that updates the hashes.
- **Fetched on first use (`DriverStore`).** Nothing is bundled and nothing is fetched at install. The first time the person turns the switch on, the app downloads the one package the pin names with an HTTP client of its own that carries no cookie and no credential, stops reading once it is longer than the pinned size, checks its SHA-256, and takes only the pinned program files out of it into `Drover/Screen/driver/<version>` in the app's own data folder. The package is deleted. No install script runs, and no Python is needed: the package is read as the archive it is.
- **Checked before every start.** Each program file is hashed again every time the screen starts. A file that is not the pinned one is removed, nothing is started, and the card says so; turning the switch off and on fetches it again.
- **The child (`DriverProcess`, `LocalProcess.StartHelper`).** The checked file is started directly, never through a shell, with `mcp` as its argument. Its environment is made for it: a fixed list of the variables a desktop program needs to find the person's session and folders (`DriverProcess.Inherited`), and the pin's switches. Nothing else the app was started with reaches it, so no key or token does. The switches turn its telemetry and its check for updates off and its script runner off (`CUA_DRIVER_RS_TELEMETRY_ENABLED=0`, `CUA_TELEMETRY_ENABLED=0`, `CUA_DRIVER_RS_UPDATE_CHECK=0`, `CUA_DRIVER_DISABLE_RUN_SCRIPT=1`). `CUA_DRIVER_DANGEROUSLY_BYPASS_APPROVALS` is never set and is not on the inherited list. The app speaks MCP to it with a small client of its own (one JSON message a line: `initialize`, `tools/call`, `notifications/cancelled`), because the MCP package belongs to the server's tool adapter alone.
- **What the driver writes is untrusted.** A line longer than 24 MiB ends the child. A line that is not an answer to a request is dropped. Its error stream is read and kept nowhere. Titles, app names and trees are cut to a length and lose their control characters; a picture larger than may be sent is made smaller by the app. Its words are never shown to the person, never logged, and never followed: a refusal is read as a code compared with a fixed list, and the bot is told in this app's own sentence ("The screen did not do that. Look at the window again, then try once more.").
- **One file knows the driver (`CuaDriverScreen.cs`).** Its tool names and arguments are mapped to `IScreen` there, so a change in the driver touches one place:

| `IScreen` | Driver tool |
| --- | --- |
| `Size` | `get_screen_size` |
| `Windows`, `Focused` | `list_windows` (the window highest in the stack is the one in front) |
| `Capture` of the display | `get_desktop_state` |
| `Capture` of a window | `get_window_state` with the picture and the tree as text |
| `Field` | `get_window_state` with the elements and no picture |
| `Click`, `Type`, `Scroll` | `click`, `type_text`, `scroll` |
| `Key` | `press_key` for one key with its modifiers, `hotkey` for a chord |
| `Release` | Nothing: the driver holds nothing between two calls |

  A window's id is the driver's process id and window id together. An element is named by the number in its brackets in the tree, and is good for the last look at that window only ("That element is from an earlier look. Look at the window again and name an element from its tree."). The app an action is in (`ScreenWindow.AppId`), whether the computer is locked, and whether a window's program is elevated are read from Windows itself and not from the driver, because refusals go by them.
- **Windows.** `ScreenPlatform` holds the checks: the app's session is not session 0, the folder the driver is kept in is not under `WindowsApps`, and a window whose program runs as administrator while the app does not is refused before the driver is asked anything ("That window runs as administrator, so a bot cannot use it."). A locked computer, or a prompt on the secure desktop, reads as locked, and nothing runs.
- **macOS (not built).** The bundle's code signature is checked before launch, and it is started through LaunchServices so Accessibility and Screen Recording attach to the driver's own identity. "Reset permissions" runs `tccutil reset` for that identity only.

### Background first

An action names one window. The driver acts on it without moving the person's pointer or taking focus. When it cannot (the driver answers that background input is unavailable or the window is covered), the device answers "Mail cannot be used in the background." unless "Let bots take over the screen" is on, in which case it brings the window forward and acts in the foreground for that action.

Built in `ScreenJobs`: every action is first asked for in the background. On "not in the background" it answers the sentence with the app's name from the last list, or, with `ScreenJobs.TakeOver` on, asks once more in the foreground. A window the bot brought forward this way has focus because of the bot, so that focus does not count as the person's (see "Stopped") until focus has been somewhere else.

### One session, one holder

A screen session starts at the first screen job of a root run and ends 120 seconds after its last screen job, so a slow model step or screen reader call does not end it. Every screen job carries its root run's id; the device cannot see a run end, so a session ends only by going idle. The session, the holder and Pause belong to the computer, across every space's connector on it. The device gives the screen to one root run per session; a job from another run, conversation or space is answered at once with "Sam's laptop's screen is in use by another conversation."

Built in `ScreenJobs`: the holder is the connector, the run and the conversation of the session's first job. Each of the holder's jobs, when it starts and when it ends, moves the end of the session to 120 seconds later, and a session never ends while one of its jobs runs. A refused job of another run changes nothing. When a session ends, its list of windows and its pictures' sizes go with it, so the next session lists and looks again. The sentence names the computer as the asking connector knows it.

The session is shared by every `ConnectorLoop` in one process, which is every space's connector of one running desktop app, the only program that offers a screen. Two copies of the desktop app running on one computer at once (two system accounts, or the app started twice) each keep their own session and Pause; nothing coordinates them yet.

### Apps

The first action in an app in a conversation is answered "Atlas needs your yes to use Mail." and the app shows a prompt naming the app: "Allow once", "Always allow Mail", "Don't allow". "Always allow" is kept on this computer only. A refused app stays refused for that conversation.

The device refuses, whatever the server sends, until the person turns a limit off (below):

- apps: password managers, terminals and shells, system settings and security prompts, DroverHand itself, and banks and trading apps, from a fixed list in `ScreenLimits.cs`;
- keys: combinations that lock the screen, log out, shut down or restart, empty the trash, or force-delete;
- text: a fixed list of destructive command shapes (a download piped to a shell, recursive deletion of a root or home folder, fork bombs, disk formatting);
- typing into an element the tree marks as a secure (password) field. This one cannot be turned off.

**What the list is and is not.** The person's yes for each app is the control: a bot acts in no app its person has not allowed. `ScreenLimits` is what stays refused even after a yes. It is a list of what is known to be dangerous, so it cannot be complete: an app that does not say what it is, a command spelled through a variable or an encoding, or a bank's page in a browser passes it. It lowers the harm of a mistake. It does not make a bot safe to leave alone with an app the person allowed.

**What the person can turn off.** Under "Advanced" on the card, above the switches: "Each of these lets bots work faster and takes a safeguard away. They are set on this computer only: no bot and no server can change them. Password fields and Drover's own window always stay off limits."

| Switch | Under it | What it does in `ScreenJobs` |
| --- | --- | --- |
| "Always allow every app" | "Bots stop asking before they use an app, so a bot can act in any app that is open." | No prompt: an app with no answer is allowed. "Don't allow" given earlier in a conversation still holds there. |
| "Let bots into password, banking, terminal and settings apps" | "A bot can then see and change what those apps hold, and run commands in a terminal." | The refused apps are treated as any other app: listed with their titles, pictured, in the whole-screen picture, and usable once the person has said yes to the app (or with the first switch on). |
| "Let bots press any key combination" | "A bot can then lock the screen, sign you out, open a place to run commands, or delete for good." | The refused combinations are not checked. |
| "Let bots type any text" | "A bot can then type a command that destroys data or runs a download." | The refused text shapes are not checked. |

Built: `ScreenChoices` in `ScreenLimits.cs` (four flags, all true in `ScreenChoices.Safe`, which is what `ScreenJobs.Choices` starts as) and `ScreenFreedom` in the presentation layer, where on means the safeguard is off. `DesktopScreen` keeps the chosen freedoms by name beside the two switches under `drover.connector.screen`, per person, hands `ScreenJobs` the choices when the screen starts and each time one changes, and ignores a kept name it does not know. Nothing in a job, a tool argument or an answer from the server reads or writes them: the only writer is `IThisComputer.SetScreenFreedom`, called by the card. Whatever is chosen, DroverHand's own window, an app the system cannot name, and a secure field stay refused. Turning a switch does not redraw the card, so keyboard focus stays on it.

**Built in `ScreenLimits` and `ScreenJobs`.**

- **Which app a window belongs to.** `IScreen.Windows` gives each window what the system calls its app: the bundle identifier on macOS, the name of the program file on Windows, the desktop entry or program name on Linux. The library compares it in lower case with no folder and no `.exe`. Refusals and the person's yes go by it and by the app's own name, never by a window's title, which the app writes as it likes. A window whose app the system does not name is refused: "This computer could not tell which app that window belongs to, so no bot is let into it."
- **Refused apps.** Each system's own shells, settings, administrator tools and password or permission prompts are listed by what the system calls them. Every other refused app is recognized by what it says of itself in its identity or its name: a word for a password store (`password`, `keychain`, `keyring`, `vault`, `credential`), for money (`bank`, `wallet`, `trading`, `trader`, `broker`, `invest`), for a terminal or shell (`terminal`, `console`, `shell`, `tty`, a name that starts or ends with `term`, the name of a shell), for settings and prompts (`settings`, `preferences`, `security`, `authentication`, `polkit`, `sudo` and the like), or `drover`. No bank or password manager is listed by its maker's name, so one whose identity and name say nothing of what it is passes until its person refuses it. An action in a refused app, and a look at its window, is answered "Bots are never let into Terminal on this computer. Ask the person to do that part themselves." and its person is never asked about it. `screen_windows` lists such a window by its app alone, with no title.
- **The whole screen.** A look at the whole display is refused while an app that keeps secrets or money has a window open, wherever it is: "The whole screen is not pictured while Passwords is open, because what it shows is never sent to a bot. Look at one window instead." A terminal, a settings window or DroverHand does not stop that picture, or it could almost never be taken; what they show in it does go to the bot's model.
- **Seeing and acting.** The conversation's approval covers seeing ("They can see the apps on it and use them."), so a look at a window of an app that is not refused runs without the app's yes. Each action needs it.
- **The yes.** `ScreenJobs` is given the desktop app's prompt as a function. At the first action in an app in a conversation it calls it and answers that action at once; the run never waits. Until the person answers, each action in that app gets the same sentence and no second prompt. "Allow once" lets the conversation use the app until the desktop app closes. "Don't allow" is answered "Sam did not allow Mail in this conversation." for as long. "Always allow" is written to the file the desktop app names (`AllowedApps`: what the system calls the app, and its name, as JSON), is read again after a restart, and is what "Apps bots may always use" lists and removes from; a removed app asks again. A prompt that fails or is closed allows nothing and asks again. With no prompt given, nothing can be allowed: "Mail needs its person's yes, and this computer has no way to ask for it yet." The sentence and the prompt name the bot from the job's `bot`, and say "A bot" for a job that carries none.
- **Refused keys**, per system, in whatever order they are given and whichever of two like keys is named. A press that holds a refused combination with more keys beside it is refused too. Windows: Windows+L, Ctrl+Alt+Delete, Windows+X, Windows+R, Shift+Delete. macOS (`super` is Command): Control+Command+Q, Shift+Command+Q, Shift+Command+Delete, Option+Command+Delete. Linux: Super+L, Ctrl+Alt+L, Ctrl+Alt+Delete, Ctrl+Alt+Backspace, Ctrl+Alt+Shift+Page Up or Page Down, Ctrl+Alt+F1 to F12, Alt+F2, Shift+Delete. Windows+R, Windows+X, Alt+F2 and the Linux console keys are refused because they open a place to run a command outside any app the person allowed.
- **Refused text**, the same on every system, read in lower case with quotes, carets, escapes and extra spaces taken out, a continued line joined, and wide letters made plain: a downloader piped or substituted into a shell or an interpreter; a deleting command beside the root of a disk, the folder of all homes or one home, however the path is spelled, or deleting everything after going to one; a function that pipes itself into itself in the background, and the like; `mkfs`, `format` with a drive, `dd` or a redirect onto a raw disk, and the disk tools' erase commands. The end of what was typed into a window (256 characters, in memory, gone with the session) is read with the next text and the next single key, so a refused text cannot be typed in halves or a key at a time. The answer never repeats the text.
- **Secure fields.** Before each piece of typed text, and before a key press that holds a letter, digit, punctuation key, space, Backspace, Delete or Insert (a paste holds one), `IScreen.Field` is asked where it would land. A secure field: "That is a password field, and a bot never types into one. Ask the person to type it on their own screen, then continue." A field the system cannot describe is not typed into either. A piece of typed text ends at a tab or a new line, which can move the keyboard, so the next piece asks again. Enter, Tab, Escape and the arrow keys type nothing and are pressed.
- **What the desktop app is told.** `ScreenJobs.Status` says whether a bot holds the screen, whether it is paused, the app in use and the holding bot's name, and `Changed` is raised when any of them changes, a session's end by idleness included, and when "Always allow" adds an app.

**Typing** is sent in chunks of up to 32 characters with a stop check between them. Stopping releases any held modifier keys and mouse buttons. Built: each chunk is one `IScreen.Type` call, a chunk never ends inside a surrogate pair, and `IScreen.Release` is called whenever an action ends short of done: stopped by the person, refused, failed, or cancelled by the server.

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
- **Built in `ScreenJobs`.** `Pause()` is what Esc and the Pause button call, and `Resume()` what the Resume button calls; nothing else resumes, and a pause outlives its session. Pause cancels the `IScreen` call that is running. Before each action, and between typing chunks, `IScreen.Focused` is read: focus on the window the action names pauses the screen, unless the bot's own foreground action put it there; focus anywhere else, or nowhere, changes nothing. That holds for the first action in a window too: a window the person is in is theirs. A look and a list read only and are not stopped by focus. After a pause, one action of the holding run is told the person took the screen back (the one that was running, else the next), and every later job, and every look, list and job of another run, gets the paused sentence, an action as `{"done":false,"note":...}` and a look or list as an error. The names in the sentences are the ones the server gave the connector at pairing.
- **Locked.** A locked computer answers "Sam's laptop is locked." and runs nothing. A sleeping one is reported as not connected, by issue 661's own sentence.
- The app registers Esc as a global shortcut only while a bot holds the screen and it is not paused, and reads which window has focus, never what the person types. Built on Windows (`WindowsStopKey`, the system's own hot key registration on a thread of its own): `IScreenSource.Start` is handed the function to call (it is `Pause`), `DesktopScreen` tells the source when a bot holds the screen (`Hold`), and `EscStops` tells the card whether to name the key. While it is registered, Esc reaches no other app; the moment the bot is paused or its session ends, the key is every app's again. Where Windows will not give the app the key, Esc does not stop a bot, the card says "To stop it, press Pause here or click into the window it is using.", and those are the two ways to stop.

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
6. Desktop app: the switches and the app prompt (built), and the check panel (built).
7. The driver: pinned, checked, started, mapped to `IScreen`, with Esc and the Windows checks (built).
8. macOS: bundle identity, permissions, restart.
9. Linux: X11, and Wayland where the driver supports it.
10. End-to-end check on a real computer per system.

## Tests

- `ConnectorStateTests.Screen_is_stored_and_cleared`; the hosted preset row.
- `ConnectorBrokerTests`: `Screen_result_bytes_never_reach_the_job_row`, `Claim_wakes_on_insert_without_polling`, `No_waiter_drops_the_bytes_and_fails_the_call`, `Screen_result_over_4_MB_is_refused`.
- `LocalScreenToolsTests`: `Offered_only_with_every_condition`, `A_second_members_run_never_queues_a_screen_job`, `A_routine_run_is_never_offered_them`, `Look_attaches_and_taints_and_is_not_stored`, `Reader_gets_the_picture_and_the_bot_gets_words`, and beside them the two-computer choice, the missing picture, and what each action sends.
- `LocalScreenApprovalTests`: `Folder_approval_does_not_cover_the_screen` and the reverse, `An_admins_answer_gets_403`, `Second_call_runs_without_asking`, and beside them a denied card, a grant of Ask, and a private approval in a shared conversation. `Drover.Server.Tests`: `ConnectorScreenApprovalApiTests` reads the 403 from the API, and `ConnectorStateTests.Turning_the_screen_off_deletes_its_screen_approvals_and_keeps_its_folder_approvals`. `Drover.Presentation.Tests`: `ToolCardTests.A_bot_asking_to_use_a_persons_screen_says_what_approving_allows_on_which_computer` for the card's words and accessible names.
- `ScreenJobTests` (connector, fake `IScreen`): `Out_of_range_point_is_refused`, `Unknown_key_is_refused`, `Paused_screen_answers_at_once`, `Focusing_the_bots_window_pauses_between_actions`, `Input_elsewhere_does_not_pause`, `Background_refusal_is_said_in_words`, `Second_run_is_told_the_screen_is_in_use`, `Typing_stops_between_chunks`, and beside them the text limit, a window that was not listed, the session's 120 seconds, a locked computer, the foreground with "Let bots take over the screen", a failure and a cancel letting go, the reported screen, and the picture posted and written nowhere. With the per-app yes and the device's refusals ("Apps"): `Refused_app_key_and_text_never_reach_the_screen`, `Secure_field_is_never_typed_into`, `First_action_in_an_app_asks_once`, and beside them always allow kept and removed, don't allow, nobody to ask, a prompt that fails, the whole screen with a password store open, a text typed in halves, and what the desktop app is told. `ScreenLimitsTests`: each system's refused apps, combinations and text shapes, and the ordinary ones that must pass. `Drover.Engine.Tests`: `DesktopCommandsTests.A_persons_own_computer_takes_the_same_key_names`.
- `CuaDriverScreenTests` (desktop, a stand-in child program that speaks MCP over its pipes, `tests/Drover.Native.Desktop.FakeDriver`; the pinned driver itself is never run by a test): `A_hash_mismatch_never_starts_the_driver`, `Each_driver_tool_maps_to_one_screen_call`, `Telemetry_is_off_at_start`, `The_driver_is_given_a_clean_environment`, and beside them the pin, the first fetch, a package that is not the pinned one or is longer, the foreground refusal, a password field, an elevated window, an element from an earlier look, what the driver writes cut to its bounds, a line that is too long, a stopped action, Esc held only when told, and the system checks (session 0, `WindowsApps`, another system).
- `ComputersViewModelTests`: every state of the screen and its sentence (no screen in this build, off, on, a missing permission, a restart needed, an unsigned build, a desktop that is not supported, a session with no desktop, a folder Windows will not start from, a screen being made ready, a screen that did not start, in use, paused), the apps always allowed and Remove, the controls' accessible names, and the prompt's question and three answers and what closing it does. The check lines of the panel come with the panel.
- `DesktopConnectorTests` (desktop, a sample `IScreenSource`): the screen is off by default and no connector reports one, turning it on reports it and turning it off reports none and lets the screen go, the switches are kept for the person who set them, a build with no screen cannot turn it on, a missing permission reports nothing until the system allows it, a screen that does not start says so, one `ScreenJobs` asks about an app once and keeps each answer, Pause and the stop key, the key held only while a bot holds the screen and it is not paused, a driver that is not the pinned file, and take over.
- The check panel: `ComputersViewModelTests.Every_check_line_says_its_sentence_its_state_and_at_most_one_fix` (every line), `While_a_check_has_not_passed_the_system_is_asked_again_every_second_and_not_once_all_pass`, `The_self_test_is_offered_once_every_check_passed_and_says_how_it_went`; `ScreenChecksTests.Json_matches_the_panel`; `ScreenSetupTests` (desktop): what the lines come to, the table of settings pages by system and version (Windows 10 and 11 never get another system's page), the self-test by element, by the middle of the picture and in the foreground, a test that fails within its limit, `The_system_is_asked_for_a_permission_only_when_the_person_turns_the_switch_on`, "Try again", and starting the app again with its marker. The self-test has not been run against a real driver on any system from this repository's tests.
- `ScreenChecks.ThisScreen` (the native screen check, a sample screen in the check build): each state's sentence at 360 and 1280 px, the check panel opening on a failing line, its fix by name, its closed line and the self-test's result, both switches, the prompt's three answers and its keyboard close, the list and Remove, Pause and Resume, each through its automation peer.
- `ScreenJobTests`: `The_bot_the_person_talks_to_is_named_in_the_sentence_the_prompt_and_the_status`, `A_job_with_no_bot_name_says_a_bot_and_a_name_is_only_ever_text`. `LocalScreenToolsTests`: `A_job_names_the_bot_the_person_talks_to_whichever_bot_beneath_it_made_the_call`.
- What the person can turn off: `ScreenJobTests` `Every_limit_holds_until_the_person_changes_one`, `With_every_app_always_allowed_no_app_asks_and_a_no_given_earlier_still_holds`, `The_refused_apps_turned_off_lets_a_bot_into_them_once_its_person_says_yes`, `The_refused_keys_and_the_refused_text_are_each_turned_off_alone`, `No_choice_lets_a_bot_into_the_desktop_app_an_unnamed_app_or_a_password_field`; `ComputersViewModelTests` `Advanced_holds_four_switches_that_start_off_and_each_says_what_it_risks`; `DesktopConnectorTests` `What_the_person_lets_bots_do_under_advanced_starts_off_reaches_the_screen_jobs_and_is_kept_for_them_only`, `The_screen_jobs_are_handed_the_persons_choices_when_they_start_and_when_one_changes`; and `ScreenChecks.ThisScreen` opens "Advanced", turns each switch and reads the closed row.
- Per system: the system checks are in `CuaDriverScreenTests.The_system_says_whether_the_screen_can_be_offered`, and `Live` tests run by hand and recorded in the pull request.
- Isolation: the new column, the six job kinds and `scope` change no ownership; the existing seeders cover them (the approval seeder writes a `screen` row), and `ConnectorIsolationTests` checks one approval of each scope per conversation and that removing a computer's `screen` approvals reaches no other person's or space's.

