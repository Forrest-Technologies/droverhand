# iOS release and TestFlight

Run **Actions → release → Run workflow** on a branch to build the Apple Silicon iOS Simulator app and the other unsigned packages. Download `ios-simulator-arm64`, unzip the inner archive, and drag the `.app` onto a booted iPhone simulator in Xcode.

## Turn on TestFlight

1. In Apple Developer, register the explicit App ID `com.forresttechnologies.drover.client`. Create the matching iOS app record in App Store Connect.
2. Create an **Apple Distribution** certificate, export it with its private key as a password-protected `.p12`, and create an **App Store Connect** provisioning profile for the App ID and that certificate.
3. Create an App Store Connect team API key with the **Developer** role for build uploads. Keep it separate from the Mac notarization key. A team key has Developer access across the team’s apps. Use the DroverHand developer team if separate app ownership is required.
4. In **Settings → Environments → release**, add the six environment secrets below. To encode a file on a Mac, run `base64 -i /path/to/file | tr -d '\n' | pbcopy` and paste it into the GitHub secret.

| Secret | Value |
| --- | --- |
| `IOS_CERTIFICATE_BASE64` | Base64 of the Apple Distribution `.p12` |
| `IOS_CERTIFICATE_PASSWORD` | Password used to export the `.p12` |
| `IOS_PROFILE_BASE64` | Base64 of the App Store Connect `.mobileprovision` |
| `IOS_ASC_KEY_BASE64` | Base64 of the App Store Connect `.p8` |
| `IOS_ASC_KEY_ID` | API key ID |
| `IOS_ASC_ISSUER_ID` | App Store Connect issuer ID |

Push a version tag such as `v1.2.3-preview.1` at a commit on `main`. A reviewer approves the protected `release` environment. The workflow uses `1.2.3` as the marketing version and the Actions run number as the build number. It verifies the signed IPA and embedded profile, attests the IPA, and uploads it to App Store Connect. Once processing succeeds, select the build in TestFlight and add it to the internal testing group. Apple may require beta review for external testers.

With all six secrets absent, the workflow skips signing and TestFlight while the desktop release can proceed. A partial set fails the iOS signing job. If Apple has already accepted a build number, use a new preview tag for another upload. Re-run a failed job on the same tag only if Apple has yet to accept the build.

Replace the certificate and profile together before either expires. Rotate an API key by adding the new key and ID before revoking the old key. The only application-specific entitlement is access to DroverHand's own keychain group for storing sign-in across launches. The signing check allows Apple's required App Store signing entitlements and rejects unexpected app entitlements.
