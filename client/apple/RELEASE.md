# iOS TestFlight candidate

This file records the bridge-free staging path for `ai.droverhand.client`. It grants no approval, no waiver, and no policy change.

The development host stays `ai.droverhand.client.dev`. Default `tools/build.sh` still produces the simulator, unsigned device, and Mac Catalyst development apps. This candidate is an explicit second path.

## What the staging payload is

`tools/package-testflight.sh` builds an unsigned `ios-arm64` app from the existing Apple entry `client/index.apple.js`. It uses the pinned SDK in place, the brand-kit AppIcon, the production identity, and packaged notices. It does not copy the SDK into the repository.

The production identity is the one the Keychain upgrade helper already recognizes. A development identity never migrates a previous sign-in. An unsigned payload cannot persist Keychain items: missing entitlements keep the store in `sessionOnly` until a later signed build carries `Release.entitlements`.

## Expo project UUID and production push entitlements

Default packaging leaves Expo push unconfigured. `Info.production.plist` has no `DroverExpoProjectId`. Committed `Release.entitlements` names only the production Keychain group. The development host ignores this configuration.

Opt in only for a later signed production candidate. Supply both values, or neither. A partial set, a malformed UUID, `aps-environment` other than `production`, a mismatched profile, or any credential fails packaging.

| Environment variable | Gitignored file key | Value |
| --- | --- | --- |
| `DROVER_APPLE_EXPO_PROJECT_ID` | `expoProjectId` | Expo project UUID |
| `DROVER_APPLE_APS_ENVIRONMENT` | `apsEnvironment` | `production` |
| `DROVER_APPLE_PROVISIONING_PROFILE` | `provisioningProfile` | Absolute path to the App Store `.mobileprovision`, when you have it |

The same keys may live in gitignored `client/apple/push.production.properties`. If the file and the environment both set a key, the values must match. Do not commit the UUID file, a profile, an Apple key, an Expo access token, or any other credential. The UUID is not a secret, and it still stays out of the repository so default builds remain unconfigured.

```sh
# Default: leave the variables unset.
python3 tools/apple_push_config.py

# Opt in for a later signed TestFlight candidate:
export DROVER_APPLE_EXPO_PROJECT_ID='<expo-project-uuid>'
export DROVER_APPLE_APS_ENVIRONMENT=production
# Optional until you have the App Store profile:
# export DROVER_APPLE_PROVISIONING_PROFILE=/absolute/path/to/appstore.mobileprovision
python3 tools/apple_push_config.py
./tools/package-testflight.sh 0.1.0 1
```

When opted in, packaging writes `DroverExpoProjectId` into the staging `Info.plist` and writes `build/testflight/Release.entitlements` with the production Keychain group and `aps-environment=production`. That entitlements file is a later signing input. The unsigned app still carries no profile and no team identifier. If a profile path is set, packaging reads the profile entitlements and requires the production identity, production `aps-environment`, and a Keychain group that covers `ai.droverhand.client`.

A configured unsigned candidate still cannot register for push. `DroverPush` reports available only after a signed build carries the Push Notifications capability.

## Opt-in RunWidget

Default TestFlight packaging omits `PlugIns/RunWidget.appex` and `NSSupportsLiveActivities`. Supply a separate App Store profile only when you intend to distribute the widget:

| Environment variable | Value |
| --- | --- |
| `DROVER_APPLE_RUN_WIDGET_PROFILE` | Absolute path to the App Store profile for `ai.droverhand.client.RunWidget` |

The host profile cannot sign the widget. Packaging validates the widget profile and writes an unsigned extension. It does not embed either profile. Signing then requires the same variable, embeds the widget profile in the appex, signs the extension before the frameworks and the app, and checks both signatures. A missing, relative, expired, host, development, or mismatched-team profile fails closed. Leave the variable unset to keep the current staging payload.

```sh
# Default: leave the variable unset.
./tools/package-testflight.sh 0.1.0 1

# Opt in for a later signed candidate:
export DROVER_APPLE_RUN_WIDGET_PROFILE=/absolute/path/to/runwidget.mobileprovision
./tools/package-testflight.sh 0.1.0 1
```

`python3 tools/test-run-widget.py` and `python3 tools/test-testflight-signing.py` rehearse profile checks and nested signing with synthetic inputs. They use no certificate, keychain, or network.

## Sign and prepare an IPA

You can run this path from your own Mac. The [apple-preview workflow](../../docs/ios-release.md) runs the same packager and signer for each `develop` preview. The signer refuses while any license gate is open, and it has no override.

List what is still missing. This command reads no credential:

```sh
python3 tools/testflight_signing.py gate --build
```

When it passes, one command checks every gate again, builds, packages and signs:

```sh
export DROVER_APPLE_SDK=/path/to/pinned/apple-sdk
./tools/release-testflight.sh 0.1.0 7 /path/to/appstore.mobileprovision \
  <identity-sha1> /path/to/signing.keychain-db /path/to/output
python3 tools/testflight_signing.py check /path/to/output/drover-ios-0.1.0-7.ipa
```

[release-testflight.sh](tools/release-testflight.sh) runs `package-testflight.sh` and then [sign-testflight.sh](tools/sign-testflight.sh). You can also run those two yourself. None of them reads a password, an API key or a certificate file.

| Gate | Rule |
| --- | --- |
| License reviews | [preview-approvals.json](notices/preview-approvals.json) must match this platform’s [reviewed inputs](notices/README.md#record-an-approval). |
| Audited frameworks | The embedded frameworks match the recorded iOS slices. The check comes with the notice work for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). Signing stays closed in a tree without it. |
| Build tools | Apple silicon, Xcode 27.3, Node.js 26, and the three pinned SDK archives with the SHA-256 values in `frameworks.sha256`. |
| Staging app | Passes `verify-testflight.py`, matches the version and build, and is unsigned. Code exists only in the app and its three frameworks, for arm64 iOS devices. |
| Profile | App Store Connect profile for the explicit App ID `ai.droverhand.client`. One team, one prefix, not expired, TestFlight allowed, no `get-task-allow`, no device list. Covers the production Keychain group. |
| Identity | A valid Apple Distribution identity in the given keychain, from the profile's team, whose certificate is in the profile. |
| Push | Off unless the package, the push configuration and the profile all carry production push. A profile that allows push does not turn push on. |
| RunWidget | Off unless the staging app contains the extension and `DROVER_APPLE_RUN_WIDGET_PROFILE` names its separate App Store profile. The host profile cannot sign the widget. |

The signer works on a temporary copy, so the staging app stays unsigned. It records the Xcode and SDK in `Info.plist`, embeds the profile, signs each framework, then signs the app with the resolved entitlements. The finished IPA is unpacked and checked again: entries, payload, profile, each signature's team, certificate and identifier, and the exact entitlements. Only an IPA that passes reaches the output directory, with its SHA-256 file. Signing uses no timestamp server and uploads nothing.

Uploading the IPA to App Store Connect is a separate step. [upload-testflight.sh](tools/upload-testflight.sh) checks the IPA and every gate again, then uploads it. Only the approved job of the workflow calls it.

`tools/test-testflight-signing.py` runs these scripts with synthetic inputs and stand-ins for the Apple tools. It needs macOS, and it uses no certificate, keychain or network. The `ci` workflow runs it on every pull request.

## Remaining gates

Distribution preflight fails closed while any of these remain:

1. Check the [Apple preview policy](../../docs/architecture/05-dependencies.md#apple-previews) against the package and intended channel.
2. An Apple Distribution certificate and App Store Connect profile for `ai.droverhand.client`.
3. A payload signed with those real credentials that carries the production Keychain access group so upgrade-session restore can persist.
4. Push stays unavailable on the unsigned candidate. After opt-in, a later signed build must carry production `aps-environment` that matches the Expo project UUID.

No real certificate, profile or Apple signature has been used with this path yet, and App Store Connect has not validated an IPA from it. The upload passes no internal-only setting, so nothing here stops someone from adding external testers in App Store Connect.

Preflight also ties the packaged notices and the three embedded frameworks to the recorded iOS slices. See [notices/README.md](notices/README.md).

## What this path does not do

- No edit to `licenses/allowed.json`
- No device install
- No change to the development identifier, default simulator build, or Mac Catalyst build
- No Expo access token, APNs key, or committed project UUID

## iPhone notification service

Use the existing push-enabled app profile. Register the explicit extension ID `ai.droverhand.client.NotificationService` with the same Apple team and App ID prefix. Create an App Store Connect provisioning profile for the extension that permits the host Keychain group. The signer checks both profiles and signs the extension before the app.

For a local release, export `DROVER_APPLE_NOTIFICATION_PROFILE` with the absolute path to that profile before packaging and signing. For an unsigned build check, set `DROVER_APPLE_NOTIFICATION_SERVICE=true`. The simulator always embeds the service. Builds without it retain generic background alerts.

For the Apple preview workflow, set the `apple-preview` environment variable `IOS_NOTIFICATION_SERVICE` to `true` and its secret `IOS_NOTIFICATION_PROFILE_BASE64` to the base64-encoded extension profile. The build step reads only the switch. The signing step decodes the profile in its temporary directory. Keep the existing Expo and production push settings.

Deploy the server and worker with the migration before installing the new build. Open the app once to sync existing consent. On a signed phone, send a reply with the app closed and check Standard, Detailed and Private. Check a muted bot, a request for private input, a tap and an unreachable server. Verify generic fallback with the server unreachable and verify that no preview is available after sign-out.
