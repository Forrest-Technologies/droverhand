# Mobile preview license decisions

For [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836), Brian and Steven can review each decision independently on [PR #1837](https://github.com/Forrest-Technologies/droverhand/pull/1837). DroverHand stays Apache-2.0. The existing package allowlist and distribution checks stay in force.

This sheet records proposals, one reported maintainer agreement, and five pending npm reviews. Merging it grants no allowlist change, no implemented exception, no counsel clearance and no permission to distribute.

## Record the votes

Each maintainer can copy the decision IDs into a review and write **approve**, **decline** or **defer** for each, with any conditions. Silence or a general PR approval leaves individual decisions pending. Record each vote, date and review link before implementing an exception. Where the votes differ, keep the affected distribution blocked.

| ID | Recommended decision | Recorded status |
| --- | --- | --- |
| A | Use [component review](05-dependencies.md#bundled-component-review) for additional permissive terms. Record MIT for fast_float where offered. Review Boost, LLVM exceptions, NCSA, Lucent, IJG and Zlib against the actual inputs. | Pending |
| B | Permit only the [identified Android Public Suffix List](android-release-license-review.md#decision-1-keep-cookie-behavior-or-wait-for-a-replacement) after the separate policy amendment and source-access checks. | Reported targeted acceptance, 2026-12-19. Not in force. |
| C | Temporarily accept SocketRocket 0.7.1 for internal iOS TestFlight previews under the conditions below. | Reported provisional acceptance, 2026-12-19. Not in force. |
| D | Temporarily accept bolts-tasks 1.4.0 via Fresco 3.7.0 for Google Play internal testing under the same conditions. | Reported provisional acceptance, 2026-12-19. Not in force. |
| E | Pursue the MIT Bolts replacement and investigate removing SocketRocket while retaining React Native. Track each separately, even if a preview exception is approved. | Pending |
| N1 | Review `jsc-safe-url` 0.2.4 as an exact 0BSD Metro input, or keep the check blocking. | Brian approved, independent review pending |
| N2 | Review `caniuse-lite` 1.0.30001835 as an exact CC-BY-4.0 Browserslist dataset. | Brian approved, independent review pending |
| N3 | Review `unicode-match-property-value-ecmascript` 2.2.1 against the published files, not npm metadata alone. | Brian conditionally approved, independent review pending |
| N4 | Review `css-in-js-utils` 3.1.0 MIT code separately from the README CC-BY-4.0 documentation sentence. | Brian approved, independent review pending |
| N5 | Review `inline-style-prefixer` 7.0.1 on the same split as N4, and confirm browser-bundle inclusion. | Brian approved, independent review pending |

Decision A keeps the seven package defaults. A future expansion of the general allowlist requires its own review. Decision B goes beyond the existing development-tool exception. If declined, retain the current block until a tested replacement preserves cookie boundaries. Neither A nor B accepts patent terms. N1–N5 stay outside the package allowlist until a later reviewed change records a specific decision.

## Reported agreement on 2026-12-19

On 2026-12-19 the user reported agreement to proceed with targeted acceptance of the Android Public Suffix List and provisional acceptance of the Facebook patent-grant components. This section records that report.

It is not an independent formal review, not a GitHub review from each maintainer, not counsel clearance, not release authorization, and not permission to distribute. Steven’s comments on this pull request addressed development-only MPL tools. They did not record a separate GitHub vote for B, C or D. No independent formal review of B, C or D is claimed here.

The reported agreement does not amend policy, does not start the six-month clock, and does not enable TestFlight, Play, or any other distribution. Those steps still need the conditions below, a reviewed implementation change, and the remaining checks.

### B. Targeted acceptance of the OkHttp Public Suffix List

**Reported scope.** Targeted acceptance of the unmodified Public Suffix List resource bundled in OkHttp 4.9.2 for the Android package `ai.droverhand.client`. The accepted input is the compiled list and its notice, identified by these SHA-256 values:

| OkHttp 4.9.2 input | SHA-256 |
| --- | --- |
| JAR | `3b2ee1b768c1df28c30d2fe6b38dda4d2c519210e30ca3d27950618c563c92de` |
| `publicsuffixes.gz` | `a1ef3d0e4ec2cbce14c1884ab0f3a4fef46e258de83530dc562ebb805bdb12fd` |
| `NOTICE` | `8a9c58fbded5ea3474315e4a9824ca8b1486098a1a03e897e0b19419d5e1876a` |

**What this report does not cover.** MPL-2.0 code, other data files, other OkHttp versions, other packages, other targets, and the development-tool exception. The package allowlist stays unchanged.

**Conditions before the exception can take effect.** Keep every condition in [Android decision 1](android-release-license-review.md#decision-1-keep-cookie-behavior-or-wait-for-a-replacement):

1. Amend policy explicitly for this identified data file only. Accepting this sheet does not amend it.
2. Archive the exact corresponding editable list and notices, and document how to reproduce the compiled data.
3. Make that matching source available under MPL-2.0, with durable retrieval instructions, and verify access from the tester’s perspective.
4. Recheck both Android packages against the hashes above and record the data separately in the release inventory.
5. Repeat review if the OkHttp version, list, notice, source match, or target changes.

Until those conditions and a reviewed implementation change are in place, Android distribution stays blocked.

### C and D. Provisional acceptance of Facebook PATENTS components

**Reported scope.**

- **C.** SocketRocket 0.7.1 in the React Native 0.88.2 iOS framework, for internal TestFlight previews of `ai.droverhand.client` only.
- **D.** bolts-tasks 1.4.0 via Fresco 3.7.0, for Google Play internal testing of `ai.droverhand.client` only.

**What this report does not cover.** External testing, public releases, Catalyst, other products, automatic upgrades, later versions, and any claim that the Facebook patent grant is acceptable without the conditions below.

**Conditions that still apply.** Provisional acceptance does not waive [the exception conditions](#proposed-exception-conditions):

1. Identify each distributing entity and obtain a dated counsel disposition on patent-grant exposure. If exposure is unresolved, hold distribution.
2. Limit any later approval to the exact component, parent version, source and packaged hashes, target, build configuration and channel.
3. Verify notices, hashes and blocking checks in the actual package before enabling either exception.
4. Expire each exception six months after the second recorded approval, or sooner on a material change. The 2026-12-19 report is not that second recorded approval, so the clock has not started. No automatic renewal.
5. Keep an exit plan: MIT Bolts replacement for D, and investigation of removing SocketRocket while retaining React Native for C.

Until counsel disposition, packaged-notice verification, assigned replacement owners and a reviewed implementation change are in place, iOS and Android distribution stay blocked.

## What C and D mean

Both versions have BSD copyright terms and a separate Facebook Additional Grant of Patent Rights v2. Review the original texts for [SocketRocket copyright](https://github.com/facebookincubator/SocketRocket/blob/0.7.1/LICENSE) and [patent grant](https://github.com/facebookincubator/SocketRocket/blob/0.7.1/PATENTS), and [Bolts copyright](https://github.com/BoltsFramework/Bolts-Android/blob/1.4.0/LICENSE) and [patent grant](https://github.com/BoltsFramework/Bolts-Android/blob/1.4.0/PATENTS).

The grant covers certain necessary Facebook patent claims for the component standing alone. It excludes claims infringed by modifications or combinations. Specified patent assertions can automatically terminate the grant without notice. The triggers reach certain conduct by subsidiaries, corporate affiliates and agents, including direct financial interests in assertions. They cover assertions against Facebook and its corporate group, assertions against others arising even partly from that group’s technology, products or services, and assertions relating to the component. Even an unrelated patent dispute with Facebook could trigger termination. The narrow exception for certain unrelated counterclaims applies only to the first category. This clause concerns the patent grant. It does not itself terminate the BSD copyright license. Each recipient must consider its own exposure. Removing the dependency from future builds cannot change prior distributions or guarantee reinstatement of a terminated grant.

The benefit of temporary acceptance is earlier testing with upstream builds while replacements are evaluated. The cost is taking that exposure for the reviewed previews and potentially complicating downstream diligence. Internal testing still distributes software. The six-month limit below governs our internal release decisions. The upstream terms continue to apply.

## Proposed exception conditions

1. **Confirm exposure before use.** Identify each distributing entity. Have qualified IP counsel assess relevant existing or contemplated assertions, affiliates, agents, financial interests and customer or investor commitments. Record a dated disposition without publishing privileged advice. If exposure is unresolved, hold distribution.
2. **Limit each approval.** Require both maintainers' explicit assent for the exact component, parent version, source and packaged hashes, target, build configuration and channel for `ai.droverhand.client`. C covers internal TestFlight on iOS only. D covers the Play internal track only. Exclude external testing, public releases, Catalyst, other products and automatic upgrades.
3. **Verify the actual package.** Before enabling either exception, record the approved scope and expiry in a reviewed implementation change. Inventory each target, ship the full applicable copyright, license, disclaimer and patent texts, and verify them in the final package. Test that missing notices, changed inputs, an expired decision or a different channel block distribution. Keep all unrelated checks active.
4. **Expire and reassess.** Expire each exception six months after the second recorded approval, or sooner on a material change. Pause new distributions and review before any wider rollout, dependency or terms change, patent acquisition or assertion, relevant affiliate change, investment or acquisition discussions, enterprise IP warranties, or availability of a supported replacement. Require fresh approval to resume. No automatic renewal.
5. **Keep an exit plan.** Assign an owner and review date for each replacement before use. If declined or expired, stop new affected distributions until replacement or renewed approval. If a possible termination event occurs, pause affected use and distribution and seek counsel about existing builds.

## Evidence and exit criteria

- **Apple.** The [React Native 0.88.2 binary audit](https://github.com/Forrest-Technologies/droverhand/blob/1e18668741eb2ef50ea606b8b3900d58c52065ce/client/apple/audit/RESULTS.md) found SocketRocket in the iOS dependencies framework. The staged notices lacked its texts. Investigate a supported upstream update or a build excluding it. Verify absence in the final binary and test React Native networking, streaming, WebSockets and calls. The same audit supports retiring ZIP/miniz for the inspected runtime after independent verification.
- **Android.** The [pinned MIT 1.5.0 experiment](https://github.com/Forrest-Technologies/droverhand/blob/1e18668741eb2ef50ea606b8b3900d58c52065ce/client/android/experiments/bolts/evidence/APK-RESULTS.md) passed debug image loading, cold cache and JPEG transcode. Follow the [release replacement checks](android-release-license-review.md#decision-2-replace-bolts-140) before adoption. A debug experiment cannot clear a release package.

## Pending npm reviews for PR 1858

These five lockfile packages made the required check `New dependencies (vulnerabilities and licenses)` fail on [PR #1858](https://github.com/Forrest-Technologies/droverhand/pull/1858). The evidence is the client audit on `origin/feat/react-wave-three`: [results](https://github.com/Forrest-Technologies/droverhand/blob/feat/react-wave-three/client/audit/RESULTS.md), [recommended treatment](https://github.com/Forrest-Technologies/droverhand/blob/feat/react-wave-three/client/audit/MAINTAINER-REVIEW.md) and [remaining decisions](https://github.com/Forrest-Technologies/droverhand/blob/feat/react-wave-three/client/audit/REMAINING-DECISIONS.md). See the [implementation and review record](../../client/audit/REMAINING-DECISIONS.md).

Each row is a pending specific review. None is an approved exception. Do not add these packages to `licenses/allowed.json` or `licenses/allowed-exceptions.json` from this sheet. Keep the dependency-review check fail-closed.

| ID | Exact input | GitHub license | Recommended treatment |
| --- | --- | --- | --- |
| N1 | `jsc-safe-url` 0.2.4, required by Metro 0.87.4. Five published files, no generated dataset. Lockfile `client/package-lock.json`. | 0BSD | Keep blocking, or later review 0BSD for this exact Metro helper only. 0BSD is a zero-clause permissive grant. Adding it would still be a policy change. Replacing Metro’s helper would be a separate dependency change. |
| N2 | `caniuse-lite` 1.0.30001835, Browserslist dataset used by Babel target selection. 842 files, including 584 generated feature tables. Lockfile `client/package-lock.json`. | CC-BY-4.0 | Do not treat transform-time use as automatic clearance. If a later review admits this exact version, scope it to the locked tarball, keep the CC-BY-4.0 text, and decide whether any distributed artifact shares the dataset or only uses it at transform time. No maintained allow-list replacement was identified. |
| N3 | `unicode-match-property-value-ecmascript` 2.2.1, Babel `regexpu-core` transform input. npm declares MIT. Published `data/mappings.js` is generated Unicode property-value alias data. Lockfile `client/package-lock.json`. | LicenseRef-scancode-unicode AND MIT | Review the published files, not npm metadata alone. Decide whether ScanCode’s classification is a metadata correction or a Unicode-data admission. Include sibling Unicode packages in that review, including `unicode-property-aliases-ecmascript` 2.2.0. Do not copy the native ICU Unicode admission onto this npm package without that review. |
| N4 | `css-in-js-utils` 3.1.0, scratch browser graph required by `inline-style-prefixer`. npm MIT. README places documentation under CC-BY-4.0. Lockfile `client/browser/scratch/package-lock.json`. | CC-BY-4.0 AND MIT | Review the README documentation sentence separately from the MIT code license. If the browser proof ships or hosts `react-native-web`, inspect that output. Source maps cannot rule out transformed data. |
| N5 | `inline-style-prefixer` 7.0.1, runtime dependency of `react-native-web` 0.21.2. npm MIT. README places documentation under CC-BY-4.0. Generated prefix maps ship in `lib/data.js`. Lockfile `client/browser/scratch/package-lock.json`. | CC-BY-4.0 AND MIT | Same scoped review as N4. Confirm whether a later browser bundle contains the prefixer runtime. A rebuilt browser map contained JavaScript from both N4 and N5 and neither README. |

A later graph refresh could add related Unicode packages that the failing check did not list. Absence from a source map is not clearance. Weakening the workflow allow-list, rewriting lockfile license fields, or treating npm MIT as enough when GitHub reports a compound expression are out of scope.
