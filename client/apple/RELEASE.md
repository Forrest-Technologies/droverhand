# Unsigned iOS TestFlight candidate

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

## Remaining gates

Distribution preflight fails closed while any of these remain:

1. Maintainer review of every item in [notices/pending-reviews.json](notices/pending-reviews.json) under [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836).
2. An Apple Distribution certificate and App Store Connect profile for `ai.droverhand.client`.
3. A signed payload with the production Keychain access group so upgrade-session restore can persist.
4. Push stays unavailable on the unsigned candidate. After opt-in, a later signed build must carry production `aps-environment` that matches the Expo project UUID.

This change uses no signing secrets, performs no upload, and makes no Apple network call.

Preflight also ties the packaged notices and the three embedded frameworks to the recorded iOS slices. See [notices/README.md](notices/README.md).

## What this change does not do

- No edit to `licenses/allowed.json`
- No change to `docs/ios-release.md` or the managed TestFlight workflow
- No device install, signing, or App Store Connect upload
- No change to the development identifier, default simulator build, or Mac Catalyst build
- No Expo access token, APNs key, or committed project UUID
