# DroverHand Android Companion

A native Kotlin + Jetpack Compose (Material 3) companion app for Android 11+ (`minSdk 30`, `ai.droverhand.client.companion`). It is installed beside DroverHand, so the main app never declares an accessibility service or Shizuku permissions ([ADR 0044](../../docs/adr/0044-an-android-companion-offers-the-phones-screen.md)).

It offers one phone screen, one folder chosen in Android's picker, notification reading, and (on Android 16+) outgoing calls through the phone's own SIM. Every capability is off until the person turns it on.

## Modules

- `:core` — pure Kotlin JVM library: the `/api/connector/` HTTP client, outbound polling loop, pairing parser, SAF path guard (`FolderTreePath` / `FolderTreeJobs`), Android screen refusal policy (`ScreenLimits`), notification secret redaction (`NotificationSecrets`), phone coordinate/swipe/key helpers, GitHub release update helper, the Front Office palette, and middle ellipsis for machine values. Its TestNG tests run without an Android SDK.
- `:app` — Android application: `ScreenService` (`AccessibilityService`), `PhoneScreen`, `NotificationReader` (`NotificationListenerService`), `SafFolderTree`, `KeystoreTokenStore` (AES-256-GCM via `AndroidKeyStore`), `ScreenNotices`, the Shizuku cellular bridge in `cellular/*.java`, and the Compose UI.
- `tools/sign-release-apk.sh` — aligns, signs, verifies with `apksigner`, and writes the SHA-256 for an already-built release APK.

## Look

The interface uses the Front Office palette, type scale, 8/14/20 dp frame, and "light means live" rule from [DESIGN.md](../../DESIGN.md). It starts dark and offers Dark, Light, or Device in Appearance. The status hero is the only primary action on the screen. Setup rows say what is missing and offer one verb. No tab bar, no invented data, no decorative animation; the only glow marks a bot using the screen and stops when it stops. `:core` has a JVM contrast gate that checks every text and status role at 4.5:1 on every surface. The app uses the platform sans and monospace faces; bundling Inter and JetBrains Mono is a component-review item under AGENTS §5 and is not claimed here.

The custom icon set in `ui/CompanionIcons.kt` uses straight segments and mitered joins instead of the rounded Material icon font, so the app carries only the icons it draws.

## Build and test

```bash
# Pure JVM unit tests (no Android SDK required)
../../client/android/gradlew -p . :core:test --no-daemon

# Full Android build, license verification, release APK, and lint
../../client/android/gradlew -p . :core:test :app:verifyLicenses :app:verifyReleaseApk :app:lintDebug --no-daemon
```

The Gradle wrapper is the pinned one in `client/android`; there is no second wrapper to keep in step. `verifyReleaseApk` refuses an APK that still carries OkHttp's MPL-2.0 Public Suffix List data. The connector uses `HttpURLConnection` so that data never ships.

## Signed APK

Every merge to `develop` runs [Android Play internal](https://github.com/Forrest-Technologies/droverhand/actions/workflows/android-play-internal.yml?query=branch%3Adevelop), which calls the Android Companion release workflow (`.github/workflows/android-companion-release.yml`) in the same run. That workflow has no trigger of its own and cannot be started by hand; if it fails, re-run the failed jobs of that run. The version code is 3000 plus the Play workflow run number. It:

1. runs `:core:test`, `:app:verifyLicenses`, `:app:verifyReleaseApk`, and `:app:lintDebug`;
2. checks the APK's package, version, and accessibility/notification/Shizuku components;
3. tests the signing script with a throwaway key, including a wrong certificate digest;
4. uploads the unsigned release APK;
5. in the protected `android-preview` environment, aligns and signs it with the DroverHand Android release key (ADR 0045), verifies the certificate, and writes `droverhand-companion.apk.sha256`;
6. uploads `signed-companion-apk` with `droverhand-companion.apk` and its checksum;
7. packages the Chromium browser companion as `droverhand-chromium.zip` with its checksum;
8. updates the fixed [`companion` release](https://github.com/Forrest-Technologies/droverhand/releases/tag/companion) with both files.

The calling workflow then attaches the same signed APK and checksum to that merge's `android-play-v0.1.0-internal.<code>` prerelease, beside the two DroverHand app APKs. It publishes that prerelease only if the companion and both app APKs are present and match their checksums. The `companion` release above is refreshed by the same push either way.

Download the signed APK and the Chromium ZIP from the [`companion` release](https://github.com/Forrest-Technologies/droverhand/releases/tag/companion), or from the newest green run on `develop` artifact `signed-companion-apk`. Workflow artifacts expire after 30 days; the release stays. The companion is never submitted to an app store.

The version code is `3000 + GITHUB_RUN_NUMBER`; the version name is `0.1.<run>`. The application ID is `ai.droverhand.client.companion`, so this app installs beside the retired `com.forresttechnologies.drover.companion` companion; uninstall the old one.

### Local signing

The same script the workflow uses:

```bash
export ANDROID_HOME=/path/to/android-sdk
export ANDROID_KEYSTORE_FILE=/path/to/release.p12
export ANDROID_KEYSTORE_PASSWORD=...
export ANDROID_SIGNING_KEY_ALIAS=...
export ANDROID_SIGNING_CERT_SHA256=...   # 64 hex digits

../../client/android/gradlew -p . :app:assembleRelease \
  -Pdrover.versionCode=2536 -Pdrover.versionName=0.1.0-local
bash tools/sign-release-apk.sh \
  app/build/outputs/apk/release/app-release-unsigned.apk \
  app/build/outputs/apk/release/droverhand-companion.apk
```

The default version code is 2536. Pass a higher `-Pdrover.versionCode` for each local update.

The script also accepts `ANDROID_KEYSTORE_BASE64` instead of `ANDROID_KEYSTORE_FILE`, which is how the protected workflow passes the key.

## Tests

- `:core:test` — `CompanionCoreTests` covers the connector API against MockWebServer, pairing input, SAF paths and jobs, screen limits, notification redaction, phone geometry, settings, and update URL construction.
- `:core:test` — `CompanionDesignTests` covers the 4.5:1 contrast gate and middle ellipsis.
- CI - `:app:lintDebug`, `:app:verifyLicenses`, and `:app:verifyReleaseApk`; the signing workflow verifies the APK's certificate digest and the signing script is exercised with a throwaway key on every pull request.
- Still open: a recorded run on a physical phone against the Python server, tracked by [#1862](https://github.com/Forrest-Technologies/droverhand/issues/1862).
