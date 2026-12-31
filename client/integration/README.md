# Shared client integration smoke

This harness is the local check for [#1854](https://github.com/Forrest-Technologies/droverhand/issues/1854). It is not part of `npm test` or `npm run check`. Those stay offline and never start a server.

It starts its own resources, then drives the real `createApiTransport` against a disposable Python server:

- a dedicated PostgreSQL container named for this run, published on loopback only, with its data in memory and the image digest `compose.yaml` pins
- the one-off `--initialize-database` step, which alone holds the superuser and owner passwords
- the API process and one worker process running one root run at a time, both signed in as `drover_app`
- a loopback OpenAI-compatible sample model that returns `Sample 1854 reply`, offers `sample-1854-model` and `sample-1854-model-alt`, and fails the labeled prompt `Sample 1854 fail` until the smoke lets that retry succeed
- a first-run sample account labeled `Sample 1854`, and at the end a second registered account labeled `Sample 1854 second` with its own space
- a sample bot labeled `Sample bot 1854`
- a simulated computer labeled `Sample 1854 computer`: an identity held in memory that pairs with a generated code over v1
- in-memory file picks and saves labeled for this run
- a loopback synthetic OpenAI-compatible speech service (`speech.mjs`): voice list, speech and transcription routes answering with bytes and text made from each request, or with a chosen error status while the smoke asks it to

It does not use a real model provider, an existing account, or another worktree. Production registration of `createApiTransport` stays unchanged.

## Run

From the repository root, with Node 26, uv, and Docker:

```sh
(cd backend && uv sync --locked)
node client/integration/run.mjs
```

It needs no client packages. The script installs nothing itself: it runs `backend/.venv/bin/python`, or the interpreter `DROVER_SMOKE_PYTHON` names. Docker pulls the PostgreSQL image if it is not there yet. The script generates every password and key, picks free loopback ports, writes keys, files and logs under a private temporary directory, and removes only what it started. The server processes get only the settings the smoke names, never the caller's environment.

## What it checks

Through `createApiTransport` in device mode and `createBrowserEntryTransport` in browser mode:

1. Open setup status (`setupStatus`), foreign-origin refusal in browser mode, and 403 refusal without the setup code
2. First-account creation (`createFirstAccount`) with native session exchange and closed setup status (`404` on repeat setup)
3. Session restore from the stored refresh token (`resume`)
4. Model provider kinds (`modelProviderKinds`), model connection creation (`createModelConnection`), testing (`testModelConnection`), catalog refresh (`fetchCatalog`) and catalog listing (`catalog`), key rotation (`rekeyModelConnection`), unreachable test failure, safe refusals, and removal (`removeModelConnection`)
5. Model catalog settings and favorites roundtrip on a disposable connection: space model choices (`spaceModels`), connection-scoped favorites (`setModelFavorite`), initial and partial pricing/capability overrides preserving untouched overrides across catalog refresh (`setModelSettings`), stale-edit refusals (`StaleModelCatalogSettings`) without mutating server state, vision toggles (`setModelVision`), partial voice flag toggles and clearing (`setModelVoice`), clearing operator overrides (`clearModelSettings`), 404 refusals for missing connections/models, and cleanup of the disposable connection
6. Policy and space status reads (`policyStatus` and `spaceStatus`) in device and browser modes: `self_hosted` policy rules, server and space status rows including the tested sample model connection, and local cross-origin/target-override refusals (`SystemStatusProblem`)
7. Inert sample extension roundtrip (`extensions`, `previewExtension`, `importExtension`, `removeExtension`): initial empty list, local remote-URL and unsupported-version refusals (`ExtensionProblem`), pasted-text preview without persisting, unconfirmed and tampered import refusals, confirmed import with single-use `reviewId` enforcement, picked-file duplicate preview (`alreadyInstalled: true`, `canImport: false`) and both local and server (`400`) duplicate refusals, 404 refusals for missing/repeat removal, and confirmed removal without connecting any extension
8. Space theme discovery (`spaceThemes`) with one sample theme extension (the built-in theme file renamed to `sample-dusk`, in `sample-theme.mjs`): no themes before import or after preview; after the confirmed import exactly that theme, with its id, name, the extension's name as `source` and a `file` holding the same JSON as the imported theme (the server keeps the package as `jsonb`, so key order is not the author's); none again after removal. The account appearance is read before and after and does not change. The theme is never applied
9. Browser-mode cookie and antiforgery flow through `createBrowserEntryTransport`: `HttpOnly` session and antiforgery cookies, `XSRF-TOKEN` rotation on sign-in, 400 refusals on missing or stale `X-XSRF-TOKEN`, cookie-authenticated reads (including `policyStatus` and `spaceStatus`) and writes, and sign-out clearing the session cookie. The sign-out and the checks after it run during step 26, so speech uses this same sign-in
10. Bot creation, instructions edit/reload, and 409 refusal when removing a connection used by a bot
11. Manual sample rule creation, dry-run, update, toggle, removal, and safe refusals
12. Disabled sample schedule creation, time-zone update, listing, removal, and safe refusals
13. Inbox, including after the main thread is opened
14. Opening the sample bot's main thread
15. History before and after a send
16. Send of `Sample 1854 hello`
17. The run event stream until the sample reply arrives
18. Replay of that same run from sequence 0
19. Search, reactions, and Markdown export of the sample conversation
20. Conversation model override to the alternate sample model, then clear back to the bot
21. Rewrite of the sample reply, then edit-and-resend of the sample hello
22. Create and edit a project, including bot scope, then create a thread in that project and move it
23. Project file and removal roundtrip: upload binary and text project files through the shared transport (`uploadProjectFile`), verify exact downloaded bytes through the fake host `save` port (`downloadProjectFile`), refuse unconfirmed `removeProjectFile` and `removeProject` locally without mutating server state, confirm file removal (`removeProjectFile` with `confirmed: true`) and 404 on repeat download/removal, confirm project removal (`removeProject` with `confirmed: true`) with an attached conversation and remaining file, and verify the unrelated project stays while the detached conversation retains its messages in `thread`, `inbox`, and `history`
24. A labeled failed run, then retry until the sample reply arrives
25. Marking the thread seen
26. Read-aloud and dictation (`speech.mjs`): `speakText` and `transcribeRecording` in device mode through the Python server to the synthetic speech service, on a temporary connection with a generated key and the one catalog model `sample-1854-speech`, marked for both with `setModelVoice`:
    - the temporary model is the only source to listen or speak with (`voiceOptions`), and `listVoices` returns the service's four sample voices
    - sample text without a voice takes the first listed one; a named voice and `wav` reach the service as asked
    - one sample message with a heading, emphasis, a link and a code block is sent to the sample bot. History keeps its markup, and reading it aloud sends the words as heard, in the space voice (`saveVoiceSettings`)
    - the bot's reply is read in the bot's own voice (`setBotVoice`), also when the voice asked for is blank; a named voice wins over it, and the person's own message stays in the space voice
    - each read makes exactly one provider request, and the client receives the service's exact bytes with the matching content type
    - two recordings (generated bytes labeled WAV and WebM, each a view into a larger buffer) arrive byte for byte with their content type and file name, and the client gets the transcript the service derived from those bytes, trimmed
    - every audio request carries the key, which no answer read here holds
    - then the same two actions in browser mode, through `createBrowserEntryTransport` on the sign-in from step 9, so no further sign-in attempt is spent: sample text as `wav`, the bot's reply in the bot's voice, and WAV and WebM recordings. Each is exactly one same-origin request carrying the session and antiforgery cookies and the current `X-XSRF-TOKEN`, with no bearer, and one provider request, with the exact bytes both ways
    - the service then refuses speech with `503` and transcription with `429`, both asking for an immediate retry. Each action reaches the server once and the service once, and fails with `502` without repeating the service's own text or the key
    - both speech routes answer `400` to the session cookie without `X-XSRF-TOKEN` or with the pre-sign-in one. After browser sign-out the session cookie is gone, both actions are refused without sending a request, and the old cookies answer `401`. None of these reaches the service
    - back in device mode, a missing message answers `404`. After the bot and space voices are reset and the connection removed, both actions answer `409`. None of these reaches the service
27. Export the sample bot to memory, preview its file, confirm import and verify a distinct paused copy with the original instructions
28. Sign-out, after which restore returns no session, followed by device sign-in (`login`) and final sign-out
29. A second space (`second-space.mjs`). Registration answers `404` by default. After every check above, only the API restarts with `OpenRegistration` on and `AllowPrivateAddresses` off (the server refuses the two together, and the loopback sample model needs private addresses), and `POST /api/register` makes a second account with its own space. One device transport then signs in to the first space, the second, and the first again:
    - `extensions` and `spaceThemes` in each space list only that space's install, although both use the same package and theme ids; removing the first space's extension leaves the second's
    - `spaceThemes`, `previewExtension`, `importExtension` and `removeExtension` naming the space that is no longer chosen are refused without sending a request
    - the client validates the returned theme files and checks the names against the current account’s space
    - a review taken in the first space cannot be imported in the second, or after switching back, and the second space cannot remove the first's extension by id (`404`)
    - each account gets `404` from the other's space, theme and extension routes, including preview, import and removal; browser mode lists the first space's theme
30. Computers (`connectors.mjs`): `connectors`, `createConnectorPairing`, `setConnectorBots` and `removeConnector` in device mode, after the API restarts with its default settings (pairing and refresh share the sign-in attempt limit, ten a minute for each address, and a restart starts the count again):
    - the list starts empty, and an unused code adds nothing to it
    - a code replaced by a newer one, an expired code and a used code each answer `401`. The expired case sets `pairing_expires_at` of that one unused row into the past using the application role inside the sample owner’s `TenantScope` in the disposable database, instead of waiting ten minutes
    - the simulated computer then pairs once and lists as connected, offering no folders, agents or screen, with both switches off and every bot allowed
    - unconfirmed bot choices and removals are refused by the client and change nothing; confirmed choices (the sample bot, the same list with the limit off, no bot) are read back; an unknown bot id answers `400` and changes nothing
    - after the confirmed removal the list is empty, the computer's refresh token goes from `200` to `401`, and repeating the removal or choosing bots for it answers `404`
    - the server and worker output holds no pairing code or computer token. Neither is printed or written by the harness
31. Notification choices (`bot-notify.mjs`): `botNotify` and `setBotNotify` from two device sessions of the first account, each with its own sign-in, after another API restart for the sign-in attempt limit:
    - the sample bot and the imported copy (its sibling) both notify by default
    - a mute saved in one session is read by the other, and the sibling stays on
    - the second session unmutes the sample bot while the sibling is muted, and the first session reads both, so neither choice changes the other
    - reading or changing an unknown bot id answers `404` and changes neither bot
    - no `/api/push` route is requested. These actions store a preference; the harness registers no device and sends no notification
32. Initiative and plan (`bot-initiative.mjs`): `botInitiative`, `setBotInitiative`, `setInitiativeLead`, `pauseBotInitiative`, `botPlan`, `addBotPlanEntry`, `changeBotPlanEntry` and `removeBotPlanEntry`, for the person, whose lead is the bot of their first chat. The first write sets the level to `off` and every later read shows no next or last check or brief:
    - full non-default settings with a decimal cost budget are saved and read back, and one-field edits (quiet end, one kind, a token budget in place of the cost, the brief time) keep every other setting; a budget in both cost and tokens answers `400` and changes nothing
    - two sample plan entries are added and read through both `botPlan` and `botInitiative`; text, list and due-date edits, including clearing the date, keep the untouched fields
    - pausing ends at midnight in the saved quiet-hours zone, not the device's; an edit while paused keeps the pause, and resuming clears it. Settings and plan are unchanged by both
    - an unconfirmed removal is refused by the client and keeps the plan; the confirmed one removes only that entry, and removing or editing it again answers `404`
    - an unknown bot is refused as lead with `404` and a paused one with `400`; choosing the lead again keeps the settings, plan and pause

No direct HTTP seeding of space content remains. Setup, first-account creation, model connection management, catalog refresh, catalog settings and favorites, status reads, inert extension import/removal, space theme discovery, bot editing, rules, routines, and chat all run through the real shared transport. The direct HTTP calls are the `/health/ready` readiness probe, a session read to identify the fixture owner, negative antiforgery probes verifying that missing or stale `X-XSRF-TOKEN` headers are rejected with 400 (on model connections and both speech routes), the replay of the signed-out browser cookies against the speech routes, and in the second-space phase `POST /api/register` with its antiforgery request (the shared client has no registration action), the closed-registration check, the non-member refusals with their own-space controls (the shared client stops those requests itself), and in the computers phase `POST /api/connector/pair` and `POST /api/connector/refresh`, which only a computer calls. That phase also makes the one direct database write described in step 30. Each mapped action is checked against the shape the shared transport returns from the live server. The schedule stays off. The smoke does not draft a sentence, run a routine, connect an extension, pair a real computer, or call a live provider.

## Failures and cleanup

A failed assertion reports the step and expectation, then exits non-zero. The harness omits raw server logs, response bodies and observed strings because they can contain credentials. Cleanup removes the container by the random name this run gave it.

Cleanup runs after a pass, a failure, Ctrl-C, or SIGTERM: the server and worker processes, the sample model and speech service, the named PostgreSQL container, and the temporary directory. It does not stop other containers, other PostgreSQL instances, or a server already listening on 8080.

## Related device harnesses

Two sibling opt-in harnesses share the same Python server bootstrap (`client/integration/python-server.mjs`), pinned PostgreSQL digest, loopback-only binding, private temporary keys, and single-worker isolation:

- **Duo live simulator stack** ([duo-README.md](duo-README.md)): `node client/integration/duo-host.mjs` starts a disposable loopback Python API, one worker, and two-model loopback sample server, seeds a labeled sample space, writes credentials to a `0600` `state.json`, and waits until `SIGINT` or `SIGTERM`. It does not launch a simulator or device.
- **Android live-entry smoke**: `node client/integration/android-live.mjs` starts a disposable loopback Python API, one worker, and loopback sample model, then exercises `createAndroidEntryTransport({ live: true })` through the Node Android HTTP and storage harness ports (`client/tests/helpers/androidLiveHarness.mjs`), including non-loopback HTTP refusal, sign-in, cold-restart session restore, bot creation, SSE streaming, history, and sign-out. It does not launch an emulator or device and never weakens `client/android/app/src/main/res/xml/network_security_config.xml` (cleartext stays disabled in the Android app and only system trust anchors are accepted).

## Gaps this harness does not cover

- Launching an Apple simulator, Android emulator, or physical device, or exercising Android's native `StreamingHttpClient` / OkHttp TLS trust store on device (`duo-host.mjs` and `android-live.mjs` are host-side harnesses only)
- A real browser engine inside `client/integration/run.mjs` (its browser-mode check runs `createBrowserEntryTransport` in Node over a cookie-jar fetch wrapper that enforces `HttpOnly` and hides `Set-Cookie`; for the real Chromium check against the disposable Python API serving the static React build, run `node client/browser/live.mjs`, documented in [../browser/README.md](../browser/README.md))
- Native device hosts, push registration or delivery (including whether a muted bot stays silent), and live calls
- Microphone capture, decoding or playing audio, and real speech or transcription quality: the sample bytes are not playable audio
- The server's own speech service, `opus` and `pcm`, text long enough to be spoken in pieces, the read-aloud and recording size limits, speech provider failures other than the two statuses above or in device mode, a sign-out while a speech request is still in flight, and live voice samples
- Another account's or space's notification choice for the same bot
- Initiative at any level but `off`: planning passes, briefs, checks and outreach, and keeping an enabled bot scheduled through a pause (`backend/tests/test_initiative_settings_postgres.py` covers that last one)
- Connected change feeds, limit enforcement, plan entries written by a bot, plan size limits, or another account's or space's initiative and plan
- Member or admin permissions inside one space: no v1 route invites or adds a member, so the second account is only ever the owner of its own space and a non-member of the first
- Tenant isolation beyond the space, extension and theme routes above (`backend/tests/` covers row-level security), or one account that belongs to two spaces
- Chat attachments, cancellation, and bot lifecycle actions such as pause or move
- The connector program, its state report, job claims, `local.*` and screen tools, or what a bot choice does to a run: the simulated computer only pairs and refreshes
- Computer actions in browser mode, the 10-computer cap, `AllowLocalConnectors` turned off, or another member's or space's computers
- Connecting an extension's tool server (`connectExtension`), or applying or drawing a space theme; the smoke stays on an inert rule-only extension and an inert theme-only one
- `spaceThemes` for a member who is not the owner
- Sentence-rule drafting, judged dry-runs, enabling a schedule, run-once, and incoming-call routines
- Device and browser host verification before maintainers retire the rollback `index.js` entry
- npm test and npm run check, which stay offline and never start this harness

## Bot exchange history

From the repository root with the same backend environment, a local Chromium installation and the browser test dependencies available, run

```sh
(cd client && npm ci && npm run browser)
DROVER_PROOF_DIR="$(mktemp -d)" node client/integration/duo-host.mjs --exchanges
```

The command starts two disposable workers so two callers can contact the same bot at once. It creates a sample astronomy club, opens Chats at 360 and 1280 px in both themes and records numbered screenshots in the chosen directory. Give it an empty directory. The numbers are temporary overlays on the sample browser view.

The captain delegates to the scout, who messages the reviewer. In the middle view, read the incoming request (1), follow-up (2), reviewer's answer (3) and reply to the captain (4). The two outside views each show only one exchange. The test holds the reviewer, reloads one viewer and withholds another viewer's event stream until the run ends. It checks that reconnection recovers the reply.

The inspector check holds and fails one history read, then reloads it against the server and checks focus on desktop. The historical check requests an ordinary page without the exchange option and opens the combined note by keyboard. The outcomes check fails one sample model call and cancels another in progress. In the parallel view the second caller gets an answer before the first. Each question and reply must appear once, in the order it occurred.
