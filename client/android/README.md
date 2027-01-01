# DroverHand Android host (shared React client)

This directory owns the Android native host for [#1840](https://github.com/Forrest-Technologies/droverhand/issues/1840). It hosts the shared React screens from `client/src/` using React Native 0.88.2 with Hermes and Kotlin Android platform bindings (`DroverModule`). `libappmodules.so` is the React Native entry point that registers core Java TurboModules.

## Current mode

`client/index.android.js` selects the transport once, at startup:

- **Debug default (labeled sample).** `drover.liveTransport=false`. The debug APK registers `createAndroidFixtureTransport` from `client/src/androidFixtureTransport.ts`. Sample data stays labeled as sample data, and this build does not open a server connection.
- **Debug opt-in live entry.** Pass `-Pdrover.liveTransport=true`. The same bundle registers `createApiTransport` from `client/src/actions.ts` with `mode: 'device'`, the Android secure-storage store, `createAndroidStreamingFetch`, `createAndroidAttachmentFetch`, `createAndroidFileOperations`, and the Android push ports from `client/src/androidPush.ts`. If the streaming adapter or attachment HTTP is missing, startup throws. It does not fall back to the sample fixture. Push stays unconfigured: a debug build never reads the push configuration.
- **Release.** A release APK or app bundle always sets live transport. Metro stays off. The sample fixture is not compiled into the release `BuildConfig`. Startup still fails closed when the streaming adapter is missing. Push uses the same live ports and stays unconfigured unless the build supplies the complete [release push configuration](#release-push-configuration).

The live entry uses `DroverSocket` and `DroverVoice` for calls. Starting a call can request microphone access. Signing in and checking call status never prompt. The host captures and plays 24 kHz mono audio. When capabilities authorize a face, `DroverVoice` decodes JPEG pictures into the registered `DroverLiveAvatar` view. Verify permission refusal, interruption, headset routing, live-avatar decode, and release of the microphone after hangup on a physical device.

Secure storage (`AndroidKeyStore` AES-256-GCM, fail-closed to `sessionOnly` in-memory mode), Storage Access Framework file picking (`ACTION_OPEN_DOCUMENT`), hardware keyboard shortcuts (`Ctrl/Meta+Enter`, `Escape`), back navigation (`BackHandler` LIFO stack + predictive back), system bar contrast, and foldable `WindowInfoTracker` posture tracking run against real Android APIs in both modes. The shared React Native `SafeAreaView` is a plain `View` on Android, so this host pads system bars, display cutouts, and the IME. Bottom padding is the larger of the navigation bar and the keyboard, which keeps the composer clear without stacking those insets. The sample transport still owns sample `attach`. The live transport turns a scoped picker result into a file handle, reads staged bytes in 64 KiB chunks, and sends upload bytes as Base64 so a UTF-8 body cannot rewrite them. A portrait pick asks for PNG, JPEG, or WebP.

The live networking adapter is `StreamingHttpClient` (OkHttp 4.9.2, the version already resolved by `react-android` 0.88.2). It streams the response body, cancels a blocked read, does not follow redirects, and does not keep a cookie jar. Each `Set-Cookie` header is returned on its own so the shared client can store it. Cookie and authorization values are not written into errors. JSON bodies stay UTF-8. File uploads send `bodyBase64` and keep the declared `Content-Length`.

Debug application ID is `com.forresttechnologies.drover.client.dev` so debug installs stay side-by-side with the shipped client (`com.forresttechnologies.drover.client`) per [ADR 0053](../../docs/adr/0053-shared-react-client.md). Release application ID is `ai.droverhand.client`, the identity approved for private Google Play internal testing of this React host. Cleartext HTTP stays disabled, including to loopback. A live session has to be an HTTPS origin the system trust store accepts.

## Prerequisites

- **Node.js 26** and **npm** (with `npm ci --ignore-scripts --no-audit --no-fund` run in `client/`).
- **JDK 21** (`JAVA_HOME` pointing to OpenJDK 21).
- **Android SDK** (`ANDROID_HOME`) with:
  - `platforms;android-37.0` (`compileSdk = 37`, `targetSdk = 36`, `minSdk = 24`)
  - `build-tools;37.0.0`
- **NDK 27.1.12297006** and **CMake 3.22.1**. The Kotlin bindings stay in `DroverModule`, but React Native 0.88 bridgeless startup loads `libappmodules.so` to register Java TurboModules such as `DeviceInfo`. Without that library the process abort on launch.

## Pinned tooling and licenses

- Gradle wrapper: `9.4.1` (SHA-256 verified in `gradle/wrapper/gradle-wrapper.properties`).
- Android Gradle Plugin: `9.2.1` (`gradle/libs.versions.toml`).
- Runtime Maven artifacts: `com.facebook.react:react-android:0.88.2`, `com.facebook.hermes:hermes-android:260318099.0.5`, `androidx.activity:activity-ktx:1.10.1`, `androidx.appcompat:appcompat:1.7.0`, `androidx.core:core-ktx:1.16.0`, `androidx.window:window:1.5.1`, `com.squareup.okhttp3:okhttp:4.9.2` (Apache-2.0; same version `react-android` already resolves), `com.google.firebase:firebase-messaging:26.0.3` (Apache-2.0; opt-in Expo push, see [Push/README.md](Push/README.md). Its Google Play services dependencies declare the Android Software Development Kit License and are pending maintainer review under #1856).
- Unit test runner: `org.testng:testng:7.11.0` (Apache-2.0).
- Every build bundles `client/index.android.js` through `client/bundle.cjs`, checking reachable JS packages against `licenses/allowed.json`.
- `./gradlew :app:verifyAndroidDependencyLicenses` checks resolved Maven POM licenses (walking parent POMs) against `licenses/allowed.json`.
- The C++ components inside the prebuilt AARs and their terms are listed in [notices/components.json](notices/components.json). Permissive terms need no approval and ship with their notices. The entries in [notices/pending-reviews.json](notices/pending-reviews.json), such as `com.parse.bolts:bolts-tasks:1.4.0` (pulled in by Fresco, BSD terms plus Facebook's `PATENTS` file), remain subject to maintainer review under [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836); this host grants no release or license exceptions. Pass `-Pdrover.strictLicenses=true` to fail on any pending `#1836` item.

## Build and test

From `client/`:

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm run check
python3 android/tools/test-packaging.py
python3 android/tools/test-push-config.py
python3 audit/test_native_notices.py
python3 android/tools/test-distribution.py
python3 android/tools/test-play-internal.py
python3 android/tools/test-notices.py
```

From `client/android/`:

```sh
./gradlew :app:testDebugUnitTest :app:verifyAndroidDependencyLicenses :app:assembleDebug
```

Debug APK output: `client/android/app/build/outputs/apk/debug/app-debug.apk`.

To connect a debug build to a live Metro server instead of the embedded asset bundle, pass `-Pdrover.useMetro=true`. Release ignores that property and never starts Metro.

To build the debug opt-in live entry instead of the labeled sample:

```sh
./gradlew :app:assembleDebug -Pdrover.liveTransport=true
```

## Release push configuration

Expo push is opt-in and applies to the release build type only. Supply all five values, or none, as environment variables or in the gitignored `client/android/push.properties`:

| Environment variable | `push.properties` key |
| --- | --- |
| `DROVER_ANDROID_PUSH_EXPO_PROJECT_ID` | `expoProjectId` |
| `DROVER_ANDROID_PUSH_FIREBASE_APP_ID` | `firebaseAppId` |
| `DROVER_ANDROID_PUSH_FIREBASE_API_KEY` | `firebaseApiKey` |
| `DROVER_ANDROID_PUSH_FIREBASE_PROJECT_ID` | `firebaseProjectId` |
| `DROVER_ANDROID_PUSH_FIREBASE_SENDER_ID` | `firebaseSenderId` |

A partial or malformed set fails the build. With none, the build is unchanged and push reports unavailable. The rules, formats, and the `FirebaseApp` setup are in [Push/README.md](Push/README.md). No `google-services.json` is used.

## Push-enabled internal test build

One script builds the signed, push-enabled release bundle for `ai.droverhand.client`: `client/android/tools/build-signed-aab.sh`. The Play internal testing workflow and a local builder run this same script, so the Gradle task (`:app:bundleRelease`), the push configuration check and the upload certificate check cannot drift. It stops at a verified signed bundle that is not approved for distribution. Uploading to Play is CI only, after the [distribution preflight](#private-google-play-internal-testing) passes.

The script fails closed. It refuses to run unless all five push values are present and well formed, the upload keystore opens with the given password, and the keystore certificate SHA-256 equals the expected one. After Gradle it checks that the bundle is a signed release for `ai.droverhand.client`, carries the push values and the requested version, and that its signature certificate SHA-256 matches again. No value is printed.

If Maven Central returns HTTP 429 while Gradle downloads a dependency, the script retries the same build once with two workers and Google's Maven Central mirror for both plugins and app dependencies. The retry uses the original version code and passes through all package checks. Other errors stop the build. The script never retries a Play upload.

### Run it in CI

The `android-play-internal` workflow runs automatically on every push to `develop`. It builds, signs and verifies the packages before authenticating to Google and uploading the bundle under the [Play internal policy](../../docs/architecture/05-dependencies.md#android-play-internal). The bundle is kept out of this public repository's workflow artifacts. The upload-key-signed APK and its checksum are the only build outputs that the job stores as an artifact (`direct-apk`, kept for 7 days). It is stored once the preflight passes, on manual runs too, even if the Play upload then fails. Start a manual run with `gh workflow run android-play-internal.yml --ref develop`. The GitHub-hosted job uses the `android-play-internal` environment and needs:

| Kind | Name | Used for |
| --- | --- | --- |
| Secret | `ANDROID_PLAY_UPLOAD_KEYSTORE_BASE64`, `ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD` | Upload key (PKCS12, alias `droverhand-play-upload`, key password equal to the store password) |
| Secret | `DROVER_ANDROID_PUSH_EXPO_PROJECT_ID`, `DROVER_ANDROID_PUSH_FIREBASE_APP_ID`, `DROVER_ANDROID_PUSH_FIREBASE_API_KEY`, `DROVER_ANDROID_PUSH_FIREBASE_PROJECT_ID`, `DROVER_ANDROID_PUSH_FIREBASE_SENDER_ID` | Release push configuration, all five |
| Variable | `ANDROID_PLAY_UPLOAD_CERT_SHA256` | Expected upload certificate fingerprint |
| Variable | `ANDROID_PLAY_WIF_PROVIDER`, `ANDROID_PLAY_SERVICE_ACCOUNT` | Workload Identity Federation. There is no JSON key |

The version code is the workflow run number plus the `version_code_offset` input (default 0), so it rises with every run. A run that the preflight stops still uses up its number. The version name is `0.1.0-internal.<code>`. Raise the offset on a manual run if Play already holds a higher code. Manual runs can choose `release_status` `draft` while Play Console has never published the app. Automatic runs and the manual default use `completed`. The upload discards the Play edit if the internal track already has an equal or higher version code. Keep the Play environment restricted to reviewed deployment branches.

### Public Android prerelease

After a successful push to `develop` reaches Play Internal, anyone can download every Android build of that merge from [GitHub Releases](https://github.com/Forrest-Technologies/droverhand/releases). Choose the matching `android-play-v0.1.0-internal.<code>` tag. Each release holds three APKs, each with a SHA-256 checksum file:

| Asset | What it is | Signed with |
| --- | --- | --- |
| `droverhand-direct-<code>.apk` | `ai.droverhand.client`, the release APK that the workflow built beside the bundle | The upload key |
| `droverhand-play-<code>.apk` | `ai.droverhand.client`, the universal APK that Google Play generated from that bundle | The Play app signing key |
| `droverhand-companion.apk` | The [companion](../../companion/android/README.md), `ai.droverhand.client.companion` | The DroverHand Android release key |

The direct APK and the Play APK are signed with different keys, so Android will not install one over the other. Stay with the one you installed, or uninstall it before switching. Installing the Play APK directly does not enroll you in the Play test. The companion installs beside either one. Manual workflow runs (`workflow_dispatch`) do not create public prereleases and do not build the companion. They still leave the direct APK as a 7-day workflow artifact.

The release is published only when all six files are present, every checksum matches, and each APK has the SHA-256 that its own build job reported (`tools/check-release-assets.sh`). If any of the three builds fails, no release is created for that merge. The companion job does not wait for the others: the same push refreshes the fixed [`companion` release](https://github.com/Forrest-Technologies/droverhand/releases/tag/companion) even when the per-merge prerelease is withheld. The companion has no separate release workflow to start by hand, and its version code is 3000 plus this workflow's run number. [ADR 0076](../../docs/adr/0076-the-direct-android-apk-is-signed-with-the-play-upload-key.md) records the signing choice and what it costs.

The workflow verifies the Play APK signature, package name and version code. It compares the full set of app signing fingerprints with the deployment and both hybrid certificates from Play Console. `tools/stage-direct-apk.sh` verifies that the direct APK's signing certificate equals `ANDROID_PLAY_UPLOAD_CERT_SHA256` before it is named and checksummed. When rotating keys, download the app signing certificates from Play Console and review their SHA-256 fingerprints in `tools/download-play-apk.sh` and its test fixture. If Play is still generating the APK, the companion build fails or GitHub publishing fails, use **Re-run failed jobs** on that run. It reruns only the failed jobs under the same run number, so the Play version code and the companion version stay the same. The direct APK is staged before the Play upload, so the build job can also be re-run if it failed before Play accepted the bundle. Once Play holds that version code, a second upload of it is refused; do not re-run the build job or all jobs then. The bundle, the keystores and the push configuration are never published.

### Build it locally

Requirements are those under Prerequisites, plus Python 3.9 or newer and `keytool` and `jarsigner` from the JDK. On Windows, run it from Git Bash with `JAVA_HOME` set. Inputs come only from environment variables or two gitignored files. Copy the examples and fill them in:

```sh
cd client/android
cp push.properties.example push.properties                  # the five DROVER_ANDROID_PUSH_* values
cp play-signing.properties.example play-signing.properties  # upload keystore, password, alias, certificate SHA-256
npm ci --prefix .. --ignore-scripts --no-audit --no-fund
DROVER_ANDROID_VERSION_CODE=42 tools/build-signed-aab.sh
```

Environment variables win over the files. The signing names are `ANDROID_PLAY_UPLOAD_KEYSTORE_FILE` (a path; CI passes `ANDROID_PLAY_UPLOAD_KEYSTORE_BASE64` instead), `ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD`, `ANDROID_PLAY_UPLOAD_KEY_ALIAS` (default `droverhand-play-upload`) and `ANDROID_PLAY_UPLOAD_CERT_SHA256`. `DROVER_ANDROID_VERSION_CODE` is required; `DROVER_ANDROID_VERSION_NAME` is optional. The result is `app/build/outputs/bundle/release/app-release.aab`. Never commit `push.properties`, `play-signing.properties` or a keystore. Only the `.example` files are tracked, and the build rejects their placeholders.

The same Gradle run also writes `app/build/outputs/apk/release/app-release.apk` for comparison with the bundle during preflight. In CI that file becomes the direct APK of the public prerelease. Tester distribution uses the reviewed `develop` workflow and the Play internal track.

## Private Google Play internal testing

The React client uses `ai.droverhand.client` in Google Play Console. The existing public listing uses `com.forresttechnologies.drover.client`. The [distribution policy](../../docs/architecture/05-dependencies.md#android-play-internal) covers both the private Play track and the public GitHub preview.

Set the Play Store icon under **Grow users → Store presence → Main store listing** using the [512 × 512 DroverHand app icon](../../assets/brandkit/02-app-icons/square/app-512.png). Android bundles already include the launcher icon from the brand kit.

After the internal release is available, copy the Google Play opt-in link from **Testing → Internal testing → Testers**. Open it with the Google account on the tester list, join the test, and follow the Play Store link to install. Internal-only releases are available through that link. [Google Play testing setup](https://support.google.com/googleplay/android-developer/answer/9845334)

Every debug and release build packages `THIRD-PARTY-NOTICES.txt` from the audit inventory, the resolved artifact LICENSE and NOTICE files, and the tagged upstream texts in `notices/`. A release build also writes a CycloneDX SBOM under `app/build/outputs/sbom/`. Play internal preflight verifies the signed bundle, its notices, native libraries, and SBOM. Unsigned local `assembleRelease` and `bundleRelease` stay available.

Version code and version name come from Gradle properties. Play requires a higher `versionCode` than any bundle already on the track.

```sh
./gradlew :app:bundleRelease \
  -Pdrover.versionCode=1 \
  -Pdrover.versionName=0.1.0
```

Unsigned output: `client/android/app/build/outputs/bundle/release/app-release.aab`. A release build with no upload-key configuration stays unsigned. It is never signed with the debug keystore.

Inspect the unsigned bundle:

```sh
python3 tools/verify-release.py \
  app/build/outputs/bundle/release/app-release.aab \
  --app-build app/build \
  --require-unsigned \
  --version-code 1 \
  --version-name 0.1.0 \
  --sbom app/build/outputs/sbom/drover-android-0.1.0-1.cdx.json
python3 tools/verify-release.py \
  app/build/outputs/apk/release/app-release-unsigned.apk \
  --app-build app/build \
  --require-unsigned \
  --version-code 1 \
  --version-name 0.1.0
python3 tools/preflight-distribution.py \
  --apk app/build/outputs/apk/release/app-release-unsigned.apk \
  --aab app/build/outputs/bundle/release/app-release.aab \
  --sbom app/build/outputs/sbom/drover-android-0.1.0-1.cdx.json \
  --version-code 1 \
  --version-name 0.1.0 \
  --require-unsigned
```

This invocation verifies an unsigned package locally. The Play workflow uses `--play-internal` with the signed bundle.

Upload signing is opt-in and reads only external configuration. Supply every value, or none:

| Gradle property | Environment variable |
| --- | --- |
| `drover.upload.storeFile` | `DROVER_UPLOAD_STORE_FILE` |
| `drover.upload.storePassword` | `DROVER_UPLOAD_STORE_PASSWORD` |
| `drover.upload.keyAlias` | `DROVER_UPLOAD_KEY_ALIAS` |
| `drover.upload.keyPassword` | `DROVER_UPLOAD_KEY_PASSWORD` |
| `drover.upload.storeType` (optional, default `PKCS12`) | `DROVER_UPLOAD_STORE_TYPE` |

The same keys may live in a gitignored `client/android/keystore.properties`. Do not commit a keystore, password, or `keystore.properties`. A partial set fails the build. Passwords on the command line are visible to other processes; prefer the environment or the gitignored file.

```sh
DROVER_UPLOAD_STORE_FILE=/absolute/path/to/upload.p12 \
DROVER_UPLOAD_STORE_PASSWORD=… \
DROVER_UPLOAD_KEY_ALIAS=… \
DROVER_UPLOAD_KEY_PASSWORD=… \
./gradlew :app:bundleRelease \
  -Pdrover.versionCode=1 \
  -Pdrover.versionName=0.1.0
```

Then verify with `--require-signed` instead of `--require-unsigned`. Play App Signing and the first Internal testing upload stay with the maintainer who holds the upload key.

## Remaining integration work

The shared client maps sign-in, account appearance, inbox, live signals, opening a conversation, message history, drafts, read status, sending, cancellation and run replay. The Android host supplies storage and streaming HTTP. See `client/src/actions.ts` for the current action list.

1. **Themes and pictures.** Startup loads Daybreak locally before sign-in. Extension themes still need integration. The live entry uses scoped picture downloads.
2. **Cold start.** The shared client restores the last authenticated origin from secure storage before resuming. Check persistence across a process restart on the device.
3. **File picker.** `pickAndroidFile` is on the bridge. The sample transport still calls it for sample `attach` and `choosePortrait`. The live entry supplies `files` and binary attachment HTTP. The shared client routes `choosePortrait` and `picture` through these ports. Device verification of the picker, staged reads, and binary upload is still open.
4. **Session-only storage.** When secure storage reports `sessionOnly`, the device store's `set` fails so the shared session marks the refresh token volatile. The value is not written.
5. **Cleartext.** The network security config refuses cleartext, including loopback. The shared origin parser allows `http://localhost` for a local server; this host cannot use that until a debug-only localhost exception is added. Do not turn on cleartext for every host.
6. **Device and emulator verification**: Install a debug or internal-testing build on narrow phone and unfolded foldable targets (light and dark, TalkBack / keyboard navigation) to visually verify shared screens, IME resize, back navigation, SAF picker, secure storage across restart, and an authenticated HTTPS smoke test of the live entry.
7. **Android Expo push / Firebase.** The release inventory includes Firebase and its transitive dependencies. The Google Play services licenses behind `firebase-messaging` need maintainer review. On-device push verification needs a signed build with publisher Firebase and Expo values. See [Push/README.md](Push/README.md).
8. **Maintainer license review (#1836).** The [Play Internal testing policy](../../docs/architecture/05-dependencies.md#android-play-internal) describes the current Android distribution scope. Review changed dependencies or terms through the standard dependency review process.
9. **Play Console**: Confirm Play App Signing for `ai.droverhand.client` and verify the first signed release appears under Internal testing.


## Native component notices

This software is based in part on the work of the Independent JPEG Group.
See the [IJG terms](notices/texts/ijg-README) and [notice inventory](notices/manifest.json).

### Lucent conversion routines

```text
/****************************************************************
 *
 * The author of this software is David M. Gay.
 *
 * Copyright (c) 1991, 2000, 2001 by Lucent Technologies.
 *
 * Permission to use, copy, modify, and distribute this software for any
 * purpose without fee is hereby granted, provided that this entire notice
 * is included in all copies of any software which is or includes a copy
 * or modification of this software and in all copies of the supporting
 * documentation for such software.
 *
 * THIS SOFTWARE IS BEING PROVIDED "AS IS", WITHOUT ANY EXPRESS OR IMPLIED
 * WARRANTY.  IN PARTICULAR, NEITHER THE AUTHOR NOR LUCENT MAKES ANY
 * REPRESENTATION OR WARRANTY OF ANY KIND CONCERNING THE MERCHANTABILITY
 * OF THIS SOFTWARE OR ITS FITNESS FOR ANY PARTICULAR PURPOSE.
 *
 ***************************************************************/
/****************************************************************
 *
 * The author of this software is David M. Gay.
 *
 * Copyright (c) 1991, 1996 by Lucent Technologies.
 *
 * Permission to use, copy, modify, and distribute this software for any
 * purpose without fee is hereby granted, provided that this entire notice
 * is included in all copies of any software which is or includes a copy
 * or modification of this software and in all copies of the supporting
 * documentation for such software.
 *
 * THIS SOFTWARE IS BEING PROVIDED "AS IS", WITHOUT ANY EXPRESS OR IMPLIED
 * WARRANTY.  IN PARTICULAR, NEITHER THE AUTHOR NOR LUCENT MAKES ANY
 * REPRESENTATION OR WARRANTY OF ANY KIND CONCERNING THE MERCHANTABILITY
 * OF THIS SOFTWARE OR ITS FITNESS FOR ANY PARTICULAR PURPOSE.
 *
 ***************************************************************/
```
