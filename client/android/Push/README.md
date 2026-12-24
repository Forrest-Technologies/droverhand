# Android push registration for the shared React client

Host registration for [#1856](https://github.com/Forrest-Technologies/droverhand/issues/1856) under [ADR 0054](../../../docs/adr/0054-expo-push-is-an-opt-in-channel-for-independent-servers.md). The shared client keeps using the person's own DroverHand server. This directory documents the Android live-entry adapter and the native `DroverPush` module. It does not send notifications, store publisher keys, or change signing.

## Selected path

The custom Android host pins React Native 0.88.2 and prebuilt artifacts. It does not use Expo autolinking or the `expo` package. `expo-notifications` is therefore not installed. The host adds one library for this slice, `com.google.firebase:firebase-messaging` 26.0.3 (Apache-2.0, exact version, no BoM). It does not apply the Google Services Gradle plugin and reads no `google-services.json`: the plugin would generate string resources from a credential file that has to sit in the source tree, and the opt-in rule below needs the values to come from the environment instead.

The live entry takes these steps.

1. Stay unconfigured unless the build carries a complete release push configuration.
2. Ask for notification permission only when the person turns notifications on.
3. Read an FCM registration token through the native `DroverPush` module.
4. Exchange that token for an Expo push token at the endpoint used by the [Expo SDK implementation](https://github.com/expo/expo/blob/main/packages/expo-notifications/src/getExpoPushTokenAsync.ts) `https://exp.host/--/api/v2/push/getExpoPushToken`, using the same body `expo-notifications` sends: `type` (`fcm`), `deviceId`, `development`, `appId`, `deviceToken`, and `projectId`.
5. Leave delivery, receipts, and server subscription to the shared push lifecycle and the server channel.

The direct token exchange depends on the SDK wire format. Recheck it on SDK upgrades and verify registration on a device with Firebase before release. Offline tests never call Expo or FCM.

## What this host does today

JavaScript lives in `client/src/androidPush.ts`. The live entry in `client/index.android.js` binds `DroverPush`, passes `androidPushOptions` into `createAndroidEntryTransport`, and starts `startAndroidPush` after the transport is configured. Launch does not prompt, register, or call `enableNotifications`. The labeled sample debug build does not bind push.

Native code is in `app/src/main/java/com/forresttechnologies/drover/react/`:

| File | Job |
| --- | --- |
| `PushConfig.kt` | Parses the five build values. Anything missing, malformed, or mismatched is unconfigured. Pure, unit tested. |
| `PushWake.kt` | Reduces a notification payload to a short `kind`. Also names the permission state. Pure, unit tested. |
| `PushWakeHub.kt` | Holds the cold-start tap and routes wake and rotation events. Pure, unit tested. |
| `PushFirebase.kt` | The only file that calls Firebase: builds the `FirebaseApp` from `FirebaseOptions`, reads the token. |
| `PushDeviceStore.kt` | The per-install device id and whether the person was ever asked for permission. |
| `DroverPushModule.kt` | The `DroverPush` bridge module. |
| `DroverMessagingService.kt` | The `FirebaseMessagingService`: token rotation and wake messages. |

`DroverPush` behaves like the Apple module:

- `projectId` is a constant read from the build. A missing, empty, or malformed value is `""`, and `androidExpoProjectId` passes that on, so `enableNotifications`, restore sync, and rotation do not prompt, read a token, or call Expo.
- `status` reports `available` only when the build is configured and the `FirebaseApp` started. It also reports `permission` (`granted`, `denied`, or `undetermined`), `applicationId` (the package name), a random per-install `deviceId`, and `development` (true for a debug build). It never prompts.
- `requestPermission` is the only place `POST_NOTIFICATIONS` is requested, and only on Android 13 and later with notifications off. Earlier releases have no prompt. The manifest declares the permission (Firebase's own manifest also adds it); declaring it asks for nothing.
- `registerRemote` refuses until notifications are on, then returns `{ type: 'android', deviceToken, applicationId, deviceId, development }`. Token generation is off at launch (`firebase_messaging_auto_init_enabled` is `false` in the manifest). After the first successful registration the host turns FCM auto-init on, so FCM can keep the token fresh and report rotation; a device that never registered never starts it.
- `droverPushWake` carries `{ kind }` and nothing else. `droverPushRotated` carries an empty body.
- `pendingWake` and `clearPendingWake` hold one cold-start tap.

The Firebase auto-initialising provider is removed from the manifest, and analytics collection is off. `DroverApplication` creates the default `FirebaseApp` only when the build is configured. On any other build `PushFirebase.initialize` returns at once and no Firebase code runs.

A wake message is read for its `kind` only (directly, or inside the JSON string Expo carries under `body`). A message with no valid `kind` is dropped. Both delivery paths keep the inbox current without posting an alert while the activity is resumed. In the background the service shows a local notification from the message's title and text, bounded and stripped of control characters, with a generic fallback. A tap opens `MainActivity` with the `kind`; the activity hands it to `PushWakeHub`, which delivers it live or keeps it as the pending wake, and JavaScript then refreshes the inbox through the signed-in session. Payload URLs, thread ids, and other targets are ignored at every step.

## Release configuration

Push is opt-in for the release build type only. Supply all five values, or none:

| Environment variable | `client/android/push.properties` key | Value |
| --- | --- | --- |
| `DROVER_ANDROID_PUSH_EXPO_PROJECT_ID` | `expoProjectId` | The Expo project UUID. |
| `DROVER_ANDROID_PUSH_FIREBASE_APP_ID` | `firebaseAppId` | The Firebase Android app id, `1:<sender id>:android:<hex>`. |
| `DROVER_ANDROID_PUSH_FIREBASE_API_KEY` | `firebaseApiKey` | The Firebase Android API key (`AIza` and 35 more characters). |
| `DROVER_ANDROID_PUSH_FIREBASE_PROJECT_ID` | `firebaseProjectId` | The Firebase project id. |
| `DROVER_ANDROID_PUSH_FIREBASE_SENDER_ID` | `firebaseSenderId` | The numeric Firebase sender id (project number). |

`push.properties` is gitignored, as is `keystore.properties`. Do not commit it. A value in the file and the same field in the environment must agree. Gradle runs `tools/android_push_config.py` only when `push.properties` exists or a `DROVER_ANDROID_PUSH_*` variable is set, so a default build needs no extra tooling. The build fails, with a message that names the field and never repeats a value, when:

- some but not all five values are present
- a value is malformed, or looks like a token or private key
- the app id and the sender id name different Firebase projects
- a `DROVER_ANDROID_PUSH_*` variable is spelled wrong
- `push.properties` has an unknown or repeated key

With no input the build is exactly the default: empty `BuildConfig` push fields, no `FirebaseApp`, push reports unavailable. The debug application id `com.forresttechnologies.drover.client.dev` is never configured; it does not read these values.

```sh
DROVER_ANDROID_PUSH_EXPO_PROJECT_ID=… \
DROVER_ANDROID_PUSH_FIREBASE_APP_ID=… \
DROVER_ANDROID_PUSH_FIREBASE_API_KEY=… \
DROVER_ANDROID_PUSH_FIREBASE_PROJECT_ID=… \
DROVER_ANDROID_PUSH_FIREBASE_SENDER_ID=… \
./gradlew :app:bundleRelease -Pdrover.versionCode=1 -Pdrover.versionName=0.1.0
```

`tools/verify-release.py --app-build app/build` checks the built release `BuildConfig`: the push fields are either all empty or a complete valid set, and it reports `pushConfigured`.

## Project UUID

The Expo project id is a UUID, not a secret. Do not commit a live UUID. Do not put a Firebase key, Expo access token, `google-services.json`, or other credential in the repository. The Firebase Android API key is not a credential that grants server access, but it is kept out of the tree with the rest.

## Account setup a signed build still needs

These steps need the publisher's accounts. This change does not perform them.

1. A Firebase project with an Android app for `ai.droverhand.client`. Its app id, API key, project id, and sender id are the four Firebase values above.
2. An Expo account and project, whose UUID is the fifth value.
3. An FCM V1 service account uploaded to that Expo project so Expo can deliver to Android. Self-hosted DroverHand servers then send to Expo; they do not hold the Firebase key.
4. A signed device or store build of `ai.droverhand.client`. The unsigned development host and the debug id cannot receive FCM.
5. Maintainer review of the Google Play services licenses that `firebase-messaging` pulls in ([license decisions](../../../docs/architecture/android-license-decisions.md#firebase-cloud-messaging-1856)), and a regenerated release audit inventory.

The Apple host documents its own account setup in [client/apple/Push/README.md](../../apple/Push/README.md).

## Not verified

On-device delivery has not been verified: it needs a signed build with real Firebase and Expo configuration. Unverified assumptions to check first on a device are the exact FCM message shape Expo sends (the `kind` is read from either a top-level data key or the JSON in `body`), that `getToken` works while auto-init is off, and notification display on Android 13 and later after the permission prompt.

## Verify

From `client/`:

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm run typecheck
node --test tests/androidPush.test.mjs tests/androidLiveEntry.test.mjs tests/push-actions.test.mjs
python3 android/tools/test-push-config.py
```

From `client/android/`, with the Android SDK installed:

```sh
./gradlew :app:testDebugUnitTest :app:verifyAndroidDependencyLicenses :app:assembleDebug :app:assembleRelease
```

The JavaScript checks use fake FCM, Expo, and wake ports. None of these checks prompt, contact Firebase or Expo, launch an emulator, or sign an app.
