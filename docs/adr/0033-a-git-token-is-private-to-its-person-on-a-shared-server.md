# 0033. A git token is private to its person on a shared server

- Status: Proposed in its pull request
- Date: 2026-12-01
- Source: [20-git-hosts.md](../architecture/20-git-hosts.md)
- Amends: [0032](0032-git-accounts-may-use-a-personal-access-token.md)

## Context

[0032](0032-git-accounts-may-use-a-personal-access-token.md) keeps a personal access token for the space and rejected a token per person: a bot works for the space, and an admin who does not want a token shared should not paste one. That fits a self-hosted server, where the person who pastes the token runs the space. It does not fit a shared one. There a token is a person's own credential, it can do everything that person can at the host, and under 0032 any bot given its account would use it in anyone's run. People will paste a token only if it stays theirs and still works for their bots.

A token also has no name, so two tokens for one account, or two accounts, cannot be told apart, and a person cannot see what a token reaches without giving a bot access and watching it fail.

## Decision

A deployment rule, `GitTokens`, says whose a token is: `Space` (self-hosted, as 0032) or `Person` (hosted preset).

Under `Person`, the vault stores the token as a secret private to the person who pasted it (`secrets.audience_user_id`, the same row-level security that keeps a personal model sign-in private), and `git_accounts.token_is_personal` records it. Consequences, all enforced by the server and by row-level security rather than by the screen:

- A bot's command gets the token only when that person starts it. For anyone else the vault does not reveal it, and the command runs as if the bot had no access to that account.
- Only that person can change which bots use the account, disconnect it, or read what it reaches. Another owner or admin is refused with a sentence.
- Two people can each connect the same account with their own token. One person cannot connect it twice.
- Which bots may use the account stays a choice of the person who owns the token. They are still all-or-nothing per bot: a host cannot narrow a token.

A token has an optional name, at most 60 characters of one line of plain text, chosen when it is connected. The Git screen shows it in the account's line, and a connected token account offers "See what this token reaches": the repositories the token can read in that account, listed a page at a time and filtered by name, read from the host when the sheet opens. Nothing is stored from the answer.

## Alternatives considered

- Refuse personal tokens on the hosted preset, leaving only the host app. Lost: the app cannot reach accounts whose owner will not install it, which was the reason for 0032, and people asked for tokens they can trust to stay theirs.
- Keep tokens space-owned and tell people not to paste one. Lost: a shared server cannot rely on a sentence for a credential that outlives the session.
- Hide the account from other people instead of refusing them. Lost for now: an account's bots and who connected it are already visible to the space's owners and admins, and hiding rows needs a user-owned table the connect flow does not yet have.

## Consequences

On a hosted server a token still lives in the vault for as long as the account is connected, but only its owner's runs can reveal it. A scheduled or delegated run uses the identity of whoever started it, so a bot that depends on a person's token stops getting it when someone else starts the run. When a person leaves a space their token stays in the vault until an owner removes the account, and nothing reveals it. Switching a server from `Space` to `Person` leaves existing tokens space-owned until they are connected again.

## Reopen when

The credential broker can swap a placeholder for git over HTTPS, so a token can stay outside the sandbox and read or chosen repositories can be enforced for it.
