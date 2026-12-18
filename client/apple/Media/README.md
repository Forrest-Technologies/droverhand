# Apple call media ports

Host bindings for [#1853](https://github.com/Forrest-Technologies/droverhand/issues/1853). These files capture and play 16-bit little-endian mono PCM at 24 kHz, keep `playedMs`, decode avatar JPEGs, and report permission, reduced motion, and a narrow layout. Mute, the 600 ms echo guard, avatar acknowledgements, and hangup stay in the [shared call session](../../src/call/README.md).

The modules self-register with React Native as `DroverMedia` and `DroverAvatarView`. [#1850](https://github.com/Forrest-Technologies/droverhand/issues/1850) owns the app shell and `Info.plist`. Do not change production registration until #1844 parity checks.

## Frameworks

Link these system frameworks. No third-party audio or image library is used.

| Framework | Use |
| --- | --- |
| `AVFAudio` / `AVFoundation` | Session, engine, voice processing, capture conversion, playback |
| `AudioToolbox` | Render callback types |
| `ImageIO` | JPEG decode |
| `CoreGraphics` | Decoded avatar image |
| `UIKit` | Reduced motion, Catalyst window width, avatar view |
| `Foundation` | Data, notifications, locks |

React Native headers are a compile input from the host, not files in this directory.

## Usage keys for #1850

Add these to the host `Info.plist`. This slice does not edit that file.

| Key | Value |
| --- | --- |
| `NSMicrophoneUsageDescription` | `Use the microphone to talk to a bot on a call.` |

Mac Catalyst uses the same microphone key. No camera key is required: live faces arrive as JPEG bytes on the call socket.

If a later host keeps a call alive off-screen, that host adds `UIBackgroundModes` `audio`. This slice does not.

## Compile the sources into the host

Add every `.h` and `.mm` file in this directory to the iOS and Mac Catalyst targets:

- `DroverPcm.h`
- `DroverPlayback.h` / `DroverPlayback.mm`
- `DroverCapture.h` / `DroverCapture.mm`
- `DroverAvatar.h` / `DroverAvatar.mm`
- `DroverAudioGraph.h` / `DroverAudioGraph.mm`
- `DroverMediaModule.mm`
- `DroverAvatarView.mm`

Use Objective-C++ with ARC. Minimum OS is iOS 17, matching the React Native Apple host. `RCT_EXPORT_MODULE` registers both modules when those translation units are linked. No extra package list is required.

## JavaScript wiring

Create the ports after the native modules exist, then pass them to `createLiveCall`. Do not register the call on `pilotRequest` or `createApiTransport`.

```ts
import { NativeEventEmitter, NativeModules } from 'react-native'
import { createLiveCall } from '../../src/call/index.ts'
import { bindAppleMediaNative, createAppleCallPorts } from '../../src/call/applePorts.ts'

const media = NativeModules.DroverMedia
const native = bindAppleMediaNative(media, new NativeEventEmitter(media))
const ports = await createAppleCallPorts(native, {
    offersVideo: bot.liveFace === true,
    policyAllowsAvatar: liveFacesAllowed,
})

const call = createLiveCall({
    scope: { ...scope, mode: 'device', head: 'apple' },
    connect,
    microphone: ports.microphone,
    speaker: ports.speaker,
    avatar: ports.avatar,
    askVideo: personWantsFace,
})
```

Mount `DroverAvatarView` where the call surface shows the face. The view reads the latest decoded picture from the native store. `showStill` and `showStalled` hide that picture so the screen can keep the bot's usual look.

`createAppleCallPorts` asks for the microphone when permission is undetermined. `microphone.open` still runs only after `ready`. Playback may open when the socket is accepted.

| Port field | Apple source |
| --- | --- |
| `microphone.availability` | Record permission, or `missing` when the session has no input |
| `speaker.cancelsEcho` | Voice processing on the shared play-and-record graph |
| `speaker.playedMs()` | Samples that have left the loudspeaker, delayed by output latency |
| `speaker.flush()` | Drops queued bot audio. The shared session calls this on `person_started` |
| `avatar.reducedMotion` | `UIAccessibilityIsReduceMotionEnabled` |
| `avatar.narrow` | Always true on iPhone and iPad. On Mac Catalyst, true when the window is narrower than 560 px |

When voice processing cannot start, capture fails and the shared session reports that the microphone stopped working. Apple's production client treats the device as echo-cancelling; the 600 ms guard remains the fallback if a host reports `cancelsEcho: false`.

An audio-session interruption pauses the engine. If the system says the session should resume, the graph starts again. `close` on either port is safe more than once, including when `open` never ran.

Reduced motion, a disallowed live-face policy, or a JPEG the decoder rejects keeps the call on the still face. The voice continues.

## Offline checks

From `client/apple/Media`:

```sh
./compile.sh
```

That builds and runs `MediaCoreTests` on macOS without opening a microphone, then compiles the core and audio graph for the iOS simulator, an iOS device, and Mac Catalyst. To compile the React Native modules as well, set `DROVER_RN_SDK` to a React Native Apple SDK root that contains `core/React.xcframework`.

From `client/`:

```sh
node --test tests/apple-call-ports.test.mjs
```

## Hardware checks this slice does not run

Do not treat the offline run as a substitute for a device.

- The system microphone prompt, a denied grant, and Settings → Privacy and Microphone.
- Playback through the loudspeaker, a headset, and a route change.
- An incoming phone call or another app taking the audio session, then resume.
- Voice processing and the 600 ms echo guard on hardware that does not cancel echo.
- Reduced motion and a narrow Catalyst window against a running provider.
- JPEG lip-sync against either live-avatar provider.
- Backgrounding, lock screen, and a Bluetooth route.
- Mac Catalyst microphone permission in System Settings.
