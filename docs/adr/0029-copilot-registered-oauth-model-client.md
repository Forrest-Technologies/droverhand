# 0029. Copilot sign-in uses a bundled public GitHub client; chat stays a DroverHand model client

- Status: Accepted
- Date: 2026-12-11
- Previous decision date: 2026-11-27
- Source: [#526](https://github.com/Forrest-Technologies/droverhand/issues/526), [#1065](https://github.com/Forrest-Technologies/droverhand/pull/1065), [GitHub OAuth setup](https://docs.github.com/en/copilot/how-tos/copilot-sdk/setup/github-oauth)

## Context

GitHub's public Copilot device flow gives a person a GitHub credential that must still be exchanged for a short-lived
Copilot model credential. The coding-agent SDK is not a chat client and carries its own tools and permission handler.
The operator does not need to register an OAuth app for DroverHand. 0025–0028 on `develop` already name other
decisions, so this is 0029.

## Decision

`copilot_signin` stays behind `IModelSignIn` and `IModelClientProvider`. Sign-in uses the bundled public GitHub
Copilot device-flow client, with no client secret and no browser-return requirement. The GitHub user token is stored
in the vault, private to that person, and is exchanged at
`/copilot_internal/v2/token` for a short-lived Copilot bearer. The exchange's account-specific endpoint is retained
with the token set and model calls use that endpoint and bearer, never the GitHub token. OAuth refresh credentials
and the Copilot bearer have separate fields and expiry.

Chat stays one `IModelChatClient` call: DroverHand's messages and tool declarations in, a completion out. Microsoft
Agent Framework remains the agent. DroverHand does not reference the Copilot SDK and does not run Copilot's tools,
sessions, or `PermissionHandler`.

## Alternatives considered

- Copilot SDK as the run: it would be a second agent, execute tools DroverHand did not grant, and download a native runtime into the server. It lost to [0001](0001-build-on-agent-framework-in-one-project.md) and [0005](0005-grants-narrow-down-the-tree.md).
- Wrapping the SDK with no tools as a chat client: still a Copilot session and runtime, and DroverHand tools would have to be re-hosted inside it. Lost; the model-provider seam is HTTP chat, not a nested agent.
- Using GitHub's user token directly as the model bearer: the live assumption failed: a GitHub user token does
  not establish a Copilot model credential. Superseded.
- Requiring an operator-owned OAuth app: rejected. It added setup without establishing a Copilot model credential and
  gave a confidential-app revocation path that the public client cannot promise. Superseded in favor of the bundled
  public device-flow identity.

## Consequences

The registered OAuth token is not a Copilot model bearer. After OAuth, DroverHand calls GitHub's internal Copilot
token exchange with static editor identity headers and stores the result with the GitHub renewal credential in the
existing per-user vault secret. These endpoints and identity headers are not a documented public model-provider API;
they can change without notice. The adapter therefore has explicit wire fixtures, a Live test, no dependency on an
internal package, and a clear support risk: an operator update may require a compatibility release.

Every device uses GitHub's public device-code flow with DroverHand's bundled client id. The client id, internal token
exchange, static editor identity headers, account endpoint, catalog, and protocol routing are not a documented
third-party model-provider contract and can change without notice. A compatibility release may therefore be needed
when GitHub changes either surface.

Sign-out only removes DroverHand's encrypted GitHub renewal and Copilot credentials. The public client cannot
authenticate GitHub's grant-revocation endpoint, so DroverHand does not pretend to revoke the device authorization.
A person can remove it in GitHub's own application settings. The hosted preset still refuses personal-plan sign-in.

## Reopen when

Reopen if GitHub publishes a documented third-party model-only endpoint, or if the public client, internal exchange, editor identity,
account endpoint, model catalog, or supported protocols change in a way that the adapter cannot preserve through a
small compatibility update.
