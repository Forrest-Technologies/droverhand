# Shared React client baseline

This is the development source for #1838. It includes the pilot screens, artwork, styling, request types and tests. No signing assets, installed frameworks, private design inputs or device binaries belong here. The separately archived TestFlight 0.1.0 (2) remains a comparison build. The source has evolved since that build.

## Verify

With Node 26 and npm, from this directory run

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm run check
```

The check runs strict TypeScript, Node tests and Metro release bundling for the default iOS and Android live entries, the explicit Apple host entry, and the rollback `index.js` entry. It compares the reachable JavaScript packages against the repository license list. Bundles in `dist/` are build checks. Installing an app requires a native host. Native dependencies and build tools require separate review under #1836. The Apple host is documented in [apple/README.md](apple/README.md).

The shared-client smoke against a disposable server is separate: see [integration/README.md](integration/README.md). It is not part of `npm run check`.

The Duo live simulator stack is also separate: see [integration/duo-README.md](integration/duo-README.md). It is not part of `npm run check`.

The opt-in static web build for the shared App is also separate: see [browser/README.md](browser/README.md). It is not part of `npm run check`.

## Integration rules

- Use this baseline commit as the common parent while #1838 is under review. Keep one branch and PR per issue. Target the dependency branch until it merges, then retarget to develop. Coordinate lockfile, root registration and shared types with the integration owner.
- Hosts call `configureTransport` once before rendering. A test host can bind a fixture as demonstrated in [the transport test](tests/transport.test.mjs). Default native bundles use `index.apple.js` and `index.android.js`. Keep platform helpers in `src/bridge.ts` or platform-specific counterparts. Only the rollback `pilotRequest` in `src/transport.ts` speaks gateway JSON.
- `createApiTransport` speaks the versioned HTTP API for first-run setup (`setupStatus` and `createFirstAccount`), sign-in, session restore, account appearance, inbox, opening a main chat, history (`before`, `around`, and `from`), seen, send, cancellation, run-event resume, the space signal stream, bot definition saves, editor lookups, pause, resume, move, duplicate, space instructions, the person's reply style, and a read of the space voice options. Startup `themes` is the built-in catalog, because the screen asks before a space exists; `listSpaceThemes` on `createDroverClient` is the extension-theme feed for a later resolver. Drafts and part lists stay on the device under `createLocalStore`, keyed by origin, user, space, and thread, and are removed on sign-out or when a different user signs in. All 92 pilot actions are registered. A device host passes a secret store; a browser host passes `mode: 'browser'` and reads the `XSRF-TOKEN` cookie. Device refresh tokens are stored per origin under `drover.native.refresh:<origin>/` and are never sent to another origin. After a successful sign-in or restore, the device also stores the last origin under `drover.native.origin`, and `address` returns that origin on a cold start so `resume` can run. Sign-out removes both. A browser session stays on the page origin. Sibling modules import `createDroverClient` from `src/api.ts`, `createLocalStore` and `localKey` from `src/localScope.ts`, `builtinThemes` from `src/palette.ts`, and `followSignals` from `src/sse.ts`. Do not import those through `src/transport.ts`, which loads the pilot native module.
- A live call uses [src/call](src/call/README.md): an authenticated probe, then a WebSocket, with microphone, loudspeaker, and face supplied by the host. The Apple development host registers `callStatus`, `startCall`, `muteCall`, `videoCall`, and `endCall` on `createApiTransport`. Do not register those actions on `pilotRequest`, and do not parse call frames in a screen.
- Default `node bundle.cjs ios` uses `index.apple.js` with the Apple resolver. Default `node bundle.cjs android` uses `index.android.js`. `index.js` remains the explicit rollback entry (`--entry index.js`) until maintainers accept the replacement. The Uno client and its release workflows were retired under [ADR 0058](../docs/adr/0058-droverhand-is-react-clients-and-a-python-server.md).
- `index.browser.js` registers `createBrowserEntryTransport`: same-origin `fetch` with `credentials: 'include'`, the readable `XSRF-TOKEN` cookie, shared SSE, bounded file reads, and the page file picker and download save. It refuses another origin, a path in a file name, and a missing page origin or fetch. It does not store a device refresh token. The opt-in static web build is `npm run browser`. It is not part of `npm run check` because this tree has no `react-native-web` package and this change does not add one.
- Expo push uses typed actions on `createApiTransport`: `notifications`, `enableNotifications`, `disableNotifications`, `syncNotifications`, `rotateNotifications`, and `openNotification`. Consent stays per origin and user. Enable asks for permission first. Restore sync never prompts. A tap refreshes the inbox through the signed-in session and never follows a notification URL. Do not register push on `pilotRequest`, do not register at launch, and do not import the lifecycle through `src/transport.ts`. See [src/push](src/push/README.md).
- The [92 gateway actions](gateway-inventory.md) and view models are local to the pilot. Check projections against the [HTTP contract](../contracts/openapi/README.md), Drover.Client and the archived gateway when they change. Keep all wire handling outside screens. Preserve account, origin and space scope in requests, subscriptions, drafts and caches.
- No screen redesign is part of this extraction. Preserve the shared themes, character artwork and accessibility requirements. Review new layouts with realistic labeled fixtures before integration.

## Parallel work

| Issue | Owned work | Dependency |
| --- | --- | --- |
| #1839 | Transport and session implementation | Start with v1 and fixture tests |
| #1840 | Android head and platform bindings | Fixture entry first, then #1839 |
| #1841 | Bot editor field and permission inventory | Start against the existing app |
| #1842 | Voice and avatar lifecycle and protocol tests | [Voice contract](../contracts/voice/README.md), fixtures first |
| #1848 | Shared live call session behind host ports | [Call lifecycle](src/call/README.md), on the #1842 contract. Not registered in the transport |
| #1853 | Apple microphone, playback, avatar host ports, the Apple call controller, and typed call actions on the Apple development host | [Apple media](apple/Media/README.md), `src/appleCall.ts`, `src/appleCallRuntime.ts`. Default iOS bundles use `index.apple.js` |
| #1843 | Contract drift CI and SSE compatibility | Coordinate wire changes with #1839 |
| #1844 | Apple and browser host replacement | Default native bundles use the live entries. `index.js` stays as rollback. The [opt-in static web build](browser/README.md) mounts the shared app with pinned scratch dependencies. Production hosting remains open |
| #1850 | Apple development host without a managed runtime | Shared client; live HTTP from #1851 |
| #1856 | Apple Expo push registration and typed notification actions | Settings → Notifications checks [mobile push](apple/Push/README.md) availability before offering opt-in |
| #1845 | Editor design, navigation and shared tokens | Consult #1841 before finalizing controls |
| #1849 | Shared chat attachments on the v1 file API | [attachments.md](attachments.md); uses `session.authorize` from #1839 |

The [Windows host proposal](windows/README.md) compares the options and lists the decisions it needs. No Windows host exists yet. Windows uses the browser client.

Keep server-side policy intact. See [ADR 0053](../docs/adr/0053-shared-react-client.md) and [ADR 0058](../docs/adr/0058-droverhand-is-react-clients-and-a-python-server.md).
