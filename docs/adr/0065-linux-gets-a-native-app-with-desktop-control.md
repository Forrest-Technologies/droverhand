# 0065. Linux gets a native app with desktop control inside it

- Status: Accepted
- Date: 2026-12-23
- Source: Owner decision on 2026-12-23: Linux gets a desktop app, and desktop control on Windows, macOS and Linux is part of the app, not a separate companion. [Issue 2013](https://github.com/Forrest-Technologies/droverhand/issues/2013)
- Amends [0058](0058-droverhand-is-react-clients-and-a-python-server.md), which removed the last Linux app without a replacement. Extends [0053](0053-shared-react-client.md), [0063](0063-windows-gets-a-native-app-with-desktop-control.md) and [0064](0064-the-mac-app-controls-the-computer-itself.md) to Linux.

## Context

Linux had the browser client and the command-line connector. The app must draw the shared screens with native controls, because the owner rejected web views for device apps.

React Native has no Linux host of its own. These were the options:

| Option | Why not, or why |
| --- | --- |
| Electron, Tauri or another web view | Rejected by the owner for device apps. |
| A host written here on React Native's C++ core | Text layout, input, scrolling, lists and accessibility would all be ours to write and keep. |
| React Native for Windows or macOS | They do not run on Linux. |
| Basalt 0.2 | A host for React Native's C++ core that draws with GTK 4. It supports React Native 0.88, which the other apps use, reports roles and labels to assistive software, and has the MIT license. |

## Decision

- `client/linux` is a Basalt app with its own `package.json` and lockfile. It uses the React Native and React versions of `client/package.json` and draws the same `client/src` screens as every other app.
- The native modules have the names and methods of the Windows ones, so shared code keeps one set of host ports.
- Every C++ source that the app compiles is fetched by commit. `client/linux/sources.json` holds the commits, and the build stops when Basalt wants other versions.
- The build turns on `Intl` in the JavaScript engine, which is off there by default. The shared screens sort, format dates and use time zones with it. It works with ICU from the person's system. Its number format and its change to small or capital letters are only stubs, so `client/src/linuxText.ts` replaces them.
- The build corrects three faults in Basalt with a patch in `client/linux/patches`: a field that went away while it had the focus crashed the app, moving only the caret emptied a field, and a text ended at its first line break. The build stops when the patch no longer fits. Each part goes when a release of Basalt has that fix.
- Desktop control works as on macOS: the app starts the helper of `client/desktop` with its own Python and talks to it over inherited pipes. A second process of the helper ends a bot's commands when the helper crashes. A person never sees or installs it separately.
- Sign-ins are kept in the person's keyring through the Secret Service. Without a keyring they stay in memory and are gone when the app quits. A locked keyring is an error and never looks empty.
- The screen is offered on X11 only. A Wayland session is refused in words, and folders still work there. [Issue 1599](https://github.com/Forrest-Technologies/droverhand/issues/1599) tracks Wayland.
- GTK, libsoup, libsecret and the other system libraries come from the person's system and are linked dynamically. The app does not ship them.
- Each release holds a `.deb` and a plain archive for x64 and ARM64. The release job publishes nothing when one family fails.

## Consequences

- Basalt is young and has one main author. Its exact version and every source under it are pinned, its license lets us keep a copy, and the app's own modules touch it in few places. If it stops, the choices are to maintain that copy or to move to another host. The shared screens do not depend on it.
- Building takes long the first time, because the JavaScript engine and React Native are compiled from source. CI keeps both between builds.
- The packages are built on Ubuntu 24.04 and need its library versions or newer ones.
- Many desktops start a Wayland session by default. A person there has to choose the X11 session at sign-in before a bot can use the screen.
- GTK 4 gives password fields the role of any other text field and hands out what they hold. The helper compares the text a field holds with the text it draws. A bot gets the words of a field, and types in it, only when the two are the same. An empty field shows no difference, so there the words of the window and the other fields of the program decide.
- X11 does not separate the programs of one person from each other. Every program in the session, with or without DroverHand, can read the screen and send keys.
- The pairing stays in a file that only the person's account can read, as on Windows. [0064](0064-the-mac-app-controls-the-computer-itself.md#consequences) says what a command of a bot could do with it.
- A command that deliberately starts its own session can outlive Stop, as on macOS.
- Calls, dictation, spoken replies, the share sheet and the taskbar state are not in this app yet. The client leaves those controls out.
- A closed app gets no notifications, because no push channel for Linux exists yet.
