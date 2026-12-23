# 0064. The Mac app controls the computer itself

- Status: Accepted
- Date: 2026-12-23
- Source: Owner decision on 2026-12-23: desktop control on Windows, macOS and Linux is part of the app, not a separate companion
- Amends [0042](0042-the-screen-runs-through-a-pinned-driver.md), which gave macOS permissions to the driver's own identity through LaunchServices. Extends [0063](0063-windows-gets-a-native-app-with-desktop-control.md) to macOS.

## Context

The Mac app had no desktop control. The Python screen host knew macOS, but it started the driver in a mode that hands the work to a separately installed `CuaDriver.app`, which nobody had. So a Mac never offered its screen.

macOS grants Accessibility and Screen Recording to the *responsible* process: the app that started a chain of programs. 0042 wanted those permissions on the driver, so that DroverHand would not hold them. That needs a second app in System Settings with a name the person never installed, and any program can start that app and use its permissions.

## Decision

- The Mac app contains the same helper as the Windows app, in `Contents/Resources/Desktop`. The app starts it as a child process and talks to it over inherited pipes.
- The helper runs the pinned driver in its embedded mode, also as a child process. System Settings shows one name, DroverHand.
- The driver runs with those permissions, and its file lies in a folder that other programs of the person can write to. So `driver.json` also names the code hash of the driver. The helper starts the driver held, asks macOS which code it loaded, and lets only the pinned code go on. A look at the file alone would leave time to replace it.
- A command that a bot runs must not inherit those permissions. The helper starts each command through its own program, which first gives up the responsibility of DroverHand (`responsibility_spawnattrs_setdisclaim`). Apple does not document this call. Chromium, Firefox and LLDB depend on it. If macOS ever drops it, commands are refused and do not run with the permissions. `drover-connector --allow-screen` separates its commands in the same way.
- A second process of the helper keeps the process id of each command. It ends them when the helper crashes, or when the app ends a helper that hangs.
- Every file of the helper is signed with DroverHand's team and the hardened runtime, without entitlements. `client/desktop/code-macos-arm64.txt` lists that code. The build and the signing tools refuse an app that holds any other.
- Closing the window, signing out or quitting stops sharing.

## Consequences

- Two names can ask for a private folder such as Documents: DroverHand when a bot reads a shared file, and DroverHandDesktop when a command does.
- A command that deliberately starts its own session can outlive Stop. macOS has no job objects. It has no screen or keyboard permission.
- The pairing stays in a file that only the person's account can read, as with the connector on every system. A command that a bot runs has the person's own rights, which its approval says, so it can read that file too. The Keychain would not change that much, because the same command can start the helper that may read the item. The server limits it: the credential reaches only this computer's jobs, changes at every refresh, and a second use of an old one ends the pairing.
- An unsigned build offers folders and refuses the screen, because macOS would not keep its permissions.
- The app grows by about 60 MB for its own Python.
- "Reset permissions" from 0042 is not built. The signed identity stays the same between updates, so permissions stay valid.
