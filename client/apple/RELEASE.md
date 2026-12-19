# Unsigned iOS TestFlight candidate

This file records the bridge-free staging path for `ai.droverhand.client`. It grants no approval, no waiver, and no policy change.

The development host stays `ai.droverhand.client.dev`. Default `tools/build.sh` still produces the simulator, unsigned device, and Mac Catalyst development apps. This candidate is an explicit second path.

## What the staging payload is

`tools/package-testflight.sh` builds an unsigned `ios-arm64` app from the existing Apple entry `client/index.apple.js`. It uses the pinned SDK in place, the brand-kit AppIcon, the production identity, and packaged notices. It does not copy the SDK into the repository.

The production identity is the one the Keychain upgrade helper already recognizes. A development identity never migrates a previous sign-in. An unsigned payload cannot persist Keychain items: missing entitlements keep the store in `sessionOnly` until a later signed build carries `Release.entitlements`.

## Remaining gates

Distribution preflight fails closed while any of these remain:

1. Maintainer review of every item in [notices/pending-reviews.json](notices/pending-reviews.json) under [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836).
2. An Apple Distribution certificate and App Store Connect profile for `ai.droverhand.client`.
3. A signed payload with the production Keychain access group so upgrade-session restore can persist.
4. Push stays unconfigured until a later signed build sets `DroverExpoProjectId` and the Push Notifications capability.

This change uses no signing secrets, performs no upload, and makes no Apple network call.

## What this change does not do

- No edit to `licenses/allowed.json`
- No change to `docs/ios-release.md` or the managed TestFlight workflow
- No device install, signing, or App Store Connect upload
- No change to the development identifier, default simulator build, or Mac Catalyst build
