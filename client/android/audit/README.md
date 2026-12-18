# Android React release audit

This directory holds the Android release-readiness audit for the shared React host in `client/android`. It records evidence for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). It grants no license approval, no policy exception, and no permission to distribute an APK.

The current host is still a development build: application id `com.forresttechnologies.drover.client.dev`, version `0.1.0-react-dev`. Nothing in this directory changes Gradle files, the license allowlist, or runtime code.

## What to read

| File | Purpose |
| --- | --- |
| [RELEASE-REVIEW.md](RELEASE-REVIEW.md) | Blockers, evidence, recommended dispositions, and safe alternatives |
| [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt) | Draft notices for a future distribution. Not packaged into the APK |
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

Add `--package-release` to also produce and inspect an unsigned release APK. That path skips the release lint-vital tasks, because `./gradlew :app:assembleRelease` currently fails on an undeclared dependency from `generateReleaseLintVitalReportModel` to the generated JS assets. The check does not sign, install, or publish anything.

The existing Gradle task `./gradlew :app:verifyAndroidDependencyLicenses` still inspects only `debugRuntimeClasspath` and `debugUnitTestRuntimeClasspath`. This audit checks the release classpath separately and does not change that task.
