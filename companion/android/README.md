# DroverHand Android Companion

Native Kotlin + Jetpack Compose (Material 3) Android companion app (`com.forresttechnologies.drover.companion`, Android 11+ / `minSdk 30`).

Installed alongside DroverHand from GitHub releases so the main app never declares an accessibility service or Shizuku permissions ([ADR 0044](../../docs/adr/0044-an-android-companion-offers-the-phones-screen.md)).

## Modules

- `:core` — Pure Kotlin JVM library containing the `/api/connector/` HTTP client, outbound polling loop, pairing parser, SAF path guard (`FolderTreePath` / `FolderTreeJobs`), Android screen refusal policy (`ScreenLimits`), notification secret redaction (`NotificationSecrets`), phone coordinate/swipe/key helpers, and GitHub release update verification.
- `:app` — Android application hosting `ScreenService` (`AccessibilityService`), `PhoneScreen`, `NotificationReader` (`NotificationListenerService`), `SafFolderTree`, `KeystoreTokenStore` (AES-256-GCM via `AndroidKeyStore`), `ScreenNotices`, the ported `Cellular/*.java` Shizuku call bridge, and a native Material 3 UI styled with the Front Office / Daybreak palette tokens from [DESIGN.md](../../DESIGN.md).

## Commands

```bash
# Pure JVM unit tests (no Android SDK required)
../../client/android/gradlew -p . :core:test --no-daemon

# Full Android build, license verification, and lint
../../client/android/gradlew -p . :core:test :app:verifyLicenses :app:assembleDebug :app:lintDebug --no-daemon
```
