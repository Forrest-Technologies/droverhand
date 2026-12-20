# DroverHand Android Companion

A native Kotlin + Jetpack Compose (Material 3) companion app for Android 11+ (`minSdk 30`, `com.forresttechnologies.drover.companion`). It is installed beside DroverHand, so the main app never declares an accessibility service or Shizuku permissions ([ADR 0044](../../docs/adr/0044-an-android-companion-offers-the-phones-screen.md)).

It offers one phone screen, one folder chosen in Android's picker, notification reading, and (on Android 16+) outgoing calls through the phone's own SIM. Every capability is off until the person turns it on.

## Modules

- `:core` — pure Kotlin JVM library: the `/api/connector/` HTTP client, outbound polling loop, pairing parser, SAF path guard (`FolderTreePath` / `FolderTreeJobs`), Android screen refusal policy (`ScreenLimits`), notification secret redaction (`NotificationSecrets`), phone coordinate/swipe/key helpers, GitHub release update helper, the Front Office palette, and middle ellipsis for machine values. Its TestNG tests run without an Android SDK.
- `:app` — Android application: `ScreenService` (`AccessibilityService`), `PhoneScreen`, `NotificationReader` (`NotificationListenerService`), `SafFolderTree`, `KeystoreTokenStore` (AES-256-GCM via `AndroidKeyStore`), `ScreenNotices`, the Shizuku cellular bridge in `cellular/*.java`, and the Compose UI.
- `tools/sign-release-apk.sh` — aligns, signs, verifies with `apksigner`, and writes the SHA-256 for an already-built release APK.

## Look

The interface uses the Front Office palette, type scale, 8/14/20 dp frame, and "light means live" rule from [DESIGN.md](../../DESIGN.md). Dark follows the system; light is fully supported. The status hero is the only primary action on the screen. Setup rows say what is missing and offer one verb. No tab bar, no invented data, no decorative animation; the only glow marks a bot using the screen and stops when it stops. `:core` has a JVM contrast gate that checks every text and status role at 4.5:1 on every surface.

The custom icon set in `ui/CompanionIcons.kt` uses straight segments and mitered joins instead of the rounded Material icon font, so the app carries only the icons it draws.

## Build and test

```bash
# Pure JVM unit tests (no Android SDK required)
../../client/android/gradlew -p . :core:test --no-daemon

# Full Android build, license verification, release APK, and lint
../../client/android/gradlew -p . :core:test :app:verifyLicenses :app:assembleRelease :app:lintDebug --no-daemon
```

The Gradle wrapper is the pinned one in `client/android`; there is no second wrapper to keep in step.

## Signed APK

Every merge to `develop` runs [Android Companion](https://github.com/Forrest-Technologies/droverhand/actions/workflows/android-companion.yml), which:

1. runs `:core:test`, `:app:verifyLicenses`, `:app:assembleRelease`, and `:app:lintDebug`;
2. uploads the unsigned release APK;
3. in the protected `android-preview` environment, aligns and signs it with the DroverHand Android release key (ADR 0045), verifies the certificate, and writes `droverhand-companion.apk.sha256`;
4. uploads `signed-companion-apk` with `droverhand-companion.apk` and its checksum.

Download the signed APK from the newest green run of that workflow, artifact `signed-companion-apk`. The README links here. The companion is never submitted to an app store.

The version code is `3000 + GITHUB_RUN_NUMBER`, above the last .NET companion (`2535`), so the signed APK can install over it. The version name is `0.1.0-companion.<run>`.

### Local signing

The same script the workflow uses:

```bash
export ANDROID_HOME=/path/to/android-sdk
export ANDROID_KEYSTORE_FILE=/path/to/release.p12
export ANDROID_KEYSTORE_PASSWORD=...
export ANDROID_SIGNING_KEY_ALIAS=...
export ANDROID_SIGNING_CERT_SHA256=...   # 64 hex digits

../../client/android/gradlew -p . :app:assembleRelease
bash tools/sign-release-apk.sh \
  app/build/outputs/apk/release/app-release-unsigned.apk \
  app/build/outputs/apk/release/droverhand-companion.apk
```

The script also accepts `ANDROID_KEYSTORE_BASE64` instead of `ANDROID_KEYSTORE_FILE`, which is how the protected workflow passes the key.

## Tests

- `:core:test` — `CompanionCoreTests` covers the connector API against MockWebServer, pairing input, SAF paths and jobs, screen limits, notification redaction, phone geometry, settings, and update URL construction.
- `:core:test` — `CompanionDesignTests` covers the 4.5:1 contrast gate and middle ellipsis.
- CI — `:app:lintDebug` and `:app:verifyLicenses`; the signing workflow verifies the APK's certificate digest.
- Still open: a recorded run on a physical phone against the Python server, tracked by [#1862](https://github.com/Forrest-Technologies/droverhand/issues/1862).
