# Unsigned Mac Catalyst release candidate

This file records the opt-in Mac Catalyst packaging path for the existing protected Mac DMG pipeline. It grants no approval, no waiver, and no policy change.

The shipped Mac client stays `com.forresttechnologies.drover.client`. Default `tools/build.sh maccatalyst-arm64` still produces `DroverHand Dev.app` with `ai.droverhand.client.dev`. Default `scripts/package-desktop-macos.sh` and `.github/workflows/release.yml` stay on the current .NET publish. This candidate is an explicit second path. It does not sign, notarize, upload, or edit the workflow.

## Parent integration interface

Do not call this path from `macos-build` or `macos-finalize` until a later change opts in. Until then the protected pipeline remains:

```text
dotnet publish src/Drover.Native -f net11.0-desktop -r osx-arm64 --self-contained true -o artifacts/publish
scripts/package-desktop-macos.sh artifacts/publish artifacts/package "$VERSION"
# tag finalize:
scripts/package-desktop-macos.sh publish release "$VERSION" signed-notarized "$identity"
codesign --force --timestamp --sign "$identity" "$dmg"
xcrun notarytool submit "$dmg" ... --wait
xcrun stapler staple "$dmg"
```

When a later change opts in, replace only the Mac publish and app-packaging steps. Keep the same version string, the same five Mac signing secrets, the same DMG filename shape, and the same notarize, staple, Gatekeeper, checksum, and attestation stages.

### Unsigned candidate (this change)

```sh
export DROVER_APPLE_SDK=/path/to/pinned/apple-sdk
client/apple/tools/package-catalyst.sh artifacts/package 0.1.0
python3 client/apple/tools/verify-catalyst.py \
  artifacts/package/DroverHand.app --version 0.1.0 --require-unsigned
```

`package-catalyst.sh` writes this directory:

| Path | Role |
| --- | --- |
| `DroverHand.app` | Unsigned Mac Catalyst app. Identity `com.forresttechnologies.drover.client`. |
| `Catalyst.entitlements` | Later hardened-runtime signing input. Not embedded in the unsigned app. |
| `catalyst-handoff.json` | Machine-readable contract for `macos-build` / `macos-finalize`. |
| `catalyst-app.tar.gz` | Archive of `DroverHand.app` plus `Catalyst.entitlements` for the finalize job. Replaces `publish.tar.gz` only after opt-in. |
| `drover-macos-arm64-<version>-unsigned.dmg` | Same filename shape as `scripts/package-desktop-macos.sh`. |
| `drover-macos-arm64-<version>-unsigned.dmg.sha256` | Checksum of that DMG. |

Version input is the same form as the current Mac packager: `1.2.3` or `1.2.3-preview.1`. `CFBundleShortVersionString` is `major.minor.patch`. `CFBundleVersion` is `major.minor.(patch * 100000 + revision)`, with revision `99999` for a stable version and the preview number otherwise.

`package-catalyst.sh` accepts no signing identity, no status other than unsigned, and no certificate environment. A later identity argument fails closed.

### Later signed handoff (not run here)

A later `macos-finalize` opt-in must:

1. Unpack `catalyst-app.tar.gz`. Do not call `scripts/package-desktop-macos.sh`. That script expects `Drover.Native`, moves Mach-O files into `Contents/MacOS`, and adds `com.apple.security.cs.allow-jit`.
2. Set `DROVER_MAC_APP_ID_PREFIX` to the verified ten-character App ID prefix for this Mac identity without the trailing dot. Confirm the signing profile authorizes that Keychain group. The standalone signer expands the template and verifies the signed group. Sign with `client/apple/tools/sign-catalyst.sh <app> <Catalyst.entitlements> <identity>`.
3. Keep the existing DMG sign, `notarytool`, staple, `spctl`, checksum, and attestation steps.
4. Keep the DMG name `drover-macos-arm64-<version>-signed-notarized.dmg`.

Hardened signing order, inside out:

1. Nested Mach-O files inside `Contents/Frameworks`, deepest path first.
2. Each embedded framework bundle.
3. `Contents/MacOS/DroverHand` with `Catalyst.entitlements`, `--options runtime`, `--timestamp`.
4. `DroverHand.app` with the same entitlements, hardened runtime, and timestamp.
5. The DMG with `--timestamp`.

`Catalyst.entitlements` carries microphone input and the Mac Keychain access group. It does not carry `com.apple.security.cs.allow-jit`. Hermes interprets bytecode. This host has no .NET runtime.

### `catalyst-handoff.json`

```json
{
  "optIn": true,
  "defaultPipeline": "dotnet-desktop-dmg",
  "identity": "com.forresttechnologies.drover.client",
  "executable": "DroverHand",
  "app": "DroverHand.app",
  "archive": "catalyst-app.tar.gz",
  "entitlements": "Catalyst.entitlements",
  "dmg": "drover-macos-arm64-<version>-unsigned.dmg",
  "status": "unsigned",
  "hardenedRuntime": true,
  "allowJit": false,
  "replacesWhenOptedIn": {
    "macosBuildPublish": "dotnet publish src/Drover.Native ... -r osx-arm64",
    "macosBuildPackage": "scripts/package-desktop-macos.sh artifacts/publish artifacts/package \"$VERSION\"",
    "macosFinalizeUnpack": "tar -xzf unsigned/publish.tar.gz -C publish",
    "macosFinalizePackage": "scripts/package-desktop-macos.sh publish release \"$VERSION\" [signed-notarized \"$identity\"]"
  },
  "preserves": {
    "identity": "com.forresttechnologies.drover.client",
    "dmgName": "drover-macos-$architecture-$version-$status.dmg",
    "secrets": [
      "MACOS_CERTIFICATE_BASE64",
      "MACOS_CERTIFICATE_PASSWORD",
      "APPLE_NOTARY_KEY_BASE64",
      "APPLE_NOTARY_KEY_ID",
      "APPLE_NOTARY_ISSUER_ID"
    ],
    "notarize": "xcrun notarytool submit",
    "staple": "xcrun stapler staple"
  }
}
```

## What the staging payload is

`tools/package-catalyst.sh` builds an unsigned `maccatalyst-arm64` app from `client/index.apple.js`. It uses the pinned SDK in place, the stock Catalyst Hermes slice, the brand-kit Mac icon, the current Mac identity, and packaged notices. It does not copy the SDK into the repository.

Bundle layout:

```text
DroverHand.app/Contents/Info.plist
DroverHand.app/Contents/PkgInfo
DroverHand.app/Contents/MacOS/DroverHand
DroverHand.app/Contents/Frameworks/React.framework
DroverHand.app/Contents/Frameworks/ReactNativeDependencies.framework
DroverHand.app/Contents/Frameworks/hermesvm.framework
DroverHand.app/Contents/Resources/main.jsbundle
DroverHand.app/Contents/Resources/PrivacyInfo.xcprivacy
DroverHand.app/Contents/Resources/THIRD-PARTY-NOTICES.txt
DroverHand.app/Contents/Resources/DroverHand.icns
```

Framework slices must be `ios-arm64_x86_64-maccatalyst`. The packager copies Hermes from `hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework`, not from the iOS `local/hermesvm.xcframework` rebuild. Each embedded binary must report Mac Catalyst and include `arm64`. An iOS slice, a missing `arm64` slice, or a .NET assembly fails closed.

The unsigned app carries no team identifier, no provisioning profile, and no Keychain entitlements. Missing entitlements keep host storage in `sessionOnly`, as on the current Catalyst development build. A later signed build must carry `Catalyst.entitlements` before a refresh token can persist.

Notices fail closed when a vendored text, the pinned Hermes license, a JavaScript LICENSE file, or `THIRD-PARTY-NOTICES.txt` is missing. Pending items in [notices/pending-reviews.json](notices/pending-reviews.json) stay listed. Unsigned local staging still succeeds. Distribution preflight compares the embedded frameworks with the recorded Catalyst slices and fails while that list is non-empty.

## Commands

```sh
python3 client/apple/tools/test-catalyst.py
# Optional, only when the pinned SDK and client npm packages are already present:
export DROVER_APPLE_SDK=/path/to/pinned/apple-sdk
./client/apple/tools/check-catalyst.sh 0.1.0
```

`check-catalyst.sh` runs the offline tests. It builds at most one unsigned Catalyst candidate, and only when `DROVER_APPLE_SDK` or `client/apple/.sdk` already exists. Distribution preflight is expected to fail closed.

## Remaining gates

1. Maintainer review of every item in [notices/pending-reviews.json](notices/pending-reviews.json) under [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). The Catalyst slices now have [their own check](audit/RESULTS.md#mac-catalyst-slices). The proposed SocketRocket exception excludes Mac Catalyst.
2. A later workflow opt-in that swaps the .NET publish for this packager and the Catalyst signer. This change does not edit `release.yml`.
3. Developer ID signing with `Catalyst.entitlements`, notarization, and staple on the existing protected Mac secrets.
4. Signed Keychain persistence and upgrade continuity for `com.forresttechnologies.drover.client`. The current upgrade-session helper still keys off `ai.droverhand.client`.
5. Launch, install, and remembered sign-in checks on a Mac. This change does not install or start an app.

## What this change does not do

- No edit to `scripts/package-desktop-macos.sh`, `scripts/check-macos-app.sh`, or `.github/workflows/release.yml`
- No change to the development identifier, default simulator build, or default Catalyst development build
- No live signing, notarization, secrets, or upload
- No .NET publish, no `allow-jit` entitlement, and no reuse of `check-macos-app.sh` launch checks
- No device, simulator, Docker, or other Apple target builds
