# Apple push registration for the shared React client

Host registration for [#1856](https://github.com/Forrest-Technologies/droverhand/issues/1856). The shared client keeps using the person's own DroverHand server. This directory only obtains an Apple device token after an explicit permission request. It does not send notifications, store publisher keys, or change signing.

## Selected path

Expo SDK 58 documents `expo-notifications` on React Native 0.88. That package is not a supported install on this host:

- The Apple host compiles against the pinned React Native 0.88.2 and Hermes xcframeworks. It has no CocoaPods, no Expo autolinking, and no `expo` package.
- `expo-notifications` requires `expo`, Expo modules, and `npx pod-install`. Installing that stack would replace the custom host.
- React Native 0.88.2 still contains `PushNotificationIOS` sources as a separate `React-RCTPushNotification` pod. Those objects are not in the prebuilt `React.xcframework` this host links. The leftover headers cannot register for remote notifications.
- Adding `expo`, `expo-notifications`, or `@react-native-community/push-notification-ios` would be an unreviewed package and would break the current unsigned development build.

The custom host takes these steps.

1. Ask for notification permission only when the person turns notifications on.
2. Register with Apple Push Notification service through `UserNotifications` and `UIApplication`.
3. Exchange the APNs token for an Expo push token at the endpoint used by the [Expo SDK implementation](https://github.com/expo/expo/blob/main/packages/expo-notifications/src/getExpoPushTokenAsync.ts) `https://exp.host/--/api/v2/push/getExpoPushToken`, using the same body `expo-notifications` sends: `type`, `deviceId`, `development`, `appId`, `deviceToken`, and `projectId`.
4. Supply a new random installation UUID with `NSUUID` when the shared client has no saved one. The client stores the UUID in Keychain and registers the Expo token and UUID with the server.

After a denial, **Open notification settings** opens the system notification page, falling back to the app’s settings page. Return to the app within two minutes to continue. The client verifies permission again before requesting a token. A timeout or account change requires a new attempt.

The direct token exchange depends on the SDK wire format. Recheck it on SDK upgrades and verify registration on a signed device before release. Offline tests never call Expo.

## What this host does today

`DroverPushModule.mm` self-registers as `DroverPush`. The host compiles every `Push/*.mm` file and forwards APNs callbacks from `Host.mm`. Launch installs the notification-center delegate so a tap can be recorded, but it does not prompt and does not call `registerForRemoteNotifications`. A tap keeps the kind and an optional opaque wake reference. The [notification service](../RELEASE.md#iphone-notification-service) can use that reference while the app is closed. JavaScript then refreshes the inbox through the signed-in session. A Mac Catalyst run-status notice uses the identifier `drover.run-status`. That tap opens the app and is not recorded as a wake.

On iOS, `status` checks the profile and executable entitlements. When both are absent on a physical device, the production bundle identifier and valid packaged Expo project UUID indicate a push-enabled distribution build. Signing verifies production APNs before upload. Actual registration still requires user permission and an APNs token. Development builds stay disabled:

- Simulator entitlements stay the Keychain group only. Adding `aps-environment` would change signing.
- Device builds stay unsigned and carry no provisioning profile.
- Mac Catalyst development builds stay without push entitlements. For a release, set both `DROVER_APPLE_EXPO_PROJECT_ID` and `DROVER_APPLE_APS_ENVIRONMENT=production` throughout packaging, signing and verification. Catalyst ignores the local TestFlight properties file. The Developer ID profile must authorize `com.apple.developer.aps-environment` in production. The app checks its signed entitlement at runtime.

To verify a signed Mac build, use a server with `AllowExpoPush` enabled. Turn on notifications in Settings, allow the system request and trigger a notification from another session while the app is in the background. Check that tapping the notification refreshes the signed-in inbox. Repeat with the app closed. Turn notifications off and confirm that further pushes stop. Local run notices are separate.

Until a later signed build carries the Push Notifications capability, `available` is false and permission is not requested. The app still builds and runs.

JavaScript binds the module from `client/index.apple.js`. The live entry passes `applePushOptions` into `createAppleEntryTransport` and starts `startApplePush` after the transport is configured. Launch does not prompt, register, or call `enableNotifications`.

## Project UUID

The Expo project id is a UUID, not a secret. This development host leaves it unset:

- `DroverPush.constantsToExport` reads `DroverExpoProjectId` from `Info.plist`.
- A missing, empty, or malformed value becomes `""`.
- `index.apple.js` passes that value to `bindExpoNative`.
- An empty or malformed project id keeps Expo push unconfigured. `enableNotifications`, restore sync, and rotation do not prompt, read a token, or call Expo.

A later signed published build sets `DroverExpoProjectId` to that build's Expo project UUID. Do not commit a live UUID into this development host. Do not put an Apple key, Expo access token, or other credential in the plist.

The unsigned TestFlight packager keeps the same default. Production UUID and profile entitlements are opt-in through `DROVER_APPLE_EXPO_PROJECT_ID` and `DROVER_APPLE_APS_ENVIRONMENT=production`, or the gitignored `client/apple/push.production.properties` file. Supply both, or neither. When a provisioning profile path is set, packaging checks that the profile names `ai.droverhand.client`, `aps-environment=production`, and a Keychain group that covers that identity. Exact commands are in [../RELEASE.md](../RELEASE.md).

## Account setup a signed build still needs

These steps need the publisher's accounts. This change does not perform them.

1. A paid Apple Developer account, an App ID for the published bundle, and the Push Notifications capability.
2. An Apple Push Notifications authentication key (`.p8`), key id, and team id. Keep the key out of the repository.
3. An Expo account and project. The project id is a UUID, not a secret, but it is absent from this development host on purpose.
4. Upload the APNs key to that Expo project so Expo can deliver to Apple. Self-hosted DroverHand servers then send to Expo; they do not hold the Apple key.
5. A signed device or store build of the published identifier. The current `ai.droverhand.client.dev` unsigned host cannot receive APNs.

Android has its own native module and opt-in configuration, documented in [client/android/Push/README.md](../../android/Push/README.md). This directory does not change Android files.

## Verify

From `client/`:

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm run typecheck
node --test tests/expoNative.test.mjs tests/appleHost.test.mjs
apple/Push/check.sh
```

`check.sh` runs native unit checks and compiles the module for iOS, the iOS simulator, and Mac Catalyst. It does not prompt, contact APNs or Expo, launch a simulator, or sign an app.
