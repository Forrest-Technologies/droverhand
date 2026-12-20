# Mac Catalyst release candidate

This file records how a maintainer packages, signs and notarizes the shared client for the Mac. It grants no approval, no waiver, and no policy change.

You can run this path from your own Mac. The [apple-preview workflow](../../docs/ios-release.md) runs the same scripts for each `develop` preview. `tools/build.sh maccatalyst-arm64` still produces `DroverHand Dev.app` with `ai.droverhand.client.dev`. The candidate uses `com.forresttechnologies.drover.client`, the identity of the last released Mac client. It starts signed out, as [MAC-UPGRADE.md](MAC-UPGRADE.md) explains.

**Distribution is closed today.** The signer and the notarization script refuse while any gate below is open, and they have no override.

## Release from a maintainer's Mac

List what is still missing. This command reads no credential:

```sh
python3 client/apple/tools/catalyst_signing.py gate --build
```

When it passes, one command checks every gate again, builds, packages and signs:

```sh
export DROVER_APPLE_SDK=/path/to/pinned/apple-sdk
client/apple/tools/release-catalyst.sh 0.1.0 /path/to/developer-id.provisionprofile \
  <identity-sha1> /path/to/signing.keychain-db /path/to/output
```

That writes `drover-macos-arm64-<version>-signed.dmg` and uploads nothing. codesign does contact Apple's timestamp server, because notarization requires a secure timestamp.

Add a `notarytool` Keychain profile as a sixth argument to also upload the disk image to Apple's notary service. Store that credential once with `xcrun notarytool store-credentials`. These scripts never read a password, an API key or a certificate file. Publishing the result is a separate, manual step.

| Script | What it does |
| --- | --- |
| [release-catalyst.sh](tools/release-catalyst.sh) | Runs every gate, then the three scripts below. Notarizes only when given a notary profile. |
| [package-catalyst.sh](tools/package-catalyst.sh) | Builds the unsigned candidate. |
| [sign-catalyst.sh](tools/sign-catalyst.sh) | Signs a copy of the candidate and writes the signed DMG. |
| [notarize-catalyst.sh](tools/notarize-catalyst.sh) | Mounts and checks the signed DMG, uploads it, staples the ticket, checks Gatekeeper, and writes `drover-macos-arm64-<version>-signed-notarized.dmg` with its SHA-256. |

### Gates

| Gate | Rule |
| --- | --- |
| License reviews | Every item in [notices/pending-reviews.json](notices/pending-reviews.json) has [complete, unexpired Mac evidence](notices/README.md#record-an-approval). |
| Mac slice review | `notices/catalyst-slice-review.json` links the maintainer review of the Catalyst slices. The Mac approvals do not replace it. |
| Audited frameworks | The embedded frameworks match the recorded Catalyst slices. The check comes with the notice work for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). Signing stays closed in a tree without it. |
| Build tools | Apple silicon, Xcode 27.3, Node.js 26, and the three pinned SDK archives with the SHA-256 values in `frameworks.sha256`. |
| Profile | A Developer ID profile for the explicit App ID. One team, one prefix, not expired, no debugging, and it covers the app's Keychain group. |
| Identity | A valid Developer ID Application identity in the given keychain, from the profile's team, whose certificate is in the profile. |

`notices/catalyst-slice-review.json` does not exist yet. A maintainer adds it after the review. A change to `frameworks.sha256` closes the gate again.

```json
{
  "slice": "ios-arm64_x86_64-maccatalyst",
  "frameworks": { "<archive name>": "<SHA-256 from frameworks.sha256, for all three archives>" },
  "review": "https://github.com/Forrest-Technologies/droverhand/issues/<number>"
}
```

### Signing

The signer works on a temporary copy, so the candidate stays unsigned. It refuses any code outside the app and its three frameworks. It embeds the profile, because macOS refuses to start an app that claims a Keychain group without one. Then it signs inside out with the hardened runtime and a secure timestamp:

1. Each framework in `Contents/Frameworks`.
2. `DroverHand.app` with the resolved entitlements.
3. The DMG.

The App ID prefix and team come from the profile. They replace the `$(AppIdentifierPrefix)` template in `Catalyst.entitlements` and add the application and team identifiers that macOS matches against the profile. The signed entitlements must equal the resolved set. They carry microphone input and the Keychain group, and never `com.apple.security.cs.allow-jit`: Hermes interprets bytecode.

## Unsigned candidate

```sh
export DROVER_APPLE_SDK=/path/to/pinned/apple-sdk
client/apple/tools/package-catalyst.sh artifacts/package 0.1.0
python3 client/apple/tools/verify-catalyst.py \
  artifacts/package/DroverHand.app --version 0.1.0 --require-unsigned
```

`package-catalyst.sh` writes this directory:

| Path | Role |
| --- | --- |
| `DroverHand.app` | Unsigned Mac Catalyst app. |
| `Catalyst.entitlements` | Signing input. Not embedded in the unsigned app. |
| `drover-macos-arm64-<version>-unsigned.dmg` | Disk image with the app beside an Applications shortcut. |
| `drover-macos-arm64-<version>-unsigned.dmg.sha256` | Checksum of that DMG. |

The version is `1.2.3` or `1.2.3-preview.1`. `CFBundleShortVersionString` is `major.minor.patch`. `CFBundleVersion` is `major.minor.(patch * 100000 + revision)`, with revision `99999` for a stable version and the preview number otherwise.

`package-catalyst.sh` accepts no signing identity and no certificate environment. An extra argument fails.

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

The unsigned app carries no team identifier, no provisioning profile, and no Keychain entitlements. Missing entitlements keep host storage in `sessionOnly`, as on the current Catalyst development build. A signed build must carry the resolved entitlements before a refresh token can persist.

Notices fail closed when a vendored text, the pinned Hermes license, a JavaScript LICENSE file, or `THIRD-PARTY-NOTICES.txt` is missing. Pending items in [notices/pending-reviews.json](notices/pending-reviews.json) stay listed. Unsigned local staging still succeeds. Distribution preflight compares the embedded frameworks with the recorded Catalyst slices and always fails, because an unsigned candidate cannot be distributed.

## Commands

```sh
python3 client/apple/tools/test-catalyst.py
python3 client/apple/tools/test-catalyst-signing.py
# Optional, only when the pinned SDK and client npm packages are already present:
export DROVER_APPLE_SDK=/path/to/pinned/apple-sdk
./client/apple/tools/check-catalyst.sh 0.1.0
```

`test-catalyst-signing.py` runs the real signing, notarization and release scripts with synthetic inputs and stand-ins for the Apple tools. It needs macOS, and it uses no certificate, keychain, disk image or network. The `ci` workflow runs these tests on every pull request.

`check-catalyst.sh` runs the offline tests. It builds at most one unsigned Catalyst candidate, and only when `DROVER_APPLE_SDK` or `client/apple/.sdk` already exists. Distribution preflight is expected to fail closed. It reports on an unsigned candidate and never passes; the signer has its own gates.

## Remaining gates

1. Maintainer review of every item in [notices/pending-reviews.json](notices/pending-reviews.json) under [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). The Catalyst slices now have [their own check](audit/RESULTS.md#mac-catalyst-slices). Brian reported on 2026-12-19 that both maintainers agreed, including public distribution of the pinned notarized DMG as a GitHub prerelease. [Linked approvals remain pending](../../docs/architecture/mobile-preview-license-decisions.md#apple-preview-reviews).
2. The gates in the table above, including a Developer ID profile and certificate that nobody has used with this path yet.
3. A first real run. Signing with a real certificate, notarization, stapling and Gatekeeper have not been exercised.
4. Installing and starting the notarized app on a clean Mac, then signing in, quitting and reopening to check that the sign-in is kept.
5. A decision to ship this app under the identity of the last released Mac client. The scripts here publish nothing. After approval, the workflow publishes a prerelease under a `macos-v` tag. Neither writes the [desktop update feed](../../docs/desktop-updates.md).
