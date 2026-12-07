# 20. Git hosts

Bots that work on code clone, push and open pull requests from their sandboxes. A space connects accounts at a git host once, and owners and admins choose which bots may use each, with which repositories and whether they may write. An account is reached through the operator's host app or, as an option that needs no operator setup, a personal access token. The decisions are [ADR 0031](../adr/0031-git-access-through-a-host-app-and-per-command-tokens.md) and [ADR 0032](../adr/0032-git-accounts-may-use-a-personal-access-token.md).

## The interface

`IGitHost` in `src/Drover.Domain/Git/` is provider-neutral. An adapter implements it and passes `GitHostConformance` (`tests/Drover.Adapters.Conformance/Git`).

| Member | What it does |
| --- | --- |
| `Kind`, `DisplayName`, `GitHost` | The stored name (`github`), the name a person reads, and the host git talks to (`github.com`) |
| `SetupProblem` | What the operator has not set up, in plain words, or null |
| `InstallAddress` | Where a person adds this server's app to another account at the host |
| `AcceptsTokens` | Whether a person may connect with a personal access token. A host that does not throws `NotSetUp` from the two token members |
| `ListTokenAccounts` | Checks a token and lists the accounts it reaches, each with id `token:{login}`. The token is used for these calls and never kept |
| `ListTokenRepositories` | The repositories a token reaches in one owner's account |
| `BeginSignIn`, `PollSignIn` | A device sign-in. Once approved, the accounts the person may connect; the person's token is dropped |
| `ListRepositories` | The repositories this server may reach in an account |
| `IssueCredential` | A credential for exactly the repositories and access level asked, which expires on its own |

Failures are `GitHostException` with `NotSetUp`, `Unavailable`, `Refused` or `Malformed`, and a sentence that never holds a code, a token, or the host's answer.

## GitHub

`Drover.Adapters.GitHub` uses the operator's GitHub App ([self-hosting guide](../self-hosting.md#git-hosts)). No package: five HTTP calls.

- **Sign-in** is the app's device flow (`login/device/code`, then `login/oauth/access_token`), so every client works the same, a phone included, and the server needs no return address. The person's user token reads `GET /user/installations` once: the app's installations that person can reach, which is the proof that they may connect each. When the operator set the app's client secret, the token is then revoked (`DELETE /applications/{client_id}/token`); otherwise it is left to expire. It is never stored.
- **An account** is an installation. The space stores its id and login, never a credential.
- **A credential** is an installation token: the app signs a nine-minute RS256 token with its private key and asks `POST /app/installations/{id}/access_tokens` with the bot's repositories (left out for every repository) and permissions. Read is `contents: read`; write is `contents: write` and `pull_requests: write`; both have `metadata: read`. GitHub ends the token within an hour.
- Answers are read up to a megabyte; lists up to ten pages of a hundred.

## Personal access tokens

A token is an option for an account whose owner has not installed the app, or on a server whose operator set no app up (the Git screen then offers only tokens). Everything after connecting is the same as for an app account except what a host cannot do.

- **Checking.** `POST /git/token` sends the token to `GitSignIns.CheckToken`, outside any transaction. The GitHub adapter reads `GET /user`, `GET /user/orgs`, and up to ten pages of `GET /user/repos?affiliation=owner,collaborator,organization_member`, and returns the person, their organizations and the owner of every repository the token can read, so a fine-grained token that cannot list organizations still finds the ones it has repositories in. The accounts are held with the token in memory for the person who sent it, in that space only, for ten minutes, and the attempt id then connects one of them like after a sign-in.
- **Storing.** `GitAccountService.Connect` stores the token as a `git_token` secret (space audience) and records its id in `git_accounts.token_secret_id`; `Disconnect` deletes it. The request is an inbound credential form: `ToString` prints nothing, and no response, log line or audit row carries a token (the audit row says only `Auth: token`).
- **Using.** `GitHostAccess.ForCommand` reveals the token of each token account in the same short transaction that reads the bot's access, and puts it in the command's environment exactly like an app credential, with the same scrubbing and redactor. No host is asked and nothing is cached; the credential's username is the account's login.
- **No narrowing.** A host cannot restrict a token per bot, so the API refuses `read` and chosen repositories for a token account (`GitAccountService.TokenAccessProblem`) and bots given one always have write to every repository, meaning: whatever the token allows. The person limits the token at the host (a fine-grained token, chosen repositories, an expiry). The screen says this where the token is pasted and where bots are chosen.
- **Naming.** A person may name a token when connecting it (`label`, at most sixty characters of one line of plain text), so two tokens are told apart on the Git screen and in the audit log.
- **Whose.** `DeploymentPolicy.GitTokens` says whose a token is. Under `Space` (self-hosted) it is the space's: stored with the space audience, usable by any bot given the account, in anyone's run. Under `Person` (the hosted preset, [ADR 0033](../adr/0033-a-git-token-is-private-to-its-person-on-a-shared-server.md)) `Connect` stores it private to the person (`secrets.audience_user_id`) and sets `git_accounts.token_is_personal`. The vault then reveals it only in that person's runs, so `ForCommand` hands another person's command nothing for that account, and `GitAccountService` refuses `SetAccess` and `Disconnect` from anyone else (`GitWords.NotYours`, 403 on disconnect). `GitHostAccess.ListRepositories` refuses them too. Two people may each connect the same account with their own token; one person may not connect it twice.
- **What a token reaches.** A connected token account's menu offers "See what this token reaches": `GET /git/accounts/{id}/repositories` read from the host with the token and shown a page at a time, filtered by name. Nothing is stored from the answer.
- **Rotation.** Disconnect and connect again with a new token. A token the host has revoked fails at the host, in the bot's command.

## Data

`git_accounts` and `git_access` are space-owned ([02-data-model.md](02-data-model.md)). `git_accounts.token_secret_id` names the vault secret of a token account and is null for an app account. `label` is the optional name of a token. `token_is_personal` is true when the secret is private to `connected_by_user_id`. An app account is unique per space; a token account is unique per space and person. A bot with no `git_access` row has no access. `repositories` holds lowercase names without the owner; empty means every repository the installation reaches. Names are checked against `GitRules` because they are written into the credential helper's shell text: logins `^[a-z0-9](?:[a-z0-9-]{0,38})$`, repositories `^[a-z0-9._-]{1,100}$`, at most 100 named repositories per bot and 200 bots per account. Bots are archived, not deleted, so their rows stay valid.

## API

Under `/api/spaces/{spaceId}`. Owners and admins, except the last route, which members may read.

| Route | What it does |
| --- | --- |
| `GET /git` | The hosts this server offers, each with its `setupProblem` and install address, the connected accounts with every bot's access (a token account with its `label` and whether it is private), and `personalAccessIsPrivate`, which says a token pasted here stays private to its person |
| `POST /git/token` | Checks a personal access token and returns an attempt id and the accounts it reaches. The token is never returned. Connect one with `POST /git/accounts` and that id |
| `POST /git/sign-in` | Starts a device sign-in at a host. Returns the address and user code; the device code stays on the server |
| `GET /git/sign-in/{attemptId}` | Where it stands. The server asks the host at most once per the host's interval. Once done, the accounts found, each marked if already connected |
| `POST /git/accounts` | Connects an account a finished sign-in found. A token account may be given a `label` |
| `DELETE /git/accounts/{id}` | Disconnects it and removes every bot's access. A token private to another person is refused with 403 |
| `PUT /git/accounts/{id}/access` | Replaces every bot's access: `read` or `write`, and the repositories. A token private to another person is refused |
| `GET /git/accounts/{id}/repositories` | The account's repositories, asked of the host |
| `GET /bots/{botId}/git` | What one bot may use. Never a credential |

`GitSignIns` holds an attempt in the server's memory for the person who started it, in that space only, until its code runs out, then ten more minutes to choose. Starting another at the same host ends the first. `GitAccountService` checks `MaxGitAccountsPerSpace` under a per-space lock and records `git_account.connected`, `.access_changed` and `.disconnected` in `audit_log`. Routes that ask a host open no transaction while they wait.

## In the sandbox

`SandboxBroker` asks `GitHostAccess.ForCommand` before each command, for the bot whose command it is, a person's command in that bot's sandbox included. It reads the bot's access in a short tenant transaction, closes it, then gets a credential per account: reused while it has more than twenty minutes left, keyed by space, account, bot, access and repositories, and held only in memory. An account its host cannot serve right now is left out, and the command still runs.

`GitCommandEnvironment` puts it in that one process's environment, never in the command text or a file:

- `GIT_CONFIG_COUNT` and `GIT_CONFIG_KEY_n`/`GIT_CONFIG_VALUE_n` set, for each host, an empty `credential.https://{host}.helper` (clearing any other helper), the helper itself, and `useHttpPath`.
- The helper picks a credential by host and owner, the first part of the path, so two accounts on one host stay apart, and answers nothing for any other.
- `DROVER_GIT_USER_n` and `DROVER_GIT_TOKEN_n` hold the values. The helper reads them; they are never written into its text.
- `GIT_TERMINAL_PROMPT=0`, so git fails instead of waiting for a prompt.

Each token is scrubbed from the command's streamed output and result (`CommandTranscript`, held back across chunks), and handed to the run's `Redactor` (`BuiltinToolCall.RememberSecret`), which scrubs it from every later result, a file read back included. A `sandbox.run` description tells the model that git over HTTPS already has its access.

The token is in the sandbox for the command's life. A bot steered by something it read can use it against its own repositories, at its own access level, until it expires. GitHub's narrowing and expiry bound that, not the redactor. Protecting the default branch at the host keeps pushes to branches. In a sandbox several bots share, a token a command writes to a file can be read by the next command there. When the credential broker is built ([07-sandbox.md](07-sandbox.md)), the token can stay outside the sandbox for git over HTTPS without a change to this screen or API.

## Policy

`MaxGitAccountsPerSpace` ([16-deployment-policies.md](16-deployment-policies.md)): 50 self-hosted, 10 hosted. `GitTokens`: `Space` self-hosted, `Person` hosted. On a shared server every space uses the operator's one app, so its rate limit and standing at the host are shared.

## Interface

The Git screen, for owners and admins: what the operator has not set up, with a link here (and, when the host takes tokens, the screen stays usable with a masked token field); signing in with a code; the accounts found; and for each connected account, which bots may read or write which repositories. The bot editor's Sandbox section lists what that bot may use.
