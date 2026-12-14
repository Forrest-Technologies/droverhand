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
| The Claude plan runs the provider's official, unmodified Claude Code command line tool, installed by the provider's own installer into a volume at the first Claude sign-in. | Keep DroverHand's own sign-in and Messages calls. The terms do not allow it. Bake or patch the tool into the image. The person running the server should get the provider's tool as the provider ships it. Install when the runner starts. A server where nobody uses the Claude plan would fetch the tool for nothing. |
| The runner ships in the default compose file, with the server's address for it set, so the Claude plan needs nothing set up. An empty address turns it off. | An opt-in compose profile. Every self-hoster who wants the plan would have to find and set it. |
| The tool runs in a separate service, the Claude runner (`src/Drover.ClaudeRunner`, its own image target and compose service). It references no other DroverHand project. It is on a network that cannot reach the database, it has no server secret but the one it shares with the server, and it is not published to the host. | Run the tool as a child of the server. It would share the server's files, secrets and network. |
| The server calls the runner with a shared secret over a private network. The runner keeps one private `CLAUDE_CONFIG_DIR` for each sign-in, named by a random 32 character id, mode 0700. A caller never sends a path. | Name profiles after people or spaces. A guessable or caller-chosen name could reach another person's profile. |
| The sign-in is the tool's own (`claude auth login`). DroverHand passes the address the tool prints and the code the person pastes, once, to the tool's standard input. DroverHand stores only the profile id. It never stores or logs a token or a pasted code. | Read the tool's credential file. That is the same credential handling this decision removes. |
| The tool is the model and nothing else. Each turn is `claude -p` with no tools of its own, no settings files, no session, one turn. DroverHand's tools are listed to it by a stub tool server that runs nothing; the tool's request to call one ends the turn, and DroverHand's own tool loop, grants and usage carry on as for any model. | Let the tool run its agent loop. Its tools would act outside DroverHand's grants. |
| Signing out stops the profile's turns, runs `claude auth logout` and deletes the profile. There is no API key fallback. A migration removes every Claude plan sign-in kept by the earlier design, with its tokens, so each person signs in again. | Fall back to an operator key. The person chose their own plan. Keep the old token sets until each is used. Real tokens would stay on the server for people who never come back. |
| `SubscriptionSignIn` and `Drover:Models:SignInOff` still decide whether the kind is offered. A server with no runner configured says which setting is missing. | A new policy rule. The existing rules already cover who may use a personal plan. |

The runner runs as a non-root user, gives the tool an allowlisted environment with its cache and state in the turn's own folder, passes arguments as a list and never through a shell, bounds output size, time and concurrency (a few turns for each profile with a short queue, more for the runner as a whole), and kills the process tree when a turn is cancelled. A profile id appears in the runner's addresses, so neither the server's client for the runner nor the runner's request logging writes request paths to the log. The runner's way out is an ordinary network: it is not limited to the provider.

The installer is the provider's script, downloaded over https to a file and then run as the runner's own user, with the release DroverHand was tested with unless the operator names another. That makes the provider's download a trust boundary as wide as the tool itself: whatever it installs runs as the runner's user, can read every profile on the runner and reach anything the runner's network reaches. It cannot reach the database or the server's secrets, which the runner does not have. Pinning the version narrows what a fresh volume takes; it does not check what the provider serves for that version.

The person running the server is responsible for their own use of the tool under the provider's terms. DroverHand does not accept those terms for anyone.

## Consequences

- Every conversation reaches the tool as a text transcript inside one user message, because the tool takes one new message per turn and reads a message that starts with a slash as one of its own commands. The native turn structure is lost, and so is prompt caching across turns.
- Structured output, a forced tool choice, PDFs, maximum output tokens and temperature are not passed. The model list is the operator's setting when set, otherwise the models the tool lists for the person's plan in answer to its opening request, which sends no message.
- The sign-in address the tool prints is opaque, so DroverHand cannot check its state. A sign-in on the desktop uses the same paste flow as any other device.
- Sign-in conformance for a kind whose sign-in its provider's own client runs is a suite of its own (`ModelSignInByClientConformance`), because the PKCE and state promises of the browser-flow suite belong to the tool.
