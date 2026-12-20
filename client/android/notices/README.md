# Android third-party notices

This directory holds the vendored license texts and the pending-review list used to package notices into the React Android host. It grants no license approval, no allowlist change, and no permission to distribute.

The packager in `client/android/tools/package-notices.py` reads:

- the audit inventory in `client/android/audit/`
- the hashed texts in `texts/`, listed in [manifest.json](manifest.json)
- the component inventory in [components.json](components.json)
- LICENSE and NOTICE files extracted from the resolved release artifacts
- LICENSE files of JavaScript packages recorded for the Android bundle

It writes a deterministic `THIRD-PARTY-NOTICES.txt`. A release build also writes a CycloneDX SBOM for that version.

## Component inventory

[components.json](components.json) lists each native component with its license terms, its notice texts and the open reviews that hold it. Where upstream offers a choice, it records the selected option. `client/audit/native_notices.py` compares the inventory with the [license policy](../../../docs/architecture/05-dependencies.md#permissive-licenses):

- Terms on `licenses/allowed.json` need no review.
- Any other term needs an open review of kind `approval` or `terms`. Deleting the review makes packaging and preflight fail.
- A license review of permitted terms also fails, so the list cannot go stale.
- A component may lack notice texts only while an open `approval` review holds it. The Google Play services artifacts behind `firebase-messaging` are in that state (#1856).
- A review of kind `obligation` covers something that permitted terms ask for and a package check cannot prove.

## Distribution preflight

`client/android/tools/preflight-distribution.py` checks the exact APK, Play bundle and SBOM:

- Every native library matches a library in a pinned release AAR, for every ABI. An added or missing library fails. `libappmodules.so` is built from this checkout, so preflight prints its hash and cannot pin it.
- Both packages carry every notice text word for word, the current review list and the same notice file.
- The SBOM names that notice file by hash and matches the current inventory.

The review record stays in [pending-reviews.json](pending-reviews.json). The [Android Play internal policy](../../../docs/architecture/05-dependencies.md#android-play-internal) governs distribution. Preflight verifies the signed bundle against the release inventory. Unsigned local APK and bundle builds still succeed.

Run `python3 client/android/tools/test-distribution.py` and `python3 client/audit/test_native_notices.py` for the offline checks. They need no Gradle cache and no npm packages.
