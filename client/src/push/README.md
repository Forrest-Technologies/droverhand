# Expo push lifecycle

Opt-in Expo registration for the shared client. The shared device transport owns the lifecycle when secure storage is provided. Logout and account or server changes attempt revocation before changing credentials, including in builds without a configured project. Hosts must supply the push configuration to enable registration. Do not import it through `src/transport.ts`.

## UX hookup

Settings → Notifications shows the choice for the signed-in account on this device across spaces on the current server. Opening it and choosing **Check again** only read status. On iOS, Mac and Android, the signed-in workspace also offers **Enable notifications** and one reminder after **Maybe later** when a new chat run starts. Both **Enable notifications** and **Turn on notifications** use the same explicit permission request. On iOS and Mac, **Open notification settings** takes a person who previously denied permission to Settings and resumes enrollment when they return with permission. A person can still turn off an existing registration when the device blocks delivery. A failed registration offers a retry. An uncertain change offers a read-only status check.

Preferences calls the first three actions through the workspace request. The host owns synchronization, rotation and taps.

| Action | Person's job | Result |
| --- | --- | --- |
| `notifications` | See whether this account can turn notifications on | `{ status, problem, available?, permission? }` with `unconfigured`, `signed-out`, `off`, or `on`. Never a token |
| `enableNotifications` | Turn notifications on | Asks the platform for permission first. Registers only after a grant. Launch, sign-in, and restore never call this |
| `disableNotifications` | Turn notifications off | Revokes the installation while the session can still authenticate |
| `syncNotifications` | After restore, refresh a registration this account already opted into | No-op without consent. Never prompts |
| `rotateNotifications` | The platform issued a new token | Re-registers only when this origin and user already opted in |
| `openNotification` | A notification was tapped | `{ refreshInbox: true }` lists the inbox through the signed-in session. Payload URLs, thread ids, and other targets are ignored. `action` may be `open`, `review`, `reply`, `approve`, `deny`, `react`, or `dismiss`. Dismiss and unknown actions do nothing. Every other action only opens the signed-in app. None of them send, grant, or expose content |

`resume` and `login` already call restore sync. A cold-start tap stays pending until the first successful authenticated inbox read. An active inbox receives a change signal and refreshes through its existing subscription. Do not open a URL, thread, or other target named by the notification.

The Apple live entry binds `DroverPush` and these actions. An unconfigured host offers no opt-in. This control does not manage Web Push.

A push is a wake-up. The payload is untrusted. The host refreshes the inbox through the signed-in session. It never opens a URL, thread, or other target named by the notification.

## What the host wires

Foreground inbox updates are silent. Android suppresses local alerts from both distributors while the activity is resumed. The Apple delegate suppresses presentation in the active app. Windows posts a system notification only when another app is in front. A focused browser temporarily pauses delivery for its own subscription. Expo carries a generic alert at every level. On iPhones with the notification service, an opaque reference lets the extension fetch a preview from the signed-in server and attach a bundled bot portrait. Private skips that lookup.

Use the shared client’s `push` instance. The example below illustrates standalone construction for tests. Pass `configured: true` only when this build has an Expo project. A missing project fails closed: `enable`, `sync`, and `rotate` do not ask for a token and do not call the server.

```ts
import { createExpoPush } from './push/index.ts'

const push = createExpoPush({
    session,
    store,
    configured: Boolean(expoProjectId),
    readToken: () => host.readExpoPushToken(),
})
```

`session` is the object `createSession` returns, or any value with `origin`, `person`, and `request`. Credentials stay on the session. The lifecycle never logs a token, never puts one in an error, and never returns one from `state()`.

| Call | When the host uses it |
| --- | --- |
| `state()` | Read `unconfigured`, `signed-out`, `off`, or `on` for the current origin and user |
| `enable()` | The person turned notifications on. This is the consent. Ask the platform for permission first |
| `disable()` | The person turned notifications off |
| `leave()` | Immediately before sign-out or an account switch, while the session can still authenticate |
| `rotate(token)` | The platform issued a new token. Ignored unless this origin and user already opted in |
| `sync()` | After restore, to refresh a registration this origin and user already opted into |
| `readWake(data)` | A notification arrived. `{ refreshInbox: true }` means refresh the inbox with the signed-in session |

`enable` is the only path that records consent. Launch, sign-in, restore, and `sync` never register a person who has not opted in. Consent is stored per origin and user. Another account, or the same account on another server, starts off.

## Server

Registration is authenticated:

- `PUT /api/push/expo` with `{ token, installationId }`
- `DELETE /api/push/expo/{installationId}`

`installationId` is a UUID kept on the device. The token is an Expo push token. A server that has not configured Expo answers 404, 501, or 503; the lifecycle treats that as unconfigured and does not mark notifications on.

Call `leave()` before `session.signOut()`. Sign-out drops credentials first, so a later delete cannot authenticate. If the delete cannot reach the server, local consent is still forgotten so the next person on the device is not treated as registered.

## Wake-ups

`readWake` accepts the notification data object, or an envelope whose `data` field holds it. Only `kind: 'wake'` can refresh the inbox. On iPhone a reference can select a chat only after the server verifies it and the current inbox contains the chat. Extra fields, including `url`, `thread`, `user`, and any target address, are ignored. When nobody is signed in, the result is `{ refreshInbox: false }`.

The host then lists the inbox through the existing authenticated client. It does not follow a link from the notification.

## What this slice does not do

- No change to `session.ts`.
- No automatic registration.
- No live tokens, device checks, or publishing.
