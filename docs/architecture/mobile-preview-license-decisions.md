# Mobile preview license decisions

For [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836), Brian and Steven can review each decision independently on [PR #1837](https://github.com/Forrest-Technologies/droverhand/pull/1837). **All decisions are pending.** Merging this document records proposals only. DroverHand stays Apache-2.0. The existing package allowlist and distribution checks stay in force.

## Record the votes

Each maintainer can copy the decision IDs into a review and write **approve**, **decline** or **defer** for each, with any conditions. Silence or a general PR approval leaves individual decisions pending. Record each vote, date and review link before implementing an exception. Where the votes differ, keep the affected distribution blocked.

| ID | Recommended decision | Brian | Steven |
| --- | --- | --- | --- |
| A | Use [component review](05-dependencies.md#bundled-component-review) for additional permissive terms. Record MIT for fast_float where offered. Review Boost, LLVM exceptions, NCSA, Lucent, IJG and Zlib against the actual inputs. | Pending | Pending |
| B | Permit only the [identified Android Public Suffix List](android-release-license-review.md#decision-1-keep-cookie-behavior-or-wait-for-a-replacement) after the separate policy amendment and source-access checks. | Pending | Pending |
| C | Temporarily accept SocketRocket 0.7.1 for internal iOS TestFlight previews under the conditions below. | Pending | Pending |
| D | Temporarily accept bolts-tasks 1.4.0 via Fresco 3.7.0 for Google Play internal testing under the same conditions. | Pending | Pending |
| E | Pursue the MIT Bolts replacement and investigate removing SocketRocket while retaining React Native. Track each separately, even if a preview exception is approved. | Pending | Pending |

Decision A keeps the seven package defaults. A future expansion of the general allowlist requires its own review. Decision B goes beyond the existing development-tool exception. If declined, retain the current block until a tested replacement preserves cookie boundaries. Neither A nor B accepts patent terms.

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
