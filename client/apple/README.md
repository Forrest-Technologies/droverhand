# DroverHand Apple host (shared React client)

This directory owns the opt-in Apple development host for [#1850](https://github.com/Forrest-Technologies/droverhand/issues/1850). It hosts the shared React screens from `client/src/` with React Native 0.88.2 and Hermes. There is no .NET runtime.

The legacy client used `com.forresttechnologies.drover.client`. This host uses `ai.droverhand.client.dev` so a development install cannot replace the release identity `ai.droverhand.client`. Simulator builds embed the development Keychain group in the Mach-O sections `__TEXT,__entitlements` and `__TEXT,__ents_der`. Keep the ad-hoc host signature free of restricted entitlements or macOS refuses to launch the simulator app. Device builds stay unsigned. Mac Catalyst builds keep the toolchain linker signature and no Keychain entitlements. These development builds use no Apple account, certificate, provisioning profile, or distribution step.

## Current mode

`client/index.apple.js` registers `createApiTransport` from `client/src/actions.ts` with `mode: 'device'`, the Keychain store, `appleFetch` from [#1851](https://github.com/Forrest-Technologies/droverhand/issues/1851), and `appleAttachmentFetch` for file bytes. The entry binds NativeModules.DroverHttp before the first request, NativeModules.DroverSocket before the first call, and NativeModules.DroverMedia for the call ports. It does not fall back to a sample fixture or to React Native's default fetch. Live-call actions are `callStatus`, `startCall`, `muteCall`, `videoCall`, and `endCall`. Launch does not start a call or ask for the microphone.

Keychain uses the bundle identifier as the service name and `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` for stored items. Before the first secret write, the host writes and removes a probe item. Missing entitlements result in `sessionOnly` storage, as on the unsigned Catalyst host. Drafts can stay in memory, but a refresh token cannot be reported as saved. A locked or temporarily unavailable Keychain can recover on the next access. A failed individual item write does not disable the store.

The production identity `ai.droverhand.client` can restore a sign-in left by the earlier Apple host. That host stored the HTTPS origin with a trailing slash in UserDefaults `drover.server` and the refresh token at Keychain account `drover.native.refresh:<absolute URI>`. On the first read of `drover.native.origin`, the host copies a matching origin into Keychain without the trailing slash, and only when that exact refresh credential is still present. A development identity never migrates. A leftover pointer after sign-out, a reinstall, a malformed origin, a mismatched credential, or unavailable secure storage stays signed out. Mac Catalyst does not restore a sign-in left by the released Uno macOS desktop client; see [MAC-UPGRADE.md](MAC-UPGRADE.md).

The root view is pinned to the keyboard layout guide. Hardware Command+Return and Control+Return send the focused `chat-composer` field. React Native `AppState` follows the scene lifecycle. Shared screens keep using `SafeAreaView`.

`index.apple.js` binds `NativeModules.DroverPush` and passes the shared push lifecycle into the live transport. The Expo project UUID comes from `DroverExpoProjectId` in `Info.plist` and is unset on this development host, so push stays unconfigured. The host does not ask for notification permission at launch. A tap records `{ kind }` only; JavaScript refreshes the inbox after sign-in and never opens a payload URL.

## Local run status

The iOS simulator build includes `PlugIns/RunWidget.appex` and the optional
`NativeModules.DroverRunStatus` bridge. Its promise methods are
`show(runId, "running" | "waiting")`, `end(runId)` and `clear()`. The host
keeps one run ID in memory. Only the phase reaches ActivityKit. A tap uses
the system’s default app launch, with no URL or conversation content. Starting
requires an active app and enabled Live Activities. There is no permission
request, push token or remote update channel.

A phase update renews the two-minute deadline. The app dismisses the activity
when that deadline elapses, another run replaces it, or the matching run ends.
During suspension WidgetKit can show “Status out of date” until the app runs
again. Launch and `clear()` remove surviving activities.

Unsigned device builds omit the module and widget unless
`DROVER_APPLE_RUN_WIDGET_PROFILE` names an absolute path to a separate
`ai.droverhand.client.dev.RunWidget` profile. That path stays unsigned and
does not embed the profile. Default device builds stay unchanged when the
variable is absent.

Mac Catalyst builds include `DroverRunStatus` and post one local notice with
the same two-minute expiry. The notice title is DroverHand and the body is
Running or Waiting. It never prompts, never carries a run ID or URL, and a
tap opens the app without becoming a push wake. Launch, `end`, `clear` and
the expiry timer remove the notice. Catalyst never packages RunWidget.

Run `./RunStatus/check.sh` for offline lifecycle, privacy and SDK checks.
The simulator build also checks the extension identity and versions.
Signed iOS distribution needs a separate `ai.droverhand.client.RunWidget`
app ID and provisioning profile. See [RELEASE.md](RELEASE.md#opt-in-runwidget).

## Sibling hookup

| Issue | Files this host includes when present | What those files must do |
| --- | --- | --- |
| #1851 | `client/apple/Networking/*.mm`, `client/src/appleFetch.ts`, `client/src/appleAttachmentFetch.ts` | `appleFetch` implements `ClientOptions.fetch`. `appleAttachmentFetch` sends and reads attachment bytes. Each `.mm` file is a self-registering React Native module. This host compiles every `Networking/*.mm` into the same binary. |
| #1853 | `client/apple/Media/*.mm`, `client/apple/Networking/DroverSocket*.mm` | Self-registering microphone, playback, avatar, and authenticated call-socket modules. Compiled when present. |
| #1856 | `client/apple/Push/*.mm`, `client/src/expoNative.ts`, `client/src/expoNativeRegistration.ts`, `client/src/applePush.ts` | Self-registering `DroverPush` module. Permission is explicit. Unconfigured builds stay disabled. Typed actions live on the shared transport. See [Push/README.md](Push/README.md). |
| Wave 53 | `client/apple/Sharing/*`, `client/apple/ShareExtension/*`, `client/src/appleSharing.ts` | Self-registering `DroverSharing` module. Default builds compile the host and omit the share extension. See [Sharing/README.md](Sharing/README.md). |
| Desktop control | `client/apple/Desktop/*.mm`, `client/desktop/*`, `client/src/desktopSharing.ts` | Mac Catalyst only. Self-registering `DroverDesktop` module and the helper it starts. See [CATALYST.md](CATALYST.md#desktop-control). |

Keep standalone test executables in subdirectories so the app links only one main function.

## Prerequisites

- Node.js 26 and npm, with `npm ci --ignore-scripts --no-audit --no-fund` in `client/`.
- Xcode 27.3 with the iOS, Simulator, and Mac Catalyst SDKs.
- `DROVER_APPLE_SDK` pointing at an already extracted tree of the pinned archives:
  - React Native artifacts 0.88.2 `core` and `dependencies`
  - Hermes 260318099.0.5
- Fetch all three archives with `python3 tools/provision_sdk.py fetch /path/to/new/sdk`.
- Archive SHA-256 values are in `frameworks.sha256`. The build reads the frameworks in place. It does not copy the SDK into the repository.

## Build

From `client/apple/`:

```sh
export DROVER_APPLE_SDK=/path/to/pinned/apple-sdk
./tools/bundle.sh
./tools/build.sh iossimulator-arm64
./tools/build.sh ios-arm64
./tools/build.sh maccatalyst-arm64
```

Or `./tools/check.sh` to typecheck, run client tests, bundle, and build all three targets.

Outputs:

- `client/apple/build/iossimulator-arm64/DroverHand Dev.app` (ad-hoc signed for simulator Keychain)
- `client/apple/build/ios-arm64/DroverHand Dev.app` (unsigned)
- `client/apple/build/maccatalyst-arm64/DroverHand Dev.app` (linker-signed, no Keychain entitlements)

`python3 tools/verify-payload.py` checks the development identifier, embedded React and Hermes frameworks, the Hermes bundle, the absence of .NET assemblies or a provisioning profile, the simulator’s embedded Keychain group and ad-hoc signature, and that device payloads stay unsigned. `./tools/check-keychain.sh` exercises host Keychain storage and compiles the store for each Apple target. `./tools/check-upgrade-session.sh` exercises the production upgrade-session helper with fake stores. Neither check launches a simulator.

## Unsigned TestFlight candidate

The development identity, default simulator build, and Mac Catalyst build stay unchanged. An explicit packaging path builds an unsigned production-identity staging app for `ai.droverhand.client` from the same `index.apple.js` entry. It does not sign, upload, or call Apple.

```sh
export DROVER_APPLE_SDK=/path/to/pinned/apple-sdk
./tools/package-testflight.sh 0.1.0 1
python3 tools/verify-testflight.py build/testflight/DroverHand.app --version 0.1.0 --build 1 --require-unsigned
python3 tools/preflight-distribution.py --app build/testflight/DroverHand.app --version 0.1.0 --build 1 --require-unsigned
```

Or `./tools/check-testflight.sh` to run the packaging tests, the upgrade-session check, the staging build, and the fail-closed preflight.

To sign that app and prepare an IPA, use the opt-in `tools/release-testflight.sh` described in [RELEASE.md](RELEASE.md#sign-and-prepare-an-ipa). The Mac has the same kind of path in [CATALYST.md](CATALYST.md#release-from-a-maintainers-mac). Both stay closed while a license gate is open.

The staging app is `client/apple/build/testflight/DroverHand.app`. Version and build are required inputs. The payload includes the brand-kit icon, privacy manifest, usage descriptions, embedded React and Hermes frameworks, and `THIRD-PARTY-NOTICES.txt`. Default packaging leaves `DroverExpoProjectId` and production `aps-environment` unset. Opt in with the Expo project UUID and `DROVER_APPLE_APS_ENVIRONMENT=production` as described in [RELEASE.md](RELEASE.md). A partial or mismatched set fails closed.

## Remaining work

1. Verify the native HTTP module against a live HTTPS session.
2. Draw the conversation call controls against the typed actions in [src/call/README.md](../src/call/README.md). Mount `LiveAvatar` from `client/src/LiveAvatar.apple.tsx` for the native face. Metro's iOS platforms are `ios` and `native`, so `bundle.cjs --apple-host` maps `./LiveAvatar` to `LiveAvatar.apple.tsx`. Default Metro does not. The fallback `LiveAvatar.tsx` belongs to the screen work. Live faces stay off until a member-readable policy read exists.
3. Device, simulator, and Catalyst launch checks are separate from this packaging host. This change does not install or start an app.
4. Verify the [pinned Apple preview inputs](notices/README.md#record-an-approval) before signing.
5. Production registration of `index.js` stays on the current client until #1844 parity checks. The staging candidate uses the explicit Apple entry and does not replace that registration.

## Native component notices

See the [notice inventory](notices/components.json) for every component and its terms.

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
