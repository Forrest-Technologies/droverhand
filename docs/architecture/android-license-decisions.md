# Android license decisions

**Decision requested.** Which Android release blockers can be cleared by replacement or removal, and which remaining native terms need a scoped review? This document grants no approval, no allowlist change, no policy exception, and no legal clearance. Until maintainers record a decision for every pending input, keep the Android React host undistributed.

Evidence date: 2026-12-18. Scope: `client/android` release runtime for React Native 0.88.2, Hermes 260318099.0.5, Fresco 3.7.0, Bolts Tasks 1.4.0, and OkHttp 4.9.2. Inventory, hashes, and the unsigned APK inspection are in [`client/android/audit/`](../../client/android/audit/README.md). The proposed review process is on [`docs/1836-native-license-review`](https://github.com/Forrest-Technologies/droverhand/pull/1837). That proposal still excludes MPL-2.0.

## Recommended path

Keep the current artifacts blocked. Clear a blocker only by removing the extra term or by replacing it with a published artifact whose tagged license is already allowed. Use the proposed component review only for remaining permissive native terms after replacement is shown to be impractical.

| Input | Ships today | Safe way to clear | Upgrade or replacement now |
| --- | --- | --- | --- |
| Bolts 1.4.0 `PATENTS` v2 | Yes, through Fresco disk cache | Replace with a published MIT Bolts artifact, then re-audit image load, disk cache, and transcode | Fresco 3.7.0, 3.9.0, and 3.10.0 still pin `bolts-tasks` 1.4.0. React Native 0.89.1 still pins Fresco 3.9.0. Maven Central still publishes Bolts only through 1.4.0. |
| OkHttp Public Suffix List, MPL-2.0 | Yes, in `okhttp-4.9.2.jar` and the APK | Remove the MPL-covered data from the distributed artifact, or replace it with data under an allowed license, then prove cookie and public-suffix behavior | React Native 0.88.2 and 0.89.1 still pin OkHttp 4.9.2. OkHttp 5.5.1 still ships the list. Dropping the host’s direct OkHttp call leaves React Native’s OkHttp on the classpath. |
| Boost, LLVM exception, Dragonbox, Lucent dtoa, ZIP, IJG | Native libraries in the stock AARs | Prefer removal where the code is unused. Otherwise review each exact term under the proposed process | A React Native or Hermes bump needs a new inventory. The iOS Boost.Context rebuild does not cover this Android binary. |
| Notices | Packaged in the APK and Play bundle | Verify notices against each candidate | Release preflight still blocks pending reviews. |

The current package allowlist remains Apache-2.0, MIT, BSD-2-Clause, BSD-3-Clause, ISC, PostgreSQL, and MS-PL. A POM license is not the shipped terms. Metadata correction cannot authorize `PATENTS` or MPL-2.0.

## Policy this review uses

Current `AGENTS.md` and [`licenses/allowed.json`](../../licenses/allowed.json) exclude every license outside that list, including MPL.

The open proposal keeps that exclusion and adds a narrow path for a bundled component under other **permissive** terms:

1. Identify the exact input, version, checksum, target, and whether it ships.
2. Link the tagged license text and record notice, patent, and redistribution duties.
3. Require a maintainer other than the author to approve that component and scope.
4. Keep package checks, add artifact checks, and fail on an unreviewed input.
5. Reopen review when the parent, component, hash, terms, build, or target changes.

This Android note follows that process. It records evidence and recommended dispositions. It approves none of them. MPL-2.0 stays outside both the current policy and the proposal, so the Public Suffix List cannot be cleared by component review.

## Current pins and later versions

Checked on 2026-12-18 against Maven Central metadata, published POMs, and tagged upstream source.

| Package | Version this host ships | Later version checked | License-relevant result |
| --- | --- | --- | --- |
| `com.facebook.react:react-android` | 0.88.2 | 0.89.1, latest on Maven Central | 0.89.1 still depends on OkHttp 4.9.2. Fresco moves from 3.7.0 to 3.9.0. |
| `com.facebook.hermes:hermes-android` | 260318099.0.5 | 260318099.0.9 exists | A later Hermes AAR needs a new native inspection. This note does not treat 0.9 as reviewed. |
| `com.facebook.fresco:imagepipeline` | 3.7.0 | 3.9.0 and 3.10.0 | Both later POMs still declare `com.parse.bolts:bolts-tasks:1.4.0` at runtime. Fresco 3.10.0 still pins libjpeg-turbo 2.1.5.1. |
| `com.parse.bolts:bolts-tasks` | 1.4.0 | 1.5.0 on GitHub only | Maven Central metadata still lists 1.4.0 as latest, published 2016-01-15. |
| `com.squareup.okhttp3:okhttp` | 4.9.2 | 4.12.0 and 5.5.1 | 4.12.0 keeps the same `publicsuffixes.gz` NOTICE under MPL-2.0. 5.5.1 still carries Public Suffix data and an MPL-2.0 notice in source. |

Artifact hashes for the shipped versions:

| Artifact | SHA-256 |
| --- | --- |
| `react-android-0.88.2-release.aar` | `4713ca60c27a9c80dc0c6205074983c33fc167a28636733b88aca1fa6b47a08e` |
| `hermes-android-260318099.0.5-release.aar` | `1c171d2ace4057127a91ee543c3fd17206fce5053c2ea85aa9376473f1e200eb` |
| `bolts-tasks-1.4.0.jar` | `9bc51e3eca853a9df2fbac62c2317db2c9ea619b95b5531c30440243daaccee2` |
| `okhttp-4.9.2.jar` | `3b2ee1b768c1df28c30d2fe6b38dda4d2c519210e30ca3d27950618c563c92de` |
| Android `libhermesvm.so` | `692e6644a32faead01e1a06b8b95d49b1c77c0b7e687e8cf09c26f46ff8bf55d` |
| Android `libreactnative.so` | `a9713a254fad7c00a1925d33daf76bbb1676cae69f997b4144a257696c498f77` |
| Android `libnative-imagetranscoder.so` | `2aed28298a25afd52ac670cf9682398c6c7ba42a57195c01efd565e7ddfe17ca` |

## Bolts 1.4.0 and Fresco

### What ships

`react-android` 0.88.2 depends on Fresco 3.7.0. The published `imagepipeline`, `imagepipeline-base`, `nativeimagefilters`, and `nativeimagetranscoder` 3.7.0 POMs each declare `bolts-tasks` 1.4.0. The cached `imagepipeline-3.7.0.aar` has eight classes whose bytecode references `bolts.Task` or `Lbolts/`, including `BufferedDiskCache`, `DiskCacheReadProducer`, and `PartialDiskCacheProducer`. The unsigned release APK contains those Bolts classes. Fresco is the Android image pipeline for React Native `Image`, which the shared client uses. Removing Bolts without a working replacement would break disk-cache paths.

The Maven POM names the license `BSD License` and points at `blob/master/LICENSE`. That URL now resolves to the later MIT text. The license of the shipped artifact is the 1.4.0 tag, not current `master`.

### Tagged license evidence

[Bolts-Android 1.4.0](https://github.com/BoltsFramework/Bolts-Android/tree/1.4.0) contains:

- [`LICENSE`](https://github.com/BoltsFramework/Bolts-Android/blob/1.4.0/LICENSE): Facebook BSD three-clause, Copyright (c) 2013-present, Facebook, Inc.
- [`PATENTS`](https://github.com/BoltsFramework/Bolts-Android/blob/1.4.0/PATENTS): Additional Grant of Patent Rights Version 2

The 1.4.0 `Task.java` header states that the source is under the BSD-style LICENSE and that an additional grant of patent rights is in `PATENTS`.

`PATENTS` grants a patent license for Necessary Claims in Bolts standing alone. It grants no patent license for modifications or for combinations with other software. The grant ends automatically if the recipient starts a Patent Assertion against Facebook or its affiliates, against a party over Facebook software, or against a party relating to the Software. Those terms are extra conditions beside the BSD copyright license. They are not BSD-3-Clause, and they are not on the allowlist.

The published `bolts-tasks-1.4.0.jar` contains 36 classes and `META-INF/MANIFEST.MF`. It contains no `LICENSE` and no `PATENTS`.

### Redistribution duties if 1.4.0 stayed

This is an inventory of the tagged texts, not a compliance opinion.

BSD-3-Clause, as written in the 1.4.0 `LICENSE`, requires:

- Source redistributions to retain the copyright notice, conditions, and disclaimer.
- Binary redistributions to reproduce that notice, those conditions, and the disclaimer in the documentation and/or other materials provided with the distribution.
- No use of Facebook’s name to endorse the product without prior written permission.

A distribution of the current JAR would still need those BSD notices in the APK or accompanying materials. The `PATENTS` file is part of the 1.4.0 tag. Whether a recipient of the binary also receives that patent grant, and whether the termination-on-suit term can be accepted, is a counsel question. The proposed component review says to resolve unclear terms with counsel or remove the component. `PATENTS` is not a routine permissive-license review.

### Replacement viability

[Bolts-Android 1.5.0](https://github.com/BoltsFramework/Bolts-Android/releases/tag/1.5.0) was published on 2019-03-11 with the note “Re-released under the MIT license.” The 1.5.0 tree has [`LICENSE`](https://github.com/BoltsFramework/Bolts-Android/blob/1.5.0/LICENSE) with MIT text, Copyright (c) Facebook, Inc. and its affiliates. The 1.5.0 tree has no `PATENTS` file. The 1.5.0 `Task.java` header is MIT and no longer mentions `PATENTS`.

The public method declarations in `Task.java` match between 1.4.0 and 1.5.0: 65 public declarations, none unique to either tag. The files are not identical. Compatibility of the full `bolts-tasks` API, including `TaskCompletionSource`, executors, and cancellation, still needs a binary and Fresco runtime check. This note did not run that check.

1.5.0 is not a drop-in Maven replacement today:

- Maven Central does not publish `bolts-tasks` 1.5.0.
- Fresco 3.7.0, 3.9.0, and 3.10.0 still compile against `com.parse.bolts:bolts-tasks:1.4.0`.
- React Native 0.89.1 still depends on Fresco 3.9.0, so a React Native bump does not clear Bolts.
- Substituting a GitHub source build, a locally published JAR, or a coordinate that is not the reviewed Maven artifact is a supply-chain change. It needs its own pin, hash, license check, and Fresco proof.

The [isolated compatibility experiment](../../client/android/experiments/bolts/evidence/RESULTS.md) built the pinned 1.5.0 source and substituted it in a disposable release classpath. Public API, task behavior, and Fresco disk-cache checks passed on the JVM with Android shims. The [disposable debug APK](../../client/android/experiments/bolts/evidence/APK-RESULTS.md) also passed image loading, offline disk-cache reuse after process death, and native JPEG transcoding on the Pixel Fold emulator. Rebuilding from the integration branch reproduced the scratch JAR hash and the 60-method `bolts.Task` fingerprint. The release host still resolves 1.4.0.

Safe Bolts options, in order:

1. Keep distribution blocked while Fresco still resolves 1.4.0.
2. Ask Fresco and React Native to depend on a published Bolts build whose tag is MIT-only.
3. After a separate supply-chain review, publish or otherwise pin a reviewed MIT Bolts artifact, force that coordinate, and prove image load, disk cache, and transcode on the candidate APK.
4. Treat a `PATENTS` review as a counsel decision outside the proposed permissive-component path. This document does not recommend that review as the first clearance.

Do not exclude `bolts-tasks` and leave Fresco unresolved. Do not treat the current `master` LICENSE URL as evidence for 1.4.0.

## OkHttp Public Suffix List

### What ships

`okhttp-4.9.2.jar` contains:

- `okhttp3/internal/publicsuffix/publicsuffixes.gz` (37,730 bytes)
- `okhttp3/internal/publicsuffix/NOTICE` (218 bytes)

The NOTICE, matching [OkHttp tag `parent-4.9.2`](https://github.com/square/okhttp/blob/parent-4.9.2/okhttp/src/main/resources/okhttp3/internal/publicsuffix/NOTICE), says the gzip file is compiled from the Public Suffix List and is subject to MPL-2.0. The OkHttp POM reports Apache-2.0 only. The unsigned release APK contains both files. The audit script fails if either file disappears or if the NOTICE stops mentioning MPL.

`PublicSuffixDatabase` in 4.9.2 loads `publicsuffixes.gz` from the classpath. In the [pinned JVM experiment](../../client/android/experiments/publicsuffix/evidence/RESULTS.md), deleting the resource caused the first parent-domain lookup to throw and subsequent lookups to block. Returning null for all domains rejected 14 cookies stock OkHttp accepted. Each simplified suffix rule accepted six cases stock rejected. Distribution preflight checks the hashes of the list and its notice in both the APK and the Play bundle. React Native 0.88.2 builds its networking client with `ReactCookieJarContainer`. Cookie handling uses the public suffix database. The host `StreamingHttpClient` sets `CookieJar.NO_COOKIES`, which does not remove the resource from the APK and does not remove React Native’s OkHttp.

### Exact MPL-2.0 source duties

The Public Suffix List [`LICENSE`](https://github.com/publicsuffix/list/blob/master/LICENSE) is MPL-2.0. OkHttp’s NOTICE points at the same license. [MPL-2.0](https://mozilla.org/MPL/2.0/) section 1.13 defines Source Code Form as the form preferred for making modifications. For this data, that form is the Public Suffix List source, `public_suffix_list.dat`, not only OkHttp’s compiled `publicsuffixes.gz`.

If MPL-covered data were distributed, the license text requires:

- **Section 3.1.** Source Form distribution stays under MPL-2.0. Recipients must be told that the Source Code Form is governed by MPL-2.0 and how to obtain a copy of the license.
- **Section 3.2.** Executable Form distribution must also make the Covered Software available in Source Code Form, and must tell recipients of the executable how to obtain that Source Code Form by reasonable means in a timely manner, at a charge no more than the cost of distribution. The executable may be sublicensed under other terms only if those terms do not limit recipients’ rights in the Source Code Form.
- **Section 3.3.** The APK can be a Larger Work under other terms, provided the Covered Software still meets MPL-2.0.
- **Section 3.4.** License notices in the Source Code Form must be kept.

The current APK ships the compiled list and OkHttp’s NOTICE. It does not ship `public_suffix_list.dat`, and it does not tell recipients how to obtain that Source Code Form. NOTICE in the APK is not source.

These duties matter only if maintainers later chose to distribute MPL-covered data. Current policy and the #1836 proposal both exclude MPL. Meeting MPL notice and source duties would still leave the package outside the allowlist.

### Replacement viability

Upgrading OkHttp does not clear this blocker. OkHttp 4.12.0 still ships `publicsuffixes.gz` with the same MPL-2.0 NOTICE. OkHttp 5.5.1 source still contains Public Suffix data: Android asset `PublicSuffixDatabase.list`, JVM resource `okhttp3/internal/publicsuffix/PublicSuffixDatabase.list`, and a NOTICE that the list is compiled from the Public Suffix List under MPL-2.0. React Native 0.89.1 still pins OkHttp 4.9.2, so a React Native bump does not move OkHttp either.

Other replacements:

| Option | Why it does or does not clear the blocker |
| --- | --- |
| Strip `publicsuffixes.gz` from the APK | `PublicSuffixDatabase` fails to load the list. Cookie and public-suffix behavior in React Native would need a replacement implementation. |
| Drop the host’s direct OkHttp dependency | React Native and Fresco `imagepipeline-okhttp3` still resolve OkHttp 4.9.2. |
| Force OkHttp 5.5.1 | Major-version change, and the MPL-covered list still ships. |
| Replace the list with independently maintained data under an allowed license | Possible in principle. No allowed-license Public Suffix dataset is pinned here. Cookie correctness would need proof. This is a runtime change, not a packaging flag. |
| Ask Square or React Native to ship the list under allowed terms, or to make the list optional | Upstream change. Recheck the candidate JAR or AAR after it exists. |
| Keep the list and add MPL source offer plus NOTICE | Still MPL-2.0, still excluded. A policy edit would be required first. This note does not propose that edit. |

Safe OkHttp options, in order:

1. Keep distribution blocked while the APK contains the MPL-covered list.
2. Remove or replace the MPL-covered data, then re-audit the JAR, the APK, cookie behavior, and React Native networking.
3. Recheck after an upstream OkHttp or React Native release that no longer ships MPL-covered data.

Do not treat an OkHttp upgrade, a POM license, or the host’s cookie-less client as clearance.

## Other native concerns

The stock Android AARs are not the iOS pilot rebuild. Hermes on Android still exports `hoost_make_fcontext`, `hoost_jump_fcontext`, and `hoost_ontop_fcontext`. Review each Android binary on its own.

The proposed process prefers removal of unused code, then an allowed license when upstream offers a choice, then a scoped review of other permissive terms. Copyleft stays excluded.

| Input | Tagged evidence | Ships on Android | Redistribution notes from the tagged text | Recommended disposition |
| --- | --- | --- | --- | --- |
| Boost 1.86.0 Context in Hermes | [Hermes `external/boost/README.md`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/boost/README.md) records a partial Boost 1.86.0 copy, renamed to `hoost`. [BSL-1.0](https://www.boost.org/LICENSE_1_0.txt) | Yes. Stripped `libhermesvm.so` still exports `hoost_*`. Unstripped paths name `boost_1_86_0`. | BSL-1.0 requires the copyright notices and license statement in copies of the Software, unless the copy is solely machine-executable object code generated by a source language processor. | Keep stock Hermes blocked until BSL-1.0 is reviewed for this exact AAR, or rebuild Hermes with Boost.Context disabled and re-audit. Do not reuse the iOS result. |
| Boost 1.83.0 headers in ReactAndroid | React Native 0.88.2 pins `boost=1_83_0`. Unstripped `libreactnative.so` paths name `boost_1_83_0`. | Header use can compile code into the `.so` without a Boost SONAME. | Same BSL-1.0 text. | Same Boost review, for this ReactAndroid binary. Confirm header use from compiler dependencies if the review proceeds. |
| LLVH / LLVM Support | [Hermes `external/llvh/LICENSE.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/llvh/LICENSE.txt): Apache License v2.0 with LLVM Exceptions. The file also retains the legacy University of Illinois/NCSA text. | Yes. Unstripped paths and the runtime string `LLVM ERROR`. | Apache-2.0 redistribution conditions apply unless the LLVM exception covers the embedded object form. The SPDX id is not plain Apache-2.0. | Review the full Apache-2.0 WITH LLVM-exception expression. Preserve the LLVH notice. |
| Android NDK `libc++_shared.so` | LLVM libc++ | Yes | Same LLVM-exception family as LLVH, for the NDK build that produced this `.so`. | Same LLVM-exception review, recorded separately for the NDK artifact. |
| Dragonbox | Hermes vendored commit `beeeef91cf6fef89a4d4ba5e95d47ca64ccb3a44`. [`dragonbox.h`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dragonbox/dragonbox/dragonbox.h) offers Apache-2.0 with LLVM Exceptions or BSL-1.0. | Yes. Unstripped symbols and `FastDoubleToDecimal.cpp`. | Dual license. The review must choose one option and keep the matching notice. | Choose one license in the review record. Prefer the option already chosen for LLVM if that review proceeds. |
| Lucent `dtoa.c` and `g_fmt.c` | Hermes tag [`dtoa.c`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dtoa/dtoa.c) and [`g_fmt.c`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dtoa/g_fmt.c). SPDX [`dtoa`](https://spdx.org/licenses/dtoa.html). | Yes. Unstripped paths and `g_dtoa` / `g_freedtoa`. | Permission is granted provided the entire notice is included in all copies of any software which is or includes a copy or modification of this software **and in all copies of the supporting documentation**. | Review both notices against the Hermes tag. If approved, put both notices in the packaged notices and in supporting documentation. |
| ZIP / miniz | [Pinned binary inspection](../../client/android/experiments/hermes/evidence/RESULTS.md) | Only debug references found across four ABIs. Boost.Context remains live. | Keep the provisional ZIP inventory pending evidence review. | Compare the release package hashes with the audited images in preflight. |
| libjpeg-turbo 2.1.5.1 | Fresco 3.7.0 and 3.10.0 both pin `LIBJPEG_TURBO_VERSION=2.1.5.1`. [`LICENSE.md`](https://github.com/libjpeg-turbo/libjpeg-turbo/blob/2.1.5.1/LICENSE.md) and [`README.ijg`](https://github.com/libjpeg-turbo/libjpeg-turbo/blob/2.1.5.1/README.ijg). | Yes. `libnative-imagetranscoder.so` contains the libjpeg-turbo copyright string. | Binary distribution of IJG code must state in accompanying documentation that “this software is based in part on the work of the Independent JPEG Group.” Modified BSD terms apply to the TurboJPEG API. IJG is not on the allowlist. | Review IJG and the libjpeg-turbo BSD text for this exact Fresco library. If approved, put the IJG acknowledgment in the packaged notices. A Fresco bump to 3.10.0 does not change the libjpeg-turbo pin. |
| Folly, glog, double-conversion, Yoga, fmt, fast_float | React Native 0.88.2 third-party tree and `libs.versions.toml`. Stripped `libreactnative.so` contains `folly`, `glog`, and `fast_float` strings. | Folly, glog, and fast_float strings are present. fmt and double-conversion still need the earlier unstripped inspection. | These are generally Apache, BSD, or MIT, but the Android AARs ship no LICENSE files. fast_float 8.0.0 upstream offers MIT and Apache-2.0. The React Native tree vendors CMake files and downloads the headers, so the vendored license files still need to be confirmed. | Record versions from the 0.88.2 Android build and package the matching notices. Confirm fmt and fast_float license files before treating them as already allowed. |

`libimagepipeline.so` and `libnative-filters.so` did not show libpng, giflib, or libwebp strings in the earlier inspection. Absence of those strings is not a full codec inventory. Fresco 3.7.0 still pins libpng 1.6.37, giflib 5.2.1, and libwebp 1.3.2 as native dependency versions. Recheck those libraries if a later inspection finds them in the shipped `.so` files.

## Firebase Cloud Messaging (#1856)

Opt-in Expo push adds `com.google.firebase:firebase-messaging` 26.0.3 (Apache-2.0). The initial review used the published POMs on 2026-12-19. The versions below follow the [resolved release classpath](../../client/android/audit/release-runtime-classpath.txt). Seven artifacts declare the Android Software Development Kit License (`https://developer.android.com/studio/terms.html`) instead of an allowlisted license:

| Artifact | Version in the 26.0.3 closure |
| --- | --- |
| `com.google.android.gms:play-services-base` | 18.9.0 |
| `com.google.android.gms:play-services-basement` | 18.10.0 |
| `com.google.android.gms:play-services-cloud-messaging` | 17.4.0 |
| `com.google.android.gms:play-services-stats` | 17.0.2 |
| `com.google.android.gms:play-services-tasks` | 18.4.1 |
| `com.google.firebase:firebase-iid-interop` | 17.1.0 |
| `com.google.firebase:firebase-measurement-connector` | 19.0.0 |

The rest of the closure (Firebase libraries, `transport-*`, AndroidX, `kotlinx-coroutines-play-services`, `error_prone_annotations`, Kotlin) declares Apache-2.0 terms. FCM cannot hand out a registration token without Google Play services, so the artifacts cannot be dropped while the Expo channel uses FCM.

This change records the seven artifacts as pending under #1856 and does not edit `licenses/allowed.json`: `verifyAndroidDependencyLicenses` lists them as pending (and fails under `-Pdrover.strictLicenses=true`), and `client/android/notices/pending-reviews.json` keeps distribution preflight closed. A maintainer other than the author has to decide whether those terms are acceptable for the published client, or whether Android push waits for another path. The release audit inventory has to be regenerated from a real Gradle resolution before that decision is final.

## Notices

The [Android packaging process](../../client/android/README.md) now embeds third-party notices in the APK and Play bundle and generates a separate CycloneDX inventory. Check both packages against the final dependency set after any substitution. The pending reviews remain open.

## What maintainers can decide now

1. **Bolts.** Choose replacement with a published MIT Bolts artifact, an upstream Fresco/React Native change, or continued blockage. Do not clear 1.4.0 by POM metadata.
2. **OkHttp Public Suffix List.** Choose removal or replacement of the MPL-covered data, or continued blockage. Do not send MPL-2.0 through the proposed permissive-component review.
3. **Boost on Android.** Choose a stock-Hermes BSL-1.0 review, or an Android Hermes rebuild with Boost.Context disabled and a new audit.
4. **LLVM exception, Dragonbox, Lucent dtoa, IJG.** If replacement is impractical, open one scoped review per component under the proposed process, with tagged texts and notice duties recorded above.
5. **ZIP.** Decide whether the matched loadable sections, debug information and package hashes suffice in place of a release link map. Recheck if the artifact changes.
6. **Notices.** Require packaged notices on the candidate artifact after the component decisions.

Declined components must be removed or replaced. Approval of one version, hash, or target does not extend to another.

## Recheck conditions

Repeat this evidence when any of these change: React Native, Hermes, Fresco, Bolts, OkHttp, the Android Gradle Plugin, AAR or JAR hashes, JNI hashes, or the distribution target. Run [`client/android/audit/check-release-audit.sh`](../../client/android/audit/check-release-audit.sh). Re-read the tagged license files. Confirm whether Bolts classes and the OkHttp public-suffix files are still in the APK.

## What this note did not do

- No change to `licenses/allowed.json`, `licenses/allowed-exceptions.json`, `AGENTS.md`, Gradle files, or CI.
- No dependency update, Hermes rebuild, Bolts publication, or OkHttp resource replacement.
- No release signing, release installation, Play upload, or other distribution.
- No link-map proof that ZIP objects survive into stripped `libhermesvm.so`.
- No release candidate verification of image loading, disk cache across process restarts, or native transcoding with Bolts 1.5.0.
- No inspection of `hermes-android` 260318099.0.9.
- No legal opinion. License names above are inventory labels for maintainers.
