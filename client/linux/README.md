# DroverHand for Linux

A native app for x64 and ARM64. It draws the shared screens in `client/src` with [Basalt](https://github.com/vincentvella/basalt), a React Native host on GTK 4, and includes desktop control. [ADR 0065](../../docs/adr/0065-linux-gets-a-native-app-with-desktop-control.md) records why.

## Layout

| Path | Contents |
| --- | --- |
| `native/` | The native modules in C++, and `launch.c`, the program a person starts |
| `native/tests/` | Checks of the native code that need no window |
| `../desktop/` | Desktop control: the Python helper that the Mac app also uses |
| `package/` | The desktop entry |
| `notices/` | The native components the app contains, and their terms |
| `tools/` | Sources, notices and the checks that CI runs |
| `patches/` | The corrections to Basalt that `build.sh` puts in before it compiles |
| `sources.json` | The commit of every C++ source that is compiled into the app, and the build options that are turned on in it |
| `../index.linux.js` | The entry point that binds the native modules to the shared client |

## Build

Use Ubuntu 24.04 with Node 26 and CPython 3.13.

```sh
sudo apt-get install $(grep -v '^#' client/linux/packages.txt)
npm ci --prefix client/linux --ignore-scripts
client/linux/build.sh 0.1.0
client/linux/package.sh 0.1.0
```

The staged app is in `client/linux/dist/app` and the packages in `client/linux/dist/packages`. The first build compiles the JavaScript engine and React Native, which takes about ten minutes on GitHub's computers and longer on a small one. Set `DROVER_THIRD_PARTY` to a folder that keeps their sources and the engine, and `CMAKE_LAUNCHER=ccache` to keep the compiled objects.

Without Linux you can still typecheck and bundle the shared source:

```sh
npm --prefix client/linux run check
```

## Install

```sh
sudo apt install ./DroverHand-Linux-x64.deb
```

The `.deb` is for Ubuntu 24.04. The `.tar.xz` holds the same files for other systems, which need the same versions of the libraries that the `.deb` depends on. Unpack it and start `droverhand/droverhand`.

## Native modules

Each module has the methods of the Windows module of the same name, so shared code does not branch on the platform.

| Module | Job |
| --- | --- |
| `Drover` | Clipboard, sign-ins in the person's keyring, zoom keys, keys that a field claims, links, notifications, notices |
| `DroverHttp`, `DroverSocket` | Streaming HTTP and WebSocket requests through libsoup |
| `DroverFiles` | File and folder dialogs |
| `DroverDesktop` | Starts and ends desktop control |

`droverhand` hands a second start or a link to the open window over the session bus. It starts the app when there is none.

## Desktop control

Open **Computers** and choose **Pair this computer**. It works as in the [Windows app](../windows/README.md#desktop-control).

- **The screen needs an X11 session.** Under Wayland the app says so and offers folders only. On the sign-in screen of Ubuntu, the gear button offers "Ubuntu on Xorg" where it is installed.
- **Windows are read through AT-SPI**, the accessibility service. The package installs it. Many desktops keep it off. Then the card says so and has a button, **Turn on accessibility**.
- **Esc pauses the screen** from any app while a bot uses it.
- **The desktop must say whether it is locked.** Without that answer a bot can neither look nor act, and the card says why the screen is off.
- **The driver needs `libX11.so.6`, `libXi.so.6` and `libxkbcommon.so.0`.** The card names the ones that are missing.
- **A password field is the person's.** GTK 4 does not mark one, and hands its real text to anyone who reads the window. So a bot gets the words of a GTK 4 text field, and types in it, only when the program gives no sign that the screen shows something else. DroverHand types into such a field itself, because the driver picks another field when the one it was given takes no text. It types only into the field that the bot saw, and reads afterwards what the field made of the text.

`DroverHandDesktop` does the work, over standard input and output as on Windows. It keeps the pairing in `~/.config/droverhand/desktop`, which only the person's account can read. Closing the pipe stops sharing, and a second process ends the commands of a bot when the helper crashes.

## Checks

[linux-app.yml](../../.github/workflows/linux-app.yml) runs on GitHub's x64 and ARM64 Linux computers for every change to the client. It typechecks, checks the native code with and without a keyring, builds, tests desktop control on a real X11 screen, where a bot types and clicks in another program, builds the packages, installs the `.deb`, walks through the app in light and dark, and removes it again. The pictures of the walk-through are attached to the run.

```sh
client/linux/native/tests/run.sh
client/linux/tools/session.sh /usr/bin/python3 client/linux/tools/journey.py client/linux/dist/app/droverhand pictures --screen
```

`tools/session.sh` gives a check a desktop session and a home folder of its own, so it cannot reach the windows or sign-ins of the person who starts it.

## Releases

A merge to `develop` updates the fixed [Linux preview release](https://github.com/Forrest-Technologies/droverhand/releases/tag/linux) with the packages of both processor families and their checksums. If either family fails, neither is published.

## Known limits

- No calls, dictation, spoken replies or share sheet yet. The app leaves those controls out.
- Notifications arrive only while the app is open. Pressing one shows the app, but does not open its chat.
- An empty password field of a GTK 4 program gives no sign of what it is. Words such as "Password" in the window, or another field of that program that hides its text, keep a bot out. Those words are English. Without them a bot can start to type there. Once the field hides that text, DroverHand removes it, but only when it is still exactly what the bot typed. Otherwise it removes nothing and asks for the person. It also removes nothing when the driver had to press the keys, which happens when no GTK 4 field takes the text in the background. What a person types in the instant between that check and the removal can be lost. While a field of the program hides its text, a bot also cannot type into its fields without a name.
- A GTK 4 field can hide its text behind an unusual character, such as `x` in place of a dot. A password made only of that character, such as `xxxx`, cannot be told from ordinary text.
- In a single line that repeats one character more than 128 times, such as a long row of dashes, a bot cannot type. The same goes for a shorter one, such as `1000`, in a program that tells only what its field draws.
- A bot cannot name one of several GTK 4 fields that look the same, such as two empty fields without a name. It has to click the field first and then type.
- A bot has to look again when a GTK 4 field changed since its last look, and when a field shortens or changes what is typed.
- Some GTK 4 fields keep the cursor in front of new text and do not let it be moved. There a bot types at most 32 characters at a time, and has to press End before the next ones.
- In a program that is not made with GTK 4, text for a field that takes none, such as a read-only one, goes to the field that has the keyboard. The driver does not say that it will.
- Numbers are written the English way, such as 1,234.5, in every language. The engine formats only dates by the language of the system.
- A message has no menu on the right mouse button. Use **More** below the message.
- The packages are not signed, and the app does not update itself.
- Files cannot be dropped on the window or pasted into a message yet. Use the attach button.

## Native component notices

See the [notice inventory](notices/components.json) for every native component and its terms. The app carries all texts in `THIRD-PARTY-NOTICES.txt`.

### Lucent conversion routines

```text
/****************************************************************
 *
 * The author of this software is David M. Gay.
 *
 * Copyright (c) 1991, 2000, 2001 by Lucent Technologies.
 *
 * Permission to use, copy, modify, and distribute this software for any
 * purpose without fee is hereby granted, provided that this entire notice
 * is included in all copies of any software which is or includes a copy
 * or modification of this software and in all copies of the supporting
 * documentation for such software.
 *
 * THIS SOFTWARE IS BEING PROVIDED "AS IS", WITHOUT ANY EXPRESS OR IMPLIED
 * WARRANTY.  IN PARTICULAR, NEITHER THE AUTHOR NOR LUCENT MAKES ANY
 * REPRESENTATION OR WARRANTY OF ANY KIND CONCERNING THE MERCHANTABILITY
 * OF THIS SOFTWARE OR ITS FITNESS FOR ANY PARTICULAR PURPOSE.
 *
 ***************************************************************/
/****************************************************************
 *
 * The author of this software is David M. Gay.
 *
 * Copyright (c) 1991, 1996 by Lucent Technologies.
 *
 * Permission to use, copy, modify, and distribute this software for any
 * purpose without fee is hereby granted, provided that this entire notice
 * is included in all copies of any software which is or includes a copy
 * or modification of this software and in all copies of the supporting
 * documentation for such software.
 *
 * THIS SOFTWARE IS BEING PROVIDED "AS IS", WITHOUT ANY EXPRESS OR IMPLIED
 * WARRANTY.  IN PARTICULAR, NEITHER THE AUTHOR NOR LUCENT MAKES ANY
 * REPRESENTATION OR WARRANTY OF ANY KIND CONCERNING THE MERCHANTABILITY
 * OF THIS SOFTWARE OR ITS FITNESS FOR ANY PARTICULAR PURPOSE.
 *
 ***************************************************************/
```
