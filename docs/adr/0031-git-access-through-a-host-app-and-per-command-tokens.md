# 0031. Bots reach git through the operator's host app, with a narrowed token per command

- Status: Proposed in its pull request
- Date: 2026-11-30
- Source: [20-git-hosts.md](../architecture/20-git-hosts.md)

## Context

Bots that work on code need to clone, push and open pull requests from their sandboxes. A person must be able to sign in safely, choose which bots may use which repositories, and never hand a bot more than that. The credential broker that would keep a value out of the sandbox entirely (#393 to #395) is not built, and git over SSH can never go through it.

## Decision

A git host is an `IGitHost` behind an adapter; GitHub is the first, through a GitHub App the operator registers. A person signs in with the app's device flow to prove which accounts they may connect; their own token is used once to list the app's installations, revoked where the app's secret allows, and never kept. The space stores the connected account (no credential) and, per bot, read or write access to all or chosen repositories. Each sandbox command a bot runs gets, in that one process's environment, an installation token GitHub issues for exactly that bot's repositories and permissions, expiring within an hour, through git's own credential helper settings. The token is scrubbed from the command's output and remembered by the run's redactor. Only owners and admins give access; a bot cannot give it.

## Alternatives considered

- A person's OAuth or personal access token, copied into sandboxes. Lost (but offered as an option by [0032](0032-git-accounts-may-use-a-personal-access-token.md), with its limits stated): it carries everything the person can do, lives for months, and cannot be narrowed to one bot's repositories.
- A GitHub App user-to-server token per person. Lost: it acts as the person and cannot be narrowed below the app's installations, so every bot would get every repository.
- Waiting for the credential broker. Lost for now: it is several issues away, needs TLS interception, and does not cover SSH. A token that GitHub itself narrows and expires is the control available today, and moves behind the broker without a change to the screen when the broker lands.
- Bot identities at the host. Lost to [0006](0006-credentials-belong-to-users-or-spaces.md): the connection belongs to the space, and access to a bot is a grant on it.

## Consequences

Commits and pull requests are made as the app, which is what a bot is. A token is inside the sandbox for the command's life, so a steered bot can use it against its own repositories until it expires; GitHub's narrowing and expiry, not the redactor, bound the harm. Default-branch protection at the host stays the person's control over pushes. A self-hoster registers one GitHub App. Another host needs only an adapter that passes the git host conformance suite.

## Reopen when

The credential broker is built and can swap a placeholder for git over HTTPS, or a host offers per-request credentials that never enter the sandbox.
