# Remaining Android distribution decisions

This file records what still blocks Play internal testing of `ai.droverhand.client`. It grants no approval, no waiver, and no policy change.

Notices now ship in the APK and Play bundle. Each release build writes a CycloneDX SBOM. Artifact checks compare the packages with the audit inventory. Distribution preflight fails closed while any item below is open. Unsigned local testing remains available.

## Still required before distribution

1. **Maintainer review of every pending term** in [pending-reviews.json](../notices/pending-reviews.json) and [RELEASE-REVIEW.md](RELEASE-REVIEW.md). Packaging the notices does not accept Bolts PATENTS v2, Boost Software License 1.0, LLVM exceptions, Lucent dtoa, IJG, MPL-2.0, or an unrecorded fast_float or Dragonbox option.
2. **ZIP / miniz link map.** Unstripped `libhermesvm.so` still contains ZIP source paths. A link map has to show whether those objects ship in the stripped library.
3. **Replacement options.** A sibling investigation may propose replacing Bolts, rebuilding Hermes, or changing OkHttp public-suffix data. This packaging change does not adopt a replacement.
4. **Upload signing and Play Console.** The maintainer who holds the upload key still has to create the `ai.droverhand.client` app, enroll Play App Signing, and upload a signed bundle. This change uses no signing secrets and performs no upload.
5. **In-app notice screen.** Notices ship as an APK asset. No settings screen was added.

## What this change does not do

- No edit to `licenses/allowed.json` or `licenses/allowed-exceptions.json`
- No license exception
- No signing, device install, Play upload, or publication
- No rebuild of Hermes or React Native
