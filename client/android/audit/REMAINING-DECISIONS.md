# Remaining Android distribution decisions

This file records what still blocks Play internal testing of `ai.droverhand.client`. It grants no approval, no waiver, and no policy change.

Notices now ship in the APK and Play bundle. Each release build writes a CycloneDX SBOM. Artifact checks compare the packages with the audit inventory. Distribution preflight fails closed while any item below is open. The `android-play-internal` workflow runs it on the signed packages and stops before the Google sign-in when it fails. Signed and unsigned builds for local testing remain available. The [decision sheet](../../../docs/architecture/mobile-preview-license-decisions.md#open-on-both-platforms) lists what is open on Android and Apple together.

The [component inventory](../notices/components.json) holds the terms of every native component. The [maintainer worksheet](MAINTAINER-REVIEW.md#maintainer-decision-worksheet-for-follow-up-decision-pr) predates the merged policy.

## Still required before distribution

1. **Bolts patent grant.** `bolts-tasks` 1.4.0 carries the Facebook patent grant, which [needs approval](../../../docs/architecture/05-dependencies.md#licenses-that-need-approval). [Decision D](../../../docs/architecture/mobile-preview-license-decisions.md#record-the-votes) is not in force. The [Bolts 1.5.0 debug experiment](../experiments/bolts/evidence/APK-RESULTS.md) passed on the Pixel Fold emulator. Adopting it requires a release dependency change, updated notices and inventory, and verification of the release candidate.
2. **Public Suffix List.** The MPL-2.0 data in OkHttp 4.9.2 needs approval, and [decision B](../../../docs/architecture/mobile-preview-license-decisions.md#record-the-votes) is not in force. The exact matching source list and recipient access to it are also missing. The [OkHttp experiment](../experiments/publicsuffix/evidence/RESULTS.md) found no equivalent replacement.
3. **Hermes LLVH embedded texts.** The ConvertUTF, regular expression and MD5 notices match no identifier on `licenses/allowed.json` by name. Match each one, add an identifier, or get an approval.
4. **LLVM exception.** Apache-2.0 WITH LLVM-exception covers LLVH, Dragonbox and the NDK libc++. It is not on `licenses/allowed.json`, and the rewritten [permissive rule](../../../docs/architecture/05-dependencies.md#permissive-licenses) no longer names it. [Decision A](../../../docs/architecture/mobile-preview-license-decisions.md#record-the-votes) still calls it settled by that rule. [What happened to the rule](../../../docs/architecture/mobile-preview-license-decisions.md#open-on-both-platforms) is on the decision sheet. Restore the rule, add it to the allowlist, or record an approval. Dragonbox alone could instead take its BSL-1.0 option, which is on the allowlist.
5. **Firebase Cloud Messaging inventory and license (#1856).** `firebase-messaging` 26.0.3 is Apache-2.0, but five Google Play services artifacts and two Firebase interop artifacts in its dependency closure declare the Android Software Development Kit License, which is not on the allowlist. FCM needs them, so they cannot be dropped while push uses FCM. They are recorded in [pending-reviews.json](../notices/pending-reviews.json) and reported as pending by `verifyAndroidDependencyLicenses`. The release inventory in this directory (`release-runtime-classpath.txt`, `expected-release-artifacts.sha256`, `release-pom-licenses.tsv`) predates the dependency and must be regenerated from a Gradle resolution before `check-release-audit.sh` or the packaged notices cover it. No notice text is vendored for the seven artifacts. The retired .NET client's policy admitted Android SDK terms for two Play services dependencies of its in-app update library. That row covered one component in one package and is gone, so it does not cover these.
6. **Supporting documentation.** The Lucent notices and the IJG acknowledgment belong in the documentation that accompanies the app. The package and the [Android README](../README.md#native-component-notices) carry them. No in-app notice screen exists. Record which documentation accompanies a Play release.
7. **Upload signing and Play Console.** The maintainer who holds the upload key still has to create the `ai.droverhand.client` app, enroll Play App Signing, and upload a signed bundle. The upload workflow reads its signing inputs from the `android-play-internal` environment. Its first three runs, on 2026-12-19, failed while installing the Android SDK, before any build or upload.

These do not block distribution:

- **Permissive components.** Boost, NCSA, dtoa, IJG, Zlib and fast_float (MIT) terms are on the allowlist that the [license policy](../../../docs/architecture/05-dependencies.md#permissive-licenses) permits. Their notices ship, and preflight checks them in the exact package.
- **Retiring the ZIP notice.** The [binary inspection](../experiments/hermes/evidence/RESULTS.md) found only debug references to ZIP in all four release ABIs. The Unlicense is permitted and its notice ships. Decide whether that evidence is enough to drop the notice and the inventory entry.

## What this change does not do

- No edit to `licenses/allowed.json` or `licenses/allowed-exceptions.json`
- No license exception
- No signing, device install, Play upload, or publication
- No rebuild of Hermes or React Native
