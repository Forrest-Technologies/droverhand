# Isolated Bolts replacement experiment

This directory records an isolated test of a Bolts 1.4.0 replacement for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). It does not adopt, vendor, or publish a library. It does not change license policy, the Android host Gradle files, audit fixtures, devices, or signing.

The shipped Android host still resolves `com.parse.bolts:bolts-tasks:1.4.0` through Fresco 3.7.0. That 1.4.0 tag carries BSD-3-Clause plus Facebook `PATENTS` v2.

## What to run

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

## Findings from the 2026-12-18 run

See [evidence/RESULTS.md](evidence/RESULTS.md). The timestamp-normalized scratch JAR from that run had SHA-256 `c6d7b2d21e047a00c8161f42ea8f61ccbd34834cdfc74366dbcf6a8ebfbc1c6e`. That hash is an experiment output, not a published artifact.
