# Mobile preview license decisions

The [Android Play internal policy](05-dependencies.md#android-play-internal) governs the reviewed `develop` bundle on that track. The proposals and reports below describe the review that preceded it.

For [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836), the [dependency policy](05-dependencies.md#licenses-that-need-approval) records the exceptions. DroverHand stays Apache-2.0.

## Record the votes

The Apple preview decision is recorded in the policy PR. For the remaining Android proposals, record each vote, date and review link before implementing an exception. Where the votes differ, keep the affected distribution blocked.

| ID | Recommended decision | Recorded status |
| --- | --- | --- |
| A | Use allowed permissive terms and ship their notices. | The LLVM exception is scoped to the [Apple previews](#apple-preview-reviews). Android review remains open. |
| B | Permit only the [identified Android Public Suffix List](android-release-license-review.md#decision-1-keep-cookie-behavior-or-wait-for-a-replacement) after recorded approval and source-access checks. | Reported targeted acceptance, 2026-12-19. Not in force. |
| C | Accept SocketRocket 0.7.1 for the two [Apple previews](#apple-preview-reviews). | Effective on independent maintainer approval and merge of the [policy](05-dependencies.md#apple-previews). |
| D | Temporarily accept bolts-tasks 1.4.0 via Fresco 3.7.0 for Google Play internal testing under the Android conditions below. | Reported provisional acceptance, 2026-12-19. Not in force. |
| E | Pursue the MIT Bolts replacement and investigate removing SocketRocket while retaining React Native. Track each separately, even if a preview exception is approved. | Pending |
| N1 | `jsc-safe-url` 0.2.4, a 0BSD Metro helper. | Settled. 0BSD is on the allowlist. |
| N2 | `caniuse-lite` 1.0.30001835, the CC-BY-4.0 Browserslist dataset. | Settled as a [development-only tool](05-dependencies.md#development-only-tools), cleared by name. Needs approval if a bundle ever includes the data. |
| N3 | `unicode-match-property-value-ecmascript` 2.2.1, MIT code with generated Unicode data. | Settled. The Unicode license is on the allowlist. Cleared by name because the reported label is not an SPDX identifier. |
| N4 | `css-in-js-utils` 3.1.0, MIT code with CC-BY-4.0 README documentation. | Settled. The code is MIT and the documentation does not ship. Cleared by name. |
| N5 | `inline-style-prefixer` 7.0.1, the same split as N4. | Settled, as N4. |

N1 to N5 need no further vote for their original scope.

## Open on both platforms

Historical snapshot of `develop` at `3684c34cd` on 2026-12-19. The [Apple decision below](#apple-preview-reviews) supersedes the iOS and Mac columns.

| Decision | Android Play internal | iOS TestFlight | Mac Catalyst |
| --- | --- | --- | --- |
| Facebook patent grant | Open. D covers bolts-tasks 1.4.0 and is not in force. | Open. C covers SocketRocket 0.7.1 and is not in force. | Open. Assent for the Mac was [reported later on 2026-12-19](#apple-preview-reviews) and is not in force. |
| MPL-2.0 Public Suffix List | Open. B is not in force, and the matching source and access to it are missing. | Not an input. | Not an input. |
| Apache-2.0 WITH LLVM-exception | Open for LLVH, Dragonbox and the NDK libc++. | Open for LLVH and Dragonbox. | Open, as iOS. |
| Hermes LLVH embedded texts | Open. | Open. | Open. |
| Firebase and Google Play services | Open. Seven artifacts declare the Android SDK license (#1856). The release inventory predates them. | Not an input. | Not an input. |
| Accompanying documentation | Open for Lucent and IJG. | Open for Lucent. | Open for Lucent. |

Three facts to settle these from:

- The earlier general LLVM permission was dropped in #1858. The Apple exception leaves the Android review unchanged.
- **Merging the Play workflow was not a license approval.** #1866 set the upload to run on every push to `develop`. Its description says the Android SDK license still needs maintainer approval and that the pull request does not grant it. The workflow keeps that trigger and now stops at the distribution preflight.
- **Only Firebase has an open issue (#1856).** #1836 closed when #1837 delivered the process. The review lists of both platforms still point to it.

## Apple preview reviews

On 2026-12-19 Brian reported both maintainers’ agreement, including a public GitHub prerelease of the notarized Mac DMG. The [Apple preview policy](05-dependencies.md#apple-previews) takes effect when independently reviewed and merged. The review includes both framework sets and all four notice decisions. No separate digest votes, counsel attestation or replacement-owner form is required. This records a project risk decision and makes no claim of legal clearance.

Keep TestFlight internal. Anyone can download the Mac prerelease. Review SocketRocket again by 2027-06-19 and consider upstream alternatives. This is a reminder. Changed inputs still block release until reviewed. See [how to check the pins](../../client/apple/notices/README.md#record-an-approval).

## Reported agreement on 2026-12-19

On 2026-12-19 Brian reported agreement to proceed with targeted acceptance of the Android Public Suffix List and provisional acceptance of the Facebook patent-grant components. This section records that report.

It is not an independent formal review, not a GitHub review from each maintainer, not counsel clearance, not release authorization, and not permission to distribute. Steven’s comments on this pull request addressed development-only MPL tools. They did not record a separate GitHub vote for B, C or D. No independent formal review of B, C or D is claimed here.

The report alone authorizes no distribution. The [Apple policy](05-dependencies.md#apple-previews) governs C. The Android proposals still need the conditions below.

### B. Targeted acceptance of the OkHttp Public Suffix List

**Reported scope.** Targeted acceptance of the unmodified Public Suffix List resource bundled in OkHttp 4.9.2 for the Android package `ai.droverhand.client`. The accepted input is the compiled list and its notice, identified by these SHA-256 values:

| OkHttp 4.9.2 input | SHA-256 |
| --- | --- |
| JAR | `3b2ee1b768c1df28c30d2fe6b38dda4d2c519210e30ca3d27950618c563c92de` |
| `publicsuffixes.gz` | `a1ef3d0e4ec2cbce14c1884ab0f3a4fef46e258de83530dc562ebb805bdb12fd` |
| `NOTICE` | `8a9c58fbded5ea3474315e4a9824ca8b1486098a1a03e897e0b19419d5e1876a` |

**Android only.** The [proposed conditions](#proposed-exception-conditions) below apply to D.

1. Identify each distributing entity and obtain a dated counsel disposition on patent-grant exposure. If exposure is unresolved, hold distribution.
2. Limit any later approval to the exact component, parent version, source and packaged hashes, target, build configuration and channel.
3. Verify notices, hashes and blocking checks in the actual package before enabling D.
4. Expire each exception six months after the second recorded approval, or sooner on a material change. The 2026-12-19 report is not that second recorded approval, so the clock has not started. No automatic renewal.
5. Keep an exit plan for the MIT Bolts replacement.

Android distribution stays blocked until these conditions are met.

## What C and D mean

Both versions have BSD copyright terms and a separate Facebook Additional Grant of Patent Rights v2. Review the original texts for [SocketRocket copyright](https://github.com/facebookincubator/SocketRocket/blob/0.7.1/LICENSE) and [patent grant](https://github.com/facebookincubator/SocketRocket/blob/0.7.1/PATENTS), and [Bolts copyright](https://github.com/BoltsFramework/Bolts-Android/blob/1.4.0/LICENSE) and [patent grant](https://github.com/BoltsFramework/Bolts-Android/blob/1.4.0/PATENTS).

The grant covers certain necessary Facebook patent claims for the component standing alone. It excludes claims infringed by modifications or combinations. Specified patent assertions can automatically terminate the grant without notice. The triggers reach certain conduct by subsidiaries, corporate affiliates and agents, including direct financial interests in assertions. They cover assertions against Facebook and its corporate group, assertions against others arising even partly from that group’s technology, products or services, and assertions relating to the component. Even an unrelated patent dispute with Facebook could trigger termination. The narrow exception for certain unrelated counterclaims applies only to the first category. This clause concerns the patent grant. It does not itself terminate the BSD copyright license. Each recipient must consider its own exposure. Removing the dependency from future builds cannot change prior distributions or guarantee reinstatement of a terminated grant.

The benefit of temporary acceptance is earlier testing with upstream builds while replacements are evaluated. The cost is taking that exposure for the reviewed previews and potentially complicating downstream diligence. Internal testing still distributes software. The six-month limit below applies to Android only. The upstream terms continue to apply.

## Proposed exception conditions

These conditions concern Android decision D only.

1. **Confirm exposure before use.** Identify each distributing entity. Have qualified IP counsel assess relevant existing or contemplated assertions, affiliates, agents, financial interests and customer or investor commitments. Record a dated disposition without publishing privileged advice. If exposure is unresolved, hold distribution.
2. **Limit each approval.** Require both maintainers' explicit assent for the exact component, parent version, source and packaged hashes, application identity, target, build configuration and channel. D covers the Play internal track only. Exclude external mobile testing, all other public distribution, other products and automatic upgrades.
3. **Verify the actual package.** Before enabling D, record the approved scope and expiry in a reviewed implementation change. Inventory each target, ship the full applicable copyright, license, disclaimer and patent texts, and verify them in the final package. Test that missing notices, changed inputs, an expired decision or a different channel block distribution. Keep all unrelated checks active.
4. **Expire and reassess.** Expire each exception six months after the second recorded approval, or sooner on a material change. Pause new distributions and review before any wider rollout, dependency or terms change, patent acquisition or assertion, relevant affiliate change, investment or acquisition discussions, enterprise IP warranties, or availability of a supported replacement. Require fresh approval to resume. No automatic renewal.
5. **Keep an exit plan.** Assign an owner and review date for each replacement before use. If declined or expired, stop new affected distributions until replacement or renewed approval. If a possible termination event occurs, pause affected use and distribution and seek counsel about existing builds.

## Evidence and exit criteria

- **Apple.** The [React Native 0.88.2 binary audit](https://github.com/Forrest-Technologies/droverhand/blob/1e18668741eb2ef50ea606b8b3900d58c52065ce/client/apple/audit/RESULTS.md) found SocketRocket in the iOS dependencies framework. The staged notices lacked its texts. Investigate a supported upstream update or a build excluding it. Verify absence in the final binary and test React Native networking, streaming, WebSockets and calls. The same audit supports retiring ZIP/miniz for the inspected runtime after independent verification.
- **Android.** The [pinned MIT 1.5.0 experiment](https://github.com/Forrest-Technologies/droverhand/blob/1e18668741eb2ef50ea606b8b3900d58c52065ce/client/android/experiments/bolts/evidence/APK-RESULTS.md) passed debug image loading, cold cache and JPEG transcode. Follow the [release replacement checks](android-release-license-review.md#decision-2-replace-bolts-140) before adoption. A debug experiment cannot clear a release package.

## npm packages from PR 1858

These five lockfile packages made the required check `New dependencies (vulnerabilities and licenses)` fail on [PR #1858](https://github.com/Forrest-Technologies/droverhand/pull/1858). See the [audit results](../../client/audit/RESULTS.md) and [current treatment](../../client/audit/REMAINING-DECISIONS.md).

Each row is settled under the [license policy](05-dependencies.md#metadata-gaps-and-packages-cleared-by-name). The dependency-review check stays fail-closed for every package it does not name.

| ID | Exact input | GitHub license | Outcome |
| --- | --- | --- | --- |
| N1 | `jsc-safe-url` 0.2.4, required by Metro 0.87.4. Five published files, no generated dataset. Lockfile `client/package-lock.json`. | 0BSD | Allowed. 0BSD is a zero-clause permissive grant and is on the allowlist. |
| N2 | `caniuse-lite` 1.0.30001835, Browserslist dataset used by Babel target selection. 842 files, including 584 generated feature tables. Lockfile `client/package-lock.json`. | CC-BY-4.0 | Development-only, cleared by name. The data chooses build targets and is not in the bundle. If a later artifact includes the dataset, it needs approval, the CC-BY-4.0 text and attribution. |
| N3 | `unicode-match-property-value-ecmascript` 2.2.1, Babel `regexpu-core` transform input. npm declares MIT. Published `data/mappings.js` is generated Unicode property-value alias data. Lockfile `client/package-lock.json`. | LicenseRef-scancode-unicode AND MIT | Allowed, cleared by name. The code is MIT and the generated data is under the Unicode license, which is on the allowlist. A sibling Unicode package that GitHub reports the same way, such as `unicode-property-aliases-ecmascript` 2.2.0, is cleared the same way. |
| N4 | `css-in-js-utils` 3.1.0, scratch browser graph required by `inline-style-prefixer`. npm MIT. README places documentation under CC-BY-4.0. Lockfile `client/browser/scratch/package-lock.json`. | CC-BY-4.0 AND MIT | Allowed, cleared by name. The code is MIT. The CC-BY-4.0 sentence covers the README documentation, which does not ship. |
| N5 | `inline-style-prefixer` 7.0.1, runtime dependency of `react-native-web` 0.21.2. npm MIT. README places documentation under CC-BY-4.0. Generated prefix maps ship in `lib/data.js`. Lockfile `client/browser/scratch/package-lock.json`. | CC-BY-4.0 AND MIT | Allowed, as N4. A rebuilt browser map contained JavaScript from both N4 and N5 and neither README. |

A later graph refresh could add related Unicode packages that the failing check did not list. Clear each by name, with a row in the policy. Never rewrite a lockfile license field to make a check pass.
