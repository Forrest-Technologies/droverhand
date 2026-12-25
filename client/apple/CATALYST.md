# Mac Catalyst release candidate

This file records how a maintainer packages, signs and notarizes the shared client for the Mac. It grants no approval, no waiver, and no policy change.

You can run this path from your own Mac. The [apple-preview workflow](../../docs/ios-release.md) runs the same scripts for each `develop` preview. `tools/build.sh maccatalyst-arm64` still produces `DroverHand Dev.app` with `ai.droverhand.client.dev`. The candidate uses `ai.droverhand.client`, the same bundle ID as the iOS release. It starts signed out, as [MAC-UPGRADE.md](MAC-UPGRADE.md) explains.

The pinned React and ReactNativeDependencies archives contain expanded copies of the Mac framework links.
Packaging checks the copies against version A before restoring the links in the staged app. It moves Headers and Modules into version A,
links them from the framework root, places the bundles and privacy manifest under the signed version’s Resources directory and checks the executable
inventory before creating the unsigned DMG. The SDK and Hermes framework are unchanged.

Signing and notarization require the gates below.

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
| License reviews | [preview-approvals.json](notices/preview-approvals.json) must match this platform’s [reviewed inputs](notices/README.md#record-an-approval). |
| Audited frameworks | The embedded frameworks match the recorded Catalyst slices. The check comes with the notice work for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). Signing stays closed in a tree without it. |
| Build tools | Apple silicon, Xcode 27.3, Node.js 26, and the three pinned SDK archives with the SHA-256 values in `frameworks.sha256`. |
| Profile | A Developer ID profile for the explicit App ID. One team, one prefix, not expired, no debugging, and it covers the app's Keychain group. |
| Identity | A valid Developer ID Application identity in the given keychain, from the profile's team, whose certificate is in the profile. |

### Signing

The signer works on a temporary copy, so the candidate stays unsigned. It refuses any code outside the app, its three frameworks and the desktop helper. It embeds the profile, because macOS refuses to start an app that claims a Keychain group without one. Then it signs inside out with the hardened runtime and a secure timestamp:

1. Each library of the desktop helper in `Contents/Resources/Desktop`, then its program, as `ai.droverhand.client.desktop`.
2. Each framework in `Contents/Frameworks`.
3. `DroverHand.app` with the resolved entitlements.
4. The DMG.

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
DroverHand.app/Contents/Resources/Desktop/DroverHandDesktop
DroverHand.app/Contents/Resources/Desktop/python
```

Framework slices must be `ios-arm64_x86_64-maccatalyst`. The packager copies Hermes from `hermes/destroot/Library/Frameworks/universal/hermesvm.xcframework`. Each embedded binary must report Mac Catalyst and include `arm64`. An iOS slice, a missing `arm64` slice, or a .NET assembly fails closed.

The desktop helper is macOS code for `arm64`. `client/desktop/build.py` builds it from a pinned Python and the wheels in `backend/uv.lock`, each checked against a committed hash. Set `DROVER_DOWNLOADS` to a folder to keep the pinned Python between builds. `client/desktop/code-macos-arm64.txt` lists every program and library of the helper. The build stops when they differ, and the signing tools sign only what is on that list. They also refuse a helper whose DroverHand code differs from the checkout. After an update of Python or a wheel, review the change and correct the list.

The unsigned app carries no team identifier, no provisioning profile, and no Keychain entitlements. Missing entitlements keep host storage in `sessionOnly`, as on the current Catalyst development build. A signed build must carry the resolved entitlements before a refresh token can persist.

Catalyst packages `DroverRunStatus` as a local notice. It does not package RunWidget or Live Activities. `DROVER_APPLE_RUN_WIDGET_PROFILE` is refused. The notice uses the existing notification center, expires after two minutes, and a tap opens the app without a push wake.

Notices fail closed when a vendored text, the pinned Hermes license, a JavaScript LICENSE file, or `THIRD-PARTY-NOTICES.txt` is missing. Pending items in [notices/pending-reviews.json](notices/pending-reviews.json) stay listed. Unsigned local staging still succeeds. Distribution preflight compares the embedded frameworks with the recorded Catalyst slices and always fails, because an unsigned candidate cannot be distributed.

## Desktop control

Open **Computers** and choose **Pair this computer**. The screens and rules are the ones of the [Windows app](../windows/README.md#desktop-control). [ADR 0064](../../docs/adr/0064-the-mac-app-controls-the-computer-itself.md) records why the Mac app does this itself.

`Desktop/DroverDesktop.mm` starts `DroverHandDesktop`, which runs the connector and screen host from `client/desktop/helper.py`. `Desktop/DroverDesktopHelper.mm` keeps the pairing in the app's Keychain, because a command that a bot runs can read the person's files. It uses the native items of `Keychain.h`, which the bridge does not offer to JavaScript.

- **Permissions.** **Set up this Mac** on the Computers page pairs the Mac, asks for Accessibility and Screen Recording for DroverHand, and starts sharing. Each step opens the right page of System Settings and finishes when macOS reports the permission. A closed setup continues at the first missing step.
- **Signed builds only.** An unsigned build shares folders. It refuses the screen, because macOS would not keep its permissions. It forgets the pairing when it quits.
- **macOS 14.4.** The screen needs it. On an older macOS the app says so before it asks for any permission. Folders work from macOS 14.0.
- **Commands.** A bot's command runs through `DroverHandDesktop --command`, which gives up DroverHand's permissions first. macOS names DroverHandDesktop when a command asks for a private folder. A second process, `DroverHandDesktop --watch`, ends the commands when the helper crashes.
- **Driver.** The helper starts it with its pinned code hash. macOS ends any other program in its place before that program runs. With System Integrity Protection off, macOS can skip this check, and the helper then ends the wrong program just after its start.

`Desktop/check.sh` builds the helper and tests pairing, folders, commands, permissions of commands, stop and removal with a local sample server and a stand-in for the Keychain. It needs macOS and CPython 3.13. The `ci` workflow runs it on every pull request.

`Desktop/tests/screen/check.sh` uses the pinned screen driver on a small app, on this Mac's own desktop, and checks what reached the app: clicks, text, menus, choices, list rows, drags, scrolling, and what must be refused. It fetches the driver. The terminal needs the Accessibility and Screen Recording permissions, and the screen must be unlocked. The `ci` workflow runs it too.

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

1. Check the [Apple preview policy](../../docs/architecture/05-dependencies.md#apple-previews) against the package and intended channel.
2. The gates in the table above, including a Developer ID profile and certificate that nobody has used with this path yet.
3. A first real run. Signing with a real certificate, notarization, stapling and Gatekeeper have not been exercised.
4. Installing and starting the notarized app on a clean Mac, then signing in, quitting and reopening to check that the sign-in is kept.
5. Sharing the screen from that app: each missing permission, then look, click, type, fast computer use, Esc and Stop. Only a signed build can do this.

The local scripts do not publish a prerelease. After approval, the workflow publishes a prerelease under a `macos-v` tag. Neither writes the [desktop update feed](../../docs/desktop-updates.md).
