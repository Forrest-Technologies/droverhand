# Apple third-party notices

This directory holds the vendored license texts and the pending-review list used to package notices into the unsigned iOS TestFlight and Mac Catalyst candidates. It grants no license approval, no allowlist change, and no permission to distribute.

The packagers `client/apple/tools/package-notices.py` and `package-catalyst-notices.py` read:

- the hashed texts in `texts/`
- the component inventory in [components.json](components.json)
- the Hermes MIT license from the pinned SDK, read in place
- LICENSE files of JavaScript packages recorded for the Apple host bundle

They write a deterministic `THIRD-PARTY-NOTICES.txt` into the staging app.

## Component inventory

[components.json](components.json) lists each native component with its license terms, its notice texts and the open reviews that hold it. Where upstream offers a choice, it records the selected option. `client/audit/native_notices.py` compares the inventory with the [license policy](../../../docs/architecture/05-dependencies.md#permissive-licenses):

- Terms on `licenses/allowed.json` need no review.
- Any other term needs an open review of kind `approval` or `terms`. Deleting the review makes packaging and preflight fail.
- A license review of permitted terms also fails, so the list cannot go stale.
- A review of kind `obligation` covers something that permitted terms ask for and a package check cannot prove.

## Distribution preflight

Both preflights check the exact unsigned app. It must carry every notice text word for word and the current review list. Its three embedded frameworks must match the hashes in [the audit pins](../audit/pins.json), recorded apart for iOS and Mac Catalyst. Signing rewrites those files, so run preflight before signing.

Pending items stay in [pending-reviews.json](pending-reviews.json). Distribution preflight fails while that list is non-empty. Unsigned local staging builds still succeed.

Run `python3 client/apple/tools/test-notices.py` and `python3 client/audit/test_native_notices.py` for the offline checks. They need no Apple SDK.

The iOS Hermes slice in `sdk/local/hermesvm.xcframework` is the Boost.Context-disabled rebuild. React Native still carries Boost headers, so the Boost license ships in both packages.
