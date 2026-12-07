# 0029. Copilot sign-in uses a registered GitHub OAuth app; chat stays a DroverHand model client

- Status: Proposed in its pull request
- Date: 2026-11-27
- Source: [#526](https://github.com/Forrest-Technologies/droverhand/issues/526), [#1065](https://github.com/Forrest-Technologies/droverhand/pull/1065), [GitHub OAuth setup](https://docs.github.com/en/copilot/how-tos/copilot-sdk/setup/github-oauth)

## Context

GitHub documents a third-party path: the operator registers an OAuth app or GitHub App, each person authorizes it, and Copilot usage bills that person's subscription. The same pages pass that token to `CopilotClient`, which is a coding-agent runtime with its own tools and permission handler, not a chat client. 0025–0028 on `develop` already name other decisions, so this is 0029.

## Decision

`copilot_signin` stays behind `IModelSignIn` and `IModelClientProvider`. Sign-in is GitHub's OAuth for an app the operator registers. The GitHub user token is stored in the vault, private to that person, and is the credential a model call sends. Chat stays one `IModelChatClient` call: DroverHand's messages and tool declarations in, a completion out. Microsoft Agent Framework remains the agent. DroverHand does not reference the Copilot SDK and does not run Copilot's tools, sessions, or `PermissionHandler`. Editor-impersonation headers and `copilot_internal` token exchange are not used.

## Alternatives considered

- Copilot SDK as the run: it would be a second agent, execute tools DroverHand did not grant, and download a native runtime into the server. It lost to [0001](0001-build-on-agent-framework-in-one-project.md) and [0005](0005-grants-narrow-down-the-tree.md).
- Wrapping the SDK with no tools as a chat client: still a Copilot session and runtime, and DroverHand tools would have to be re-hosted inside it. Lost; the model-provider seam is HTTP chat, not a nested agent.
- Using GitHub's public editor client id and internal exchange: that is the path GitHub's docs now distinguish from the registered-app route. Lost.

## Consequences

A self-hoster registers a GitHub OAuth app or GitHub App and sets its client id (and secret, for a browser return). Desktop uses the existing `Return` wait; a head with no listener uses GitHub's device flow of that same app (`Poll`). Usage still bills the signed-in person. The hosted preset still refuses personal-plan sign-in. Whether a token from that app can list models and complete chat without the internal exchange is a Live check; if it cannot, this decision is reopened rather than impersonating another client.

## Reopen when

A registered-app GitHub token cannot call Copilot as a model, or GitHub documents a model-only client in the Copilot SDK that maps to `IModelChatClient` without a second agent loop.
