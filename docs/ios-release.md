# iOS release and TestFlight

Run **Actions → release → Run workflow** on a branch to build the Apple Silicon iOS Simulator app and the other unsigned packages. Download `ios-simulator-arm64`, unzip the inner archive, and drag the `.app` onto a booted iPhone simulator in Xcode.

## Turn on TestFlight

1. In Apple Developer, register the explicit App ID `com.forresttechnologies.drover.client`. Create the matching iOS app record in App Store Connect.
2. Create an **Apple Distribution** certificate, export it with its private key as a password-protected `.p12`, and create an **App Store Connect** provisioning profile for the App ID and that certificate.
3. Create an App Store Connect team API key with the **Developer** role for build uploads. Keep it separate from the Mac notarization key. A team key has Developer access across the team’s apps. Use the DroverHand developer team if separate app ownership is required.
4. In **Settings → Environments**, create `apple-preview` with **Selected branches and tags** and a single tag rule `v*-ios-preview.*`. Leave required reviewers and the wait timer off. Keep the separate `release` environment restricted to `v*` tags with a required reviewer.
5. Add the following six secrets to each environment that ships iOS. Rotate each copy when credentials change. To encode a file on a Mac, run `base64 -i /path/to/file | tr -d '\n' | pbcopy` and paste it into the GitHub secret.

| Secret | Value |
| --- | --- |
| `IOS_CERTIFICATE_BASE64` | Base64 of the Apple Distribution `.p12` |
| `IOS_CERTIFICATE_PASSWORD` | Password used to export the `.p12` |
| `IOS_PROFILE_BASE64` | Base64 of the App Store Connect `.mobileprovision` |
| `IOS_ASC_KEY_BASE64` | Base64 of the App Store Connect `.p8` |
| `IOS_ASC_KEY_ID` | API key ID |
| `IOS_ASC_ISSUER_ID` | App Store Connect issuer ID |

## Send a develop build to TestFlight

The same tag publishes a [notarized Mac download](desktop-installers.md#macos-signing) as a GitHub prerelease. Configure both sets of credentials in `apple-preview` before tagging.

After the change has merged and checks pass, choose a reviewed commit on `develop`. Confirm that the `v*` tag ruleset restricts creation to maintainers and that `apple-preview` allows only iOS preview tags. Use a new tag of the form `vMAJOR.MINOR.PATCH-ios-preview.N`. This example tags the latest fetched commit after you review its hash.

```bash
git fetch origin develop
git log -1 --oneline origin/develop
git tag -a v0.1.0-ios-preview.2 origin/develop -m "iOS TestFlight preview 2"
git push origin refs/tags/v0.1.0-ios-preview.2
```

Open **Actions → release** for the tag. The workflow checks tag protection and ancestry, then builds the simulator app. Signing and upload use `apple-preview` automatically, with no approval prompt. The workflow verifies the signed IPA and embedded profile, attests the IPA and uploads it to App Store Connect. Missing or partial signing credentials fail an iOS preview. The Mac job runs independently. A failure there does not prevent the TestFlight upload. This path skips Windows, Linux, Android, connector, source packaging, the update feed and the full solution test suite.

The example sets the marketing version to `0.1.0`. The Actions run number supplies the build number. After processing, verify the build in the internal TestFlight group and assign it manually if automatic distribution is off. Install it on an iPhone and check that the Connect screen opens. If Apple has accepted a build number, push a fresh preview tag for the next upload. Retry a failed job on the same tag only before acceptance.

## Full releases

Tags such as `v1.2.3` and `v1.2.3-preview.1` require a commit on `main`. They require `release` approval for signing and upload and also run the desktop release process. With all six iOS secrets absent, a full release skips TestFlight. A partial set fails the iOS signing job.

Replace the certificate and profile together before either expires. Rotate an API key by adding the new key and ID before revoking the old key. The only application-specific entitlement is access to DroverHand's own keychain group for storing sign-in across launches. The signing check allows Apple's required App Store signing entitlements and rejects unexpected app entitlements.
