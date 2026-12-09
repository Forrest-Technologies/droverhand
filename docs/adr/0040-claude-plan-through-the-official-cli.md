# 0040. The Claude plan runs the official Claude Code command line tool in a separate runner

- Status: Proposed in its pull request; supersedes the consequence of [0037](0037-external-agent-runtime-boundaries.md) on native clients, for the Claude plan only
- Date: 2026-12-08
- Source: [issue 1496](https://github.com/Forrest-Technologies/droverhand/issues/1496)

## Context

The Claude plan kind (`anthropic_signin`) signed a person in with the client identifier of the provider's own command line tool, kept the resulting tokens, and called the Messages API with them. The provider's terms ([legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)) do not allow a third party to use that sign-in to call the Messages API. DroverHand also should not hold a person's Claude credentials at all.

ADR 0037 says a native client that authenticates directly to its own provider needs a separate decision, with its login in a private profile, no transfer of a bearer credential, and approved egress, accounting and revocation. This is that decision for the Claude plan.

## Decision

| Decision | Rejected alternative and reason |
| --- | --- |
| The Claude plan runs the provider's official, unmodified Claude Code command line tool, installed by the provider's own installer into a volume. | Keep DroverHand's own sign-in and Messages calls. The terms do not allow it. Bake or patch the tool into the image. The person running the server should get the provider's tool as the provider ships it. |
| The tool runs in a separate service, the Claude runner (`src/Drover.ClaudeRunner`, its own image target and compose service). It references no other DroverHand project. It is on a network that cannot reach the database, it has no server secret but the one it shares with the server, and it is not published to the host. | Run the tool as a child of the server. It would share the server's files, secrets and network. |
| The server calls the runner with a shared secret over a private network. The runner keeps one private `CLAUDE_CONFIG_DIR` for each sign-in, named by a random 32 character id, mode 0700. A caller never sends a path. | Name profiles after people or spaces. A guessable or caller-chosen name could reach another person's profile. |
| The sign-in is the tool's own (`claude auth login`). DroverHand passes the address the tool prints and the code the person pastes, once, to the tool's standard input. DroverHand stores only the profile id. It never stores or logs a token or a pasted code. | Read the tool's credential file. That is the same credential handling this decision removes. |
| The tool is the model and nothing else. Each turn is `claude -p` with no tools of its own, no settings files, no session, one turn. DroverHand's tools are listed to it by a stub tool server that runs nothing; the tool's request to call one ends the turn, and DroverHand's own tool loop, grants and usage carry on as for any model. | Let the tool run its agent loop. Its tools would act outside DroverHand's grants. |
| Signing out runs `claude auth logout` and deletes the profile. There is no API key fallback. A token set kept by the earlier design reads as "sign in again". | Fall back to an operator key. The person chose their own plan. |
| `SubscriptionSignIn` and `Drover:Models:SignInOff` still decide whether the kind is offered. A server with no runner configured says which setting is missing. | A new policy rule. The existing rules already cover who may use a personal plan. |

The runner runs as a non-root user, gives the tool an allowlisted environment, passes arguments as a list and never through a shell, bounds output size, time and concurrency, and kills the process tree when a turn is cancelled.

The person running the server is responsible for their own use of the tool under the provider's terms. DroverHand does not accept those terms for anyone.

## Consequences

- A conversation longer than one message reaches the tool as a text transcript inside one user message, because the tool takes one new message per turn. The native turn structure is lost, and so is prompt caching across turns.
- Structured output, a forced tool choice, PDFs, maximum output tokens and temperature are not passed. The model list is the operator's setting, with the tool's aliases as the default.
- The sign-in address the tool prints is opaque, so DroverHand cannot check its state. A sign-in on the desktop uses the same paste flow as any other device.
- Sign-in conformance for a kind whose sign-in its provider's own client runs is a suite of its own (`ModelSignInByClientConformance`), because the PKCE and state promises of the browser-flow suite belong to the tool.
