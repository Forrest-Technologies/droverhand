# Browser static web build

This is the opt-in static web build for the shared React `App` on the bridge-free browser transport from #1844. It is not part of `npm test` or `npm run check`, and it does not change native defaults or shipping workflows.

The live browser entry is `index.browser.js`. It mounts the shared `App` into a page root, keeps requests on the page origin, and uses the page file picker and download save.

## Offline Crew and reading checks

After the static build, run `node client/browser/desktopReading.mjs` from the repository root. Set `DROVER_READING_SHOTS` to a directory to capture Crew and the conversation at 360, 1280 and 2000 pixels in dark, light and black. The sample exercises touch and keyboard navigation, rendered contrast, tool history, inline emphasis and saved sidebar width without a live account.

## Static build

From the repository root, with Node 26 and the client packages installed:

```sh
npm ci --prefix client --ignore-scripts --no-audit --no-fund
npm run browser --prefix client
```

That writes `client/dist/browser/index.html`, `app.js`, `boot.js`, `service-worker.js`, `manifest.webmanifest`, the branded icons, and `manifest.json`. Pass `--out` after `node client/browser/build.mjs` to choose another directory.

The build installs the pinned scratch packages in [scratch/package-lock.json](scratch/package-lock.json): `react@19.3.0`, `react-dom@19.3.0`, and `react-native-web@0.21.2`. It checks those package licenses against `licenses/allowed.json` before bundling. The bundle uses the client's existing `react@19.3.0`. Metro runs with one worker. The scratch packages stay out of `client/package.json`.

Serve the output from the same origin as the API. The page expects `/boot.js`, `/app.js`, and a `#root` element. `/boot.js` registers `/service-worker.js` with scope `/` and never reloads the page. A waiting worker takes over only after `postMessage({ type: 'SKIP_WAITING' })`. The worker stores the static shell and never stores `/api`, `/health`, or `/preview` answers. The build appends `client/browser/pushWorker.js` to that same worker. Settings → Notifications checks server setup before offering opt-in. A production host still has to send the server content security policy.

## Screen addresses

The browser opens `/chats/{threadId}` in the current signed-in space. Choose **Chat settings** then **Export** to copy that address. A link cannot select a server or a space. The browser keeps the path through sign-in and discards queries and fragments. Opening a legacy main chat uses the signed-in inbox and never creates a missing conversation.

The other workspace paths start with `/projects`, `/knowledge`, `/crew`, `/skills`, `/connections`, `/computers` and `/settings`. Old `/connections/skills` bookmarks open `/skills`. Serve the same entry document for screen requests, including the [legacy paths](../src/screenRoutes.ts). An old summary or activity link opens its conversation. Message anchors, individual activity runs, the retired gallery and native share intake have no browser destination of their own.

After the static build, run `node client/browser/screenNavigation.mjs` from the repository root. Set `DROVER_NAV_SHOTS` to a directory to capture the sample screens. The proof intercepts document and API requests in Chromium, including denied and pending requests. It checks client navigation independently of the server's route fallback and worker.

## Workspace and reading checks

Run these from the repository root after the static build. Each command uses labeled sample data.

```sh
DROVER_NAV_SHOTS="$PWD/artifacts/navigation" node client/browser/screenNavigation.mjs
DROVER_READING_SHOTS="$PWD/artifacts/reading" node client/browser/desktopReading.mjs
DROVER_TOOL_SHOTS="$PWD/artifacts/tools" node client/browser/toolCallDetails.mjs
```

The standalone checks use the default appearance at 360, 820 and 1280 px in dark and light. They also exercise saved Daybreak preferences. Reading includes 2000 px and black mode, checks the actual text and column geometry, expands repeated tool calls and opens a message by touch and keyboard. Navigation checks workspace destinations, shared authors, legacy links, Back and Forward, unsaved changes and denied reads. Omit the environment variables to run without writing images. See the [workspace checklist](../../docs/ux/quiet-workspace.md).

## Memory and models

```sh
DROVER_MEMORY_SHOTS="$PWD/artifacts/memory" node client/browser/memory.mjs
```

Run it after the static build. At 360 and 1280 px, in dark and light, it checks the notes for every bot and for one bot, what does not fit, the search and the file, bringing notes in from a text and a file, the memory service in its two states, the context ring with its parts and `Shorten now`, the conversation summary, and [the model picker](modelPicker.mjs) in the bot editor, in a conversation and on Connections. It also prints how long a list of 2,000 models takes to open and to search. It passes or fails on what is drawn and never on that time.

## Knowledge pages and search by meaning

```sh
DROVER_SKILL_SHOTS="$PWD/artifacts/knowledge" node client/browser/knowledge.mjs
```

Run it after the static build. [A sample server](knowledgeHost.mjs) keeps two bases in memory and answers as the real routes do. At 360 and 1280 px, in dark and light, the check covers the tree by keyboard, a page and its links, the search, the form with its refusals, a page that another person changed or removed, approving, removing, the history with Undo, a copy, an import from an archive and a folder, the links as a drawing and as a list, sharing, and the loading, empty, failed and gone states. It also covers a link to a page in a reply, the line of a search of past conversations, the lines about the search index in the bot editor and in Status, `Makes embeddings`, and the base of a project.

## Search every conversation

```sh
DROVER_SEARCH_SHOTS="$PWD/artifacts/search" node client/browser/search.mjs
```

Run it after the static build. It uses the sample server of the find check with searches, recent searches and projects on top. At 360 and 1280 px, in dark and light, it covers results while a person types with one search at a time, the sections and `Show more`, every row by arrow keys, the filters with a project and their chips, Tab through all of it, nothing found with and without filters and `Clear filters`, a refusal, a space whose older messages are still being indexed, the recent searches with a failed removal and `Show all`, a switch to another space, signing out and in again, a message that opens with find on its words, a project file that is there and one that is gone, and Escape. It fails when a word that was searched for is in the address or in the browser's storage.

## Find in a conversation

```sh
DROVER_FIND_SHOTS="$PWD/artifacts/find" node client/browser/find.mjs
node client/browser/findBench.mjs
```

The first command checks find at 360 and 1280 px in dark and light: the browser's find keys, stepping, options, matches in code, tables, closed tool calls and closed delegated work, earlier messages, focus, spoken words, and how much a refresh reads after an old link. The second prints how long find takes over a sample conversation of 2,000 messages. It passes or fails on match counts and never on time. The last measured numbers are in the [client manual](../../docs/architecture/18-native-client.md#find-in-a-conversation).

## Rendering proof

The Chromium rendering proof is a separate local check. It consumes this static build, serves it under the server content security policy, and drives a labeled sample sign-in and chat:

```sh
node client/browser/run.mjs
```

Run `node client/browser/run.mjs --first-run` to exercise just account setup, connecting a model, creating the lead bot, the optional computer and sending an edited starter job through a sample reply. The same check runs in the full suite.

Run `node client/browser/run.mjs --front-office` for the same suite with the loopback account set to Front Office. Each independent fixture keeps its own saved preferences. Set `DROVER_PROOF_DIR` for rich reply captures and `DROVER_CHARACTER_SHOTS` for the editor and character round trip.

The proof also exercises the Message actions keyboard and context menu, Crew’s tool grants, tool discovery and space-wide review, stale writes, project and status refresh, and PDF page turns. The fixtures hold responses to inspect pending decisions and recovery. The page counter accepts touch in addition to the existing page buttons. Those touch checks run with both motion preferences in the browser.

Playwright is loaded from `DROVER_PLAYWRIGHT` or the cached Playwright package (`~/.nuget/packages/microsoft.playwright`). Chromium comes from `PLAYWRIGHT_CHROMIUM_EXECUTABLE` or the Playwright browser cache (`ms-playwright/chromium-*`). The proof starts its own loopback sample server, generates its sample password and cookie values, and removes the temporary directory when it finishes.

## Live Python API browser smoke

The live Chromium smoke tests the same opt-in static web build served directly by a disposable Python API (`NativeClient__Path`), backed by a disposable isolated loopback PostgreSQL container (the `compose.yaml` digest), one worker (`Runs__Workers=1`), and the loopback sample model from `client/integration/model.mjs`:

```sh
node client/browser/live.mjs
```

It runs the Python API and worker using `backend/.venv/bin/python` (or `DROVER_SMOKE_PYTHON`) when available, and otherwise builds a disposable `Dockerfile --target server` container image for the run and removes it during cleanup. Every resource is bound to loopback on free ports and removed on pass, failure, `SIGINT`, or `SIGTERM`. It never touches port `8080`, live containers, or real credentials.

What the live Chromium smoke checks:

1. The Python API serves `/` (`index.html`) and `/app.js` with `backend/drover/http.py`'s content security policy (`frame-src 'none'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, and `Cache-Control: no-cache, no-store`, with zero CSP or page errors.
2. Cold `/api/session` returns 401 and renders the login form; a rejected sign-in shows an alert without leaking the password; valid browser sign-in sets `HttpOnly`+`Secure` `__Host-Drover.Session`, `__Host-Drover.Known`, and `__Host-Drover.Antiforgery` cookies hidden from `document.cookie`, rotates `XSRF-TOKEN`, never calls `/api/native/session`, and stores no password or session cookie in web storage.
3. Sending a chat message streams the reply over SSE through the disposable Python API, single worker, and loopback sample model.
4. Reloading the chat address restores the signed-in session from the `HttpOnly` cookie and loads persisted messages from PostgreSQL without selecting the bot again.
5. Exporting the conversation as Markdown downloads a real `.md` file in Chromium containing both the sent message and the streamed reply.
6. Creating a project, uploading a labeled sample file through Chromium’s filechooser over HTTP/1.1 (`POST /api/spaces/{spaceId}/projects/{projectId}/files`), confirming stored bytes, and reloading to confirm project and file persistence.
7. Signing out clears `__Host-Drover.Session`, returns to the login screen, and keeps the browser signed out across reload.

## What the rendering proof checks

1. The Metro web bundle of `index.browser.js` does not include the managed gateway and does not use `eval`.
2. The page is served with the Python server’s default content security policy with no preview origin.
3. Sign-in shows accessible names `Email address`, `Password`, and `Sign in` at 1280 px and 360 px, in dark and light.
4. A rejected sample sign-in shows the error. Retrying with the keyboard as `Sample 1844` opens the sample bot chat.
5. Clicking Send and pressing Control+Enter each produce a labeled sample reply.
6. At 360 and 1280 px, both the email field and chat composer stay visible, their text color changes with the system color scheme, and the page fits horizontally.
7. With the viewport reduced to 360 × 375 px and to 360 × 240 px for a sign-in retry, the focused field and action stay visible. The check tests the button center before clicking can scroll it into view. It also checks the sample chat title for clipping.
8. Settings → Notifications reports that mobile push is unavailable on this host. Escape returns focus to the Notifications row.
9. [Workspace settings](workspaceSettings.mjs) covers extension theme preview, scoped storage and removal, policy and health permissions, and space fallback edits, retries and conflicts. It uses pointer and keyboard input in both color schemes at both widths.
10. [Skills](skills.mjs) covers reaching the library from chat and Crew, returning to a chat draft, the old bookmark, loading, empty, failed and member states, writing, refusing, downloading and removing a skill, the switches in the bot editor and their limit, and the `@` list in the composer by keyboard and touch, in both color schemes at both widths. It also runs [the import](skillImport.mjs), from the link to a skill that a bot still lacks tools for, and [the proposals](skillProposals.mjs), in a call that waits and after a review, each with its refusals and an answer given on another device. All of them share [one sample server](skillHost.mjs). Run `node client/browser/skills.mjs` alone after the static build, and set `DROVER_SKILL_SHOTS` to a directory to save the screens.
11. [Memory and models](memory.mjs) covers what the section above lists, in both color schemes at both widths.
12. [Knowledge](knowledge.mjs) covers what its section above lists, in both color schemes at both widths.
13. [Overnight changes](dreams.mjs) covers what a bot tidied at night, in its main conversation: the line, each kind of change, the way to the message behind a new entry, applying, a refusal, undoing, discarding, entries edited since, a closed one, a failed read, and the initiative setting, in both color schemes at both widths.
14. [A computer at work](liveScreen.mjs) covers what the conversation shows while a bot uses a person's computer: the words of a step, its picture, a tall picture of a phone, a plan in progress, and a step without a picture, in both color schemes at both widths.
15. [Live cards](liveCards.mjs) covers a choices card that arrives before the reply text: the card stays hidden until the reply starts, then draws its waiting controls below the formatted reply, and history replaces it with the answerable card. Run `node client/browser/liveCards.mjs` after the static build.

The sample server is a labeled fixture for this proof. The reduced viewport checks layout only. A native keyboard still needs a device or simulator check.

## Voice calls

A call starts only when requested. The page uses the signed-in session on the same origin and asks for microphone access after the call is ready. Use HTTPS or localhost. Capture uses ScriptProcessorNode and playback uses scheduled audio buffers. Calls start with audio. When the server authorizes a live avatar and reduced motion is off, choose **Avatar** in the expanded call to see the bot. This never requests camera access. The compact call shows the portrait. Leaving the page ends the call.

The Chromium voice integration proof exercises the same static web build under `backend/drover/http.py`'s content security policy against a disposable same-origin loopback sample API, synthetic RFC 6455 WebSocket voice frames, and Chromium's fake audio capture device only (no real microphone, provider keys, external calls, or Docker):

```sh
node client/browser/voice.mjs
```

What the Chromium voice integration proof checks:

1. Explicit start: opening the signed-in chat makes zero capabilities, call probe, WebSocket, `getUserMedia`, or `AudioContext` calls.
2. Pre-upgrade refusal (`409`) shows the server problem title without opening a WebSocket, speaker, or microphone.
3. Permission denial (`NotAllowedError`) waits until `ready`, shows the browser site-settings sentence, and closes the WebSocket and Web Audio contexts.
4. Cancelling while connecting closes the WebSocket and speaker without sending `hangup` or prompting for the microphone.
5. Granted calls stream non-silent 24 kHz mono PCM16 frames from Chromium's fake audio device after `ready`, stay silent while muted without sending a `mute` frame, schedule synthetic bot PCM16 playback with real `AudioContext.currentTime` progress, send `interrupt` with mid-answer `heardMs` on `person_started`, drop stale post-interrupt captions/audio, and reset per-answer `heardMs` on follow-up speech.
6. When `/call/capabilities` answers `{ "videoAvailable": false }`, the browser socket uses `vf=bin&va=1` only, renders no video toggle, never sends `video_on`, and acknowledges synthetic binary avatar frames without switching off audio-only.
7. Hanging up and `pagehide` send `hangup`, close the WebSocket, end every `MediaStreamTrack`, close every `AudioContext`, and leave the page ready for another call with zero CSP or page errors.

Run the live avatar proof with the same setup. Set `DROVER_AVATAR_SCREENSHOTS` to a directory to save the sample screens.

```sh
node client/browser/liveAvatar.mjs
```

The sample server enables video and sends JPEGs made from bundled character artwork. At 360 and 1280 px in both color schemes the proof checks opt-in, changing pixels, captions, interruption, minimizing and expanding, a stalled picture, a failed decode, recovery, audio fallback, reduced motion and hangup. It checks that the only capture request is for audio. Real provider timing and phone playback still need hardware checks.

## Recording and read-aloud

To check the shared screens in muted Chromium with fake microphone input and loopback responses, run

```sh
node client/browser/run.mjs --speech
```

This checks editable dictation without sending, reply playback, voice settings and samples, avatar key handling and member access. Set `DROVER_SPEECH_SCREENSHOTS` to a directory to save screenshots. Run the standard rendering check separately for the other screens.

To exercise `src/browserRecorder.ts` and `src/browserSpeechPlayback.ts` in isolation, run

```sh
node client/browser/speech.mjs
```

It needs the client packages (for TypeScript) and the Playwright and Chromium described above. It starts no server: Playwright route interception answers a loopback origin with the harness, two generated clips, and the imported `src/*.ts` files transpiled by the installed TypeScript, all under `backend/drover/http.py`'s content security policy. Any other request fails the run. Chromium is muted, records only from its fake capture device (checked before a microphone opens), and requires a gesture before audio. Each scenario uses its own context and closes it.

What it checks:

1. Controls: a `data:` fetch is refused by `connect-src`, and playback started with no gesture is refused.
2. A 0.4 s WAV clip and a PCM clip each play to the end, started by Enter, Space, or pointer.
3. A recording started by Enter or pointer decodes to a non-silent clip. Cancelling while recording or while starting ends every track, and a disposed recorder refuses to start.
4. A later playback stops an earlier one, whether it is audible, loading, or from another playback instance.
5. A session reset stops playback. `pagehide` stops playback and discards a recording, on a real navigation and on a dispatched event.
6. A session reset discards a recording while it is starting, running, or being read, ends its track and removes its listener, and the same recorder then records again. The reading case holds Chromium's own recorded data back until after the reset.

The adapter harness simulates the session reset notification. The shared speech controls also discard late transcripts after cancellation.

## Gaps this work does not cover

- Real physical microphone hardware, interactive browser permission prompt UI, playback acoustics, interruption, and WebSocket proxy buffering with a live speech provider
- End-to-end browser audio with a live transcription or speech service and audible output
- Non-Chromium browsers (Safari/WebKit, Firefox)
- Live avatars, delivery by a real push service and installation on a physical device
- Cancelled system file picker dialog in a real browser page
- Sending a message in light mode
- Shipping `react-native-web` as a product dependency
- Hosted HTTPS reverse-proxy TLS termination or separate preview origin framing
