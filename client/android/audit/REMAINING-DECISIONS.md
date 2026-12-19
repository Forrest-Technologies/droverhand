# Remaining Android distribution decisions

This file records what still blocks Play internal testing of `ai.droverhand.client`. It grants no approval, no waiver, and no policy change.

Notices now ship in the APK and Play bundle. Each release build writes a CycloneDX SBOM. Artifact checks compare the packages with the audit inventory. Distribution preflight fails closed while any item below is open. Unsigned local testing remains available.

See the [maintainer worksheet](MAINTAINER-REVIEW.md#maintainer-decision-worksheet-for-follow-up-decision-pr) for the native component decisions, including the separate ARM SIMD Zlib review.

## Still required before distribution

1. **Maintainer review of every pending term** in [pending-reviews.json](../notices/pending-reviews.json) and [RELEASE-REVIEW.md](RELEASE-REVIEW.md). Packaging the notices does not accept Bolts PATENTS v2, Boost Software License 1.0, LLVM exceptions, Lucent dtoa, IJG, MPL-2.0, or an unrecorded fast_float or Dragonbox option.
2. **ZIP / miniz evidence.** Review the [binary inspection](../experiments/hermes/evidence/RESULTS.md) for Hermes 260318099.0.5. All four release ABIs show only debug references to ZIP. Preflight matches the packaged libraries against the inspected hashes. Confirm whether this evidence suffices in place of the requested release link map before retiring the provisional notice and inventory entry.
3. **Replacement options.** The [Bolts 1.5.0 debug experiment](../experiments/bolts/evidence/APK-RESULTS.md) passed on the Pixel Fold emulator. Decide whether to maintain a pinned build from the archived, unsigned upstream source or wait for a reviewed published artifact. Adoption requires a release dependency change, updated notices and inventory, and verification of the release candidate. The [OkHttp experiment](../experiments/publicsuffix/evidence/RESULTS.md) found no equivalent replacement. Retaining the original resource requires a separate policy decision and an exact source distribution plan. Current policy excludes MPL-2.0.
4. **Upload signing and Play Console.** The maintainer who holds the upload key still has to create the `ai.droverhand.client` app, enroll Play App Signing, and upload a signed bundle. This change uses no signing secrets and performs no upload.
5. **Firebase Cloud Messaging inventory and license (#1856).** `firebase-messaging` 26.0.3 is Apache-2.0, but five Google Play services artifacts and two Firebase interop artifacts in its dependency closure declare the Android Software Development Kit License, which is not on the allowlist. They are recorded in [pending-reviews.json](../notices/pending-reviews.json) and reported as pending by `verifyAndroidDependencyLicenses`. The release inventory in this directory (`release-runtime-classpath.txt`, `expected-release-artifacts.sha256`, `release-pom-licenses.tsv`) predates the dependency and must be regenerated from a Gradle resolution before `check-release-audit.sh` or the packaged notices cover it.
6. **In-app notice screen.** Notices ship as an APK asset. No settings screen was added.

## What this change does not do

- No edit to `licenses/allowed.json` or `licenses/allowed-exceptions.json`
- No license exception
- No signing, device install, Play upload, or publication
- No rebuild of Hermes or React Native
