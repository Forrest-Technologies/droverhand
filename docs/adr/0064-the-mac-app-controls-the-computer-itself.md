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
- The driver runs with those permissions, and its file lies in a folder that other programs of the person can write to. So `driver.json` also names the code hash of the driver. The helper gives this hash to macOS together with the start (`NSTask.launchRequirementData`), and macOS ends any other program before its first instruction. A look at the file alone would leave time to replace it. A program that is started held, looked at and then let go is not safe either, because every program of the person can let it go. macOS has this rule since 14.4, so an older one shares folders and no screen. The app says so before it asks for a permission or downloads the driver.
- A command that a bot runs must not inherit those permissions. The helper starts each command through its own program, which first gives up the responsibility of DroverHand (`responsibility_spawnattrs_setdisclaim`). Apple does not document this call. Chromium, Firefox and LLDB depend on it. If macOS ever drops it, commands are refused and do not run with the permissions. `drover-connector --allow-screen` separates its commands in the same way.
- A second process of the helper keeps the process id of each command. It ends them when the helper crashes, or when the app ends a helper that hangs. A command waits until that process has its id.
- The app keeps the pairing in its Keychain and gives it to the helper over the pipe. Each request of the helper has a random number that only the app's native code sees, so JavaScript, which sends its commands over the same pipe, cannot answer it. Only the signed app can read that item, and in the app only its native code: the storage that JavaScript uses cannot name it. Other programs of the person, which include the commands of a bot, can neither read it there nor look into the memory of the app or the helper.
- Every file of the helper is signed with DroverHand's team and the hardened runtime, without entitlements. `client/desktop/code-macos-arm64.txt` lists that code. The build and the signing tools refuse an app that holds any other. The signing tools also compare DroverHand's own Python files with the checkout.
- Closing the window, signing out or quitting stops sharing.

## Consequences

- Two names can ask for a private folder such as Documents: DroverHand when a bot reads a shared file, and DroverHandDesktop when a command does.
- A command that deliberately starts its own session can outlive Stop. macOS has no job objects. It has no screen or keyboard permission.
- On Windows and Linux, and with `drover-connector`, the pairing stays in a file that only the person's account can read. A command that a bot runs there has the person's own rights, so it can read that file. Those systems do not separate the programs of one person from each other. With the credential, a program can act as this computer: take its jobs, answer them, say which folders and screen it shares, and remove it. It cannot act as the person. A refresh replaces the credential, and the old one stays valid until the new one is used. After that, a use of the old one ends the pairing.
- The check before the first instruction depends on System Integrity Protection, which each Mac has on unless a person turns it off. On GitHub's hosted Macs it is off, and macOS did not enforce the check there. Other Macs without it can behave in the same way. The helper then still looks at the running code and ends a wrong program, which can have run for a moment with DroverHand's permissions. The screen stays available on such a Mac, and this is an accepted risk: another program must already run as the person and replace the driver in that moment, and the person chose a Mac with less protection between programs.
- The signing tools do not prove where the compiled Python, the packages and `main.jsbundle` come from. They come from the build of the same commit, which runs in the same job just before the signing and checks each download against a committed hash.
- An unsigned build offers folders and refuses the screen, because macOS would not keep its permissions. It has no Keychain either, so it forgets the pairing when it quits.
- The app grows by about 60 MB for its own Python.
- "Reset permissions" from 0042 is not built. The signed identity stays the same between updates, so permissions stay valid.
