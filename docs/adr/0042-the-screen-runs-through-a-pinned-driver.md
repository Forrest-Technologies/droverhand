# 0042. The screen runs through a pinned open source driver, structured first, in the background

- Status: Proposed in its pull request; supersedes part of 0038; the app, key and text limits can be turned off by the person ([0043](0043-a-person-may-loosen-the-screens-safeguards.md))
- Date: 2026-12-10
- Source: [22-your-own-computer.md](../architecture/22-your-own-computer.md), issue #1517, the owner's computer use research of 2026-12-09

## Context

ADR 0038 has the desktop app capture the screen and send input itself, by interop on each system (GDI and `SendInput`, ScreenCaptureKit and `CGEventPost`, XGetImage and XTest), and pause the bot at any key or pointer event from the person. Three problems:

- That is three platform drivers to write, sign and keep working through system updates, for work an MIT-licensed driver already does on all three systems. Other agent programs wrap it rather than writing their own.
- Pixels only. Every agent that does this well reads the accessibility tree first and uses pixels last, because a tree element is exact and costs fewer tokens than a screenshot.
- Global input acts in the foreground and moves the person's pointer, so any touch must pause the bot. The person cannot use the computer while a bot works.

## Decision

- **Driver.** On Windows, macOS and Linux the desktop app runs cua-driver (trycua/cua, `libs/cua-driver`, MIT; not the AGPL perception extension) as a child process speaking MCP over stdio, and implements the connector's `IScreen` as a client of it. DroverHand writes no capture or input interop.
- **Pinned and checked.** One file pins the driver's version and the SHA-256 of each platform's artifact. The app fetches the artifact the first time the person turns on "Let bots use this screen", never at install, checks the hash, and refuses to run on a mismatch. It never runs a remote install script. On macOS it also checks the app bundle's code signature before launch, and starts it through LaunchServices so the system's permissions attach to the driver's own identity, not to a terminal or to DroverHand. Any telemetry the driver has is turned off. Raising the pin is a pull request.
- **Structured first.** Bots get the apps and windows open, and a window's accessibility tree with its picture, and act on a tree element where one exists. Points in a picture are the fallback. A plain desktop picture stays available.
- **Background first.** An action targets one window of one app and goes to it without moving the person's pointer or taking focus. Where the driver cannot act in the background, the bot is told so in words. Foreground control, which moves the pointer, runs only when the person has turned on "Let bots take over the screen" in the app, off by default.
- **Stopping.** Esc anywhere, Pause in the app, or the person focusing the window the bot is working in, stops the current action and pauses the screen. Typing or clicking elsewhere does not. Only the person resumes. While a bot holds a window the app shows which app it is using, and a frame marks that window where the system allows one.
- **Apps.** The first action in an app in a conversation asks the person, once, naming the app. "Always allow this app" is kept on the computer and can be removed there. The device refuses, whatever the server sends: password managers, terminals and shells, system settings and security prompts, DroverHand itself, and banks and trading apps from a fixed list; key combinations that lock, log out, shut down, empty the trash or force-delete; typed text matching a fixed list of destructive commands; and typing into a field the tree marks as secure.
- **Asked when needed.** No permission is asked at install. Turning the switch on is the first use: the app names each missing system permission, opens that system's own settings page for the exact system version, watches until it is granted, and offers to restart when the system needs that. A check panel shows each condition with one sentence and a fix.
- **Wayland** is offered where the driver supports the desktop, and said in words where it does not.

Unchanged from 0038: the screen is a job kind of the connector, only the desktop app offers it, the tools are granted like any other and never to new bots, the picture is never stored, only a run started by the person's own message may use it, one root run holds the screen at a time, and `AllowLocalScreen` is the operator's off switch.

## Alternatives considered

- Keep the interop of 0038. Full control of every line, but three drivers to keep working through each system's updates, and still no accessibility tree.
- Fork the driver. Possible later if it stops being maintained; pinning keeps that open.
- Embed the driver as a library. The MCP boundary keeps a crash out of the app and keeps its code out of DroverHand's process.
- Pause at any input, as in 0038. Safer in one way, but the person cannot work while a bot does, and background actions no longer need it.

## Consequences

Screen work arrives on all three systems sooner and with the accessibility tree. DroverHand depends on a project it does not control: its behavior can change between versions, macOS updates can break its private interfaces, and a supply-chain fault in it would run with screen permissions. The pin, the hash, the signature check and the device-side refusals bound that. The driver's tool names and arguments are mapped in one place in the desktop head, so a change there touches one file. Pictures still go to the bot's model provider. The browser is not this layer: web work goes through a browser extension of its own.

## Reopen when

The driver's license changes, it goes unmaintained for six months, a pinned version cannot be verified, or a system it supports drops it.
