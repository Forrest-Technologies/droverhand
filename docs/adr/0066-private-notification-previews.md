# 0066. Resolve iPhone notification previews on the device

- Status: Accepted
- Date: 2026-12-23
- Amends the wake payload in [ADR 0054](0054-expo-push-is-an-opt-in-channel-for-independent-servers.md).

## Context

An iPhone can receive a visible alert while the app is closed. A notification service extension has a short time to prepare it. The relay must never receive readable account, server, space, bot or conversation details.

## Decision

An installation with the extension supplies a random device proof in the registration header. The server saves a digest bound to the account security stamp and records the authenticated session. Existing installations continue to receive generic wakes. A capable installation receives a mutable generic alert with one opaque, padded, vault-sealed reference bound to that registration, session, event and run.

The extension checks local consent and preview settings in the host Keychain. It contacts only the saved HTTPS origin, refuses redirects and sends the proof and reference in headers. It never refreshes a session. The server accepts a reference for one hour, checks the active session, registration, membership and mute state, and returns only event-specific fields. A tap repeats verification and must match the signed-in inbox in the current space. It never takes an action on the person's behalf.

## Consequences

Private alerts need no network lookup for presentation. Timeouts, unavailable storage, an inaccessible server and failed verification leave the generic alert intact. Standard includes the bot and event. Detailed can show a short reply, conversation title or approval tool on the lock screen. Requests for private input always use fixed text. The system decides how to display the bundled portrait attachment. Distribution requires a separate provisioning profile for the extension with access to the host Keychain group.
