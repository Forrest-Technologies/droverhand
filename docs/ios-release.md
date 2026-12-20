# iOS and Mac releases

The [apple-preview workflow](../.github/workflows/apple-preview.yml) releases the shared client from `develop`. A maintainer can also release it [from their own Mac](#release-from-your-own-mac). Both use the scripts in `client/apple/tools`.

**Distribution is closed today.** The signers refuse while any license gate is open, and there is no override. The workflow has never signed, uploaded or published anything.

| App | Identity | Where it goes | Details |
| --- | --- | --- | --- |
| iOS | `ai.droverhand.client` | TestFlight | [RELEASE.md](../client/apple/RELEASE.md#sign-and-prepare-an-ipa) |
| Mac, as a notarized DMG | `ai.droverhand.client` | GitHub prerelease `macos-v<version>` | [CATALYST.md](../client/apple/CATALYST.md#release-from-a-maintainers-mac) |

## What the workflow does

It runs on each `develop` merge that changes the client, the brand kit or the license list.

1. **Check the gates.** `apple_preview.py plan` lists every open license gate, checks the approval settings and the push configuration, and chooses the version. It reads no secret. A platform with an open gate is skipped, and the run stays green. Read its summary: a green run does not mean that anything was released.
2. **Build unsigned.** Each open platform is built and checked without secrets. This shows that the commit builds before anyone is asked to approve it. The app is then discarded, because anyone can download a workflow artifact from a public repository.
3. **Wait for approval.** The iOS and Mac jobs each wait for a reviewer of the `apple-preview` environment.
4. **Sign.** The approved job builds the app again and only then receives the signing secrets, in a temporary keychain. iOS is uploaded to TestFlight. Mac is notarized, stapled and checked by Gatekeeper.
5. **Publish the Mac app.** A job without signing secrets attests the notarized DMG and creates the prerelease.

Pull requests never reach this workflow. Their `apple-signing` check uses stand-ins and no secret.

Approve the newest waiting run and reject the older ones. Approving an older commit later publishes an older app.

### Versions

| Value | Source |
| --- | --- |
| Marketing version | `version` in `client/package.json` |
| iOS build number | Workflow run number plus 100 |
| Mac version | `<marketing version>-preview.<iOS build number>` |

`0.1.0-preview.4` already shipped under the earlier Mac identity, so the count starts at 101. A rerun keeps its number. You can rerun a failed job until App Store Connect accepts the build or the Mac prerelease exists. After that, use a new run.

## Before the first release

The settings below were read from GitHub on 2026-12-19. Secret values cannot be read, so their content is not confirmed.

### License reviews

1. [Record the evidence](../client/apple/notices/README.md#record-an-approval) for every item in [pending-reviews.json](../client/apple/notices/pending-reviews.json): `socketrocket-patents-v2`, `hermes-llvh-embedded-texts`, `apache-llvm-exception` and `native-supporting-documentation`. Brian reported on 2026-12-19 that both maintainers agreed, for iOS and the Mac. [No approval is in force](architecture/mobile-preview-license-decisions.md#apple-preview-reviews). iOS covers internal TestFlight only, so do not add external testers.
2. For the Mac, also add [catalyst-slice-review.json](../client/apple/CATALYST.md#gates). The Mac also needs its own approvals.
3. Verify that the Mac artifact matches the confirmed public channel. Only the pinned notarized DMG may go to a public GitHub prerelease once the gates pass.

### Pinned SDK

React Native and stock Hermes come from Maven Central and are checked against [frameworks.sha256](../client/apple/frameworks.sha256). iOS also needs the audited Hermes rebuild without Boost.Context, which exists only on a maintainer's Mac. A new build would have a different hash and fail the audit. Decide whether the project may host that binary, then pack it once:

```sh
python3 client/apple/tools/provision_sdk.py pack-hermes /path/to/pinned/apple-sdk /path/to/output
```

The command refuses any other binary and checks the result against [hermes-ios.sha256](../client/apple/hermes-ios.sha256). Attach the file to a release with the tag `apple-sdk-hermes-260318099.0.5`. Until then, both builds stop with a download error: the packaging scripts need the complete SDK, also for the Mac.

### GitHub environment

The `apple-preview` environment accepts only the `develop` branch. Either `VelocityLabs` or `steven-forresttechnologies` must approve deployment. Administrator bypass is disabled. The workflow checks the reviewer requirement and branch restriction before signing.

### Secrets in `apple-preview`

| Secret | State | Value |
| --- | --- | --- |
| `IOS_CERTIFICATE_BASE64`, `IOS_CERTIFICATE_PASSWORD` | Present | Apple Distribution certificate and key as a `.p12` |
| `IOS_PROFILE_BASE64` | Present, contents unverified | App Store Connect profile for `ai.droverhand.client`, with that certificate |
| `IOS_ASC_KEY_BASE64`, `IOS_ASC_KEY_ID`, `IOS_ASC_ISSUER_ID` | Present | App Store Connect API key that may upload builds |
| `MACOS_CERTIFICATE_BASE64`, `MACOS_CERTIFICATE_PASSWORD` | Present | Developer ID Application certificate and key as a `.p12` |
| `MACOS_PROFILE_BASE64` | **Missing** | Developer ID profile for `ai.droverhand.client`, with that certificate |
| `APPLE_NOTARY_KEY_BASE64`, `APPLE_NOTARY_KEY_ID`, `APPLE_NOTARY_ISSUER_ID` | Present | API key for notarization |

Each `.p12` must hold exactly one identity. Encode a file with `base64 -i <file> | tr -d '\n'`.

### Apple account

1. Register the explicit App ID `ai.droverhand.client` and create its app record in App Store Connect. The earlier iOS client used `com.forresttechnologies.drover.client`, so this is a separate app. It installs beside the earlier one and does not update it.
2. Install the Mac preview as a new app and sign in again. Move or rename the older DroverHand.app first if you want to keep it. The workflow does not write the [desktop update feed](desktop-updates.md).
3. Create an internal TestFlight group for the new app.

### Create the Mac profile

1. In [Apple Developer Profiles](https://developer.apple.com/account/resources/profiles/list), click **+** and choose **Developer ID** under Distribution.
2. Select **Mac Catalyst** and the explicit App ID `ai.droverhand.client`. The Mac and iOS releases share the identifier and use separate profiles.
3. Select the **Developer ID Application** certificate that matches the signing identity in `MACOS_CERTIFICATE_BASE64`. If several are listed, verify the certificate before proceeding.
4. Name the profile **DroverHand Mac Catalyst Developer ID**, generate it and download the `.provisionprofile`. Keep the file outside the repository.
5. Verify the team, identifier, Keychain group, certificate and expiry before storing the base64-encoded profile as `MACOS_PROFILE_BASE64` in the protected `apple-preview` environment.

### Push

Push stays off until the repository variable `DROVER_APPLE_EXPO_PROJECT_ID` holds the Expo project UUID. Set it as a repository variable, because the unsigned build has no environment. The iOS profile must then carry production push, or signing stops. A malformed value fails the first job. The Expo project also needs an Apple push key for `ai.droverhand.client`.

## Check it safely

None of these commands signs, uploads or needs a credential.

```sh
# What is still closed
python3 client/apple/tools/testflight_signing.py gate --build
python3 client/apple/tools/catalyst_signing.py gate --build

# The workflow rules and scripts, with stand-ins for every Apple tool
python3 client/apple/tools/test-apple-preview.py
python3 client/apple/tools/test-testflight-signing.py
python3 client/apple/tools/test-catalyst-signing.py
```

On GitHub, choose **Actions → apple-preview → Run workflow**. A manual run builds both unsigned apps on the hosted runner, also while license gates are open. It never enters the environment. GitHub shows that button only after the workflow file reaches `main`, the default branch.

For the first approved run, approve iOS alone and confirm the build in App Store Connect. Then approve the Mac job, install the DMG on a clean Mac, sign in, quit and reopen the app.

## Release from your own Mac

`release-testflight.sh` and `release-catalyst.sh` run every gate, build and sign. They take a keychain path, an identity fingerprint, a profile path and the name of a stored notary credential. They never take a password or a key.

- Signing the Mac app contacts Apple's timestamp server.
- Notarization uploads the DMG to Apple. It runs only when you pass the credential name from `xcrun notarytool store-credentials`.
- Neither script uploads an IPA, publishes a download or writes an update feed.

Replace a certificate and its profile together before either expires.
