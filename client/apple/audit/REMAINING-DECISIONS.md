# Remaining decisions

This audit records evidence for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). It does not approve a license, change the allowlist, or open distribution.

1. **ZIP / miniz shipping evidence.** The linked local iOS Hermes slice has no ZIP/miniz code or data. The rebuild archive still contains live `zip.c.o`. Decide whether the linked-slice result is enough to retire `hermes-zip-unproven` and the provisional Unlicense notice, or whether the archive object still counts as inclusion for review.
2. **ZIP notice packaging.** `package-notices.py` still writes the Unlicense text. Leave that packaging unchanged until the shipping decision is recorded.
3. **SocketRocket notice texts.** The pinned slice matches SocketRocket 0.7.1. The exact tag files are `LICENSE` and `PATENTS`. Public headers also carry Square and Facebook copyright lines and point at both files. Decide which of those texts the Apple notice package must include.
4. **SocketRocket identifier.** `LICENSE` is titled `BSD License`. This record does not map that title onto `BSD-3-Clause` or any other identifier.
5. **Pending list.** `client/apple/notices/pending-reviews.json` still lists `hermes-zip-unproven` and `socketrocket-notice`. Distribution preflight stays closed while that list is non-empty.
6. **Other Apple slices.** Catalyst and the stock Hermes xcframework were not the TestFlight copy source. A later Catalyst package needs its own slice check.
7. **Rebuild provenance.** The local Hermes rebuild tree is outside the repository. If that tree is discarded, keep the SDK slice hashes in [pins.json](pins.json) and re-run [check.py](check.py) against the SDK. A new Hermes binary needs a new inspection.
