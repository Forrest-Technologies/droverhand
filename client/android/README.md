# DroverHand Android host (shared React client)

This directory owns the Android native host for [#1840](https://github.com/Forrest-Technologies/droverhand/issues/1840). It hosts the shared React screens from `client/src/` using React Native 0.88.2 with Hermes and pure-Kotlin Android platform bindings (`DroverModule`).

## Current mode

`client/index.android.js` selects the transport once, at startup:

- **Default (labeled sample).** `drover.liveTransport=false`. The debug APK registers `createAndroidFixtureTransport` from `client/src/androidFixtureTransport.ts`. Sample data stays labeled as sample data, and this build does not open a server connection.
- **Opt-in live entry.** Pass `-Pdrover.liveTransport=true`. The same bundle registers `createApiTransport` from `client/src/actions.ts` with `mode: 'device'`, the Android secure-storage store, and `createAndroidStreamingFetch`. If that streaming adapter is missing, startup throws. It does not fall back to the sample fixture.

Secure storage (`AndroidKeyStore` AES-256-GCM, fail-closed to `sessionOnly` in-memory mode), Storage Access Framework file picking (`ACTION_OPEN_DOCUMENT`), hardware keyboard shortcuts (`Ctrl/Meta+Enter`, `Escape`), back navigation (`BackHandler` LIFO stack + predictive back), system bar contrast, IME/cutout insets, and foldable `WindowInfoTracker` posture tracking run against real Android APIs in both modes. The file picker is invoked by the sample transport. The live transport does not invent an `attach` action; the picker stays on the bridge for the shared action map.

The live networking adapter is `StreamingHttpClient` (OkHttp 4.9.2, the version already resolved by `react-android` 0.88.2). It streams the response body, cancels a blocked read, does not follow redirects, and does not keep a cookie jar. Each `Set-Cookie` header is returned on its own so the shared client can store it. Cookie and authorization values are not written into errors.

Application ID is `com.forresttechnologies.drover.client.dev` so debug installs stay side-by-side with the shipped client (`com.forresttechnologies.drover.client`) per [ADR 0053](../../docs/adr/0053-shared-react-client.md). Cleartext HTTP stays disabled, including to loopback. A live session has to be an HTTPS origin the system trust store accepts.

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
- Runtime Maven artifacts: `com.facebook.react:react-android:0.88.2`, `com.facebook.hermes:hermes-android:260318099.0.5`, `androidx.activity:activity-ktx:1.10.1`, `androidx.appcompat:appcompat:1.7.0`, `androidx.core:core-ktx:1.16.0`, `androidx.window:window:1.5.1`, `com.squareup.okhttp3:okhttp:4.9.2` (Apache-2.0; same version `react-android` already resolves).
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

To build the opt-in live entry instead of the labeled sample:

```sh
./gradlew :app:assembleDebug -Pdrover.liveTransport=true
```

## Remaining integration work

The shared screens call these actions on the way into a conversation. `createApiTransport` currently maps `address`, `login`, `logout`, `resume`, `bots`, `history`, `send`, `stop`, `watch`, and `unwatch`. The Android head does not add the missing names; that mapping belongs in the shared client.

1. **Startup actions still unmapped.** `themes` runs before sign-in (the screen catches the failure and keeps the default palette). After sign-in, `appearance` is caught and the screen says account settings could not be read. The chats tab loads `bots` and `inbox` together, so the unmapped `inbox` call fails the whole load. `signals` (live inbox) and `picture` (avatars) are also unmapped. Opening a conversation needs `open`, which is unmapped, so `history` and `watch` are not reached from the screen.
2. **No saved origin on a cold start.** `address` returns the shared client's in-memory origin, which is null until `login` binds one. The refresh token is stored by that client under `drover.native.refresh:<origin>/`. The head does not remember the origin itself. `resume` therefore does not run until the shared client restores the last origin.
3. **File picker.** `pickAndroidFile` is on the bridge and the sample transport calls it for `attach` and `choosePortrait`. The shared action map does not call it, and the head does not implement those actions.
4. **Session-only storage.** When secure storage reports `sessionOnly`, the device store's `set` fails so the shared session marks the refresh token volatile. The value is not written.
5. **Cleartext.** The network security config refuses cleartext, including loopback. The shared origin parser allows `http://localhost` for a local server; this host cannot use that until a debug-only localhost exception is added. Do not turn on cleartext for every host.
6. **Device and emulator verification**: Install `app-debug.apk` on narrow phone and unfolded foldable targets (light and dark, TalkBack / keyboard navigation) to visually verify shared screens, IME resize, back navigation, SAF picker, secure storage across restart, and an authenticated HTTPS smoke test of the live entry.
7. **Maintainer license review (#1836)**: Complete Android-target notice and native library inspection for `react-android` and `hermes-android` before any distribution or release work. `okhttp` 4.9.2 is Apache-2.0 and is already on the React Native classpath; this host now calls it directly. No release exception is granted.
