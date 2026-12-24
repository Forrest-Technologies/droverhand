# Browser Web Push

Opt-in Web Push for the shared browser client. Native Expo registration is unchanged. The browser entry registers one worker at `/service-worker.js` and includes [`client/browser/pushWorker.js`](../../browser/pushWorker.js).

The shared browser transport owns the lifecycle. The screen uses the existing notification actions. Do not import this module through `src/transport.ts`.

## Notification actions

Settings → Notifications already calls these actions. Opening the dialog and **Check again** only read status. The signed-in workspace also offers **Enable notifications** on supported sites. **Maybe later** defers one reminder until the first accepted chat run. The browser stores this choice per origin. Only **Enable notifications** and **Turn on notifications** may ask the browser for permission. Launch, sign-in, restore, `notifications`, and `syncNotifications` never prompt and never subscribe a person who has not opted in.

| Action | Person's job | Result |
| --- | --- | --- |
| `notifications` | See whether this account can turn notifications on | `{ status, problem, available, permission }` with `unconfigured`, `signed-out`, `off`, or `on`. Never an endpoint, key, or auth secret |
| `enableNotifications` | Turn notifications on | Asks the browser for permission, then `PUT /api/push/device`. Launch never calls this |
| `disableNotifications` | Turn notifications off | `POST /api/push/device/off`, then unsubscribes, while the session can still authenticate |
| `syncNotifications` | After restore, refresh a registration this account already opted into | No-op without consent. Never prompts |
| `rotateNotifications` | The browser issued a new subscription | `POST /api/push/device/move` when the endpoint changed. Ignored unless this origin and user already opted in |
| `openNotification` | A notification was tapped | `{ refreshInbox: true, path? }`. `path` is `/chats/{threadId}` only after the signed-in person can read that thread. Payload URLs are ignored. Dismiss does nothing. Reply, approve, deny, and react only open the signed-in app |

`resume` and `login` already call restore sync. Sign-out and an account or server change call `leave()` before credentials change.

`status` meanings:

- `unconfigured`: no Push API, no Home Screen install on iPhone or iPad, no service worker registration yet, or the server has no public push key
- `signed-out`: nobody is signed in
- `off`: this origin and user have not opted in, or the server does not hold this browser
- `on`: this origin and user opted in and the server will wake this browser

`permission` is `granted`, `denied`, `undetermined`, or `unavailable`. `available` is false when this browser cannot subscribe.

A failed enable leaves status `off`. Secrets never appear in the result, an error, or a log line.

## Host wiring

`createDroverClient({ mode: 'browser' })` creates the adapter. Pass `webPush` only in tests. The default host reads `navigator.serviceWorker.getRegistration()` and never calls `register`. Until the page registers `/service-worker.js`, status stays `unconfigured` and no permission prompt appears.

```ts
import { createWebPush, createBrowserWebPushHost } from './push/index.ts'

const push = createWebPush({
    session,
    host: createBrowserWebPushHost(),
})
```

| Call | When |
| --- | --- |
| `state()` | Read status for the current origin and user. Never prompts |
| `enable()` | The person turned notifications on. This is the only path that requests permission or records consent |
| `disable()` | The person turned notifications off |
| `leave()` | Immediately before sign-out or an account switch |
| `sync()` / `rotate()` | Refresh an existing opt-in. Never prompts |
| `readWake(data)` | Validate `{ kind, thread, user }` |
| `open(data)` | Authorize the thread, then return `/chats/{threadId}` |

Consent is stored per origin and user in `localStorage` under `drover.push.web.consent:…`. The subscription endpoint is stored beside it so sign-out can turn the server row off. Another account, or the same account on another origin, starts off.

If the browser already holds a subscription and this account has not opted in, `enable()` ends that subscription and makes a new one.

## Server

Registration is authenticated and uses the existing v1 routes:

- `GET /api/push/key` → `{ publicKey, problem }`
- `PUT /api/push/device` `{ endpoint, publicKey, authSecret }`
- `POST /api/push/device/move` `{ previousEndpoint, device }`
- `POST /api/push/device/off` `{ endpoint }`
- `POST /api/push/device/state` `{ endpoint }` → `{ on, accountId }`
- `GET /api/push/wake?kind=&thread=&user=` with `Push-Endpoint`

The adapter never logs those values.

## Worker fragment

[`client/browser/pushWorker.js`](../../browser/pushWorker.js) is classic script, not a module. It adds `push` and `notificationclick` listeners only.

After registration or restore, a visible and focused tab pauses server delivery to its own endpoint with `POST /api/push/device/focus`. The tab renews every 15 seconds and releases on blur or visibility loss. The pause expires after 30 seconds if the tab disappears without sending the release. A late release from another tab cannot clear the current pause.

On `push` it accepts only `{ kind, thread, user }` with a known kind and UUID identifiers. It asks `GET /api/push/wake` with the page cookie and `Push-Endpoint`. On 403 it unsubscribes and shows nothing. On 409 or 401 it shows nothing. If wake text is unavailable it shows only `Something changed. Open DroverHand to see it.` and stores no thread. `notifies: false` shows nothing.

The worker reads only the account’s preview level from the origin’s `drover-notification-settings` cache. Standard shows the bot and event with a bundled portrait. Detailed may show a short reply, approval tool name or failed conversation title from the authenticated wake response. Secret input always uses fixed text. Private hides the bot and event. No preview text or image is stored in notification data.

On `notificationclick` it ignores `data.url` and every other target. It opens a route only when all of these hold:

1. `data.threadId`, `data.spaceId`, and `data.user` are UUIDs
2. `GET /api/session` returns that same `userId`
3. `GET /api/spaces/{spaceId}/threads/{threadId}` returns that thread
4. The address is same-origin `/chats/{threadId}` with no query or hash

Otherwise it focuses an existing same-origin window and does not navigate.
