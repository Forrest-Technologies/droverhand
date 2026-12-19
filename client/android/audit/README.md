# Android React release audit

This directory holds the Android release-readiness audit for the shared React host in `client/android`. It records evidence for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). It grants no license approval, no policy exception, and no permission to distribute an APK.

The release package is `ai.droverhand.client`. Debug retains `com.forresttechnologies.drover.client.dev`.

## What to read

| File | Purpose |
| --- | --- |
| [RELEASE-REVIEW.md](RELEASE-REVIEW.md) | Blockers, evidence, recommended dispositions, and safe alternatives |
| [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt) | Earlier draft inventory. The packaged notices are generated from `../notices/` and the resolved artifacts |
| [REMAINING-DECISIONS.md](REMAINING-DECISIONS.md) | Decisions that still block distribution |
| [release-runtime-classpath.txt](release-runtime-classpath.txt) | Exact resolved `releaseRuntimeClasspath` modules |
| [release-pom-licenses.tsv](release-pom-licenses.tsv) | Maven POM license names for those modules |
| [expected-release-artifacts.sha256](expected-release-artifacts.sha256) | SHA-256 of every resolved release AAR/JAR |
| [native-arm64.sha256](native-arm64.sha256) | SHA-256 of the arm64 JNI libraries that ship from the release AARs |
| [check-release-audit.sh](check-release-audit.sh) | Reproducible checks against the recorded inventory |

## How to re-run the checks

From the repository root, with JDK 21, the Android SDK, and `client/` npm packages installed:

```sh
export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home
client/android/audit/check-release-audit.sh
```

Run with `--package-release` and no upload signing configured to build and inspect the unsigned APK and Play bundle at version 0.1.0 (1). Release lint remains enabled. A passing check confirms the recorded dependencies are present, including those pending review, and that packaged notices and the release SBOM match that version. Distribution preflight still fails closed.

The existing Gradle task `./gradlew :app:verifyAndroidDependencyLicenses` still inspects only `debugRuntimeClasspath` and `debugUnitTestRuntimeClasspath`. This audit checks the release classpath separately and does not change that task.
