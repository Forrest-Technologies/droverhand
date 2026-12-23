# Live call lifecycle

The shared call session for #1848 powers the [conversation call screen](../ConversationCall.tsx) through the Apple, Android and browser live transports. The pilot entry still uses `pilotRequest` and has no call binding.

A host asks for a call. This module probes, opens the socket, and drives the host's microphone, loudspeaker, and face. The screen reads `view()` and sends mute, video, hangup, and close. It does not see frames.

The behavior is the voice contract in [contracts/voice/README.md](../../../contracts/voice/README.md). `node --test tests/call-lifecycle.test.mjs` replays those fixtures through this module. Do not change the contract from here.

## What the host wires

One call is one `createLiveCall`. Create another after the first ends. There is no resume.

```ts
import { createLiveCall, browserCallSocket, sameCallScope } from './call/index.ts'

const captured = {
    origin: session.origin,
    spaceId: session.spaceId,
    threadId,
    accountId: session.person.userId,
    generation: session.generation,
}

const call = createLiveCall({
    askVideo: personWantsFace,
    scope: {
        origin: captured.origin,
        accountId: captured.accountId,
        spaceId: captured.spaceId,
        threadId: captured.threadId,
        mode: 'browser',
        head: 'browser',
        bearer: () => null,
        cookie: () => null,
        current: () => sameCallScope(session, captured, threadId),
    },
    connect: (url) => browserCallSocket(url),
    microphone,
    speaker,
    avatar,
})

await call.start()
```

`start` resolves when the probe has been refused, the socket could not open, or the socket is accepted and reading. Read `view()` after it. `whenProbed` resolves earlier, once the probe is classified and before the socket opens, so a refusal never waits on a socket.

| `view()` | What the screen shows |
| --- | --- |
| `phase` | `idle`, `connecting`, `listening`, `muted`, `thinking`, `speaking`, `ended`, `not-started` |
| `problem` | The sentence for a refusal, a failed socket, a microphone the host refused, or the end of the call |
| `note` | The face is missing or stalled, while the voice continues |
| `face` | `still`, `live`, or `stalled` |
| `personWords`, `botWords` | Captions. `bot_saying` appends, and after a `bot_said` it starts the next answer. `bot_said` replaces them with the whole answer |
| `audio.muted` | Mute is on. It changes the listening word to `muted` and does not send a frame |

Mute, a missing face, and a stalled face leave the bot's voice playing. `failed` does not end the call. The sentence clears when speech resumes.

## Probe, then socket

The probe is `GET /api/spaces/{spaceId}/threads/{threadId}/call` with no upgrade and no query. Only status 426 continues. The microphone and the loudspeaker stay closed for every other status, including while the probe is in flight.

The path is built from the scope's space and thread. The bearer or cookie is whatever `scope.bearer()` and `scope.cookie()` return at probe time.

| Host | Probe | Socket |
| --- | --- | --- |
| Browser | `credentials: 'include'`. No `Authorization`, no `Cookie` header, no antiforgery header. The page is same-origin, so the browser sends the session cookie and `Origin`. | `browserCallSocket`. It cannot set a bearer. |
| Device | `credentials: 'omit'`. `Authorization: Bearer` when `bearer()` returns a token. If it returns null, the `Cookie` header from `cookie()`. Do not set `Origin`. | The host's `connect(url, scope)`. Add the bearer there. Do not send `Origin`. |

426 is not a failure. The shared `sendHttp` helper treats every non-2xx as a failure, so this probe does not use it. Do not fold call frames into that helper or into `pilotRequest`.

A refusal's `problem` is the problem title. 403, 404, 409, and 502 are `refusalKind` `forbidden`, `not-found`, `not-ready`, and `provider`. A socket that fails after 426 keeps `authorization: 'upgrade'` and says `The call could not be connected. Try again.` A microphone refusal after `ready` also keeps the upgrade. It is not a failed login.

The socket URL is the same path. `http` becomes `ws` and `https` becomes `wss`. The query is always `vf=bin&va=1`, and, when a face is actually requested, `avatar=1` before that. A narrow layout adds `video=narrow` between them. The module asks for a face only when `askVideo` is set, the avatar port offers one, live faces are allowed, and reduced motion is off.

`current()` is checked before the probe, after the bearer is read, and again before the socket opens. Return false from it when the account, origin, space, or thread changes. Access-token refresh must leave it true. `sameCallScope` compares `session.generation`, which moves on sign-in, sign-out, server change, and space change, and does not move on refresh. When the scope is no longer current, the module closes the ports and does not open a socket. No audio is sent for the old scope.

## Host ports

The ports are silent until the module calls them. `open` on the microphone runs only after `ready`, and only when `availability` is `ok`. `open` on the speaker runs when the socket is accepted, which can be before `ready`. Playback can start then. The microphone cannot.

PCM is 16-bit little-endian, one channel, 24,000 samples a second (`limits` in `frames.ts`). Give `microphone.open` a callback and pass each chunk to it. Mute, the 600 ms echo guard, and a chunk larger than 256 KB drop the chunk. Nothing is sent for those. The echo guard runs only when `speaker.cancelsEcho` is false, starting when bot audio begins to play.

`speaker.enqueue` plays bot PCM. `speaker.flush` drops what has not been played, which is the interruption. `speaker.playedMs()` is how many milliseconds of bot audio have left the loudspeaker. It may accumulate for the whole call. The module reports the increase since the answer's first audio as `heardMs`, or since the answer before it played out when two follow each other. When the server has said the whole answer and no more than 150 ms of it are unheard, the person is answering rather than talking over the bot, so nothing is reported. Returning zero reports that the person heard nothing.

`speaker.close` and `microphone.close` release the devices and are safe to call more than once, including when `open` never ran. They run only when the call ends or an open fails. A native close can queue behind an open that is still in flight, so no other step, including `advance`, may close a device. `close` on the speaker stops playback.

`avatar.showLive` receives the JPEG bytes. This module does not decode them. `showStill` and `showStalled` are the other faces. Acknowledge happens when a picture is taken off the socket, before `showLive`. Empty pictures are not frames. A picture the module cannot decode is still acknowledged and is not shown.

Call `advance(milliseconds)` from the host clock about every 250 ms while the call is up. The first sound of an answer, while a live picture is showing and nothing is playing, is held until a picture carries `audioMs` or until 1,000 ms have been advanced. Talking over the bot drops held sound. Four seconds after the last picture, `advance` returns the face to stalled and the voice continues. The server also sends `avatar_stalled` and `avatar_unavailable`. Those apply even if the host clock is late. The 15 second wait for a first picture is the server's. This module does not time it.

`setVideo(true)` sends `video_on` after the socket is up when the port still offers a face. `setVideo(false)` sends `video_off`. The voice continues either way. Reduced motion and a disallowed policy ignore the request.

## Permission sentences

`microphone.availability` is `ok`, `permission`, `missing`, or `failed` before `start`. `open` may also return one of those three, or throw, if the grant fails while it is opening. The probe result stays an upgrade. `problem` is the sentence for `scope.head`:

| Head | Refusal |
| --- | --- |
| `browser` | Allow it for this site in the browser's site settings |
| `android` | Allow it for DroverHand in Android's settings, under Apps and Permissions |
| `apple` | Allow it for DroverHand in Settings, under Privacy and Microphone |
| `desktop` | Allow it for DroverHand in the system's privacy settings |

`missing` says the device has no microphone. `failed` says the microphone stopped working. The host owns the platform prompt. This module only records the result.

## Cleanup

| Call | Result |
| --- | --- |
| `hangup` while `connecting` | Ports and socket close. No `hangup` frame. Phase returns to `idle`. |
| `hangup` after `ready` | Sends `hangup` and keeps the ports until `ended` or the socket closes. |
| `close` while `connecting` | Same as hangup while connecting. |
| `close` after `ready` | Sends `hangup`, ends locally as `hung_up`, and closes the ports and the socket. |
| Socket closes with no `ended` | Ends as `server`. No `hangup` frame and no resume. |
| Inbound frame larger than 1 MB | Same as a lost socket. |
| `signal` aborted before the socket is accepted | Stops. No `hangup` frame. |

`ended` with `hung_up` leaves `problem` empty. `time_limit` and `provider` set their own sentences. A `problem` already showing is kept when the socket drops.

## Apple host ports

iOS and Mac Catalyst bind the three ports through [client/apple/Media](../../apple/Media/README.md) and `applePorts.ts`. Those files own permission, PCM, `playedMs`, interruption cleanup, JPEG decode, and the native avatar view. This session still decides mute, echo guard, acknowledgements, and hangup. Hardware checks are listed in that README.

`createAppleCall` in `client/src/appleCall.ts` is the host controller. It builds a session-scoped call, asks the Apple media ports, probes with `appleFetch`, and opens `DroverSocket` with the device bearer and no `Origin`. Live faces stay off unless the caller passes `liveFace: true` and `policyAllowsAvatar: true`.

The Apple development host registers typed actions on `createApiTransport`: `callStatus`, `startCall`, `muteCall`, `videoCall`, and `endCall`. Every action takes `{ account, space, thread }`. `startCall` also takes `video`, `muteCall` takes `muted`, and `videoCall` takes `on`. Each returns `{ available, videoAvailable, view }`. The screen polls `callStatus` while a call is active. `callStatus` never starts a call, never asks for the microphone, and never fetches capabilities. Only `startCall` does those. A host without Apple media ports returns `available: false`.

On explicit start, the host reads `GET /api/spaces/{spaceId}/threads/{threadId}/call/capabilities` with the signed-in session. Only HTTP 200 and JSON `{ "videoAvailable": true }` authorize a face. That literal also means the bot has a configured live face, so the host sets `liveFace` and `policyAllowsAvatar`. A missing route, timeout, 403, 404, or a body that is not that literal still starts audio and leaves `videoAvailable` false. The default start stays voice-only. After the call is up, `videoCall` turns the face on or off through the existing ports. Reduced motion and a rejected JPEG keep the still face. The host caches the start result for later `callStatus` polls and reads capabilities again on the next explicit start. Hangup, a space change, or a session reset during that GET cancels the start. The screen imports `LiveAvatar`; the Apple host Metro resolver maps that to `LiveAvatar.apple.tsx`. See [Apple media](../../apple/Media/README.md).

Hanging up, leaving the conversation or backgrounding the app ends the call. The screen releases a terminal call before retry. The host cancels pending starts when the person hangs up or changes spaces, even if microphone permission arrives later.

## Browser and Android host ports

Browser and Android follow the same capability gate as Apple. `callStatus` never fetches capabilities. Explicit `startCall` reads `GET .../call/capabilities`. Only a literal `videoAvailable: true` offers a face. Reduced motion, a missing decoder, or a rejected JPEG keeps the still face. A narrow layout adds `video=narrow`.

The browser publishes JPEG bytes through `subscribeBrowserAvatar` in `browserAvatar.ts`. A subscriber immediately receives the current picture, or `null` to clear. Stall, video off, hangup, and teardown publish `null`. Pictures with `audioMs` wait for `playedMs`, at most three wait, and a stalled playback clock or a picture more than a second ahead shows the newest frame.

Android decodes JPEG in `DroverVoice` and draws the latest picture on the registered `DroverLiveAvatar` view. The screen mounts that native view; this module does not.

## Remaining device checks

Do not treat the fixture run as a substitute for a device or a live provider.

- Microphone permission, a missing device, and playback on iOS, Android, and a browser.
- A headset route, call volume, an incoming phone call, and backgrounding.
- The 600 ms echo guard measured on hardware that does not cancel echo.
- Reduced motion and a narrow layout against a running provider.
- Either live-avatar provider, including the 15 second first picture and a real stall.
- JPEG decode, the playback clock, and lip-sync beyond the one-second hold.
- The handover model against its live service. This client does not invent an interruption. It interrupts only on `person_started`.
- A reverse proxy that buffers WebSocket binary frames.
- Reconnect. A lost socket ends the call. A new call is a new probe.
- Provider account setup. That stays on the HTTP routes in the voice contract. No key is read or sent here.
