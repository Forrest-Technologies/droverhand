# Live voice and avatar contract

This is the client-side reading of a live call for #1842. It starts from the shared baseline `2d9283c7` and follows the socket the server already speaks. It does not change that server, the shared HTTP transport, or a screen.

The checked behavior is executable:

```sh
node --test contracts/voice/protocol.test.mjs
```

Fixtures in [fixtures](fixtures) are generated from the server and client source. They contain sample identifiers only. No provider key, recording, or face image belongs here.

## Two boundaries

Authorization and platform audio are different steps.

| Step | What decides it | What it must not do |
| --- | --- | --- |
| Probe | `GET /api/spaces/{spaceId}/threads/{threadId}/call` without an upgrade. The same sign-in, membership, and conversation read as sending a message. A browser `Origin` must be this server. A native client sends no `Origin`. | Open a microphone, a loudspeaker, or a provider socket |
| Upgrade | Status 426 means the probe would have been allowed. The WebSocket uses the same path. Its query is below. | Treat a later microphone refusal as a failed login |
| Ready | The first `ready` text frame. | Send microphone audio before it |
| Platform audio | The host captures and plays PCM. Mute, echo guard, permission, and a missing device stay here. | Send a mute frame, a caption, or an authorization result |

A refusal before the upgrade is a problem whose title is the sentence to show. The status is 403 for another origin, 404 when the conversation cannot be read, 409 when the call is not ready (a paused or removed bot, a bot still working, no live model, no voice), and 502 when the provider refuses. Status 426 is the only probe result that continues. The microphone stays closed for every refusal, including 426, until `ready`.

A socket that fails after 426, and a microphone the host refuses after `ready`, leave the probe as an upgrade. The sentences for a missing, refused, or failed microphone are the host's. They are not problem titles from the call probe.

## Handshake

The current typed client always asks for binary avatar pictures and acknowledgements, and adds the face only when the person asked for video, the bot has a face, live faces are allowed, and reduced motion is off.

| Query | When |
| --- | --- |
| `avatar=1` | Start the provider face while the live model connects. The server waits for the slower of the two, then sends `ready`. |
| `video=narrow` | With `avatar=1`, cap pictures at 360 pixels on the long edge and 15 per second. Otherwise the cap is 720 and 25. |
| `vf=bin` | Avatar pictures are binary, not JSON. |
| `va=1` | The client will send `avatar_ack`. |

Order is `avatar`, then `video`, then `vf`, then `va`. A voice-only call is `vf=bin&va=1`.

Provider accounts are not opened on this socket. A space admin connects them over HTTP, and the response says `available` and `connected`. The key is never returned. The bot stores `simliFaceId` or `talkingAvatarId`. `liveFace` is set by the server when either id is present. See [provider-setup.json](fixtures/provider-setup.json). A member reads `GET /api/spaces/{spaceId}/threads/{threadId}/call/capabilities` for `{ "videoAvailable": boolean }` on a conversation they can see. That request names no provider, face, or key, and it does not ask the provider. `AllowLiveAvatars` off, which is the hosted preset, means `videoAvailable` is false and the client does not send `avatar=1`.

## Frames

Audio is 16-bit little-endian PCM, one channel, 24,000 samples a second. A 20 ms chunk is 960 bytes. The protocol accepts any smaller chunk. A client frame larger than 256 KB ends the call. A text command larger than 1 KB, or of an unknown type, is ignored by the server. The client stops reading an inbound frame larger than 1 MB and treats the call as disconnected.

Text is JSON with `type`. Null fields are omitted. Names are camel case, in this order: `type`, `model`, `voice`, `maxMinutes`, `text`, `jpeg`, `avatarAudioMs`, `avatarAnswer`, `message`, `reason`, `heardMs`, `frames`.

| Direction | Frame | Meaning |
| --- | --- | --- |
| Client to server | binary | Microphone PCM. The provider decides when the person has finished speaking. |
| Client to server | `interrupt` | The person talked over the bot. `heardMs` is how much of the answer was played. |
| Client to server | `hangup` | End the call. |
| Client to server | `video_on`, `video_off` | Open or close the provider face. The voice continues. Closing is not a pause. |
| Client to server | `avatar_ack` | `frames` is the count of pictures taken off the socket since the call began. |
| Server to client | `ready` | The call can listen. `model`, `voice`, and `maxMinutes` when the server has a limit. |
| Server to client | binary, not an avatar picture | The bot's voice, in the same PCM layout. |
| Server to client | binary avatar picture | Only when `vf=bin`. Eight-byte magic `44 52 56 46 00 01 FA CE`, one flag byte (`0x01` answer, `0x02` audio position), the JPEG length as a little-endian int32, an optional int64 answer, an optional int32 `audioMs`, then the JPEG. Any other flag bit, a non-positive length, or a length that does not fill the frame means the bytes are PCM. |
| Server to client | `avatar_frame` | The same picture as JSON, with base64 `jpeg`, for a client that did not ask for `vf=bin`. |
| Server to client | `person_started` | Stop playback now. |
| Server to client | `person_said`, `bot_saying`, `bot_said` | Captions. `bot_saying` appends, and after a `bot_said` it starts the next answer. `bot_said` is the whole answer. |
| Server to client | `avatar_stalled` | Pictures paused. The provider stream and the call stay open. |
| Server to client | `avatar_unavailable` | The face is gone. The voice continues. |
| Server to client | `failed` | A sentence to show. The call continues, and the sentence clears when speech resumes. |
| Server to client | `ended` | Last frame. `reason` is `hung_up`, `time_limit`, `provider`, or `server`. |

`avatarAnswer` is the one-based ordinal of the binary audio frame where that answer began. `avatarAudioMs` is the position in that answer. Neither is a wall-clock time.

The server keeps at most three acknowledged pictures in flight. A client may coalesce acknowledgements when each value is the latest cumulative count. Empty pictures are not frames.

A model that hands its work over does not send `person_started` and ignores `interrupt`. Audio already sent plays out. The client must not invent an interruption for that model.

## What the fixtures lock

| Fixture | Behavior |
| --- | --- |
| [connection](fixtures/connection.json) | 426, accept, `ready`, then the microphone opens. Playback can open when the socket is accepted. PCM plays. |
| [authorization](fixtures/authorization.json) | 403, 404, 409, and 502 open nothing. A failed socket and a refused microphone do not undo the upgrade. |
| [captions](fixtures/captions.json) | `person_said`, then `bot_saying` pieces, then `bot_said`. |
| [interruption](fixtures/interruption.json) | `person_started` flushes playback and sends `heardMs` in whole milliseconds, unless the answer has ended and at most 150 ms of it is unheard. Further audio and captions of an answer that has not ended are dropped until `person_said` or `bot_said`. After a whole answer nothing is dropped. |
| [mute](fixtures/mute.json) | Mute sends no frame and drops capture. Bot audio still plays. Without echo cancellation, capture is ignored for 600 ms after playback starts. |
| [end](fixtures/end.json) | `hangup`, then `ended`. Time limit and provider end close the ports. `failed` does not. Cancelling while connecting sends no `hangup`. |
| [disconnect](fixtures/disconnect.json) | The socket closes with reason `server`. There is no resume. |
| [audio-only-fallback](fixtures/audio-only-fallback.json) | Reduced motion, a disallowed policy, `avatar_unavailable`, a stall, and `video_off` all keep PCM playing. |
| [avatar-lifecycle](fixtures/avatar-lifecycle.json) | Narrow query, cumulative `avatar_ack`, a one-second hold, a four-second stall, restore, a JSON picture, and `video_on` after a voice call. |
| [provider-setup](fixtures/provider-setup.json) | HTTP setup. No key value. |

The provider sentence on a 502 probe is passed through. The fixture sentence is a stand-in, not a constant in the server.

## Client rules the session already applies

- Mute replaces the listening word only. Speaking stays speaking.
- The first sound of an answer, while a live picture is showing and nothing is playing, is held until a picture with `avatarAudioMs` or for 1,000 ms. Talking over the bot drops held sound instead of playing it. Losing or stalling the face plays it.
- Four seconds after the last shown picture, the face returns to the still picture and the voice continues. The next picture restores it. The server also sends `avatar_stalled` on that four-second gap, and `avatar_unavailable` if the first picture never arrives within 15 seconds or the provider session ends.
- `ready` is what opens the microphone. The server withholds it on a video call until the first picture or until it knows the face will not show one.

Lip-sync beyond that hold, the playback clock, and JPEG decode are host work. This session records the decisions and the byte layout. It does not decode a picture.

## Implementation slices

1. **This slice.** Protocol session, fixtures, and offline tests. No socket and no device.
2. **Host audio port.** Capture and playback of PCM16 mono at 24 kHz, `playedMs`, an echo-cancellation flag, permission sentences, reduced motion, and the narrow layout. The port never sees the probe.
3. **Socket binding.** Probe with the host's credentials, then the WebSocket on `upgrade`. Map binary and text onto `receive`. Map a close onto `disconnect`. Keep this beside the shared HTTP client. Do not put call frames in the screen, and do not fold them into the temporary gateway transport.
4. **Call surface.** Use `phase`, captions, `note`, and `face` (`still`, `live`, `stalled`). Layout and motion belong to the design work.
5. **Picture path.** Decode JPEG on the host. Acknowledge every picture taken off the socket. The server scales narrow video. The client does not resize the bytes.

## Not checked here

These still need a device or a live provider. Do not treat this contract as a substitute for them.

- Microphone permission, a missing device, and playback on iOS, Android, and a browser.
- A headset route, call volume, an incoming phone call, and backgrounding.
- The 600 ms echo guard measured on hardware that does not cancel echo.
- Reduced motion and a narrow layout against a running provider.
- Either live-avatar provider, including the 15 second first picture and a real stall.
- The handover model against its live service. The adapter was written from the published reference and has not been run there.
- A reverse proxy that buffers WebSocket binary frames.
- Reconnect. A lost socket ends the call. A new call is a new probe.

## Integration

Keep this tree on the shared baseline until that baseline merges, then retarget to `develop`. The session in [protocol.mjs](protocol.mjs) is the handoff. A later client can port it behind the host port. Screens stay viewers. The server files and the shared request adapter stay as they are.
