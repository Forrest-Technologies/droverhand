# DroverHand Android host (shared React client)

This directory owns the Android native host for [#1840](https://github.com/Forrest-Technologies/droverhand/issues/1840). It hosts the shared React screens from `client/src/` using React Native 0.88.2 with Hermes and pure-Kotlin Android platform bindings (`DroverModule`).

## Current mode

While [#1839](https://github.com/Forrest-Technologies/droverhand/issues/1839) delivers the shared TypeScript HTTP client, `client/index.android.js` registers an isolated deterministic fixture transport (`client/src/androidFixtureTransport.ts`) via `configureTransport`.

- All sample data is visibly labeled as sample data.
- Secure storage (`AndroidKeyStore` AES-256-GCM, fail-closed to `sessionOnly` in-memory mode), Storage Access Framework file picking (`ACTION_OPEN_DOCUMENT`), hardware keyboard shortcuts (`Ctrl/Meta+Enter`, `Escape`), back navigation (`BackHandler` LIFO stack + predictive back), system bar contrast, IME/cutout insets, and foldable `WindowInfoTracker` posture tracking run against real Android APIs.
- Application ID is `com.forresttechnologies.drover.client.dev` so debug installs stay side-by-side with the shipped client (`com.forresttechnologies.drover.client`) per [ADR 0053](../../docs/adr/0053-shared-react-client.md).

## Prerequisites

- **Node.js 26** and **npm** (with `npm ci --ignore-scripts --no-audit --no-fund` run in `client/`).
- **JDK 21** (`JAVA_HOME` pointing to OpenJDK 21).
- **Android SDK** (`ANDROID_HOME`) with:
  - `platforms;android-37` (`compileSdk = 37`, `targetSdk = 36`, `minSdk = 24`)
  - `build-tools;37.0.0`
- **NDK / CMake**: not required for the current pure-Kotlin Android bindings because `com.facebook.react:react-android:0.88.2` and `com.facebook.hermes:hermes-android:260318099.0.5` ship prebuilt native binaries.

## Pinned tooling and licenses

- Gradle wrapper: `9.4.1` (SHA-256 verified in `gradle/wrapper/gradle-wrapper.properties`).
- Android Gradle Plugin: `9.2.1` (`gradle/libs.versions.toml`).
- Runtime Maven artifacts: `com.facebook.react:react-android:0.88.2`, `com.facebook.hermes:hermes-android:260318099.0.5`, `androidx.activity:activity-ktx:1.10.1`, `androidx.appcompat:appcompat:1.7.0`, `androidx.core:core-ktx:1.16.0`, `androidx.window:window:1.5.1`.
- Unit test runner: `org.testng:testng:7.11.0` (Apache-2.0).
- Every build bundles `client/index.android.js` through `client/bundle.cjs`, checking reachable JS packages against `licenses/allowed.json`.
- `./gradlew :app:verifyAndroidDependencyLicenses` checks resolved Maven POM licenses (walking parent POMs) against `licenses/allowed.json`.
- Bundled C++ components inside prebuilt `react-android` / `hermes-android` AARs (such as Boost, LLVM support, Dragonbox, dtoa, and ZIP) and transitive `com.parse.bolts:bolts-tasks:1.4.0` (pulled in by Fresco inside `react-android`, whose 1.4.0 tag carries BSD-3-Clause plus Facebook's legacy `PATENTS` file) remain subject to maintainer review under [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836); this debug host grants no release or license exceptions. Pass `-Pdrover.strictLicenses=true` to fail on any pending `#1836` item.

## Build and test

From `client/`:

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm run check
```

From `client/android/`:

```sh
./gradlew :app:testDebugUnitTest :app:verifyAndroidDependencyLicenses :app:assembleDebug
```

Debug APK output: `client/android/app/build/outputs/apk/debug/app-debug.apk`.

To connect a debug build to a live Metro server instead of the embedded asset bundle, pass `-Pdrover.useMetro=true`.

## Remaining integration work

1. **Shared transport (#1839)**: Replace `createAndroidFixtureTransport(...)` in `client/index.android.js` with the shared TypeScript HTTP/SSE client once `#1839` lands, passing `createAndroidSecureStorage()` and `pickAndroidFile` from `client/src/bridge.android.ts` as its host adapters.
2. **Device and emulator verification**: Install `app-debug.apk` on narrow phone and unfolded foldable targets (light and dark, TalkBack / keyboard navigation) to visually verify shared screens, IME resize, back navigation, SAF picker, secure storage across restart, and authenticated server smoke tests once `#1839` is wired.
3. **Maintainer license review (#1836)**: Complete Android-target notice and native library inspection for `react-android` and `hermes-android` before any distribution or release work.
