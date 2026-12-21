# Android UnifiedPush

Optional UnifiedPush for the shared Android client. Expo remains the default notification path and needs no distributor. Launch, sign-in, restore, and `enableNotifications` never register a distributor.

## Actions

| Action | Result |
| --- | --- |
| `unifiedPushOptions` | `{ distributors: { id, name }[], selected?, problem? }`. `selected` is the active distributor id, including after that app is uninstalled. No distributors installed: `distributors: []` and no `problem`. Host unavailable: `distributors: []` and `problem`. |
| `enableUnifiedPush` | `{ distributor }` required. Returns `NotificationState`. Permission denied: `status: 'off'`, `permission: 'denied'`, `available: true`, even when Expo is unconfigured. |
| `notifications` | When UnifiedPush is off, Expo availability, including unconfigured. When UnifiedPush is on, UnifiedPush permission. |
| `disableNotifications` | Turns off whichever channel is active. |

Switching requires turning notifications off first. `enableUnifiedPush` refuses while Expo is on. `enableNotifications` refuses while UnifiedPush is on.

Secrets never appear in an action result, an error, or a log line.
