# Remaining Android distribution decisions

The [Android Play internal policy](../../../docs/architecture/05-dependencies.md#android-play-internal) records the decision for the `develop` preview track. The items below document the earlier review and inform future reviews if dependencies or the channel change.

This file records what still blocks Play internal testing of `ai.droverhand.client`. It grants no approval, no waiver, and no policy change.

Notices ship in the APK and Play bundle. Each release build writes a CycloneDX SBOM. Artifact checks compare the packages with the audit inventory. The `android-play-internal` workflow stops before Google sign-in if the signed packages fail verification. The [decision sheet](../../../docs/architecture/mobile-preview-license-decisions.md#open-on-both-platforms) records the earlier state of the Android and Apple reviews.

The [component inventory](../notices/components.json) holds the terms of every native component. The [maintainer worksheet](MAINTAINER-REVIEW.md#maintainer-decision-worksheet-for-follow-up-decision-pr) predates the merged policy.

## Earlier Android review criteria

1. **Bolts patent grant.** `bolts-tasks` 1.4.0 carries the Facebook patent grant, which [needs approval](../../../docs/architecture/05-dependencies.md#licenses-that-need-approval). [Decision D](../../../docs/architecture/mobile-preview-license-decisions.md#record-the-votes) is not in force. The [Bolts 1.5.0 debug experiment](../experiments/bolts/evidence/APK-RESULTS.md) passed on the Pixel Fold emulator. Adopting it requires a release dependency change, updated notices and inventory, and verification of the release candidate.
2. **Public Suffix List.** The MPL-2.0 data in OkHttp 4.9.2 needs approval, and [decision B](../../../docs/architecture/mobile-preview-license-decisions.md#record-the-votes) is not in force. The notices link to the [verified matching source](../../../docs/architecture/android-release-license-review.md#public-suffix-list-source). The [OkHttp experiment](../experiments/publicsuffix/evidence/RESULTS.md) found no equivalent replacement.
3. **Hermes LLVH embedded texts.** The ConvertUTF, regular expression and MD5 notices match no identifier on `licenses/allowed.json` by name. Match each one, add an identifier, or get an approval.
4. **LLVM exception.** Apache-2.0 WITH LLVM-exception covers LLVH, Dragonbox and the NDK libc++. It is not on `licenses/allowed.json`, and the rewritten [permissive rule](../../../docs/architecture/05-dependencies.md#permissive-licenses) no longer names it. [Decision A](../../../docs/architecture/mobile-preview-license-decisions.md#record-the-votes) still calls it settled by that rule. [What happened to the rule](../../../docs/architecture/mobile-preview-license-decisions.md#open-on-both-platforms) is on the decision sheet. Restore the rule, add it to the allowlist, or record an approval. Dragonbox alone could instead take its BSL-1.0 option, which is on the allowlist.
5. **Firebase Cloud Messaging license (#1856).** `firebase-messaging` 26.0.3 is Apache-2.0. Five Google Play services artifacts and two Firebase interop artifacts in its dependency closure declare the Android Software Development Kit License, which requires maintainer review. The release inventory includes these artifacts and their POM terms. They are recorded in [pending-reviews.json](../notices/pending-reviews.json) and reported as pending by `verifyAndroidDependencyLicenses`. No notice text is vendored for the seven artifacts.
6. **Supporting documentation.** The Lucent notices and the IJG acknowledgment belong in the documentation that accompanies the app. The package and the [Android README](../README.md#native-component-notices) carry them. No in-app notice screen exists. Record which documentation accompanies a Play release.
7. **Upload signing and Play Console.** Confirm Play App Signing for `ai.droverhand.client` and verify that the first signed release reaches Internal testing. The upload workflow reads its signing inputs from the `android-play-internal` environment.

These do not block distribution:

- **Permissive components.** Boost, NCSA, dtoa, IJG, Zlib and fast_float (MIT) terms are on the allowlist that the [license policy](../../../docs/architecture/05-dependencies.md#permissive-licenses) permits. Their notices ship, and preflight checks them in the exact package.
- **Retiring the ZIP notice.** The [binary inspection](../experiments/hermes/evidence/RESULTS.md) found only debug references to ZIP in all four release ABIs. The Unlicense is permitted and its notice ships. Decide whether that evidence is enough to drop the notice and the inventory entry.

## What this change does not do

- No edit to `licenses/allowed.json` or `licenses/allowed-exceptions.json`
- No license exception
- No signing, device install, Play upload, or publication
- No rebuild of Hermes or React Native
