# Apple sharing host and share extension

Wave 53 owns inbound review staging, outbound system share-out, and this standalone packaging helper. In-app review screens stay on the shared React client. Operating-system share sheets stay system UI.

Default `tools/build.sh`, `package-testflight.sh`, and `package-catalyst.sh` compile `Sharing/*.mm` with the other self-registering modules. They do not embed `Share.appex` or apply App Group entitlements.

## What this directory holds

| Path | Role |
| --- | --- |
| `DroverShareStore.*` | Bounded App Group inbox and unique outgoing copies |
| `DroverSharing.mm` | Self-registering `DroverSharing` module: take, cancel, reset, read, write, system share sheet |
| `../ShareExtension/` | Nonvisual share extension. It copies text and files into the App Group and completes |
| `Sharing*.entitlements` | Opt-in App Group files. They are not applied to default builds |
| `package.sh` | Builds an unsigned extension into an already built `.app` |
| `verify.py` | Unsigned layout checks. Refuses provisioning profiles and team identifiers |
| `check.sh` | Offline store tests and compiles for iOS, simulator, and Mac Catalyst |

Limits match the Android contract: 10 files, 10 MB each, 32 MB total, 32,768 characters of text. Shared addresses stay text. The extension never fetches a URL. File names are display text, never a path.

A share that arrives while signed out is discarded. The host asks the person to sign in and share again. Review stays local until the person adds the share to a draft.

## Wave 52 integration

Keep common packaging on Wave 52. After that work lands, add only this glue:

1. Keep the `Sharing/*.mm` compile glob in `tools/build.sh`, `tools/package-testflight.sh`, and `tools/package-catalyst.sh`. `DroverSharing.mm` needs UIKit and UniformTypeIdentifiers, which those scripts already link. Do not add `ShareExtension/` to those globs.

2. Leave `Info.plist`, `Info.production.plist`, `Simulator.entitlements`, and `Release.entitlements` unchanged until a signed build can carry an App Group.

3. After an unsigned app exists, package the extension only when sharing is opted in:

```sh
./Sharing/package.sh "build/ios-arm64/DroverHand Dev.app" ios-arm64
python3 Sharing/verify.py "build/ios-arm64/DroverHand Dev.app" --require-extension --require-unsigned
```

Catalyst uses `Contents/PlugIns`. The helper detects that layout.

4. Signed distribution, later and outside this wave, needs:

- App Group `group.ai.droverhand.client` on the host and `ai.droverhand.client.Share`
- Nested extension signing before the app is signed
- The opt-in entitlements in this directory merged with the existing Keychain entitlements

Do not add those signing steps here. Do not put App Group entitlements on the ad-hoc simulator signature; macOS refuses restricted entitlements there.

5. `index.apple.js` registers `createAppleSharing` when `NativeModules.DroverSharing.takeShare` exists. Share-out works from the host module. Share-in needs the opt-in extension, App Group, and a signed container.

## Checks

```sh
./Sharing/check.sh
python3 Sharing/verify.py --source-defaults
```

These checks do not launch a device or simulator.
