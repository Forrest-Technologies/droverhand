# 0054. Expo push is an opt-in channel for independent servers

- Status: Accepted, amended by [ADR 0064](0064-private-notification-previews.md) for iPhone previews
- Date: 2026-12-18
- Source: [#1856](https://github.com/Forrest-Technologies/droverhand/issues/1856)

## Context

The published phone app needs a wake-up path that does not ask every independent operator for Apple or Firebase credentials. Web Push already covers browsers, the installed web app, and UnifiedPush. Native store push was designed as a publisher relay. Expo can carry a wake-up with the publisher's credentials, but it is a third party and a visible alert.

## Decision

Expo is a separate channel, off until a self-hosted operator turns `AllowExpoPush` on. A person still opts in by registering an installation. The server posts only to Expo's fixed send and receipt addresses, with the device token and no publisher access token. The payload is a generic visible alert and `data: { kind: "wake" }` only: no message, person, thread, or server. Registration is `PUT /api/push/expo` and `DELETE /api/push/expo/{installationId}`, bound to the signed-in person. One token belongs to one person. Tickets are stored and receipts are read later. Web Push stays as it is.

## Alternatives considered

- Require each operator to hold Apple and Firebase credentials: independent servers cannot publish the store app.
- Reuse Web Push rows and `IPushChannel`: Expo addresses a token, not a Web Push subscription, and its visible alert cannot carry the encrypted Web Push payload.
- Put thread or person identifiers in the Expo payload: the lock screen and Expo would see them.

## Consequences

Expo sees the device token, the generic alert, and that a wake happened. It does not see conversation text. The phone app still has to ask the person's server what to show after a wake. Hosted stays off. Client registration, token rotation on the device, and live device checks remain later work.

## Reopen when

The publisher relay in the deployment design is running, or Expo's token-only send is no longer enough to keep independent servers free of store credentials.
