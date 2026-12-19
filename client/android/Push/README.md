# Android push registration for the shared React client

Host registration for [#1856](https://github.com/Forrest-Technologies/droverhand/issues/1856). The shared client keeps using the person's own DroverHand server. This directory documents the Android live-entry adapter. It does not send notifications, store publisher keys, or change signing.

## Selected path

The custom Android host pins React Native 0.88.2 and prebuilt artifacts. It does not use Expo autolinking or the `expo` package. `expo-notifications` is therefore not installed, and this slice adds no Firebase, Google Services, or other unreviewed package.

The live entry takes these steps.

1. Stay unconfigured unless the host supplies an Expo project UUID.
2. Ask for notification permission only when the person turns notifications on.
3. Read an FCM device token through the injected token port.
4. Exchange that token for an Expo push token at the endpoint used by the [Expo SDK implementation](https://github.com/expo/expo/blob/main/packages/expo-notifications/src/getExpoPushTokenAsync.ts) `https://exp.host/--/api/v2/push/getExpoPushToken`, using the same body `expo-notifications` sends: `type` (`fcm`), `deviceId`, `development`, `appId`, `deviceToken`, and `projectId`.
5. Leave delivery, receipts, and server subscription to the shared push lifecycle and the server channel.

The direct token exchange depends on the SDK wire format. Recheck it on SDK upgrades and verify registration on a device with Firebase before release. Offline tests never call Expo or FCM.

## What this host does today

JavaScript lives in `client/src/androidPush.ts`. The live entry in `client/index.android.js` binds `DroverPush` when that native module is present, passes `androidPushOptions` into `createAndroidEntryTransport`, and starts `startAndroidPush` after the transport is configured. Launch does not prompt, register, or call `enableNotifications`.

The labeled sample debug build does not bind push.

The current Android development host has no `DroverPush` module, no Expo project UUID, and no Firebase configuration:

- `androidExpoProjectId` reads `projectId` from the native module constants.
- A missing, empty, or malformed value becomes `""`.
- An empty or malformed project id keeps Expo push unconfigured. `enableNotifications`, restore sync, and rotation do not prompt, read a token, or call Expo.
- Token exchange uses the Android streaming HTTP adapter with redirects refused and credentials omitted. It does not fall back to React Native fetch.

Until a later host supplies Firebase and a native FCM port, registration reports unavailable. The app still builds and runs.

A tap or rotation event is routed only as a generic wake. JavaScript then refreshes the inbox through the signed-in session. Payload URLs, thread ids, and other targets are ignored.

## Project UUID

The Expo project id is a UUID, not a secret. This development host leaves it unset. Do not commit a live UUID into this development host. Do not put a Firebase key, Expo access token, `google-services.json`, or other credential in the repository.

A later published build sets the native `DroverPush` `projectId` constant to that build's Expo project UUID.

## Native Firebase needs that remain

These steps need the publisher's accounts and a later Gradle change. This change does not perform them, and it does not run a Gradle build.

1. A Firebase project for the published Android application ids (`com.forresttechnologies.drover.client.dev` for debug, `ai.droverhand.client` for release).
2. `google-services.json` for those application ids, supplied outside the repository. Do not commit it.
3. The Google Services Gradle plugin and Firebase Cloud Messaging, after a license review of the exact versions. This host currently has neither.
4. An FCM V1 service account uploaded to the same Expo project so Expo can deliver to Android. Self-hosted DroverHand servers then send to Expo; they do not hold the Firebase key.
5. A native `DroverPush` module that:
   - exports `projectId` from explicit host configuration
   - reports `available` only when FCM is present
   - requests `POST_NOTIFICATIONS` only from `requestPermission`
   - returns `{ type: 'android', deviceToken, applicationId, deviceId, development }` from `registerRemote`
   - emits `droverPushWake` with `{ kind }` only, and `droverPushRotated` when FCM rotates the token
   - records a cold-start tap in `pendingWake` / `clearPendingWake`
6. Manifest permission and a messaging service for notification taps. Launch must still not prompt.
7. A signed device or store build. The current unsigned development host cannot receive FCM.

The Apple host documents its own remaining account setup in [client/apple/Push/README.md](../../apple/Push/README.md). This directory does not change Apple files.

## Verify

From `client/`:

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm run typecheck
node --test tests/androidPush.test.mjs tests/androidLiveEntry.test.mjs tests/push-actions.test.mjs
```

These checks use fake FCM, Expo, and wake ports. They do not prompt, contact Firebase or Expo, run Gradle, launch an emulator, or sign an app.
