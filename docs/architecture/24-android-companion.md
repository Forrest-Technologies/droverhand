# 24. The Android companion: a phone's screen

The server accepts screens with platform `android`, and CI builds and checks the companion app in `src/Drover.Companion`. The Android release workflow signs and publishes the companion alongside the main app. Pairing by hand is implemented. Pairing from inside the main app is planned, and the phone tests are still open. Decisions are recorded in [ADR 0044](../adr/0044-an-android-companion-offers-the-phones-screen.md), [ADR 0045](../adr/0045-share-the-android-release-signing-key.md) and, for files, [ADR 0047](../adr/0047-a-phone-offers-one-folder-chosen-in-the-system-picker.md). Tracking issue #1604 is under #1517.

A person installs a second, small app beside DroverHand on their Android phone, pairs it, turns on its accessibility service, and a bot they talk to can then see the apps on that phone and use them, with the ten `local.*` screen tools a desktop has, one of which, `local.notifications`, only a phone answers, and one of which, `local.clipboard_read`, a phone answers only with why it cannot. It is opt in at every step, and the person stops it from a notification or by touching the screen.

Read [22-your-own-computer.md](22-your-own-computer.md) and [23-local-connector.md](23-local-connector.md) first. This document says only what differs on a phone. Everything it does not mention is as those two say: the tools, their grants, the approval once per conversation, `AllowLocalScreen`, the root run started by the person's own message, the picture that is never stored, one session and one holder, and the checks `ScreenJobs` makes before a screen is touched.

## The companion is a connector

The companion is one more program that hosts `Drover.Connector`, as `drover-connector` and the desktop app are. It pairs with a one-time code, holds its own `ConnectorBearer` credential, sends its state, claims jobs, and answers them. The server cannot tell it from a desktop except by the platform it reports.

- **Why not through the DroverHand app.** The other way is for the companion to hand its screen to the DroverHand app on the phone, and for that app to be the connector. Then the app everybody installs would carry the connector and a channel to a service that drives the screen, the two apps would need a protocol of their own that only they speak, and a bot could use the phone only while Android keeps the DroverHand app's process alive. An accessibility service is kept bound by the system for as long as it is on, so the companion is the one process that is there when a job arrives.
- **What the DroverHand app carries.** Nothing of this. No accessibility service, no screen code, no connector. Its part is to show the pairing code, as it does for any computer.
- **What the companion carries.** `Drover.Connector` and `Drover.Contracts`, and Android's own APIs. No interface framework, no package that DroverHand does not already use.

The companion offers no agents, and no shell: `local.run` and `local.agent` answer "A shell is not offered on an Android phone." and "This computer has no agent. ..." It reports a screen, and at most one folder the person chose (the next section). The folder tools find nothing on it until the person chooses one.

## Companion updates

The foreground activity checks the public GitHub release list independently of the connector. No pairing details, cookies or server address go with the request. The check ignores drafts and other channels, requires the exact APK name and builds the download address from the repository and version number. It never follows a URL from the response. The browser handles the download and Android checks the signing certificate when the person opens the APK. The companion has no permission to install packages.

## One folder for files

A person offers one folder of the phone to `local.list_files`, `local.read_file` and `local.write_file` ([ADR 0047](../adr/0047-a-phone-offers-one-folder-chosen-in-the-system-picker.md)). Nothing else on the phone's storage is reachable.

- **Choosing.** The companion's screen has a section "A folder bots may use" with "Choose folder". It opens Android's own picker (`ACTION_OPEN_DOCUMENT_TREE`, starting at Downloads). The companion keeps the permission Android grants for that folder (`takePersistableUriPermission`, read and write) and the folder's name in `folder.json` in its own storage. It declares no storage permission, so the picker is the only way it gets a folder, and the person sees and revokes the grant in Android's settings. Choosing another folder releases the first. "Stop offering this folder" releases it and forgets it. **Android 11 and later does not let an app be given the Downloads folder itself or the root of storage:** the picker greys out "Use this folder", so a person chooses a folder inside Downloads (the picker has "New folder") or any other, and the screen says so.
- **What the server sees.** The state's folder list holds one item, the folder's name as both name and path (`FolderTreePath.RootName`: control characters removed, at most 64 characters, "Phone folder" if nothing is left). The address of the tree stays on the phone. The connector reports the folder when it starts, so choosing or stopping restarts it; the files work while the phone's connector runs, which needs the same steps as the screen (paired, notifications, the service on). Everything else on the server is as for a computer: the folder approval once per conversation, grants, the tools, the limits.
- **Paths (`FolderTreePath`).** `FolderGuard` resolves file paths and cannot hold a content address, so a phone has its own rules, pure text with no lookup. A path is relative to the offered folder, written with `/`, and may begin with the folder's name (`Downloads/notes.txt` and `notes.txt` mean the same file; results always show the first form, and `Downloads/Downloads/x` is a folder named Downloads inside). It is refused with "That path is outside the folders offered on this computer." when it starts with `/` or holds `..` (never resolved, so no path climbs out), with a sentence for a backslash, a control character, a blank name or more than 1024 characters, and with "A path is needed." when empty. `.` and empty names are dropped.
- **Jobs (`FolderTreeJobs`).** `IFolderTree` (`Drover.Connector`) is the seam: `Offered`, `Find`, `List`, `Read`, `Write` over the names below the folder. `LocalJobs` takes it as `tree`, and with one routes the three file kinds to `FolderTreeJobs`, which checks the path, then the sizes (one mebibyte, 1000 entries), and answers as a computer does: a missing file or folder, a folder named as a file, a binary file reported as such. `Write` creates the folders above the file and replaces a file that is there; a file in the way of a folder is an error and nothing is written. `SafFolderTree` (`Drover.Companion`) implements it over the document provider: no file path is made, each name is found among the entries Android lists for the folder above it (`DocumentsContract` child queries), a file is created with the type `application/octet-stream` so the system keeps its name as written, and what Android throws becomes an error result with a sentence. The permission is read from Android each time, so a grant the person revoked is no longer offered.
- **No folder.** Every file tool answers "No folder is offered on this computer. On this phone, open the DroverHand Companion app and press Choose folder." (`FolderTreeJobs.NoFolderSentence`; the button's words are `PhoneGuide.ChooseFolderWords`, and a test holds them together).
- **Why an interface.** `IFolderTree` has one implementation on a phone and one in tests, and the desktop does not use it. It is there because Android's types compile only in the phone's build, and the path rules and jobs are the security of this feature: behind the interface they are tested in `Drover.Connector.Tests` like `IScreen`'s are, and without it they could be checked only on a phone. `FolderGuard` is unchanged.

## Pairing

**Built: the person carries the code.** "Add a computer" in any DroverHand client (the app on the same phone, or a browser) shows the one-time code and the command `drover-connector https://drover.example ABCD-EFGH-JKLM`. The companion's first screen has two fields, the server's address and the code, and "Paste": pasting the copied command fills both. `PairingText` reads the command, or an address and a code on their own, and `ConnectorHttp.Check` refuses an address that is not HTTPS. The companion then pairs (`POST /api/connector/pair`), names itself after the phone's model, and shows what the server answered: "Pair this phone with Sam's account in Home on drover.example?" with "Pair" and "Don't pair". "Don't pair" removes the connector from the server (`DELETE /api/connector`) and forgets the token, as the command line program does when its person declines. Nothing runs before "Pair".

The code is the person's own, valid for ten minutes, good for one use, and reaches the companion by the person's own hand. No other app takes part, so no app can pair the companion with somebody else's server.

**Designed, not built: "This phone" in the DroverHand app.** On Android, the Computers screen gains a card that asks the server for a code and hands it to the companion with an explicit intent, so nothing is copied. Each app checks the other's signing certificate against a digest compiled into it before a code is sent or taken, because a package name alone can be claimed by any app installed first. The companion's question ("Pair this phone with...") stays. This is a change to a screen of the DroverHand app and comes as its own issue.

The refresh token is kept in a file in the companion's own storage, encrypted with a key that Android's keystore holds and never gives out. The app takes no part in device backup.

## What the server sees

`PUT /api/connector/state` takes `screen.platform` `android` beside `windows`, `macos` and `linux`. For a named app the model is told to call `local_open` directly, even from DroverHand or a system window. It can then call `local_windows` and read the app with `local_look` and `treeOnly` set to true. This path needs no screenshot or vision model. Home remains available for navigating the launcher. A successful list describes visible windows. It gives the bot a Home action and instructions for the dock when its tools allow them. A refusal for System UI applies only to that window. The app being opened still needs to pass the phone's checks.

`LocalProcess.Platform` answers `android` on Android, and a connector reports its screen with the platform its `ScreenLimits` were made for.

## The ten jobs on a phone

`PhoneScreen` implements `IScreen` over the accessibility service. `ScreenJobs` checks every job first, exactly as on a desktop.

| Job | On the phone |
| --- | --- |
| `screen_windows` | The phone lists usable windows first and prioritizes the active one within each group. It also checks the active application window when the window list lags a switch. A missing root can be recovered only for the same window id. The keyboard, split divider and companion's one-pixel overlay stay out. Protected windows have `usable: false` and no title. Older companions omit `usable`. After Home, the companion checks for the default launcher for up to one second. It marks an application window from the resolved Home package with `isHome` when allowed. The server turns these fields into `access` and `role` for the model. Each action checks the current policy again. |
| `screen_tree` | Read the named window’s accessibility nodes and refresh element ids without points, a screenshot or the screenshot rate limit. Optional `find` filters the lines on the phone. |
| `screen_repeat` | Press `page_up` or `page_down` several times, checking for interruption between presses. |
| `screen_look` | The whole display through `AccessibilityService.takeScreenshot`, cut to the window, scaled so its longest side is at most 1280, as PNG; and the window's node tree as text. With no window: the display, no tree |
| `screen_click` | An element: the node's own click action, or its nearest clickable parent's. A point: a tap gesture. `right` is a long press. `middle` is refused in words. `double` taps twice |
| `screen_type` | The field's set-text action with what it holds now and the piece added. Into the element named, or the one that has the keyboard |
| `screen_key` | One key at a time: `enter` (the field's own enter action), `backspace`, `escape` (Back), `super` (Home), `menu` (the recent apps), `page_up` and `page_down` (the first thing that scrolls). Any other key, and any two together, is refused in words: "A phone has no key like that..." |
| `screen_scroll` | `up`, `down`, `left` or `right`. An element: its scroll action for that way where the app offers one (`ACTION_SCROLL_UP` and the rest), else forward for down and right and back for up and left, on it or its nearest scrolling parent, once per wheel click. A point, or neither: a swipe the other way from the direction (`PhoneSwipe`) at the point or the middle of the window, three tenths of the window's side for one click and a tenth more for each, up to nine tenths, so three clicks move half a page and left and right turn a home screen's pages. It stays a tenth of the display in from each edge, where a swipe would be Back, Home or the notifications |
| `screen_open` | Match an exact launchable package, then the whole launcher or app label, a prefix, or a substring. Equally good matches across packages require a choice. Identical labels include package names for a precise retry. The phone checks the package and application name even when an icon has a different label. A web link uses the default handler. When Android would ask which app to use, open a browser by name instead. |
| `screen_clipboard_write` | The text becomes the clipboard's one clip (`ClipboardManager.setPrimaryClip`), which Android lets any app do, the service in the background too. Android 13 and later show the person a preview of what was copied. Nothing is pasted for the bot |
| `screen_clipboard_read` | Refused before the phone is asked anything: "Android lets only the app in front, or the keyboard, read the clipboard, so this phone cannot give a bot what it holds. Ask the person to paste it into the conversation." From Android 10 only the app in front or the default keyboard may read the clipboard, and an accessibility service is neither. `PhoneScreen.ReadClipboard` refuses with the same sentence, and the tool's description tells a bot so |
| `screen_notifications` | The notifications showing now (`NotificationListenerService.getActiveNotifications`, in `NotificationReader`): the app's name and package, the title, the text (the expanded text where the app gave one) and the time posted. The summary of a group, which only counts the notifications under it, is left out. `ScreenJobs` then keeps out each notification of an app no bot is let into, by the package, and sends the rest newest first (`ScreenNotifications`) |

**The tree.** `PhoneTree` writes one line per node that says something or can be used: its kind (the last part of its class name), its text or description, what state it is in (checked, off, focused), an `element` id, and `at x,y`, the middle of the part of it the picture shows, in that picture's pixels (`PhonePicture.InPicture`, the other way from `OnDisplay`). Every line has an id, so text an app draws with no button of its own (a launcher's search bar, a custom view) is clicked by name: the click goes to the node's nearest clickable parent, and where it has none, its middle is tapped. And a bot that taps by position uses the tree's point, never one guessed from pixels. The text of a password field is never written. A node with no area is left out. The tree stops at 4,000 nodes and each text at 1,000 characters. Ids are good for the last look at that window; an element that has gone since is answered "That element is no longer on the screen. Look at the window again."

**Notifications.** A bot reads the notifications with `local.notifications`: a read, with the same approval once per conversation as the rest of the screen and no question of its own. The companion's notification listener is a second switch the person turns on in Android's settings, under "Notification access"; it is not one of the steps above, because nothing else needs it, and the screen is offered without it. Without it a bot is told "This phone has not allowed DroverHand Companion to read its notifications. Its person turns that on in the phone's settings: Settings, Apps, Special app access, Notification access, then DroverHand Companion." (`PhoneGuide.NotificationAccessSentence`). Turning it off ends the reading at once, with no pairing to undo. The listener reads only when a bot asks, keeps nothing and cannot dismiss, answer or snooze a notification. What `ScreenJobs` sends is decided by `ScreenNotifications.Shape`: a notification whose app the limits refuse (password and money apps while the person has not lifted that, the system's apps, DroverHand and the companion themselves, so the question this app asks is never sent back to a bot) or whose app the system does not name is never sent, and nothing in the result says how many were left out. Each title and text is one line of at most 500 characters, with control characters removed and white space collapsed, cut with "...". A notification that looks like a one-time code, a password-reset or sign-in link or another secret (`NotificationSecrets`, as in [22-your-own-computer.md](22-your-own-computer.md), "Notifications") is sent with its app and time and the title "Hidden: it looks like a code or a secret." and no text, so a code that arrives by message or app never leaves the phone. At most 50 are sent, newest first, and `truncated` says when more were showing. A locked or paused phone sends none. The text is untrusted and taints the run, as a window's tree does.

**Opening an app.** A bot opens an app or a link with `local.open`, then lists the windows to use it. It can still press `super` for Home and tap the app in the launcher, which is an app like any other and asks for its yes. The companion declares queries for launchable apps, Home and web link handlers.

**The picture.** `takeScreenshot` is the service's own capability (`canTakeScreenshot`), given when the person turns the service on. It needs Android 11, which is therefore the oldest system the companion installs on. Android leaves a window an app marked secure black in that picture, so what a bank or a password field chose to hide is hidden from the bot as well. Android allows one picture a second; a look that comes sooner waits for it.

MediaProjection, which issue 1604 names, is not used. It asks its own question every session, Android offers no way for a person to answer it once, it needs a foreground service of its own kind, and it pictures secure windows no better. See the ADR.

**Background and foreground.** A desktop acts in a window behind the person's own. A phone has one screen and whatever a bot uses is on it. `PhoneScreen` therefore answers every action as done in the background and never asks for "Let bots take over the screen", which the companion does not have: turning the service on is that choice.

**A point must be the window's.** Before a tap, a long press or a swipe at a point, `PhonePicture.NotTheWindows` reads the windows on the screen now: when another window lies over that point (the keyboard, a notification that dropped in, a system dialog), nothing is sent and the bot is told "Something else is over that point now. Look at the window again." So a bot cannot type on the keyboard by tapping its keys, which would pass by the secure-field check, and cannot answer a system question by tapping through the app beneath it.

**Secure fields.** `Field` reads the node now: a password node is `Secure`, an editable one `Open`, anything else `Unknown`, and `ScreenJobs` types only into `Open`. No setting changes this.

**Locked.** A phone that is locked, or whose screen is off, answers "Sam's phone is locked." and runs nothing.

## Stopping

- **The notification.** While the phone's screen is offered, the companion keeps one ongoing notification: "Bots you allow can use this screen.", then "Atlas is using Mail." while a bot holds it, with **Stop**. Stop is `ScreenJobs.Pause`: the action that is running is cancelled, and every later job is answered at once with the paused sentence. While paused it says "Paused. No bot can use this screen." with **Resume**. Android 14 and later let a person swipe an ongoing notification away; the companion puts it back while the screen is offered.
- **A touch.** A one-pixel accessibility overlay receives the start of a touch. The companion checks the source and input device without reading coordinates. With pause on touch enabled, a physical touchscreen or stylus pauses an active session even during a bot gesture, except in the apps listed below. Virtual input and events without an identifiable physical device do not pause, regardless of when they arrive. If Android cancels a gesture, only that action fails. A separate touch, Stop or Pause can still pause the session.
- **Focus.** On a desktop the person focusing the bot's window pauses it. On a phone the app in front always has focus, so `PhoneScreen.Focused` answers none and the touch is what says the person took the screen back.
- **Resume** is the person's only: Resume in the notification, or in the companion.
- **Off.** Turning the accessibility service off in Android's settings ends everything at once. The companion then reports no screen, and the server deletes that phone's `screen` approvals.

The notification's own window belongs to the system's interface, which no bot is let into, and no setting lifts that. A bot cannot press Resume, or answer a question the companion asks.

## The person's yes, and the switches

Before a bot's first action on the phone in a conversation, the phone asks once for the whole phone, not for each app ([ADR 0046](../adr/0046-a-phone-asks-once-before-a-bot-takes-it-over.md); `ScreenChoices.AskOnceForTheScreen`). The question is a notification: "Atlas needs your yes to use CPH2749.", "Allow lasts for this conversation. Don't allow stops it.", with "Allow" and "Don't allow". The action waits up to 60 seconds for the answer and goes on at "Allow"; with no answer by then it gets that sentence, and its next action finds the answer. The yes is kept for the conversation only. Apps kept under "Apps bots may always use" (from an earlier version's "Always allow") need no question, each with Remove.

The server maps Android `local_key` with `["home"]` to `["super"]`. Home works from any listed window, including DroverHand. An empty window id also works for this one global action when no window is available. In either case, it takes the phone to its home screen and does nothing inside the app, so a bot is never stuck behind the app its person chats in (`ScreenLimits.Leaves`). It still needs the yes for the phone. Every other action in a refused app stays refused.

Three switches in the companion, each the person's own choice, kept on the phone only (`PhoneSettings`, a file in the app's storage). Nothing the server sends reads or sets them. The first two are the choices a desktop has under "Advanced" ([22-your-own-computer.md](22-your-own-computer.md), "What the person can turn off", [ADR 0043](../adr/0043-a-person-may-loosen-the-screens-safeguards.md)): `PhoneSwitches.Choices` turns them into the `ScreenChoices` the companion hands `ScreenJobs.Choices`, which is the one place a person's choice reaches the checks. The third is the companion's own.

| Switch | Default | What it changes |
| --- | --- | --- |
| "Full auto" | Off | Off: the phone asks once per conversation before a bot takes it over. On: nothing asks; a "Don't allow" given in a conversation stays there. `ScreenChoices.AskForEachApp` false (kept as `allowEveryApp`) |
| "Let bots into password and money apps" | Off | On: an app that keeps passwords or money is treated like any other. It is covered by the yes for the phone unless the switch above is on. `ScreenChoices.RefuseApps` false, which on Android lifts those apps only (`ScreenLimits.PersonMayLift`) |
| "Pause when I touch the screen" | On | Off: a touch no longer pauses. Stop in the notification always does. A touch while DroverHand or the system's interface is in front never pauses, since no bot acts there: the person chatting with the bot does not stop it. Not a `ScreenChoices` flag: the companion reads it when a touch begins |

The companion has no switch for the refused key combinations or the refused text, so `ScreenChoices.RefuseKeys` and `RefuseText` stay true on a phone.

Under the second: "These stay refused unless you turn this on: apps that keep passwords, banks, wallets and trading apps. A bot's model sees what they show."

What no switch lifts: Android's settings, the system's interface (the notification shade, the lock screen, permission questions, the installer), shells, DroverHand and the companion themselves, a window whose app the system does not name, the refused text shapes, and typing into a password field. A bot let into settings could turn the accessibility service or these very switches, and one let into the system's interface could press Resume or answer a question for its person, so those are not the person's to hand over by a switch. A desktop differs here: its "Advanced" switch for the refused apps lifts terminals and settings windows too. `ScreenLimits.PersonMayLift` holds the difference: on every system it keeps the app itself and an unnamed app, and on `android` it keeps the system's apps and shells as well.

**Refused on Android** (`ScreenLimits`, platform `android`), beside what every system refuses by the words in an app's identity or name: `com.android.systemui`, the permission controller, the package installer, the system's own services package, and `com.android.shell`. `com.android.settings` and each maker's settings app are caught by `settings` in their identity. Android has no refused key combinations, because a phone's `screen_key` presses one key.

## Turning it on

Nothing is asked at install. The companion's one screen is a short list, and each line that is not done says what to do and has one button:

1. **Pair this phone.** See "Pairing".
2. **Allow notifications.** Stop and the questions live there, so no screen is offered without them. On Android 13 and later this is the system's own question.
3. **Let Android offer the switch.** For an app installed from a file, Android 13 and later hide the accessibility switch until the person allows it: "Open App info, press the three dots at the top right, and choose Allow restricted settings." with "Open App info". Android shows that choice only after the person has tried the switch once and been refused, and the line says so. The companion cannot see whether this was done, so the line stays until step 4 is.
4. **Turn on the accessibility service.** "Open Accessibility, choose DroverHand Companion, and turn it on." with "Open Accessibility".

Said plainly where they apply: "Android does not allow this while you are on a call. End the call, then try again." (Android 15 and later), and "If this phone has Advanced Protection on, Android does not let an app installed from a file use accessibility. The companion cannot work on this phone while it is on."

The service's description, shown by Android when it is turned on, says what it does in the same words as the companion: "Lets the bots you allow in DroverHand see this screen and use apps for you. Stop them at any time from the notification."

When all four are done the service starts the connector and reports the screen. When any stops holding, it reports none.

## The app

`src/Drover.Companion`: one Android project, package `com.forresttechnologies.drover.companion`, Android 11 (API 30) and later. Plain Android views, written in C#, in the default theme's dark and light colors by the system's night setting; its sentences follow [DESIGN.md](../../DESIGN.md): sentence case, verbs on buttons, one primary button, and nothing shown that does nothing.

| File | Holds |
| --- | --- |
| `Phone/*.cs` | Everything that needs no phone: `PhoneTree`, `PhoneKeys`, `PhonePicture`, `PhoneTouch`, `PhoneGesture`, `PhoneSettings`, `PhoneFolder` (the kept choice), `PairingText`, `PhoneGuide`. Compiled into `Drover.Connector.Tests` as well, where its tests are |
| `ScreenService.cs` | The accessibility service: what Android gives the companion while it is on, and the one-pixel window that is told a touch began |
| `Companion.cs` | One for the process: pairing, the switches, the offered folder, the `ConnectorLoop` while the service is on, Pause and Resume |
| `SafFolderTree.cs` | `IFolderTree` over Android's document provider: the one folder the person picked |
| `PhoneScreen.cs` | `IScreen` over the service |
| `MainActivity.cs` | The one screen: the list above, the folder bots may use, the three switches, the apps always allowed, Pause and Resume, "Remove this phone" |
| `NotificationReader.cs` | The notification listener the person turns on under "Notification access": the notifications showing, when a bot asks |
| `ScreenNotices.cs` | The ongoing notification, the question for an app, and `NoticeReceiver`, which takes their buttons and is not exported |
| `KeystoreTokenStore.cs` | `IConnectorTokenStore`: the refresh token in a file encrypted with a key the Android Keystore holds |
| `Packages.cs`, `AndroidLog.cs` | An app's name as the phone shows it; the log |

It asks for the network, for notifications (and for no storage permission: a folder is given by the system's picker), and to read whether Advanced Protection is on (so it can say why the service cannot be turned on), and its two services may be bound only by the system, as an accessibility service and as a notification listener. It declares that it looks up the names of apps that can be started, to show "Mail" for a package name.

## Signing and release

- The companion is built by the job that builds the DroverHand APK (`android-build.yml`), from the same commit and with the same version, checked for its package name, version and accessibility service, and uploaded as its own artifact, `unsigned-android-companion-apk`. A pull request that changes `src/Drover.Companion` or `src/Drover.Connector` runs that job. The project is in no solution, because it builds only with the Android workload.
- The protected Android release job aligns and signs both APKs with the existing DroverHand release key. It verifies each APK against the configured certificate digest and writes its SHA-256 checksum. The release includes `drover-companion-<tag>.apk` and its `.sha256` beside the main app. The apps keep distinct package names.
- It is distributed from GitHub releases only. It is never submitted to an app store: stores limit apps that use accessibility to drive other apps, and the companion must not be mistaken for an accessibility tool, which it does not claim to be (`isAccessibilityTool` is not set).
- No image, no registry.

## What is not in this layer

The hand-over from the DroverHand app; dragging, pinching and held touches; a second display; a work profile's apps; tablets' desktop windows beyond what `getWindows` lists; an ADB path for developers (issue 1604 names it as optional); iOS, which has no way for one app to control others.

## What is not checked yet

CI packaged the companion as part of the Android release build for preview 2232. It has not run on a phone or an emulator, and its screen has not been looked at in dark or light. Nothing here says a bot has read or tapped in an app on Android; the picture, the gestures, the touch window and the notifications are written to Android's documentation and untried. Issue 1604's acceptance criteria that need one (the guide reaches an enabled service on a sideloaded install; a bot reads and taps; Stop halts within one action; refused apps are never acted on, on Android 13 and 15) are open until a `Live` run by hand is recorded.

## Tests

- `Drover.Server.Tests`: `ConnectorStateTests.A_phone_reports_its_screen_as_android`, and the refused platform still refused.
- `Drover.Engine.Tests`: `LocalScreenToolsTests.A_phone_is_described_with_its_own_keys`.
- `Drover.Connector.Tests`, `ScreenJobTests`: `On_a_phone_password_and_money_apps_stay_refused_until_their_person_lets_bots_in`, `On_a_phone_no_choice_lets_a_bot_into_settings_a_shell_or_the_app_itself`, `A_screen_is_reported_with_the_platform_of_its_limits`, beside the tests of the choices themselves that doc 22 lists. `ScreenLimitsTests`: Android's refused apps and the ordinary ones that pass, and `Which_refused_apps_a_person_may_turn_off_depends_on_the_system`.
- `Drover.Connector.Tests`, `ScreenJobTests`: `A_window_scrolls_every_way`, `An_opening_that_is_not_one_app_or_one_web_link_is_refused_before_the_screen`, `An_app_opens_by_name_once_the_person_said_yes_for_the_phone`, `An_app_no_bot_is_let_into_is_never_opened_by_name`. `Drover.Engine.Tests`: `LocalScreenToolsTests.An_app_or_a_web_link_opens_and_a_scroll_goes_sideways`.
- `Drover.Connector.Tests`, `Companion/`: `PhoneTreeTests` (a password's text is never written, an id and a point on every line, the point in the picture's pixels and back, the limits), `PhoneSwipeTests`, `PhoneAppsTests`, `PhoneKeysTests`, `PhonePictureTests` (scaling, a point mapped back, a point another window covers), `PhoneTouchTests`, `PhoneSettingsTests` (safe defaults, a file that cannot be read, the two switches as `ScreenChoices`), `PairingTextTests`, `PhoneGuideTests` (the steps in order, and Android's description of the service equal to the companion's).
- `Drover.Connector.Tests`, `FolderTreeTests` (paths: names below the folder, the folder's own name accepted, `..`, roots, backslashes and control characters refused before the tree is asked; jobs: list, read, write with the folders above, replace, missing, a folder as a file, a file in the way, the mebibyte, binary; no folder offered says where to offer one; a phone has no shell or agent; the loop reports the folder and does a file job in it) and `Companion/PhoneFolderTests` (the kept choice, an unreadable file offers none, the tree's address is never in the words sent).
- `Live`, by hand on a phone with Android 13 and with Android 15, recorded in the pull request: the four acceptance criteria above.

## Cellular AI calling on a paired test phone

Calling is off by default. This experimental path covers a single locally approved outgoing SIM call on a validated build. Incoming calls stay with the normal dialer. No bot tool or server job can dial through it. Existing Bland calls and screen pairing continue independently. No database migration is required.

### Compatibility and consent

1. In the sideloaded Companion APK choose **Check compatibility**. The check reads Android calling support, airplane mode, logical SIM state and Shizuku launcher visibility locally. Android 13 is the minimum for the check. Some later builds also lack required methods. A ready SIM or visible package does not establish voice service, audio access or Telecom eligibility.
2. Use **Set up cellular calling** on an authorized test device. Allow phone calls, phone state and notifications locally. Start Shizuku using its [official setup guide](https://shizuku.rikka.app/guide/setup/), repeat setup after the grants and authorize Companion in Shizuku. Restart Shizuku when needed after reboot. Only the shell backend is accepted.
3. Review ongoing call access and authenticate locally. The Shizuku service checks cellular audio support without opening media. If [Telecom](https://developer.android.com/reference/android/telecom/InCallService) access is missing, the service can change only the installed Companion caller’s `android:manage_ongoing_calls` operation from default to allowed. An explicit denial is preserved. Android must confirm access before Companion enables the non-UI service. Android can then deliver call details for all calls. Companion ignores unrelated calls except to stop automation if ownership becomes ambiguous. The ordinary dialer stays in place. There is no test-role override. OEM restrictions can still prevent callbacks or digital audio.
4. On an eligible phone choose **Check next call**. Within two minutes, make an independently authorized, manual outgoing test call with the intended SIM and end it normally. This check observes only a Telecom callback and its account. It neither opens media nor controls the manual call. The proof expires in ten minutes, on use, on disable or on process death.
5. With the one-time operator grant below, choose **Review one authorized call**. Choose the verified SIM, confirm the participant has consented to AI and provider processing, re-enter the exact international number and authenticate with the device credential or a strong biometric. The server checks the selected Live model before dialing. The call notification shows the last four digits, hides lock-screen details and includes **Stop AI call**. The provider is instructed to introduce itself as AI and ask before continuing. This prompt cannot guarantee what the participant actually hears. Prior independent consent is mandatory.

### One-time operator configuration

For a self-hosted test server, use a private runtime configuration provider. Keep real numbers and identifiers out of tracked files and logs. Configure the following under `Drover:Cellular`. Restrict the ledger and settings to the server account. Do not enable on a shared or replicated deployment without a common durable ledger and coordinated session ownership.

| Key | Required value |
| --- | --- |
| `Enabled` | Literal lowercase `true`. Remove or set to `false` to withdraw authorization. Deployment policy must also allow phone calls. |
| `SpaceId`, `UserId`, `ConnectorId` | Exact GUIDs for the paired phone and its owner in the intended space. |
| `RequestId`, `ExpiresAt` | Fresh GUID and UTC round-trip timestamp with seven fractional digits and offset, at most ten minutes ahead. Expiry also ends the call. |
| `Ledger` | Existing absolute private directory on persistent storage. Each accepted attempt creates an exclusive empty request receipt. Keep receipts through expiry across restarts. |
| `ConnectionId`, `Model`, `Voice` | Exact connection GUID, Live-tagged catalog model and one voice ID listed by its realtime adapter. The space default is unaffected. |
| `Destination` | One previously authorized E.164 test number. Emergency and known premium ranges are refused. The operator must exclude service, premium and nonconsenting destinations. |
| `VerifiedBuild` | Exact Android build fingerprint approved for this test after the hardware checks below. It is an operator assertion, not remote device attestation. |

The server accepts only the paired connector bearer over HTTPS and WSS, without a browser origin. `GET /api/connector/cellular/v1/offer` returns the single matching offer. On `/api/connector/cellular/v1/media`, Companion echoes the offer, the server consumes it before granting permission to dial (2), the handset confirms active ownership and digital audio (3), then the server opens the selected provider (4). No reconnect or redial follows an ambiguous result. One socket carries one call. Binary audio messages contain 960 bytes of mono signed PCM16 at 24 kHz, 20 ms each. A one-byte 1 flushes playback on interruption. Credentials, model instructions and provider selection stay server-side. No chat history, action tools, recording or transcript storage is enabled by this path. Providers may process audio and produce transient transcription events under their own terms.

### Implementation and recovery

- `src/Drover.Companion/CellularSession.cs` and `src/Drover.Connector/ConnectorApi.cs` use the existing keystore-backed pairing and a private unnamed socket pair. `Cellular/CellularCalls.java` binds an outgoing call to a fresh nonce, exact account, full number, direction and platform object. If Android strips the nonce or sends no callback, automation cannot safely hang up. **Use the normal dialer to end the call.** Check mute there if another call is waiting.
- `Cellular/AudioBridge.java` and `CallAudio.java` use a non-daemon Shizuku UserService. It checks the real shell UID, Android attribution, permission, caller, call mode and microphone mute. Unsupported system methods fail closed. No acoustic fallback, arbitrary privileged commands, public listener or accessibility-based audio access is provided. Binder death, timeout and stop release media. Check the dialer after process death.
- `src/Drover.Server/Voice/CellularEndpoint.cs` periodically rechecks pairing and grant validity. `CellularMedia.cs` bridges the socket to `VoiceService.OpenCellular` and the existing `IRealtimeVoiceSession`. The normal `PhoneTools.cs`, `PhoneCallService.cs`, `IPhoneCaller` and `BlandPhoneCaller.cs` path stays separate. There is no paid fallback.
- To roll back, disable the server grant and choose **Pause cellular calling**. This stops automation, clears the SIM proof and disables the Telecom service and Shizuku provider. The Android operation stays allowed across pauses. Resume through setup and verify the SIM again. Revoking Shizuku alone does not reset Android’s saved operation. To remove that grant entirely, uninstall Companion, which also removes pairing and local settings. End any remaining call manually. Reverting the patch and rebuilding removes the feature.

### Hardware gate for issue #1748

| Target | Local check | Ordinary dialer and call ownership | Two-way media and latency |
| --- | --- | --- | --- |
| OnePlus 15 | Untested | Untested | Unmeasured |
| Pixel and another OEM | Untested | Untested | Unmeasured |

No SIM handset or consenting second endpoint was available for this change. Before enabling any provider, obtain separate test authorization and use only consenting participants and allowlisted test endpoints. Record sanitized build, API level, modem count, selected voice account alias, Shizuku version and backend. Recheck after reboot or OS changes. Keep numbers, identifiers, credentials, recordings and transcripts out of reports.

1. Verify the ordinary dialer remains in control. Confirm documented eligibility, exact platform identity, direction and account. Reject ambiguous, manual, waiting, conference, emergency and service calls. Stop if access requires bypassing restrictions or replacing the dialer.
2. Verify separate inbound and outbound consent, disclosure, local stop, private lock-screen notification, server and device policy, stale heartbeat, replay and tenant isolation. Confirm revocation, unpair, binder death, process death and network loss release only owned resources with no redial.
3. Independently identify different digital signals at each endpoint with handset audio isolated. Check answer, DTMF, interruption, disconnect and route restoration. Frame counters alone cannot prove delivery. Measure p50 and p95 transit, first audio and turn latency over 15 and 30 minutes with packet loss and network transitions.
4. Block release until recovery, distribution, carrier, privacy and consent reviews pass. Keep recording off. No acoustic fallback, accessibility workaround or remote privilege grants.

Android 13 baseline references are [PackageManager and TelephonyManager](https://android.googlesource.com/platform/frameworks/base/+/0d3ff311e6e80dee7fe88a2a2cfa272ce231c3c6/), [audio policy](https://android.googlesource.com/platform/frameworks/av/+/d722067c74786ab5683405e6caef1ca25543ac7f/services/audiopolicy/service/AudioPolicyInterfaceImpl.cpp) and [Telecom](https://android.googlesource.com/platform/packages/services/Telecomm/+/3f4456d1b27cc019b4bc4f79fda8273d4506ea95/src/com/android/server/telecom/InCallController.java). Verify the actual OEM build before drawing conclusions about call control or media access.
