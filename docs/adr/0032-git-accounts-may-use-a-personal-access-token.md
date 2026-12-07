# 0032. A git account may be reached with a personal access token

- Status: Proposed in its pull request
- Date: 2026-11-30
- Source: [#1187](https://github.com/Forrest-Technologies/droverhand/issues/1187), [20-git-hosts.md](../architecture/20-git-hosts.md)

## Context

[0031](0031-git-access-through-a-host-app-and-per-command-tokens.md) reaches a git host only through the operator's app, and rejected a person's personal access token because it cannot be narrowed to one bot's repositories. That leaves a person with no way in where the app is not installed and cannot be: an organization they belong to but do not own, a client's organization, an account whose owner will not install an app. The person can reach those repositories with their own token, and a fine-grained token can already be limited to chosen repositories and permissions at the host.

## Decision

A space may connect an account with a personal access token as an option beside the app, so a space can have both. A person pastes the token on the Git screen; the server checks it with the host once, lists the accounts it reaches (the person's own, their organizations, and the owners of every repository it can read), and the person connects the ones bots may use. The token is stored in the secret vault as `git_token`, named by `git_accounts.token_secret_id`, and deleted with the account. A token account needs nothing set up by the operator, so a server without an app still offers the Git screen.

Because the host cannot narrow a token, the DroverHand cannot either: a bot given a token account gets exactly what the token allows, in its sandbox for the life of each command, through the same credential helper and redaction as an app credential. The API refuses `read` and chosen repositories for a token account, so no setting promises a limit nothing enforces, and the screen says so where the token is pasted and where bots are chosen. The limit is the token's own, set at the host.

## Alternatives considered

- Leave the app as the only way (0031). Lost: it excludes accounts the person can reach but cannot install an app on, which is a common case.
- Store the token and enforce read or chosen repositories on the server. Lost: nothing between the sandbox and the host can enforce it until the credential broker exists, and a label that does not bind would mislead.
- A token per person instead of per space. Lost for now: a bot works for the space, and the connection is the space's, as 0006 says of credentials a space owns. A space admin who does not want a token shared should not paste one.

## Consequences

A token lives in the vault for as long as the account is connected, rather than for an hour, so a leak of the vault or of a sandbox command is worse than with an app token: the person limits the token at the host (a fine-grained token, chosen repositories, an expiry) and rotates it by disconnecting and connecting again. Commits are made as the token's person, not as an app. The token is held in server memory for ten minutes between being checked and being connected, and is never logged, returned, put in an audit row or shown by a command's output.

## Reopen when

The credential broker can swap a placeholder for git over HTTPS, at which point a token can stay outside the sandbox and read or chosen repositories can be enforced for it.
