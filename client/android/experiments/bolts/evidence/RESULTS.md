# Bolts replacement experiment results

Evidence date: 2026-12-18. Command: `client/android/experiments/bolts/run.sh` with JDK 21. This record grants no adoption, publication, allowlist change, or release clearance.

## Upstream 1.5.0 provenance

| Item | Value |
| --- | --- |
| Repository | [BoltsFramework/Bolts-Android](https://github.com/BoltsFramework/Bolts-Android), archived, last push 2019-03-11 |
| Tag | `1.5.0`, annotated tag object `16ca1f4e80bbe8747f749bc9ebee8ae379645d16`, **unsigned** |
| Commit | `54e9cb8bdd4950aa4d418dcbc0ea65414762aef5` |
| GitHub release | 2019-03-11, “Re-released under the MIT license.” No Maven artifact attached. |
| Tag tarball SHA-256 | `44c5735f8a35cbd9d82606428d3ed2e86c5aeb67d55163beab592e3c61e0aace` |
| `LICENSE` SHA-256 | `52412d7bc7ce4157ea628bbaacb8829e0a9cb3c58f57f99176126bc8cf2bfc85` |

The 1.5.0 tree contains MIT `LICENSE` text, Copyright (c) Facebook, Inc. and its affiliates. It contains no `PATENTS`, `NOTICE`, `COPYING`, or `THIRD_PARTY_LICENSES` file. Every `bolts-tasks` main source header is MIT and does not mention `PATENTS`. Source file hashes are in [pins.json](../pins.json). The tag tarball and the commit tarball unpack to the same `LICENSE` and `bolts-tasks` trees.

`bolts-tasks` 1.5.0 is a Java library with a `provided` compile dependency on Android. The experiment compiled only those 13 main sources with `javac --release 8` against the SDK `android.jar`. It did not run the 2019 Gradle wrapper, Maven publisher, signing plugin, or JUnit.

A timestamp-normalized scratch JAR of that build had SHA-256 `c6d7b2d21e047a00c8161f42ea8f61ccbd34834cdfc74366dbcf6a8ebfbc1c6e` and 34,787 bytes. That hash identifies this experiment build only. It is not a published artifact.

## Published alternatives searched

| Candidate | Result |
| --- | --- |
| Maven Central `com.parse.bolts:bolts-tasks` | Latest remains 1.4.0, published 2016-01-15. `1.5.0` POM returns 404. |
| Google Maven `com.parse.bolts:bolts-tasks` | 1.5.0 and metadata both 404. |
| TTGameSDK mirror of `com.parse.bolts:bolts-tasks` | Still 1.4.0. |
| JitPack `com.github.BoltsFramework:Bolts-Android:1.5.0` | A 2019 JitPack rebuild exists. JAR SHA-256 `ae16b913a3cf7692376bc7b32d3bcb21f78c1740fd24e1c0c5714bb094d276db`. The POM has no license. The JAR has classes and a manifest only: no LICENSE and no PATENTS. The coordinate is not `com.parse.bolts:bolts-tasks`. JitPack is a third-party rebuild service, not an upstream publication. |
| `io.github.mokhtarabadi:bolts-tasks:4.4.6` | Published 2026-11-30 from a personal Parse SDK fork. POM license is BSD. Classes live in `com.parse.boltsinternal`, so Fresco’s `bolts.Task` references would not resolve. Not a trusted upstream Bolts publication. |
| `fr.avianey:bolts-android-api:1.1.0` | Unmaintained 2014 Maven port of an older Bolts API. |

No maintained, trusted, published MIT `bolts-tasks` artifact was found. The viable MIT source remains the archived upstream 1.5.0 tag, which still has to be built and pinned by someone.

## Compatibility results

`run.sh` completed with `EXPERIMENT_OK`.

- Scratch 1.5.0 and Maven 1.4.0 each contain 36 classes. Public members of every top-level class match.
- Fresco `imagepipeline` 3.7.0 references 12 `bolts` members. Both JARs provide them. The referring classes remain `BufferedDiskCache`, `ImagePipeline`, `DiskCacheReadProducer`, and `PartialDiskCacheProducer`.
- Task checks passed on both JARs: `forResult`, `call`, `continueWith`, `continueWithTask` with a cancellation token, `forError`, cancelled tasks, cancelled tokens, `TaskCompletionSource`, `whenAll` aggregate faults, and a rejecting executor that surfaces `ExecutorException`.
- Fresco 3.7.0 `BufferedDiskCache` + `DefaultDiskStorage` passed on both JARs: write, contains after clearing staging, get, reopen the same directory, missing key, remove, and a rejected read executor that faults the Task.
- A disposable copy of the Android host resolved `releaseRuntimeClasspath`. Stock resolution contained `bolts-tasks-1.4.0.jar`. After excluding `com.parse.bolts:bolts-tasks` and adding the scratch JAR, 1.4.0 was gone and the scratch JAR was present.

The disk-cache run is a JVM test. Fresco calls `android.util.Base64`, `android.os.Environment`, `android.os.StatFs`, and `android.os.SystemClock`, so the experiment supplies those four shims. EncodedImage width and height were set so metadata parsing would not call `BitmapFactory`. This is not a device, emulator, React Native `Image`, or transcode run.

## Risks

1. **No published MIT artifact.** Substituting a locally built JAR is a supply-chain change. The 1.5.0 tag is unsigned. The repository is archived and unmaintained.
2. **JitPack is not a substitute for publication.** Its POM omits the license, its JAR omits the MIT notice, and its coordinate is not the one Fresco declares.
3. **The mokhtarabadi artifact is the wrong package and the wrong provenance.** It cannot satisfy Fresco without a relocation or a Fresco change.
4. **Classpath substitution is easy to get wrong.** Excluding Bolts without adding a replacement would break Fresco disk-cache paths. A later host change must force one reviewed artifact and re-audit the release classpath and APK.
5. **This experiment did not prove image load on Android.** Disk-cache Tasks worked on the JVM with shims. Device image load, disk cache after process death, and native transcode still need a candidate APK.
6. **MIT notice duty remains.** A later distribution of a 1.5.0 build still has to carry the MIT copyright and permission notice. The current 1.4.0 JAR also ships without its license file.
7. **Fresco and React Native still declare 1.4.0.** Fresco 3.7.0, 3.9.0, and 3.10.0 still request `bolts-tasks` 1.4.0. A React Native bump does not clear Bolts.

## Next steps

1. Keep the current host blocked on Bolts 1.4.0 until maintainers choose a path.
2. Prefer an upstream Fresco or React Native change that depends on a published MIT Bolts artifact.
3. If maintainers instead want a DroverHand-built artifact, do a separate supply-chain review: pin the unsigned 1.5.0 commit, publish or otherwise pin one hashed JAR, record the MIT notice, force that coordinate, and prove image load, disk cache, and transcode on the candidate APK.
4. Do not adopt JitPack, the mokhtarabadi fork, or an unreviewed GitHub JAR as the release replacement.
5. Re-run this experiment if the 1.5.0 tag, Fresco, React Native, or the scratch build inputs change.
