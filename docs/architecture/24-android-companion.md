# 24. The Android companion: a phone's screen

Status: design, with the first build beside it. Built: the server takes a screen whose platform is `android`; Android's own refused apps in the connector library, and which of them a person's choice lifts on a phone (`ScreenLimits.PersonMayLift`); the companion's two switches as the `ScreenChoices` a desktop already has; the companion's logic that needs no phone, with its tests; and the companion app itself (`src/Drover.Companion`), which CI builds. Not verified: the app has not been packaged or run on a phone, see "What is not checked yet". Not built: the hand-over of a pairing from the DroverHand app, and signing and publishing the companion's APK. Decision: [ADR 0044](../adr/0044-an-android-companion-offers-the-phones-screen.md). Tracking: issue 1604, under issue 1517.

A person installs a second, small app beside DroverHand on their Android phone, pairs it, turns on its accessibility service, and a bot they talk to can then see the apps on that phone and use them, with the six `local.*` screen tools a desktop already has. It is opt in at every step, and the person stops it from a notification or by touching the screen.

Read [22-your-own-computer.md](22-your-own-computer.md) and [23-local-connector.md](23-local-connector.md) first. This document says only what differs on a phone. Everything it does not mention is as those two say: the tools, their grants, the approval once per conversation, `AllowLocalScreen`, the root run started by the person's own message, the picture that is never stored, one session and one holder, and the checks `ScreenJobs` makes before a screen is touched.

## The companion is a connector

The companion is one more program that hosts `Drover.Connector`, as `drover-connector` and the desktop app are. It pairs with a one-time code, holds its own `ConnectorBearer` credential, sends its state, claims jobs, and answers them. The server cannot tell it from a desktop except by the platform it reports.

- **Why not through the DroverHand app.** The other way is for the companion to hand its screen to the DroverHand app on the phone, and for that app to be the connector. Then the app everybody installs would carry the connector and a channel to a service that drives the screen, the two apps would need a protocol of their own that only they speak, and a bot could use the phone only while Android keeps the DroverHand app's process alive. An accessibility service is kept bound by the system for as long as it is on, so the companion is the one process that is there when a job arrives.
- **What the DroverHand app carries.** Nothing of this. No accessibility service, no screen code, no connector. Its part is to show the pairing code, as it does for any computer.
- **What the companion carries.** `Drover.Connector` and `Drover.Contracts`, and Android's own APIs. No interface framework, no package that DroverHand does not already use.

The companion offers no folders and no agents: it reports a screen and nothing else. The four folder tools find nothing on it.

## Pairing

**Built: the person carries the code.** "Add a computer" in any DroverHand client (the app on the same phone, or a browser) shows the one-time code and the command `drover-connector https://drover.example ABCD-EFGH-JKLM`. The companion's first screen has two fields, the server's address and the code, and "Paste": pasting the copied command fills both. `PairingText` reads the command, or an address and a code on their own, and `ConnectorHttp.Check` refuses an address that is not HTTPS. The companion then pairs (`POST /api/connector/pair`), names itself after the phone's model, and shows what the server answered: "Pair this phone with Sam's account in Home on drover.example?" with "Pair" and "Don't pair". "Don't pair" removes the connector from the server (`DELETE /api/connector`) and forgets the token, as the command line program does when its person declines. Nothing runs before "Pair".

The code is the person's own, valid for ten minutes, good for one use, and reaches the companion by the person's own hand. No other app takes part, so no app can pair the companion with somebody else's server.

**Designed, not built: "This phone" in the DroverHand app.** On Android, the Computers screen gains a card that asks the server for a code and hands it to the companion with an explicit intent, so nothing is copied. Each app checks the other's signing certificate against a digest compiled into it before a code is sent or taken, because a package name alone can be claimed by any app installed first. The companion's question ("Pair this phone with...") stays. This is a change to a screen of the DroverHand app and comes as its own issue.

The refresh token is kept in a file in the companion's own storage, encrypted with a key that Android's keystore holds and never gives out. The app takes no part in device backup.

## What the server sees

`PUT /api/connector/state` takes `screen.platform` `android` beside `windows`, `macos` and `linux`. A screen tool's description then ends "The computer runs Android: a phone or a tablet. Its keys are enter, backspace, escape for Back, super for Home, menu for the recent apps, page_up and page_down.", so the bot knows before its first call. Nothing else on the server changes: a phone is a computer the person paired, named as they named it.

`LocalProcess.Platform` answers `android` on Android, and a connector reports its screen with the platform its `ScreenLimits` were made for.

## The six jobs on a phone

`PhoneScreen` implements `IScreen` over the accessibility service. `ScreenJobs` checks every job first, exactly as on a desktop.

| Job | On the phone |
| --- | --- |
| `screen_windows` | The windows on the screen now (`AccessibilityService.getWindows`): each app window and each system window, with the app's name, the window's title, and the app's package name as what the system calls it. The keyboard's window and the companion's own are never listed. A phone shows one or two apps at a time, so the list is short |
| `screen_look` | The whole display through `AccessibilityService.takeScreenshot`, cut to the window, scaled so its longest side is at most 1280, as PNG; and the window's node tree as text. With no window: the display, no tree |
| `screen_click` | An element: the node's own click action, or its nearest clickable parent's. A point: a tap gesture. `right` is a long press. `middle` is refused in words. `double` taps twice |
| `screen_type` | The field's set-text action with what it holds now and the piece added. Into the element named, or the one that has the keyboard |
| `screen_key` | One key at a time: `enter` (the field's own enter action), `backspace`, `escape` (Back), `super` (Home), `menu` (the recent apps), `page_up` and `page_down` (the first thing that scrolls). Any other key, and any two together, is refused in words: "A phone has no key like that..." |
| `screen_scroll` | An element: its scroll action, or its nearest scrolling parent's, once per wheel click. A point, or neither: a swipe gesture at the point or the middle of the window |

**The tree.** `PhoneTree` writes one line per node that says something: its kind (the last part of its class name), its text or description, what state it is in (checked, off, focused), and an `element` id for a node that can be clicked, typed into or scrolled. The text of a password field is never written. A node with no area is left out. The tree stops at 4,000 nodes and each text at 200 characters. Ids are good for the last look at that window; an element that has gone since is answered "That element is no longer on the screen. Look at the window again."

**Opening an app.** A bot presses `super` for Home, lists the windows, and taps the app in the launcher, which is an app like any other and asks for its yes. A job that opens an app by name would be a seventh kind and is not in this layer.

**The picture.** `takeScreenshot` is the service's own capability (`canTakeScreenshot`), given when the person turns the service on. It needs Android 11, which is therefore the oldest system the companion installs on. Android leaves a window an app marked secure black in that picture, so what a bank or a password field chose to hide is hidden from the bot as well. Android allows one picture a second; a look that comes sooner waits for it.

MediaProjection, which issue 1604 names, is not used. It asks its own question every session, Android offers no way for a person to answer it once, it needs a foreground service of its own kind, and it pictures secure windows no better. See the ADR.

**Background and foreground.** A desktop acts in a window behind the person's own. A phone has one screen and whatever a bot uses is on it. `PhoneScreen` therefore answers every action as done in the background and never asks for "Let bots take over the screen", which the companion does not have: turning the service on is that choice.

**A point must be the window's.** Before a tap, a long press or a swipe at a point, `PhonePicture.NotTheWindows` reads the windows on the screen now: when another window lies over that point (the keyboard, a notification that dropped in, a system dialog), nothing is sent and the bot is told "Something else is over that point now. Look at the window again." So a bot cannot type on the keyboard by tapping its keys, which would pass by the secure-field check, and cannot answer a system question by tapping through the app beneath it.

**Secure fields.** `Field` reads the node now: a password node is `Secure`, an editable one `Open`, anything else `Unknown`, and `ScreenJobs` types only into `Open`. No setting changes this.

**Locked.** A phone that is locked, or whose screen is off, answers "Sam's phone is locked." and runs nothing.

## Stopping

- **The notification.** While the phone's screen is offered, the companion keeps one ongoing notification: "Bots you allow can use this screen.", then "Atlas is using Mail." while a bot holds it, with **Stop**. Stop is `ScreenJobs.Pause`: the action that is running is cancelled, and every later job is answered at once with the paused sentence. While paused it says "Paused. No bot can use this screen." with **Resume**. Android 14 and later let a person swipe an ongoing notification away; the companion puts it back while the screen is offered.
- **A touch.** While a bot holds the screen, the person touching it pauses the same way. The service keeps a window one pixel in size that takes no touches and is told of each touch outside itself, which is every touch; it learns that a touch began and nothing of where or what. A bot's own taps and swipes arrive the same way, so `TouchWatch` does not count a touch that begins while one of the bot's gestures is being sent or within 250 ms after. A node action sends no touch at all.
- **Focus.** On a desktop the person focusing the bot's window pauses it. On a phone the app in front always has focus, so `PhoneScreen.Focused` answers none and the touch is what says the person took the screen back.
- **Resume** is the person's only: Resume in the notification, or in the companion.
- **Off.** Turning the accessibility service off in Android's settings ends everything at once. The companion then reports no screen, and the server deletes that phone's `screen` approvals.

The notification's own window belongs to the system's interface, which no bot is let into, and no setting lifts that. A bot cannot press Resume, or answer a question the companion asks.

## The person's yes, and the switches

The first action in an app in a conversation asks, as on a desktop. The question is a notification: "Atlas needs your yes to use Mail.", with "Allow once", "Always allow" and "Don't allow". Until it is answered each action in that app gets that sentence and the run does not wait. "Always allow" is kept in a file on the phone, listed in the companion under "Apps bots may always use", each with Remove.

Three switches in the companion, each the person's own choice, kept on the phone only (`PhoneSettings`, a file in the app's storage). Nothing the server sends reads or sets them. The first two are the choices a desktop has under "Advanced" ([22-your-own-computer.md](22-your-own-computer.md), "What the person can turn off", [ADR 0043](../adr/0043-a-person-may-loosen-the-screens-safeguards.md)): `PhoneSwitches.Choices` turns them into the `ScreenChoices` the companion hands `ScreenJobs.Choices`, which is the one place a person's choice reaches the checks. The third is the companion's own.

| Switch | Default | What it changes |
| --- | --- | --- |
| "Always allow every app" | Off | On: no app asks; an app the person answered "Don't allow" for in a conversation stays refused there. `ScreenChoices.AskForEachApp` false |
| "Let bots into password and money apps" | Off | On: an app that keeps passwords or money is treated like any other. It still asks for its yes unless the switch above is on. `ScreenChoices.RefuseApps` false, which on Android lifts those apps only (`ScreenLimits.PersonMayLift`) |
| "Pause when I touch the screen" | On | Off: a touch no longer pauses. Stop in the notification always does. Not a `ScreenChoices` flag: the companion reads it when a touch begins |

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
| `Phone/*.cs` | Everything that needs no phone: `PhoneTree`, `PhoneKeys`, `PhonePicture`, `TouchWatch`, `PhoneSettings`, `PairingText`, `PhoneGuide`. Compiled into `Drover.Connector.Tests` as well, where its tests are |
| `ScreenService.cs` | The accessibility service: what Android gives the companion while it is on, and the one-pixel window that is told a touch began |
| `Companion.cs` | One for the process: pairing, the switches, the `ConnectorLoop` while the service is on, Pause and Resume |
| `PhoneScreen.cs` | `IScreen` over the service |
| `MainActivity.cs` | The one screen: the list above, the three switches, the apps always allowed, Pause and Resume, "Remove this phone" |
| `ScreenNotices.cs` | The ongoing notification, the question for an app, and `NoticeReceiver`, which takes their buttons and is not exported |
| `KeystoreTokenStore.cs` | `IConnectorTokenStore`: the refresh token in a file encrypted with a key the Android Keystore holds |
| `Packages.cs`, `AndroidLog.cs` | An app's name as the phone shows it; the log |

It asks for the network, for notifications, and to read whether Advanced Protection is on (so it can say why the service cannot be turned on), and its service may be bound only by the system as an accessibility service. It declares that it looks up the names of apps that can be started, to show "Mail" for a package name.

## Signing and release

- The companion is built by the job that builds the DroverHand APK (`android-build.yml`), from the same commit and with the same version, checked for its package name, version and accessibility service, and uploaded as its own artifact, `unsigned-android-companion-apk`. A pull request that changes `src/Drover.Companion` or `src/Drover.Connector` runs that job. That is the whole of the CI change, and it is in this layer. The project is in no solution, because it builds only with the Android workload.
- **Not built, and the owner's to set up:** the companion is signed with a key of its own, never the DroverHand app's, so neither app can be replaced by the other's signer, and a person who trusts one has not thereby trusted the other. The signing step is the one the DroverHand APK already has (align, sign, verify the certificate against the digest the environment names, write the SHA-256), with its own keystore secret and certificate digest. The signed file `drover-companion-<tag>.apk` and its `.sha256` are attached to the same GitHub release as the app. Release notes say how to check the digest and how to install from a file.
- It is distributed from GitHub releases only. It is never submitted to an app store: stores limit apps that use accessibility to drive other apps, and the companion must not be mistaken for an accessibility tool, which it does not claim to be (`isAccessibilityTool` is not set).
- No image, no registry.

## What is not in this layer

The hand-over from the DroverHand app; signing and publishing; opening an app by name; dragging, pinching and held touches; a second display; a work profile's apps; tablets' desktop windows beyond what `getWindows` lists; an ADB path for developers (issue 1604 names it as optional); iOS, which has no way for one app to control others.

## What is not checked yet

Said plainly. The companion's Android code (`ScreenService`, `PhoneScreen`, `Companion`, `MainActivity`, the notices, the token store) has been compiled against the Android reference assembly with the repository's analyzers and no warnings. It has not been packaged into an APK where it was written, because the Android SDK could not be downloaded there, so the CI steps above have not run either: resources, the manifest, linking and trimming are unproven until that job passes. It has not run on a phone or an emulator, and its screen has not been looked at in dark or light. Nothing here says a bot has read or tapped in an app on Android; the picture, the gestures, the touch window and the notifications are written to Android's documentation and untried. Issue 1604's acceptance criteria that need one (the guide reaches an enabled service on a sideloaded install; a bot reads and taps; Stop halts within one action; refused apps are never acted on, on Android 13 and 15) are open until a `Live` run by hand is recorded.

## Tests

- `Drover.Server.Tests`: `ConnectorStateTests.A_phone_reports_its_screen_as_android`, and the refused platform still refused.
- `Drover.Engine.Tests`: `LocalScreenToolsTests.A_phone_is_described_with_its_own_keys`.
- `Drover.Connector.Tests`, `ScreenJobTests`: `On_a_phone_password_and_money_apps_stay_refused_until_their_person_lets_bots_in`, `On_a_phone_no_choice_lets_a_bot_into_settings_a_shell_or_the_app_itself`, `A_screen_is_reported_with_the_platform_of_its_limits`, beside the tests of the choices themselves that doc 22 lists. `ScreenLimitsTests`: Android's refused apps and the ordinary ones that pass, and `Which_refused_apps_a_person_may_turn_off_depends_on_the_system`.
- `Drover.Connector.Tests`, `Companion/`: `PhoneTreeTests` (a password's text is never written, ids only on what can be used, the limits), `PhoneKeysTests`, `PhonePictureTests` (scaling, a point mapped back, a point another window covers), `TouchWatchTests`, `PhoneSettingsTests` (safe defaults, a file that cannot be read, the two switches as `ScreenChoices`), `PairingTextTests`, `PhoneGuideTests` (the steps in order, and Android's description of the service equal to the companion's).
- `Live`, by hand on a phone with Android 13 and with Android 15, recorded in the pull request: the four acceptance criteria above.
