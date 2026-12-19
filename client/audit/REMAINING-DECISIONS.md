# N1–N5 review for the React client

Brian approved N1, N2, N4 and N5 on 2026-12-19 and approved N3 subject to data verification and notices. The verification is below. This audit grants no license approval. The [policy merged in #1860](https://github.com/Forrest-Technologies/droverhand/pull/1860) settled all five entries without a separate vote. N1 uses the general 0BSD allowance. N2–N5 are cleared by name under the [dependency policy](../../docs/architecture/05-dependencies.md#metadata-gaps-and-packages-cleared-by-name).

The scope is the five [pinned artifacts](pins.json), their listed parents and the two recorded lockfiles. The general package allowlist, vulnerability checks and native distribution gates are unchanged.

| Decision | Scope and conditions |
|---|---|
| N1 | Metro helper jsc-safe-url 0.2.4, [0BSD](evidence/jsc-safe-url-0.2.4-LICENSE.txt). Build only. |
| N2 | Browserslist data caniuse-lite 1.0.30001835, [CC BY 4.0](evidence/caniuse-lite-1.0.30001835-LICENSE.txt). Build only. Credit the original and packed data and identify transformations even where only generated tables may remain. |
| N3 | Babel helper unicode-match-property-value-ecmascript 2.2.1, [MIT code](evidence/unicode-match-property-value-ecmascript-2.2.1-LICENSE-MIT.txt) and [Unicode License v3](evidence/Unicode-3.0.txt) for the alias data. Build only. Retain both notices. |
| N4 | Browser only, css-in-js-utils 3.1.0, [MIT code](evidence/css-in-js-utils-3.1.0-LICENSE.txt). Exclude CC BY 4.0 documentation. |
| N5 | Browser only, inline-style-prefixer 7.0.1, [MIT code](evidence/inline-style-prefixer-7.0.1-LICENSE.txt). Exclude CC BY 4.0 documentation and retain browser data credits for generated prefix maps. |

The browser proof includes both runtime modules. Browser and native packaging include the [attribution](evidence/attribution.txt) and full texts. The notice covers all build inputs even when they are absent from runtime code. No patent exception or approval for sibling packages is included.

## Unicode evidence

All 772 entries in the pinned mappings file match the [Unicode 17 property aliases](https://www.unicode.org/Public/17.0.0/ucd/PropertyValueAliases.txt), including the 346 Script aliases also used for Script_Extensions. This establishes data correspondence, without inferring which generator release upstream ran. Apply the [Unicode data terms](https://www.unicode.org/copyright.html) alongside MIT. Download that file and run `node client/audit/verify-unicode.cjs /path/to/PropertyValueAliases.txt` after installing the locked client. The script checks the input digest before comparing the tables.

## Enforcement

The [pinned GitHub action](https://github.com/actions/dependency-review-action/blob/bbc44d14a204704ccc493733616cd1e93a0321ec/src/purl.ts) ignores versions when comparing package URLs. CI therefore checks the complete lockfile hashes, package URLs, integrity, licenses, parents, workflow and evidence before applying the four name-based license exclusions. Other dependency graphs cannot reuse those names. Review changed pins before updating hashes. Refresh the evidence on upgrade. Shipping the Browserslist dataset or CC BY documentation requires separate approval. Keep the standard vulnerability review for all five.
