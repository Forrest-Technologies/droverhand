# 0029. Copilot sign-in uses a registered GitHub OAuth app; chat stays a DroverHand model client

- Status: Accepted
- Date: 2026-12-11
- Previous decision date: 2026-11-27
- Source: [#526](https://github.com/Forrest-Technologies/droverhand/issues/526), [#1065](https://github.com/Forrest-Technologies/droverhand/pull/1065), [GitHub OAuth setup](https://docs.github.com/en/copilot/how-tos/copilot-sdk/setup/github-oauth)

## Context

GitHub documents a third-party path: the operator registers an OAuth app or GitHub App, each person authorizes it, and Copilot usage bills that person's subscription. The same pages pass that token to `CopilotClient`, which is a coding-agent runtime with its own tools and permission handler, not a chat client. 0025–0028 on `develop` already name other decisions, so this is 0029.

## Decision

`copilot_signin` stays behind `IModelSignIn` and `IModelClientProvider`. Sign-in is GitHub's OAuth for an app the
operator registers. The GitHub user token is stored in the vault, private to that person, and is exchanged at
`/copilot_internal/v2/token` for a short-lived Copilot bearer. The exchange's account-specific endpoint is retained
with the token set and model calls use that endpoint and bearer, never the GitHub token. OAuth refresh credentials
and the Copilot bearer have separate fields and expiry.

Chat stays one `IModelChatClient` call: DroverHand's messages and tool declarations in, a completion out. Microsoft
Agent Framework remains the agent. DroverHand does not reference the Copilot SDK and does not run Copilot's tools,
sessions, or `PermissionHandler`.

## Alternatives considered

- Copilot SDK as the run: it would be a second agent, execute tools DroverHand did not grant, and download a native runtime into the server. It lost to [0001](0001-build-on-agent-framework-in-one-project.md) and [0005](0005-grants-narrow-down-the-tree.md).
- Wrapping the SDK with no tools as a chat client: still a Copilot session and runtime, and DroverHand tools would have to be re-hosted inside it. Lost; the model-provider seam is HTTP chat, not a nested agent.
- Using GitHub's user token directly as the model bearer: the live assumption failed: a registered-app token does
  not establish a Copilot model credential. Superseded.
- Using GitHub's public editor client id: the operator's app remains the GitHub OAuth client. Internal exchange and
  editor identity headers are used only to call Copilot after that registered-app sign-in.

## Consequences

The registered OAuth token is not a Copilot model bearer. After OAuth, DroverHand calls GitHub's internal Copilot
token exchange with static editor identity headers and stores the result with the GitHub renewal credential in the
existing per-user vault secret. These endpoints and identity headers are not a documented public model-provider API;
they can change without notice. The adapter therefore has explicit wire fixtures, a Live test, no dependency on an
internal package, and a clear support risk: an operator update may require a compatibility release.

A self-hoster registers a GitHub OAuth app or GitHub App and sets its client id and secret. The secret is required
before either flow starts because GitHub's grant-revocation endpoint authenticates the registered app. Desktop uses the
existing `Return` wait; a head with no listener uses GitHub's device flow of that same app (`Poll`). Usage still bills
the signed-in person. The hosted preset still refuses personal-plan sign-in.

## Reopen when

Reopen if GitHub publishes a model-only endpoint for registered apps, or if the internal exchange, editor identity,
account endpoint, model catalog, or supported protocols change in a way that the adapter cannot preserve through a
small compatibility update.
