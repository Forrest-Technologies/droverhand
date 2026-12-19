# Android third-party notices

This directory holds the vendored license texts and the pending-review list used to package notices into the React Android host. It grants no license approval, no allowlist change, and no permission to distribute.

The packager in `client/android/tools/package-notices.py` reads:

- the audit inventory in `client/android/audit/`
- the hashed texts in `texts/`
- LICENSE and NOTICE files extracted from the resolved release artifacts
- LICENSE files of JavaScript packages recorded for the Android bundle

It writes a deterministic `THIRD-PARTY-NOTICES.txt`. A release build also writes a CycloneDX SBOM for that version.

Pending items stay in [pending-reviews.json](pending-reviews.json). Distribution preflight fails while that list is non-empty. Unsigned local APK and bundle builds still succeed.
