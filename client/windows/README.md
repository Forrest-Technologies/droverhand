# Windows host for the shared React client: proposal

Status: proposal, checked on 2026-12-19 against `develop` at `6bd72f063`. There is no Windows host code here. This document adds no dependency, approves no license and records no maintainer decision.

It follows [ADR 0058](../../docs/adr/0058-droverhand-is-react-clients-and-a-python-server.md), which made the product the React clients and the Python server, and [ADR 0053](../../docs/adr/0053-shared-react-client.md), which defines the shared client. [#1844](https://github.com/Forrest-Technologies/droverhand/issues/1844) covers the Apple and browser hosts only, and no issue covers a Windows React host. [Draft issue text](#draft-issue) is at the end.

## Where Windows stands

- **There is no maintained Windows app.** ADR 0058 removed the Uno client, its packaging and its release workflows. The last source is at the tag [`dotnet-final`](https://github.com/Forrest-Technologies/droverhand/tree/dotnet-final) (`3905d45a7`).
- **Windows users can use the browser client.** The Python server serves the React build at `/`. It has no live calls, push notifications or web app manifest yet.
- **Old installers remain on the releases page.** They are unsigned Uno builds that get no further fixes. Nobody has recorded running one against the Python server.

## Recommendation

1. **Use the browser client on Windows for now.** It is the only maintained option, and the fallback if a Windows host is delayed or withdrawn.
2. **Do not adopt `react-native-windows` now.** No release works with the pinned React Native 0.88.2, and it needs the Windows App SDK, whose terms are not permissive.
3. **If maintainers want a Windows app, build a small native C++ host that draws the shared React build in WebView2.** It reuses the browser build's renderer with a device session, and it has no managed runtime.
4. **Ask the owner first.** No decision since ADR 0058 asks for a Windows app or says a web view is acceptable for one. [ROADMAP.md](../../ROADMAP.md) still lists a Windows app, in text written for the retired client. [ADR 0015](../../docs/adr/0015-one-native-client.md) is superseded and no longer binds, but it records that the owner rejected web views on devices because "the apps are not native". Stage 3 must not start until a new ADR settles this.

Stages 1 and 2 do not depend on the renderer. They are worth doing only once maintainers want a Windows app.

If the answer is no, Windows stays on the browser client. Review again if a `react-native-windows` release passes the [recheck conditions](#when-to-recheck-react-native-windows).

## React Native for Windows compatibility

The client pins React Native 0.88.2 and React 19.3.0 in [package.json](../package.json).

| Fact | Evidence |
| --- | --- |
| The newest stable release is 0.85.4, from 2026-12-09. It accepts only `react-native ^0.85.0`, which for a 0.x version means 0.85.x. React Native itself is at 0.89.1. | [npm record for 0.85.4](https://registry.npmjs.org/react-native-windows/0.85.4) |
| There is no 0.86, 0.87 or 0.88 release, preview or stable branch. | [Full npm record](https://registry.npmjs.org/react-native-windows), [upstream branches](https://github.com/microsoft/react-native-windows/branches/all?query=-stable) |
| The main branch has passed 0.88. It follows a 0.90 nightly, so a matching 0.88 release may never exist. Moving the client to a newer React Native does not help until Windows ships that version. | [Upstream package.json at `7e290f2b6`](https://github.com/microsoft/react-native-windows/blob/7e290f2b684cd152edaf3ee21e9ecb42b6b0f821/vnext/package.json) |
| Canary builds carry no stability promise and are not meant for production. | [Release strategy](https://microsoft.github.io/react-native-windows/docs/releases) |
| React must match too. The React Native 0.85.3 renderer refuses any React version except 19.2.3. React Native 0.88.2 carries the 19.3.0 renderer. | `Libraries/Renderer/implementations` in the [0.85.3](https://registry.npmjs.org/react-native/-/react-native-0.85.3.tgz) and [0.88.2](https://registry.npmjs.org/react-native/-/react-native-0.88.2.tgz) packages |
| 0.85 needs Visual Studio 2026 and Windows App SDK 1.8. It supports the New Architecture only. | [0.85.0 release notes](https://github.com/microsoft/react-native-windows/releases/tag/react-native-windows_v0.85.0) |
| Support is limited to GitHub issues and discussions. | [Support policy](https://github.com/microsoft/react-native-windows/blob/main/SUPPORT.md) |

Windows releases trail React Native by months. The npm publish dates show the gap:

| Version | React Native | Windows | Days behind |
| --- | --- | --- | --- |
| 0.81.0 | 2025-08-12 | 2025-12-20 | 130 |
| 0.82.0 | 2025-10-08 | 2026-03-12 | 155 |
| 0.83.0 | 2025-12-10 | 2026-05-26 | 167 |
| 0.84.0 | 2026-02-11 | 2026-06-18 | 127 |
| 0.85.0 | 2026-04-07 | 2026-10-19 | 195 |

A separate Windows lockfile on React Native 0.85.3 and React 19.2.3 is possible. It would make every shared screen support two React Native and two React versions, and hold shared code to the older one. Moving the whole client back to 0.85 would undo the pins the Apple and Android hosts are built on. Neither is worth it for one target.

Upstream also says its New Architecture is [not at full parity](https://microsoft.github.io/react-native-windows/docs/new-architecture) with other platforms. An open report says [Narrator cannot focus TextInput](https://github.com/microsoft/react-native-windows/issues/14499). It dates from April 2025, is still open and was not reproduced here.

### When to recheck react-native-windows

Review it again when all of these hold:

- A stable release accepts the exact React Native and React versions the client pins.
- A maintainer other than the author has approved the Windows App SDK terms for this use.
- A labeled sample build passes the [accessibility checks](#accessibility) with Narrator and a keyboard.

## Options compared

| Option | Works with the current pins | Shipped terms | Outcome |
| --- | --- | --- | --- |
| C++ host with WebView2 | Yes. Uses the existing web build with React 19.3.0 | The SDK is BSD-3-Clause. The runtime is part of Windows 11 | **Recommended**, if the owner accepts a web view |
| `react-native-windows` | No | Windows App SDK terms need approval | Recheck later |
| Electron | Yes | MIT, plus a bundled Chromium and its media libraries that need their own review | Rejected. It ships and patches a browser that Windows already maintains |
| C# host with WebView2 | Yes | Same SDK | Rejected. It brings back the .NET runtime and build that ADR 0058 removed |
| Browser client from the server | Yes. The server serves it at `/` today | Nothing new | **The current state and the fallback.** It has no protected device session, server choice or desktop integration |
| Bring back the Uno client | Not applicable | Unmaintained | Rejected. ADR 0058 retired it. Its source is kept for reference only |

## License constraints

The rules are in the [dependency policy](../../docs/architecture/05-dependencies.md#licenses-that-need-approval).

| Input | Terms | What it needs |
| --- | --- | --- |
| WebView2 SDK, candidate 1.0.4402.50 | [BSD-3-Clause text](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4402.50/License) with a separate notice file | Allowed. The package metadata names a file, not an SPDX identifier, so record the correction. Ship its license and notice |
| WebView2 Evergreen runtime | Microsoft terms | Do not bundle the runtime or its bootstrapper. Link to Microsoft's download when it is missing. Bundling either would need approval |
| Windows App SDK 1.8 | [Microsoft terms](https://www.nuget.org/packages/Microsoft.WindowsAppSDK.Base/1.8.251216001/License). They require distributors and users to accept protective terms, and they include an indemnity | Needs approval. This plan does not use it |
| Microsoft C++ runtime | Visual Studio distributable code terms | **Open question.** The policy covers development-only tools but does not mention a compiler runtime library linked into the app. A maintainer must decide |
| `react-native-web` 0.21.2 and `react-dom` 19.3.0 | MIT | Allowed. Both are recorded for the [static browser bundle](../../docs/architecture/05-dependencies.md#client-dependencies-clientpackage-lockjson). Add the Windows package to that row |
| `css-in-js-utils` and `inline-style-prefixer` | MIT code | [N4 and N5](../audit/REMAINING-DECISIONS.md) clear them for the browser only. Confirm that a Windows package carrying the same bundle is covered, and ship the same notices |

The host needs one new native dependency, the WebView2 SDK. Use Win32 and Windows Runtime APIs from the Windows SDK for HTTP, sockets, encryption, dialogs and JSON. Pin the SDK by hash, as [frameworks.sha256](../apple/frameworks.sha256) does. The package inspected for this plan had SHA-256 `ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b`. Check it again when adopting it.

## What the retired Windows app left behind

This section is history. Nothing here is built or maintained now. It matters because people may still have the old app installed.

| Channel | Package | Final state |
| --- | --- | --- |
| Merges to `develop` | Per-user [Inno Setup `.exe`](https://github.com/Forrest-Technologies/droverhand/blob/dotnet-final/scripts/package-desktop-windows-exe.ps1) for x64 and arm64, [unsigned](https://github.com/Forrest-Technologies/droverhand/blob/dotnet-final/docs/desktop-installers.md#preview-builds) | Published up to [0.1.2535-preview.2535](https://github.com/Forrest-Technologies/droverhand/releases/tag/android-v0.1.2535-preview.2535). These are the only Windows packages on the releases page |
| Version tags | [x64 MSIX](https://github.com/Forrest-Technologies/droverhand/blob/dotnet-final/scripts/package-desktop-windows.ps1), to be signed when secrets existed | Never published. The [workflow](https://github.com/Forrest-Technologies/droverhand/blob/dotnet-final/.github/workflows/release.yml) is gone. [#285](https://github.com/Forrest-Technologies/droverhand/issues/285) is still open and describes it |
| In-app updates | A [signed feed](../../docs/desktop-updates.md) that offered the MSIX | No Windows feed was published, so no installed copy can be moved to a new app this way |

Facts a new host must respect:

- **The old installer's identity is in use.** Its `AppId` is `6D1F5B0E-3B7A-4E0B-9C0A-5E7B1C4A9D21` and its name and default folder are `DroverHand`. A new Setup program with that `AppId` would install over the old app.
- **The old sign-in is kept outside the program folder.** It is [encrypted with DPAPI](https://github.com/Forrest-Technologies/droverhand/blob/dotnet-final/src/Drover.Native/Platforms/Desktop/SystemSecrets.cs) under `Drover\Secrets` in local application data. The installer had no step to delete it on uninstall.
- **Old sign-ins do not survive the server upgrade.** When a .NET server becomes a Python server, [everyone signs in again and desktops pair again](../../docs/python-backend/upgrade.md#what-does-not-carry-over). That upgrade cannot be reversed.
- **No MSIX identity is in use.** The unpublished manifest used `ForrestTechnologies.Drover` and `CN=Forrest Technologies`. Because no one could install it from a release, both names can still be chosen freely.

Two signing facts outlive the old pipeline:

- **The planned certificate may not be obtainable as described.** #285 asks for an exportable certificate file. Microsoft says that since June 2023 OV certificate keys [must be kept on a hardware module or token](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options).
- **The publisher name is fixed by the first signed MSIX.** It must equal the certificate subject exactly, and a public certificate often has more fields than a company name. Changing it later changes the package identity. Windows can [bridge two publishers](https://learn.microsoft.com/en-us/windows/msix/package/persistent-identity), but only on Windows 11 21H2 and later, and only with the old certificate.

## Architecture

```text
DroverHand.exe (C++, one window, standard user rights)
├── core          no renderer types
│   ├── secrets   DPAPI files
│   ├── http      WinHTTP requests, streams and, later, call sockets
│   └── files     dialogs, bounded reads, saves
├── bridge        checks and dispatches messages
└── view          WebView2, locked to one packaged page
        └── app.js   shared App, device session, react-native-web
                 │
                 └── bridge → http → /api/ on the chosen DroverHand server (Python)
```

Proposed files. None exists yet:

| Path | Job |
| --- | --- |
| `client/index.windows.js` | Registers the app and the Windows transport. Follows [index.apple.js](../index.apple.js) |
| `client/src/windowsLiveEntry.ts` | Calls `createApiTransport` with `mode: 'device'`. Throws if a required port is missing |
| `client/src/windowsHost.ts` | Typed messages, and the HTTP, storage and file ports |
| `client/src/bridge.windows.ts` | The screen helpers in [bridge.ts](../src/bridge.ts). Needs an explicit resolver mapping, as the Apple host has in [bundle.cjs](../bundle.cjs), because the bundle is built for `web` and would pick [bridge.web.ts](../src/bridge.web.ts) |
| `client/windows/core`, `bridge`, `view` | The native parts above |
| `client/windows/tests` | Native tests, in a program separate from the app |
| `client/windows/tools` | Bundle, build, package and payload checks |

### One shared change comes first

`App.tsx` shows the Server field only [when `Platform.OS` is not `web`](../src/App.tsx). In this host the platform is `web`, but the person still has to choose a server. Replace that check with a host capability, such as `choosesServer`. Keep the other `web` checks: they supply the focus, wheel and Escape behavior that this host also needs.

### The page

- Serve the bundle from the package with a [virtual host name](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/working-with-local-content), such as `https://app.droverhand.example/`. Deny cross-origin access to the folder. The `.example` domain is reserved and has no real site.
- Start from the [server's content policy](../../backend/drover/http.py) and narrow it: `default-src 'none'`, scripts from the package only, no `wasm-unsafe-eval`, `connect-src 'none'` and `frame-src 'none'`. All server traffic goes through the host.
- Cancel every navigation, frame, new window and download that is not the packaged page. Deny every permission request until voice needs the microphone.
- Turn off host objects, developer tools, browser shortcuts, autofill and password saving in release builds.
- Use a private profile with an explicit data folder under local application data. The default folder is beside the program, which an MSIX cannot write to.
- Never load server HTML or a conversation file as a document. HTML preview stays refused with Save available. [ADR 0017](../../docs/adr/0017-preview-untrusted-files-by-type.md) sets what a native target must prove before that changes.

### The bridge

Messages are JSON with a protocol version, a request id, a method and its parameters. Use `PostWebMessageAsJson` to reply. [Microsoft's guidance](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/security) is to check the sender and avoid generic proxies.

| Group | Methods |
| --- | --- |
| Secrets | `status`, `get`, `set`, `remove`, `clearPrefix`. Keys must start with `drover.native.` or `drover.local.v1:` |
| HTTP | `open`, `read`, `cancel` |
| Files | `pick`, `read`, `release`, `save` |
| Shell | `copyText`, `openLink`, `setTheme`, `about` |

- Refuse a message unless its source is the packaged page. Refuse unknown methods, unknown versions, repeated ids and oversized values.
- Limit open requests, open files and the size of each message. Cancel all of them when the page reloads or its process fails.
- Never accept or return a file path. The page gets an opaque id and a display name.
- Do not put values in errors or logs.

The bridge limits what a fault in the page can reach. It does not make a compromised page safe: the page holds the session, as it does on the Apple and Android hosts. The content policy and the packaged-only script rule are the main defenses.

### Networking

Use WinHTTP and match the port in [appleFetch.ts](../src/appleFetch.ts).

- Allow HTTPS origins only. Allow loopback HTTP in test builds, under the rule in [origin.ts](../src/origin.ts). Require a path under `/api/`.
- [Turn off automatic redirects, cookies and authentication](https://learn.microsoft.com/en-us/windows/win32/winhttp/option-flags). The shared client handles redirects and the cookie used once at sign-in. Return each `Set-Cookie` header separately.
- Use the Windows certificate store and the system proxy. Never offer to ignore a certificate error.
- Stream response bodies so run events arrive as they are sent. WinHTTP's normal receive timeout would end a quiet stream, so set time limits for streams separately.
- Never send `Origin`. The [voice contract](../../contracts/voice/README.md) says a native client sends none, and the [Python server](../../backend/drover/voice/calls.py) refuses an origin that is not its own. Calls therefore use a [WinHTTP WebSocket](https://learn.microsoft.com/en-us/windows/win32/api/winhttp/nf-winhttp-winhttpwebsocketcompleteupgrade) with the bearer token, not the page's `WebSocket`.

No server change or CORS rule is needed.

### Storage

- Keep one file for each key, encrypted with [`CryptProtectData`](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) for the current user. Name it by a hash of the key, write to a temporary file, then replace the old one. The retired client used the same Windows feature.
- Write, read and remove a probe before trusting the store. If that fails, report `sessionOnly`. The shared client then refuses to report a refresh token as saved.
- Use a folder that belongs to this host and channel. Do not use `Drover`, which may still hold the retired client's data.
- DPAPI protects against other accounts and offline copies. It does not protect against another program running as the same person.
- Uninstalling the MSIX removes its redirected application data. An Inno Setup uninstaller must offer to remove its folder.

### Files

- Open and save with the system dialogs. Read in the shared client's 64 KiB steps. Keep the size, count and picture limits in [attachmentBounds.ts](../src/attachmentBounds.ts).
- Use only the last part of a suggested name, and refuse reserved device names. Write to a temporary file and replace on success.
- Call [`IAttachmentExecute::Save`](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-iattachmentexecute-save) after a save so Windows can scan the file and mark where it came from.
- Never open a saved file. A bot can send a program. Show the folder instead, as the retired client did.
- Dropping and pasting files is part of parity. The bridge helper for it returns nothing on every host today, so it needs shared work.

### Accessibility

WebView2 supplies accessibility itself when it is [hosted as a window](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/windowed-vs-visual-hosting). Use that mode. Visual hosting would make it our work.

The host still has to:

- give the window a title and move focus into the page on start, after a dialog and after switching back;
- pass on display scale and the Windows text size, both at start and when they change;
- follow the system light, dark, contrast and reduced-motion settings;
- keep the system shortcuts that the page does not handle, such as Alt+F4.

Check with Narrator and NVDA, by keyboard alone, at 200% text size, in a contrast theme, with a Japanese input method, and at 360 px and desktop width in light and dark. Cover sign-in, the conversation while a reply streams, an approval, the bot editor and a system dialog.

### Privacy

WebView2 [sends required diagnostic data to Microsoft](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/data-privacy) whatever the person's Windows setting is. The host can turn off its SmartScreen lookups, which is reasonable because it loads only packaged content, and can keep crash data local. Maintainers must accept the rest, and the install documentation must say it.

## Stages

Each stage is its own issue and pull request. Each ends with evidence, not with a statement that it works.

| Stage | Work | Exit evidence |
| --- | --- | --- |
| 0. Decide | Settle decisions 1 to 4 below. Open the Windows issue. Write the ADR | An issue and an accepted ADR |
| 1. Shared seam | Add the server-choice capability. Write the message types, the Windows entry and a fake host | Offline client tests. Apple, Android and browser bundles unchanged in behavior |
| 2. Native core | Secrets, HTTP and files, with no renderer | Native tests on hosted x64 and arm64 Windows runners |
| 3. Window and chat | WebView2, the locked page and the bridge. First a labeled sample, then a live sign-in, chat, restart and sign-out | Automated page run and a recorded check on a Windows 11 machine |
| 4. Desktop behavior | Drop and paste, notifications, one running copy, tool sign-in return, scale, keyboard and screen readers | The accessibility checks above, with Windows and screen reader versions |
| 5. Calls | Microphone and playback in the page, the call socket in the host | The voice contract fixtures, then a call on a real machine |
| 6. Packaging | Unsigned side-by-side preview, then signed MSIX and updates | Install, upgrade, repair and uninstall on clean Windows 10 and 11 |
| 7. Release | Compare against the browser client and offer the app as the Windows download | Maintainer acceptance and a rehearsed withdrawal |

The retired app is no longer available as a comparison build, so use its source and documents as the list of desktop features to decide on. Stage 7 needs an answer for each, either built or left out on purpose:

- **Bots using this computer.** The retired desktop app ran the connector for offered folders and was the [only desktop program that offered the screen](../../docs/architecture/22-your-own-computer.md). The separate `drover-connector` program was retired too. The Python server still has the connector protocol, and [#1861](https://github.com/Forrest-Technologies/droverhand/issues/1861) tracks a Python `drover-connector` for folders and commands. The open screen issue, [#1525](https://github.com/Forrest-Technologies/droverhand/issues/1525), is written for the retired app. Do not add a managed runtime to this host for it.
- Notifications while the app is open, signed updates and the tool sign-in return.
- The gaps in the [bot editor audit](../bot-editor-react-audit.md). These are shared by every React host.

[#571](https://github.com/Forrest-Technologies/droverhand/issues/571), where the retired app fell back to UTC, should not carry over. The shared client reads the [time zone from `Intl`](../src/routineSchedule.ts), which Chromium reports as an IANA name. Test it on a Windows machine, because the shared code also falls back to UTC without saying so.

## Tests

| Layer | What it covers | Where it runs |
| --- | --- | --- |
| Client | Messages, missing ports, session-only storage, cancellation, text split across chunks, file release | `node --test` on every pull request |
| Native core | A failed probe, a damaged or copied secret file, redirects, several `Set-Cookie` headers, an idle stream, cancellation, a bad certificate, long and reserved file names | Hosted `windows-2025` and `windows-11-arm` runners, with a local test server |
| Bridge | Wrong source, unknown method or version, oversized and repeated messages, a page reload during a request | Native tests |
| Page | The [browser proof](../browser/README.md) flow inside the real host, over a [debugging connection](https://playwright.dev/docs/webview2) compiled only into test builds | Hosted Windows runner |
| Payload | No .NET files, no debugging switch, expected architecture, notices present, signature state matches the file name | Packaging step |
| Manual | Screen readers, input methods, scaling, sleep and resume, proxy, missing or disabled WebView2 | Real Windows 10 and 11 machines, recorded in the pull request |

The browser proof needs repair first. [run.mjs](../browser/run.mjs) still reads its content policy from the removed `src/Drover.Server/Security/SecurityHeaders.cs`.

The repository has no Windows job now, so stage 2 adds the first one. Pull request jobs use hosted runners and hold no secrets. Build the host only when its files change.

## Packaging, signing and upgrade from the retired app

**Identities.** Keep development, preview and production separate, as the Apple and Android hosts do.

| Channel | Identity | Installs beside the retired app |
| --- | --- | --- |
| Development | `ai.droverhand.client.dev`, unpackaged | Yes |
| Preview | A new Inno Setup `AppId`, folder and name that says React preview | Yes |
| Production | Signed MSIX. Name and publisher: decision 5 | Yes. An MSIX never replaces an Inno Setup install |

Never reuse the retired installer's `AppId`. Setup would install over the old app and leave its files mixed with the new ones.

**Signing.** Sign the program as well as the package, and timestamp both. Evaluate a signing service that works from GitHub Actions without an exportable key. Microsoft names Azure Artifact Signing and, for open source projects, SignPath Foundation. Neither removes the first SmartScreen warnings, which fade as the publisher gains a reputation. Keep the retired pipeline's rule that a missing set of secrets produces a file labeled `unsigned` and a partial set fails.

**Missing runtime.** Windows 11 includes WebView2. [Some Windows 10 machines do not](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution). Check before creating the window. If it is absent, say so in a native dialog with a link to Microsoft's download.

**Updates.** There is no updater to reuse. The retired one was C#. Until a replacement exists, the host offers no update control and people install from the release page. Evaluate Windows' own [App Installer updates](https://learn.microsoft.com/en-us/windows/msix/app-installer/auto-update-and-repair--overview) first because they need no code of ours. They rely on the package signature alone, so a maintainer must accept losing the separate update key, the version floor and the channel rules that [desktop-updates.md](../../docs/desktop-updates.md) describes for the retired app. Otherwise write an updater that keeps those rules. Updating is required before stage 7.

**First launch.** Start signed out. The person enters the server address and signs in again.

Do not read or copy the old sign-in, even though DPAPI would let any program the same person runs open it. A Python server does not accept a sign-in issued by the .NET server. If someone signed in to a Python server with the old app, copying would make both apps share one session, so signing out of either would end both. Drafts, theme and other device settings do not carry over, and the release notes must say so.

**Old installation.** Do not remove it. If the production host finds the Inno Setup copy, it says that an older, unmaintained app is still installed and links to Windows' Installed apps page. Uninstalling it can leave the old encrypted sign-in file behind. The install documentation should say where it is.

## Rollback

There is no older Windows app to return to. The rollback target is the browser client, which needs no installation and is kept working by the server.

| When | What to do |
| --- | --- |
| Before stage 7 | Uninstall the preview and use the browser client. Nothing else on the computer was changed |
| After stage 7 | Remove the Windows download, point people to their server's address in a browser, then publish a fixed version under a **higher** number. App updates must refuse an older one |
| A faulty WebView2 runtime update | The runtime updates itself and the app cannot pin it. Publish a fix, or send people to the browser client. Test against Edge preview channels to find this early |
| A harmful release | Withdraw the package and feed, then publish a higher fixed version. An installed copy cannot be recalled |

Conversations, files and settings live on the server, so moving to the browser loses only drafts and device settings. The person signs in again there. Rehearse the second row before stage 7.

Do not send people back to the old Uno installer. It gets no fixes, and a server upgraded from .NET [cannot go back](../../docs/python-backend/upgrade.md).

## Decisions needed

None has been made. This plan assumes no answer.

| # | Question | Who | Recommendation | Blocks |
| --- | --- | --- | --- | --- |
| 1 | Does DroverHand want a Windows app beyond the browser client, and may it use a web view? | Owner | Yes to both, for Windows only, in a new ADR | Stage 1. The web view answer blocks stage 3 |
| 2 | Is shipping the Microsoft C++ runtime with the app allowed? | Maintainer other than the author | Record the terms, then decide | Any published build |
| 3 | Do the scoped browser clearances N4 and N5 extend to a Windows package? | Maintainer other than the author | Yes, with the same pins and notices | Any published build |
| 4 | Is WebView2's required diagnostic data acceptable? | Owner | Accept and disclose | Any published build |
| 5 | Which signing service, publisher name and MSIX name? | Owner | Decide before the first signed MSIX | Stage 6, and the Windows part of #285 |
| 6 | App Installer updates, or our own signed feed? | Maintainers | Test App Installer first | Stage 6 |
| 7 | What offers a Windows computer's folders and screen to bots? | Maintainers | #1861 for folders and commands. A separate issue for the screen | Stage 7 |
| 8 | What is the oldest supported Windows version? The retired MSIX said build 17763 | Maintainers | Build 19041, which App Installer updates need | Stage 6 |
| 9 | What should the releases page, [README](../../README.md) and [ROADMAP](../../ROADMAP.md) say about the old Uno installers? Both files still say each merge to `develop` attaches Windows builds | Maintainers | Say they are unmaintained and point to the browser client | Nothing here. It affects people today |

## Related Windows issues

All of these except #1861 were written for the retired client and are still open. Maintainers should decide which to close, rewrite or keep. This plan changes none of them.

| Issue | Connection |
| --- | --- |
| [#285](https://github.com/Forrest-Technologies/droverhand/issues/285) | Signing. The workflow it describes is gone. The exportable certificate and the publisher name need another look |
| [#613](https://github.com/Forrest-Technologies/droverhand/issues/613), [#611](https://github.com/Forrest-Technologies/droverhand/issues/611) | x64 and arm64 packages, and starting each one before release. The same rules suit this host |
| [#614](https://github.com/Forrest-Technologies/droverhand/issues/614), [#622](https://github.com/Forrest-Technologies/droverhand/issues/622) | Notification icon and tests. Inputs for stage 4 |
| [#605](https://github.com/Forrest-Technologies/droverhand/issues/605), [#607](https://github.com/Forrest-Technologies/droverhand/issues/607) | Links into the app, tray and start at sign-in. Not part of this plan |
| [#1525](https://github.com/Forrest-Technologies/droverhand/issues/1525) | The screen driver, specified for the retired app. See decision 7 |
| [#1861](https://github.com/Forrest-Technologies/droverhand/issues/1861) | A Python `drover-connector`. See decision 7 |

## Not checked

- Nothing was built or run. No Windows machine, emulator, signing service or credential was used.
- Package metadata, license texts and upstream source were read. `react-native-windows` and WebView2 were not executed.
- App Installer updates from GitHub release files, bridge speed with large files and startup time have not been measured.
- The C++ runtime terms and Electron's bundled components were not reviewed in detail.
- Releases were checked by file name. No installer was downloaded, and no old Uno build was run against the Python server.
- The retired app was read at `dotnet-final`. It was not built.

## Draft issue

For a maintainer to open. Suggested label: `area: apps`.

> **apps: add a Windows host for the shared React client**
>
> **Context.** Part of #1838. #1844 covers Apple and browser only. ADR 0058 retired the Uno Windows app, so Windows has only the browser client. See `client/windows/README.md`.
>
> **Goal.** A person can install a side-by-side Windows preview of the shared React client, sign in to their server, chat and stay signed in after a restart.
>
> **Depends on.** An accepted ADR on having a Windows app and using a web view for it.
>
> **Acceptance.**
>
> - The package contains no managed runtime and installs beside a leftover Uno app without changing it.
> - Sign-in, streaming chat, restart and sign-out work against a disposable Python server over HTTPS.
> - The sign-in is encrypted for the Windows user. If that fails, it is not reported as saved.
> - The page cannot navigate away, load remote script or reach a method outside the listed bridge.
> - Attachments can be chosen and saved within the shared limits. A saved file is never opened.
> - Primary flows pass by keyboard and with Narrator and NVDA, in light, dark and contrast themes.
> - Notices and a dependency row exist for every shipped input.
>
> **Out of scope.** Calls, production signing, updates, and folder or screen access for bots.
