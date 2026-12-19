# Apple third-party notices

This directory holds the vendored license texts and the pending-review list used to package notices into the unsigned iOS TestFlight candidate. It grants no license approval, no allowlist change, and no permission to distribute.

The packager in `client/apple/tools/package-notices.py` reads:

- the hashed texts in `texts/`
- the Hermes MIT license from the pinned SDK, read in place
- LICENSE files of JavaScript packages recorded for the Apple host bundle

It writes a deterministic `THIRD-PARTY-NOTICES.txt` into the staging app.

Pending items stay in [pending-reviews.json](pending-reviews.json). Distribution preflight fails while that list is non-empty. Unsigned local staging builds still succeed.

The iOS Hermes slice in `sdk/local/hermesvm.xcframework` is the Boost.Context-disabled rebuild. That fact does not clear the remaining Boost headers in React Native, LLVM, Dragonbox, Lucent, ZIP, fast_float, or SocketRocket reviews.
