# 0049. A browser profile pairs as a connector

Proposed in this pull request on 2026-12-12. Extends [0039](0039-a-connector-on-a-persons-own-computer.md). Related to issue #1602.

## Context

People want to give selected bots access to web sessions in a particular browser, including on phones with extension support. Requiring a local desktop process would prevent a browser on a different device from pairing on its own.

## Decision

A Manifest V3 extension exchanges a one-time code for its own connector identity. It talks directly to the selected server over outbound HTTPS. It uses the existing per-person, per-space connector records, bot selection, bearer scheme and job leases. A distinct risky tool, `local.browser`, and the browser's own consent both apply. Browser connectors cannot accept shell, folder, agent or computer-screen jobs. Jobs require an attended private conversation.

Only the server supplies bot and conversation identity. It checks live eligibility before claim and again after the local prompt. The extension scopes tabs to the paired server, bot and conversation, exposes an in-page pointer and Stop control, and keeps Pause and Block in the toolbar. Page data and console output are untrusted. The command protocol excludes arbitrary script evaluation. Web sessions still carry real authority and may expose confidential content.

Use Chromium's debugger on the target tab where available. Where only scripting is available, request page access explicitly and offer the actions that can be confined to that tab. Never fall back after a debugger denial or capture whichever tab happens to be active. Use capability checks for groups and touch devices.

## Consequences

No desktop bridge, new database schema or inbound listener is required. The paired server is trusted to authenticate bots and dispatch commands. The extension must protect its connector credential and the browser profile must be secured by its owner. Android may suspend the browser. A service worker resumes polling from durable state, and work whose original caller is gone fails closed. Sideloads update by explicit replacement of the verified ZIP. A store can later manage updates for its own installations.
