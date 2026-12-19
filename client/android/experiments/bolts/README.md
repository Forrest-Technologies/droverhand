# Isolated Bolts replacement experiment

This directory records an isolated test of a Bolts 1.4.0 replacement for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836) and the Android React host in [#1840](https://github.com/Forrest-Technologies/droverhand/issues/1840). It does not adopt, vendor, or publish a library. It does not change license policy, the Android host Gradle files, audit fixtures, or signing.

The shipped Android host still resolves `com.parse.bolts:bolts-tasks:1.4.0` through Fresco 3.7.0. That 1.4.0 tag carries BSD-3-Clause plus Facebook `PATENTS` v2.

## JVM classpath experiment

```sh
export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home
client/android/experiments/bolts/run.sh
```

The script fetches the pinned Bolts-Android 1.5.0 tag tarball into a temporary directory, checks the hashes in [pins.json](pins.json), compiles only `bolts-tasks`, and then:

1. Compares the public API with Maven `bolts-tasks` 1.4.0.
2. Checks that every `bolts` member referenced by Fresco `imagepipeline` 3.7.0 exists.
3. Runs Task success, fault, cancellation, and executor-rejection checks against both JARs.
4. Runs Fresco `BufferedDiskCache` against a real `DefaultDiskStorage` directory with both JARs.
5. Resolves a disposable release-like classpath of React Native 0.88.2, Hermes, and Fresco 3.7.0, then substitutes the scratch 1.5.0 JAR for `bolts-tasks` 1.4.0.

Scratch output stays out of the repository. Set `BOLTS_EXPERIMENT_KEEP_SCRATCH=1` to keep the temporary directory.

The disk-cache run is a JVM test. Fresco’s cache code calls `android.util.Base64`, `android.os.Environment`, `android.os.StatFs`, and `android.os.SystemClock`, so the experiment supplies those four classes as shims. That is not a device or emulator run, and it is not a React Native `Image` load.

## Disposable debug APK experiment

```sh
export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home
# client/ must already have node_modules from npm ci
BOLTS_APK_OUT=/tmp/drover-bolts-debug.apk client/android/experiments/bolts/run-apk.sh
```

`run-apk.sh` rebuilds the same pinned scratch JAR, copies the Android host into a temporary tree, and applies scratch-only overlays:

- debug application id `com.forresttechnologies.drover.bolts.experiment`
- Bolts 1.5.0 JAR substituted for `bolts-tasks` 1.4.0
- a React Native probe activity that loads `http://10.0.2.2:18765/probe.jpg`
- cleartext limited to the emulator host alias `10.0.2.2`
- a native JPEG transcode of the same probe image through Fresco `NativeJpegTranscoder`

It then builds a local debug APK and checks that the debug classpath and `bolts.Task` dex fingerprint match the scratch 1.5.0 JAR, not Maven 1.4.0. The shipping host files stay unchanged.

Device proof is separate from the APK build. Serve the scratch JPEG, install the disposable APK, and exercise the sample `Image` face plus the probe activity. [evidence/APK-RESULTS.md](evidence/APK-RESULTS.md) records the 2026-12-18 emulator run.

## Findings from the 2026-12-18 runs

See [evidence/RESULTS.md](evidence/RESULTS.md) and [evidence/APK-RESULTS.md](evidence/APK-RESULTS.md). The timestamp-normalized scratch JAR from those runs had SHA-256 `c6d7b2d21e047a00c8161f42ea8f61ccbd34834cdfc74366dbcf6a8ebfbc1c6e`. That hash is an experiment output, not a published artifact.
