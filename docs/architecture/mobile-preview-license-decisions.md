# Mobile preview license decisions

For [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836), Brian and Steven can review each decision independently on [PR #1837](https://github.com/Forrest-Technologies/droverhand/pull/1837). DroverHand stays Apache-2.0. The [license policy](05-dependencies.md#license-policy-enforced) allows permissive licenses without approval. Only the decisions about other terms are left: B, C, D and E.

This sheet records those proposals and two reported maintainer agreements. Merging it approves none of B, C or D. It gives no counsel clearance and no permission to distribute.

## Record the votes

Each maintainer can copy the decision IDs into a review and write **approve**, **decline** or **defer** for each, with any conditions. Silence or a general PR approval leaves individual decisions pending. Record each vote, date and review link before implementing an exception. Where the votes differ, keep the affected distribution blocked.

| ID | Recommended decision | Recorded status |
| --- | --- | --- |
| A | Permissive terms in bundled components: MIT for fast_float where offered, BSL-1.0 for Boost, the LLVM exception, NCSA, Lucent (dtoa), IJG and Zlib. | Settled by the [permissive rule](05-dependencies.md#permissive-licenses). No vote needed. Ship the notices. |
| B | Permit only the [identified Android Public Suffix List](android-release-license-review.md#decision-1-keep-cookie-behavior-or-wait-for-a-replacement) after recorded approval and source-access checks. | Reported targeted acceptance, 2026-12-19. Not in force. |
| C | Temporarily accept SocketRocket 0.7.1 for internal iOS TestFlight previews, and [for Mac Catalyst previews](#apple-preview-reviews), under the conditions below. | Reported provisional acceptance for both, 2026-12-19. Not in force. |
| D | Temporarily accept bolts-tasks 1.4.0 via Fresco 3.7.0 for Google Play internal testing under the same conditions. | Reported provisional acceptance, 2026-12-19. Not in force. |
| E | Pursue the MIT Bolts replacement and investigate removing SocketRocket while retaining React Native. Track each separately, even if a preview exception is approved. | Pending |
| N1 | `jsc-safe-url` 0.2.4, a 0BSD Metro helper. | Settled. 0BSD is on the allowlist. |
| N2 | `caniuse-lite` 1.0.30001835, the CC-BY-4.0 Browserslist dataset. | Settled as a [development-only tool](05-dependencies.md#development-only-tools), cleared by name. Needs approval if a bundle ever includes the data. |
| N3 | `unicode-match-property-value-ecmascript` 2.2.1, MIT code with generated Unicode data. | Settled. The Unicode license is on the allowlist. Cleared by name because the reported label is not an SPDX identifier. |
| N4 | `css-in-js-utils` 3.1.0, MIT code with CC-BY-4.0 README documentation. | Settled. The code is MIT and the documentation does not ship. Cleared by name. |
| N5 | `inline-style-prefixer` 7.0.1, the same split as N4. | Settled, as N4. |

A and N1 to N5 need no vote. An embedded text that matches no listed identifier, such as the Henry Spencer regex and Solar Designer notices in Hermes LLVH, is added to the allowlist by an ordinary pull request if it passes the permissive test, and needs approval if it does not. Decision B is MPL-2.0 data in a shipped package, so it [needs approval](05-dependencies.md#licenses-that-need-approval). If declined, retain the current block until a tested replacement preserves cookie boundaries. The permissive rule accepts no separate patent terms, so C and D need approval too.

## Open on both platforms

Checked on 2026-12-19 against `develop` at `3684c34cd`, issue #1836 and pull requests #1837, #1858, #1860, #1865 and #1866. This table records what is missing. It approves nothing.

| Decision | Android Play internal | iOS TestFlight | Mac Catalyst |
| --- | --- | --- | --- |
| Facebook patent grant | Open. D covers bolts-tasks 1.4.0 and is not in force. | Open. C covers SocketRocket 0.7.1 and is not in force. | Open. Assent for the Mac was [reported later on 2026-12-19](#apple-preview-reviews) and is not in force. |
| MPL-2.0 Public Suffix List | Open. B is not in force, and the matching source and access to it are missing. | Not an input. | Not an input. |
| Apache-2.0 WITH LLVM-exception | Open for LLVH, Dragonbox and the NDK libc++. | Open for LLVH and Dragonbox. | Open, as iOS. |
| Hermes LLVH embedded texts | Open. | Open. | Open. |
| Firebase and Google Play services | Open. Seven artifacts declare the Android SDK license (#1856). The release inventory predates them. | Not an input. | Not an input. |
| Accompanying documentation | Open for Lucent and IJG. | Open for Lucent. | Open for Lucent. |

Three facts to settle these from:

- **The LLVM rule was dropped without a recorded decision.** #1860 merged a policy that said the exception "only adds permission" and passes. The merge of #1858 (`7c24e1ab3`) replaced that document with a shorter one that leaves the sentence out, and its description does not mention this. Row A above still relies on the old text. The checks follow the policy as it stands, so the review stays open until maintainers restore the sentence or decide otherwise.
- **Merging the Play workflow was not a license approval.** #1866 set the upload to run on every push to `develop`. Its description says the Android SDK license still needs maintainer approval and that the pull request does not grant it. The workflow keeps that trigger and now stops at the distribution preflight.
- **Only Firebase has an open issue (#1856).** #1836 closed when #1837 delivered the process. The review lists of both platforms still point to it.

## Apple preview reviews

On 2026-12-19 Brian also reported that both maintainers agreed to the four open Apple reviews, for internal TestFlight on iOS and for Mac Catalyst. This extends decision C to the Mac, which the first report below excluded.

This is Brian's report. It links no review or comment from either maintainer and names no counsel disposition. All four reviews stay open on both platforms, and no expiry period has started.

[preview-approvals.json](../../client/apple/notices/preview-approvals.json) holds the evidence for each review, for iOS and the Mac apart. The signers, the preflights and the release workflow read it. Each review needs:

- an approval from each maintainer, with its date and a link to their own GitHub review or comment
- for SocketRocket, also a dated counsel disposition that names each distributing entity, and a replacement owner with a review date
- for the Lucent notices, also the document that accompanies the distribution. The proposal is `client/apple/README.md`, which carries both notices.

Each maintainer can use a single review or comment for multiple scopes by quoting each approved SHA-256. Print each scope in full with `python3 client/apple/tools/apple_preview.py scopes`. It holds the identity, the channel, the three framework hashes, and the versions, terms and notice hashes of the components. Changing any of them voids the approval. SocketRocket approvals expire six months after the second one. The other reviews remain valid for unchanged inputs.

| Review | iOS scope | Mac scope |
| --- | --- | --- |
| `socketrocket-patents-v2` | `82f1369408343e6cfdfd83f90db9a74d3ce4263695468b92597f9609f0b53b72` | `4967e95d841b8d8608c69adedc96afde03a34a10a3334fcb7c57263ab8301a72` |
| `hermes-llvh-embedded-texts` | `22b7d2b59b9b1643ef051e99443d9e8f516b971ec0f58b4abe564959ce5ed659` | `f3aba590f25239cdfffe03bb59d5113260ed564e0f24ece3e7f237929694e266` |
| `apache-llvm-exception` | `aed6e2023f39d3d0f4e373bddc94b4572e6aa1b7b907926cf626d2bd088ad4ce` | `d04e8438c886a41c625fc2452ca3b194ae5e3e89242f00a4c6778651efca3adb` |
| `native-supporting-documentation` | `2b01e2457f5b5c4fcf5f4edddc6a1c9d09b30e5c620b40d60c5e1a4736cf37e9` | `a9f7848fa90cd355b61af95aaa2ad32dfa2f2d656ed3eef5384ace611a3a9e18` |

**Mac channel confirmed.** Brian confirmed on 2026-12-19 that both maintainers agreed to distribute the pinned, notarized Mac Catalyst DMG for `ai.droverhand.client` as a public GitHub prerelease. Anyone can download it. The Mac scopes above use the new bundle ID and require fresh evidence. The iOS scopes have not changed. This is the only public channel covered by [decision C](#proposed-exception-conditions). The evidence requirements above still apply.

These approvals cover only the pinned Apple previews. They add nothing to `licenses/allowed.json` and do not apply to Android.

## Reported agreement on 2026-12-19

On 2026-12-19 Brian reported agreement to proceed with targeted acceptance of the Android Public Suffix List and provisional acceptance of the Facebook patent-grant components. This section records that report.

It is not an independent formal review, not a GitHub review from each maintainer, not counsel clearance, not release authorization, and not permission to distribute. Steven’s comments on this pull request addressed development-only MPL tools. They did not record a separate GitHub vote for B, C or D. No independent formal review of B, C or D is claimed here.

The reported agreement is not an approval under the policy, does not start the six-month clock, and does not enable TestFlight, Play, or any other distribution. Those steps still need the conditions below, a reviewed implementation change, and the remaining checks.

### B. Targeted acceptance of the OkHttp Public Suffix List

**Reported scope.** Targeted acceptance of the unmodified Public Suffix List resource bundled in OkHttp 4.9.2 for the Android package `ai.droverhand.client`. The accepted input is the compiled list and its notice, identified by these SHA-256 values:

| OkHttp 4.9.2 input | SHA-256 |
| --- | --- |
| JAR | `3b2ee1b768c1df28c30d2fe6b38dda4d2c519210e30ca3d27950618c563c92de` |
| `publicsuffixes.gz` | `a1ef3d0e4ec2cbce14c1884ab0f3a4fef46e258de83530dc562ebb805bdb12fd` |
| `NOTICE` | `8a9c58fbded5ea3474315e4a9824ca8b1486098a1a03e897e0b19419d5e1876a` |

**What this report does not cover.** MPL-2.0 code, other data files, other OkHttp versions, other packages, other targets, and the development-only rule. MPL-2.0 does not join the allowlist.

**Conditions before the exception can take effect.** Keep every condition in [Android decision 1](android-release-license-review.md#decision-1-keep-cookie-behavior-or-wait-for-a-replacement):

1. Record the approval for this identified data file only, as a row in the policy's [approvals table](05-dependencies.md#licenses-that-need-approval). Accepting this sheet does not approve it.
2. Archive the exact corresponding editable list and notices, and document how to reproduce the compiled data.
3. Make that matching source available under MPL-2.0, with durable retrieval instructions, and verify access from the tester’s perspective.
4. Recheck both Android packages against the hashes above and record the data separately in the release inventory.
5. Repeat review if the OkHttp version, list, notice, source match, or target changes.

Until those conditions and a reviewed implementation change are in place, Android distribution stays blocked.

### C and D. Provisional acceptance of Facebook PATENTS components

**Reported scope.**

- **C.** SocketRocket 0.7.1 in the React Native 0.88.2 iOS framework, for internal TestFlight previews of `ai.droverhand.client` only.
- **D.** bolts-tasks 1.4.0 via Fresco 3.7.0, for Google Play internal testing of `ai.droverhand.client` only.

**What this report does not cover.** External testing, public releases, Catalyst (reported [separately](#apple-preview-reviews)), other products, automatic upgrades, later versions, and any claim that the Facebook patent grant is acceptable without the conditions below.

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
2. **Limit each approval.** Require both maintainers' explicit assent for the exact component, parent version, source and packaged hashes, application identity, target, build configuration and channel. C covers internal TestFlight on iOS and, under [separate Mac approvals](#apple-preview-reviews), the pinned notarized Mac Catalyst DMG on a public GitHub prerelease. D covers the Play internal track only. Exclude external mobile testing, all other public distribution, other products and automatic upgrades.
3. **Verify the actual package.** Before enabling either exception, record the approved scope and expiry in a reviewed implementation change. Inventory each target, ship the full applicable copyright, license, disclaimer and patent texts, and verify them in the final package. Test that missing notices, changed inputs, an expired decision or a different channel block distribution. Keep all unrelated checks active.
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
