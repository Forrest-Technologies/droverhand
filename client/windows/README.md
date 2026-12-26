# DroverHand for Windows

A native React Native for Windows app for x64 and ARM64. It draws the shared screens in `client/src` and includes desktop control. [ADR 0063](../../docs/adr/0063-windows-gets-a-native-app-with-desktop-control.md) records why it has its own packages.

## Layout

| Path | Contents |
| --- | --- |
| `app/` | The C++ host: window, native modules, icon and version details |
| `desktop/` | Desktop control: the Python helper, its launcher and its packaging |
| `installer/` | The Inno Setup script for both processor families |
| `tools/` | Build, installer, notices and the checks that CI runs |
| `package.json` | React Native 0.85.3, React Native for Windows 0.85.4 and React 19.2.3, apart from the versions in `client/package.json` |
| `../index.windows.js` | The entry point that binds the native modules to the shared client |

## Build

Use Windows 11 with Visual Studio 2026 and its C++ desktop tools, Node 26, CPython 3.13 of the target processor family, and Inno Setup 6 for the installer.

```powershell
npm ci --prefix client/windows --ignore-scripts
client/windows/tools/build.ps1 -Architecture x64       # or arm64
client/windows/tools/installer.ps1 -Architecture x64
```

The staged app is in `client/windows/dist/x64` and the installer in `client/windows/dist/installers`. The app carries the Windows App SDK, the Visual C++ runtime and its own Python, so a person installs nothing else.

Without Windows you can still typecheck and bundle the shared source against the Windows packages:

```sh
npx --prefix client/windows tsc --noEmit -p client/windows
node client/windows/bundle.cjs
```

## Native modules

Each module follows the contract of the Apple host module of the same name, so shared code does not branch on the platform.

| Module | Job |
| --- | --- |
| `Drover` | Clipboard, secrets encrypted by Windows for this account, zoom keys, links, questions, notifications, the window's state and place, the icon beside the clock, the mouse wheel over a view, the find keys and Escape while find is open, and the keys of the sandbox keyboard and of text fields |
| `DroverHttp`, `DroverSocket` | Streaming HTTP and WebSocket requests through WinHTTP |
| `DroverFiles`, `DroverSharing` | File and folder dialogs, dropped and pasted files, files sent from Explorer, the Windows share panel |
| `DroverMedia` | Microphone and speaker for calls, voice messages and speech |
| `DroverRunStatus` | A quiet taskbar state while a run works or waits, with notifications on |
| `DroverDesktop` | Starts and ends desktop control |

Set `DROVER_LOG` to a file path to record native and JavaScript warnings. It is off by default, because an error can hold conversation content.

## Notifications

**Settings → Notifications** turns them on for this computer. The app then starts with Windows and keeps running when its window closes, with an icon beside the clock. A notification opens its conversation, or Chats when several conversations sent one. **Quit DroverHand** in the icon's menu ends the app, and notifications stop until it starts again, by hand or at the next sign-in to Windows. Turning them off, or removing the app, also removes it from the programs that start with Windows. Without them, closing the window ends the app.

Screen and folder sharing never continue without a window. Closing it stops the session.

## Desktop control

Open **Computers** and choose **Pair this computer**. For each session, turn on the screen, then the mouse and keyboard, and add folders. A bar above every screen shows what a bot is doing, asks before a bot clicks or types in an app, and pauses or stops the session. A dialog covers it, but Esc pauses the screen from any app. A bot with screen access can see everything on the screen and use apps you allow in the background. **Mouse and keyboard** also lets it bring those apps to the front and take over. A bot with a folder can run commands with your Windows rights. Stopping a session that shared folders also ends the programs its commands started. The icon beside the clock says when bots can use the computer.

`DroverHandDesktop.exe` does the work. It runs the same connector and screen host as the command line connector, and speaks one JSON object on each line over standard input and output:

- The app sends `pair`, `unpair`, `start`, `stop`, `pause`, `resume`, `answer`, `load`, `check` and `allow`.
- The helper answers with its whole state whenever it changes. The pairing credential is never part of it. `block` in the state is what stands in the way of the screen, and the app shows it before the person starts ([details](../../docs/architecture/22-your-own-computer.md#before-the-person-shares)).
- The helper ends when the app closes the pipe. A Windows job object ends it, and everything it started, if the app crashes.

It keeps the pairing in `%LOCALAPPDATA%\DroverHand\Companion`, where the earlier companion kept it. Bots cannot use DroverHand's own windows, because the screen host refuses every program whose name contains the product name.

`python client/desktop/test_helper.py` tests it against a local sample server on any system that has the backend packages. `--driver` also offers the real screen.

## Checks

[windows-app.yml](../../.github/workflows/windows-app.yml) runs on GitHub's Windows computers for every change to the client: on x64 for a pull request, and on x64 and ARM64 after a merge to `develop`. For a change that may act differently on ARM64, also start it by hand on the branch. It typechecks, builds, starts the app, tests desktop control with the real screen, builds the installer, installs it twice, checks that it never replaces an open app, walks through sign-in, chat, every tab and screen sharing in light and dark, and uninstalls it. The walk-through uses UI Automation, which is what Narrator uses. Its pictures are attached to the run.

`tools/screen/check.ps1` uses a small window through the real screen driver, as a bot would: a click, typing, a list that opens, a slider, rows with keys held, a drag and menus. The window writes down what reached it.

`tools/features.ps1` checks what needs a real mouse, keyboard or second window: the time zone, zoom, announcements, questions, the message menu and actions, the find keys, moving through search results and knowledge pages with the arrow keys, the wheel on the drawing of links, importing a folder of pages, sending and starting a line with Enter, reading back during a reply, choosing, saving, pasting and dropping files, a file sent from Explorer, the encrypted sign-in, the version and notices, notifications with the window closed, the window's place, a sandbox screen, and a shared folder. `tools/voice.ps1` checks a call with a moving avatar, dictation and read aloud. Those computers have no sound device, so it starts the installed app with a bundle in which `voice-check.js` replaces the microphone and the speaker. Real sound still needs a check on a real computer.

`features.ps1`, `voice.ps1` and the other scripts that open the app use the Windows account they run in, so they refuse to run unless `CI` is `1` or `true`. On GitHub's own computers they also change three settings of the whole computer, one of them the time zone.

## Releases

A merge to `develop` updates the fixed [Windows preview release](https://github.com/Forrest-Technologies/droverhand/releases/tag/windows) with both installers and their checksums. If either processor family fails, neither is published.

The installer needs no administrator rights. It never replaces an open app, and says how to quit one that has only its icon beside the clock. It refuses the wrong processor family, registers the app's link address and adds DroverHand to **Send to** in Explorer. It has a new identity, so it does not replace the retired Windows app. People can remove that one in Windows settings.

## Known limits

- The installers are not signed, so SmartScreen warns before the first start.
- Notifications need the app to run, with or without its window. An inactive window can show a bundled portrait. Private hides bot details and Detailed allows short previews. No push channel for Windows exists yet.
- The app sends to the Windows share panel but is not a target in it, because only a signed package can be one. Files arrive through **Send to** in Explorer, by dropping or by pasting.

## Workarounds for React Native for Windows 0.85

Check each one when the package is updated, and remove it when the release no longer needs it.

| Where | Problem in 0.85.4 |
| --- | --- |
| `View.js`, put in place by `bundle.cjs` | A first child that arrives after its parent's background is drawn behind it. Fixed upstream, not yet released. |
| `View.js` | `transformOrigin` is ignored, so a transform turns and scales around the top left corner of its view. |
| `Text.js`, put in place by `bundle.cjs` | Text keeps its old line breaks when only its width changes. |
| `Text.js` | The background, underline or strikethrough of a part of a text is drawn only when the part has another color. |
| `ScrollViewNativeComponent.js`, put in place by `bundle.cjs` | A list that scrolls during a click takes the press away from the button, also in a dialog in front of it. A click on a scroll bar also presses the row under it. A scroll bar never comes back after everything fitted once. |
| `ringRoom` in `client/src/ui.tsx` | A scrolling list cuts off the right side of the focus ring. |
| `droverWindow` in `client/index.windows.js` | The size of the window is read once and never again. |
| `client/src/TextField.windows.tsx` | A text change from the app is ignored after the field loses focus. On ARM64 a single line starts at the middle of its field. |
| `client/src/Modal.windows.tsx` | A dialog is always nearly as tall as the screen. Without a title bar, its window is taller than its content. Nothing in it has the focus, and a removed control keeps it, so it hears no key. Unless it sits in a corner of its own, a click in it ends when the mouse moves. |
| `client/src/Pressable.windows.tsx` | Assistive software can press only controls that handle its events. |
| `Icon` in `client/src/ui.tsx` | An image keeps its first tint. |
| `Face`, `LiveAvatar.windows.tsx` and `LiveSandboxScreen.tsx` in `client/src` | An image keeps the size of its first picture. |
| `LiveRegion.js` | A change in a live region is never announced. |
| `client/src/TextField.windows.tsx` | Esc has another name than on the other platforms. |
| `client/src/TextField.windows.tsx` | A text field with several lines acts on Enter and the arrows without reporting them, also when they are in `keyDownEvents`. Shift+Enter leaves a vertical tab in its text. |
| `client/src/confirm.windows.ts` | In an alert, Enter confirms the action and Esc does nothing. |
| `client/src/screenKeys.windows.ts` | A text field acts on Ctrl+C, the arrows and other keys without reporting them, and reports its first change twice. |
| `client/src/wheel.windows.ts` | The mouse wheel is never reported to JavaScript, and a list that can scroll takes it before any view hears of it. |
| `droverState` and `droverMotion` in `client/index.windows.js` | The app always counts as active, and a change of the animation setting is never reported. |
