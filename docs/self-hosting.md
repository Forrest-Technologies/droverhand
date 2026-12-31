# Self-hosting DroverHand

This guide covers running DroverHand on a machine you control: reaching it from other devices, setting its public address, backing up, restoring, and moving to another machine. For the first start, see the [README](../README.md#quick-start).

## What has been tested

| Part | State |
| --- | --- |
| Start, restart, and data kept across restarts | Tested on macOS with Docker |
| Setup, chat, the bot editor, tool connections with a header | Tested on macOS with Docker |
| A live model provider key | Not verified for this guide |
| A tool server sign-in | Not verified for this guide |
| The HTTPS proxy on a real domain | Not verified for this guide |
| Backup and restore as written below | Not verified for this guide |

Where a section below covers an untested part, it says so.

## What runs

`docker compose up --build` starts `db` (PostgreSQL), two one-shot services that prepare secrets and the database, and `drover`. It listens on `127.0.0.1:8080` only. The first start prints a setup address and a one-time setup code in the `drover` log:

```sh
docker compose logs drover
```

The image serves the browser client at `/`. Until 2026-11-20 it was served at `/native/`; that address now sends the
browser to the same address at `/`. An app installed from `/native/` is moved to `/` the next time it is opened and
keeps its own window. Notifications a browser had on at `/native/` are turned on again at `/` the next time the
person signs in, when the browser still allows them; otherwise DroverHand says to turn them on again. `DROVER_BUILD_NATIVE` no
longer exists: the image always includes the browser client.

## Reaching DroverHand from other devices

`compose.yaml` binds DroverHand to this machine only. To open it from a phone or another computer, put HTTPS in front with the proxy overlay.

1. Point a domain name at the machine.
2. Open ports 80 and 443 to it. The proxy needs them to obtain a certificate.
3. Start both files together:

```sh
DROVER_DOMAIN=drover.example.org docker compose -f compose.yaml -f compose.proxy.yaml up --build
```

To enable HTML previews, point a second DNS name at the same proxy and add the preview override:

```sh
DROVER_DOMAIN=drover.example.org DROVER_PREVIEW_DOMAIN=drover-preview.example.net \
  docker compose -f compose.yaml -f compose.proxy.yaml -f compose.preview.yaml up --build
```

Replace both names with names you control. The preview name must be on a separate site, such as `example.net` when
the application is on `example.org`. This boundary keeps bot-written HTML away from application cookies. Put both
values in a file named `.env` beside `compose.yaml` to keep them between runs. The server conservatively compares
the final two DNS labels. Choose names with different final two labels if a multi-label public suffix causes rejection.

The overlay adds a `proxy` service that gets and renews the certificate, redirects HTTP to HTTPS, and forwards to DroverHand. It gives the compose network a fixed subnet (`DROVER_PROXY_SUBNET`, default `172.30.80.0/24`) and the proxy a fixed address in it (`DROVER_PROXY_ADDRESS`, default `172.30.80.250`). DroverHand trusts the forwarded client address and scheme from that address only. If the default subnet clashes with another network on the machine, set both variables.

The overlay was not tested on a real domain for this guide. If the certificate is not issued, read the proxy log with `docker compose -f compose.yaml -f compose.proxy.yaml logs proxy`.

### A proxy of your own

Skip the overlay and set two things on the `drover` service:

| Setting | Value |
| --- | --- |
| `DROVER_PUBLIC_URL` | The address people open, such as `https://drover.example.org` |
| `DROVER_PREVIEW_URL` | A separate HTTPS site used only for untrusted HTML previews, such as `https://drover-preview.example.net` |
| `Drover__Proxy__TrustedAddresses__0` | The proxy's address or network, as DroverHand sees it |

Route both HTTPS names to the DroverHand server. Preview routes are refused on the application name. Application and API
routes are refused on the preview name. If `DROVER_PREVIEW_URL` is absent, file downloads continue to work and HTML
preview explains what the operator must configure. Do not record preview query strings in proxy access logs. The
provided overlay discards access logs for the preview name because its query carries the one-use grant.

Without the trusted-address setting DroverHand still works, but every person shares the proxy's address for the sign-in
limit. Never set `ASPNETCORE_FORWARDEDHEADERS_ENABLED`; the server refuses to start with it.

## Sandboxes

A sandbox is an isolated computer in which a bot can run code, keep files and drive a screen. Sandboxes are off until you give the server a provider; bots without one work as before.

### Docker

Docker sandboxes need no account and no steps. `docker compose up --build` builds the sandbox image and starts a small gate and a socket proxy that give the server the few Docker calls it needs on this machine's engine, and nothing else: the Docker socket is never given to the server or to a sandbox. Turn Sandbox on in a bot and it gets a container with its own work volume.

What to know:

- Each sandbox is a plain container, not a virtual machine. It runs as a non-root user with every capability dropped, a read-only root, 2 GB of memory and 2 CPUs by default. Use it on a server for people you trust. A server set to hard-boundary-only sandboxes does not offer it.
- Network access works with no setup. A bot set to named hosts or open access gets a private network of its own with no route out. Its traffic goes through the server's egress proxy (port 8081, reachable only from sandbox networks), which checks the bot's setting on every connection and never connects to a private address. A bot set to named hosts can also always reach code hosts, package registries, language and operating system downloads and model provider APIs, so installing packages works without listing them. Choosing open shows a warning in the editor first. A bot set to off has no network at all, IPv6 included. Tools in a sandbox that ignore the standard proxy variables cannot reach the internet. Docker sandboxes offer network access only when the server itself runs in a container, which compose does.
- Both sandbox images come with the common developer toolchains, so a bot does not download them itself: Python 3 with pip, venv and pipx, build-essential, the .NET SDK 10 and 11, Node.js LTS with pnpm and yarn through corepack, Rust, and the GitHub CLI ([sandbox-images/README.md](../sandbox-images/README.md)). That makes the base image about 2.6 GB on disk, and its first build downloads several hundred megabytes.
- A sandbox with a screen uses a second image, `drover-sandbox-desktop:local`, which `docker compose up --build` builds too (about 3.2 GB on disk; the build time is below). It adds a desktop session and Firefox. Firefox reaches the internet through a small relay inside the sandbox that signs in to the egress proxy for it, so it never asks for a proxy password. It runs with the same restrictions as any sandbox, and it has a network only when the bot is set to one, through the same egress proxy. A sandbox with a screen gets at least 4 GB of memory, however small a size the bot is set to. To turn screens off, set `Drover__Sandbox__Docker__DesktopImage` to an empty value; the editor then does not offer Desktop.
- A bot's sandbox size (Small, Standard, Large or a custom number of cores and memory) is passed to the container, and it is kept when the sandbox is made again to turn its network on or off. A server set to the hosted rules limits a sandbox to 2 cores and 2 GB; a self-hosted server has no limit unless you set `MaxSandboxCpu` or `MaxSandboxMemoryMb` ([deployment policies](architecture/16-deployment-policies.md)).
- When a sandbox goes idle the server stops its container. Files in the home folder stay; anything that was running does not.
- Rebuilding the sandbox images (`docker compose up --build` after an upgrade) updates existing sandboxes too: when a stopped sandbox resumes and its image has been rebuilt, the server makes its container again from the new image around the same home folder and settings. A sandbox that is running keeps its image until it next goes idle.
- The proxy mounts the host's Docker socket and runs as root with all capabilities dropped, because that socket belongs to root. It only answers the docker-gate service, which reads each request that makes a container, network or volume and refuses any it does not recognise exactly (the sandbox image and the desktop image are the only images it allows). The gate answers only the drover service. If Docker on this host does not use `/var/run/docker.sock` (a rootless engine, for example), put `DOCKER_SOCKET=/path/to/docker.sock` in `.env` beside `compose.yaml`.
- The status page says when the engine does not answer or the sandbox image is missing (`docker compose build sandbox-image`). A missing desktop image shows only when a sandbox with a screen is asked for (`docker compose build sandbox-desktop-image`).

| Setting | What it does |
| --- | --- |
| `Drover__Sandbox__Docker__Endpoint` | The engine's proxy. Compose sets `tcp://docker-gate:2375`. Removing it turns Docker sandboxes off |
| `Drover__Sandbox__Docker__Image` | The image a sandbox starts from. Default `drover-sandbox:local`, which compose builds. The server never pulls one |
| `Drover__Sandbox__Docker__Runtime` | A stronger container runtime the host has, for example `runsc`. Default empty, the engine's own |
| `Drover__Sandbox__Docker__DesktopImage` | The image a sandbox with a screen starts from. Default `drover-sandbox-desktop:local`, which compose builds. Empty means no sandbox has a screen |
| `Drover__Sandbox__Docker__DesktopMemoryMb`, `DesktopSharedMemoryMb` | The least memory and the shared memory (`/dev/shm`) of a sandbox with a screen. Defaults 4096 and 512 |
| `Drover__Sandbox__Docker__MemoryMb`, `Cpus`, `PidsLimit` | What each sandbox may use. Defaults 2048, 2 and 1024 |

With an E2B key set as well, the server uses E2B; set `Drover__Sandbox__Provider` to `docker` to use Docker anyway.

### E2B

E2B runs each sandbox as a remote machine at the provider. You need an account there, and the provider bills you for the time sandboxes run; a sandbox with a screen is a much larger machine than one without ([sandboxes](architecture/07-sandbox.md)).

1. Create an API key at the provider.
2. Put `E2B_API_KEY=e2b_...` in `.env` beside `compose.yaml` and run `docker compose up -d`. The key is held in memory only; `.env` is not tracked by git.

If you need more than that one line, these settings go beside it on the `drover` service:

| Setting | What it does |
| --- | --- |
| `Drover__Sandbox__E2B__ApiKeyFile` | Use a file holding the key instead of the value above. Never set both; the server stops at start if you do. |
| `Drover__Sandbox__E2B__Domain` | The provider's domain. Default `e2b.app`. |
| `Drover__Sandbox__E2B__Template` | The machine a sandbox starts from. Default `base`. |
| `Drover__Sandbox__E2B__DesktopTemplate` | The machine a sandbox with a screen starts from. Default `drover-desktop`: the provider's desktop image at 2 vCPU and 2 GB, which you build once with `E2B_API_KEY=... python3 scripts/e2b-build-desktop-template.py`. Set `desktop` to use the provider's own 8 vCPU, 8 GB machine instead; it costs about four times as much for every second a sandbox runs. |

The server stops at start, naming the setting, when a key does not start with `e2b_`, when both key settings are set, or when the key file is not readable. No key means no sandboxes, which is not an error.

One setting tunes how long a person's command may run in a bot's sandbox:

| Setting | What it does |
| --- | --- |
| `Drover__Sandbox__PersonCommandSeconds` | How long one command a person runs in a bot's sandbox may take, in seconds. Default `300`, no fixed ceiling; the deployment rule `MaxSandboxCommandSeconds` still stops it first, and you can raise that one too |

### Other providers

Daytona ([#660](https://github.com/Forrest-Technologies/droverhand/issues/660)) and Novita ([#141](https://github.com/Forrest-Technologies/droverhand/issues/141)) each add their own subsection when they land.

### After it is on

Turn Sandbox on in the bot's editor, then grant the sandbox tools the bot may use. The bot's sandbox page is at `/bots/{botId}/sandbox`. Self-hosted limits are `MaxSandboxCommandSeconds` (3600), `MaxSandboxFileBytes` (50 MB) and `MaxSandboxIdleMinutes` (60); what they bound is in [deployment policies](architecture/16-deployment-policies.md). To turn sandboxes off again, remove `E2B_API_KEY` from `.env` and run `docker compose up -d`; an empty value means no provider is registered. Nothing then clears sandboxes that already exist: with no key the server registers no sandbox provider, no sandbox tools and no sweep, so the rows stay in DroverHand and the sandboxes stay at the provider with their files until someone removes them in the provider's own console; check the provider's pricing for paused sandboxes. Leave the key in until they have been cleared if you want the server's sweep to handle them. [Issue 649](https://github.com/Forrest-Technologies/droverhand/issues/649) covers sandboxes left at a previous provider.

## Uploads

A file someone uploads and never attaches to a message is kept for seven days and then removed by the server's sweeper. Set `Files__UnsentUploadDays` on the `drover` service to change that: a number of days, or `0` to keep unsent uploads forever. A value above 100,000, or below 0, stops the server at start and says why; the setting never reaches the sweeper as a smaller cutoff than a day, whatever it is set to.

## Git hosts

Bots can clone, push and open pull requests from their sandboxes once you register a GitHub App for this server and a space admin connects an account on the Git screen. The app is yours: it decides what any bot on this server could ever reach, and each bot gets a token narrowed below that, per command, valid at most an hour ([git hosts](architecture/20-git-hosts.md)).

1. On GitHub, open Settings, Developer settings, GitHub Apps, New GitHub App. Give it a name and any homepage address.
2. Tick **Enable Device Flow**. No callback address is needed. Leave **Active** under Webhook off unless you want prompt [board updates](architecture/26-project-boards.md#repository-setup).
3. Under Repository permissions, set **Contents** to Read and write and **Pull requests** to Read and write. Metadata stays Read-only. For optional project boards, also enable read access to **Checks**.
4. Choose who can install it: only your account, or any account if people outside it will connect theirs.
5. Create it. On its page, note the **Client ID** and the app's name in its public address (`github.com/apps/<name>`), and generate a **private key** (a `.pem` file).
6. Optional: generate a **client secret**. With it, a person's sign-in token is revoked the moment it has listed their accounts instead of expiring on its own.
7. Install the app on the accounts and repositories bots may use. Protect the default branch of each repository you want only people to change.

Then set these on the `drover` service, in `.env` beside `compose.yaml` (`compose.yaml` passes the first three):

| Setting | What it does |
| --- | --- |
| `DROVER_GITHUB_CLIENT_ID` (`Drover__Git__GitHub__ClientId`) | The app's client id |
| `DROVER_GITHUB_APP_SLUG` (`Drover__Git__GitHub__AppSlug`) | The app's name in its address, for the "Add the app on GitHub" link |
| `DROVER_GITHUB_PRIVATE_KEY` (`Drover__Git__GitHub__PrivateKey`) | The private key, as one line with `\n` where its line breaks were |
| `Drover__Git__GitHub__PrivateKeyFile` | A file holding the key instead. Never set both; the server stops at start if you do |
| `Drover__Git__GitHub__ClientSecret` | The optional client secret |
| `Drover__Git__GitHub__WebAddress`, `ApiAddress`, `GitHost` | For GitHub Enterprise Server: its web and API addresses (https) and git host name |

For optional [project boards](architecture/26-project-boards.md#repository-setup), set `DROVER_GITHUB_WEBHOOK_SECRET` in the Compose environment if you enable app callbacks. The same guide describes a [public project installation](architecture/26-project-boards.md#public-project-installation) that needs no bot credentials.

The key is held in memory only, never in the database or a log. Without these settings the Git screen says what is missing, and a person can still connect with a personal access token pasted on that screen, which needs no app and no settings here. A token cannot be narrowed per bot: a bot given its account gets everything the token allows, so give people a fine-grained token limited to what bots need. The token is kept encrypted in the database like a model key. A bot also needs a network setting that reaches `github.com`.

## Local model servers

The provider list on Connect a model includes servers that run on a computer of your own: LM Studio, Ollama, vLLM and llama.cpp. Their addresses (`localhost` or `127.0.0.1` and a port) are where the server of that provider listens when it runs on the same computer as the DroverHand server. "This computer" means the one the DroverHand server runs on, not the one holding your browser or phone. When DroverHand runs in a container, `localhost` is the container, so use "Change address" and enter an address the container can reach, such as `http://host.docker.internal:11434/v1` (add `extra_hosts: ["host.docker.internal:host-gateway"]` to the `drover` service on Linux). A server that sets `AllowPrivateAddresses` to false does not list these providers and refuses private addresses.

## Before you expose it

- Finish setup before making DroverHand available over the internet. Read the one-time code from `docker compose logs drover`.
- Leave open registration off for a private server. With open registration, immediate sign-up reveals whether an address already has an account. Set up [account email](#account-email) and enable `Drover__Policy__Rules__RequireEmailVerification` on the API to require a 30-minute code before sign-up. Without a sender, that setting blocks registration.
- Set `Drover__Policy__Rules__AllowPrivateAddresses=false` on the `drover` service if you do not need model and tool connections to private networks. DroverHand refuses to start with open registration and private addresses both enabled. The services you name in the server's own configuration (the speech container of `compose.voice.yaml`, a search service beside the server) keep working either way: the rule covers addresses a space, a person, or a bot supplies, not yours.
- Keep database and key ring backups private. Together they can be used to read stored secrets.

## Account email

Choose one provider for the server. Leave the provider and SMTP host empty to keep email off. An operator can always run `docker compose run --rm drover --reset-password person@example.com` at a terminal and give the person the one-time code privately.

Set `DROVER_PUBLIC_URL` to the address people use to reach the server. For SMTP, put these settings in the Compose `.env` file, replacing the example addresses with your relay and sender.

```dotenv
Drover__Email__Provider=smtp
Drover__Email__Smtp__Host=smtp.example.org
Drover__Email__Smtp__From=accounts@example.org
Drover__Email__Smtp__Port=587
Drover__Email__Smtp__Security=StartTls
```

If the relay requires sign-in, set `Drover__Email__Smtp__Username` and `Drover__Email__Smtp__PasswordFile`. The default requires STARTTLS. For TLS from the first byte, use `SslOnConnect` and the relay’s TLS port. Only a loopback relay can use `None`.

For Resend, set `Drover__Email__Provider=resend`, `Drover__Email__Resend__From` to a sender on your verified domain and `Drover__Email__Resend__ApiKeyFile` to the key file.

File paths refer to files inside the `drover` container. Mount the file read-only in a Compose override, readable by the service with mode `0600`. To supply a credential through the environment instead, remove the `File` suffix from its setting and omit the file setting. Keep credentials out of version control. Each provider defaults to a 30-second timeout, adjustable with its `TimeoutSeconds` setting.

The API accepts up to six requests per address and 500 overall per hour. Set `Drover__Policy__Rules__MaxAccountEmailsPerRecipientPerHour` and `Drover__Policy__Rules__MaxAccountEmailsPerHour` to adjust these limits. The hosted preset only allows lower limits.

Run `docker compose up -d drover` to apply changes. Check **Email** in server status for the sending domain or the most recent delivery failure. Request a reset for your own account to check delivery. A code works once within 15 minutes. Requesting another code replaces it.

## The public address

`DROVER_PUBLIC_URL` is the address people open DroverHand at. It is empty by default, which is fine on one machine. Tool server sign-ins need it, because the tool server sends the person back to this address. The overlay sets it for you from `DROVER_DOMAIN`.

The status page (`/status`, for admins) has a row for it. It warns when the address is plain HTTP on a name other than this machine.

## Starting a routine from another system

A routine can be started by a call instead of a time. In a bot's Routines, choose **When called from another system**. Saving it shows the routine's address and its secret once; copy the secret then, because DroverHand keeps only a fingerprint of it. **Replace the secret**, a button on the open routine's row, makes a new one and ends the old one at once.

The other system sends the secret in the `X-Drover-Secret` header and anything it likes as the body:

```sh
curl -X POST "https://drover.example.com/api/calls/ADDRESS_KEY" \
  -H "X-Drover-Secret: $DROVER_ROUTINE_SECRET" \
  -H "Content-Type: application/json" \
  --data '{"build":"1482","status":"failed"}'
```

A call that starts the routine is answered `202` with no body. Every refusal (a wrong secret, an unknown address, a routine that is off, a paused bot, a routine whose maker is no longer an owner or admin, a body that is too large, too many calls in an hour, too many calls from one address, a call that would queue nothing because the routine's earlier message still waits) is `404` with the same empty body and the same headers, so the answer tells a stranger nothing. How long the answer takes differs by path. The routine's row counts the calls today and how many were refused.

- `Drover__Policy__Rules__AllowCallRoutines` turns these routines on or off. It is on for a self-hosted server.
- `Drover__Policy__Rules__MaxCallBodyBytes` is the largest body taken (1 MB by default).
- `Drover__Policy__Rules__MaxCallsPerRoutinePerHour` is how many calls start one routine in an hour (60 by default).
- `Drover__RoutineCallRateLimit__PermitLimit` and `Drover__RoutineCallRateLimit__Window` limit the calls from one address, across every routine on the server (60 a minute by default).

The limit by address counts the address DroverHand sees. Behind a reverse proxy, name the proxy in `Drover__Proxy__TrustedAddresses__0`, or every caller shares the proxy's address and the server takes 60 calls a minute in all. A CI system that calls from one outgoing address also shares one limit; raise it if that system calls more often.

The body reaches the bot as quoted material from outside, never as instructions, and the run that reads it is treated as having read something untrusted.

## Signing in to a model provider

Signing in with a person's own account in place of a key is being added one provider at a time ([#526](https://github.com/Forrest-Technologies/droverhand/issues/526)); the server side is in place. Each person signs in for themself, and a bot uses that account only for work it does for that person ([model providers](architecture/15-model-providers.md#signing-in-with-a-subscription)). On a self-hosted server every sign-in kind is on. GitHub Copilot needs the operator's GitHub OAuth app first: set `Drover__Models__SignIn__copilot_signin__ClientId` and `Drover__Models__SignIn__copilot_signin__ClientSecret` on the `drover` service, with callback `http://127.0.0.1:1455/auth/callback`. Poe needs `Drover__Models__SignIn__poe_signin__ClientId`. Register the app at https://poe.com/api/clients. A localhost callback works without being registered. Web and phone sign-in is not offered, because an https callback must match a registered redirect exactly and this server's return address changes with every attempt. The xAI plan kind is on for a self-hosted server and refused on the hosted service. Its client id and addresses have defaults. Whether a plan token is accepted at the inference address is unconfirmed. The other sign-in kinds need nothing set. To switch one off without a new release, list its kind: `Drover__Models__SignInOff__0=<kind>`.

Some sign-ins borrow the identifiers of a provider's own tool, because the provider offers no sign-in to other apps. Such a provider can change or block the flow at any time and can act against an account. You accept that risk by leaving the kind on. Every identifier, address, scope and header is a setting under `Drover:Models:SignIn:<kind>` (for example `Drover__Models__SignIn__xai_signin__ClientId`), so following a change needs no release.

### Claude plan

The Claude plan (`anthropic_signin`) runs the official Claude Code command line tool, unmodified, in a separate service: the Claude runner. Each person signs in to their own plan through the tool, and DroverHand stores only the id of that person's private profile in the runner, never a Claude token ([ADR 0040](adr/0040-claude-plan-through-the-official-cli.md)). The person running the server is responsible for their use of the Claude Code command line tool under Anthropic's terms: https://code.claude.com/docs/en/legal-and-compliance.

It needs nothing set up. `docker compose up` starts the runner beside the server, and the server reaches it at `http://claude-runner:8080`. The runner installs the tool with Anthropic's own installer into the `drover-claude-cli` volume the first time someone signs in with a Claude plan, not when it starts. While the install runs, the sign-in says so and asks the person to try again in a minute or two; if the install fails, it says so, the runner's log shows the installer's last output, and the next sign-in a minute later tries again. `DROVER_CLAUDE_CODE_VERSION` in `.env` picks the release it installs (2.1.332 by default, or another version number, `stable` or `latest`); to change it later, remove that volume and sign in again.

The runner is on two networks of its own: `claude-runner`, which the server reaches it on and which has no way out, and `claude-egress`, its way out. `claude-egress` is an ordinary Docker network: it reaches the internet, not only Anthropic, and also your private network (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16) and a cloud provider's metadata address (169.254.169.254). Compose cannot block addresses on a network by itself, so block those from the runner with your host's firewall (for example in Docker's `DOCKER-USER` chain) if that matters on your machine. The runner cannot reach the database and is not published to the host. The `init` service makes the secret the server and the runner share on the `drover-runner-secret` volume; the runner mounts no other secret. Sign-ins are kept on the `drover-claude-profiles` volume, one folder per sign-in; losing it signs everyone out of the Claude plan. The runner keeps a few more of any one person's turns waiting briefly beyond the two it runs for them.

Sizing: measured with version 2.1.332, the runner takes about 100 MB and 17 threads, each waiting sign-in about 150 MB and 11 threads, and each turn about 250 MB, 20 threads and 4 processes (a turn was measured with a tool listed; a long reply may take more). By default it runs up to 8 turns (`ClaudeRunner__MostTurns`) and keeps up to 4 sign-ins waiting (`ClaudeRunner__MostSignIns`), about 2.7 GB and 250 threads at most, inside a memory limit of 3 GB (`DROVER_CLAUDE_RUNNER_MEMORY`) and 512 processes and threads. Keep 100 MB + 150 MB × sign-ins + 250 MB × turns under the memory limit when you change either number.

The installer runs as the runner's own user and writes the tool into the `drover-claude-cli` volume, which the runner runs from; what it installs can read every Claude sign-in on the runner, as the tool itself must. Pin `DROVER_CLAUDE_CODE_VERSION` (2.1.332 by default, the release DroverHand was tested with) unless you want each fresh volume to take whatever the provider ships.

To turn the Claude plan off, set `DROVER_CLAUDE_RUNNER_URL=` (empty) in `.env` and start without the runner: `docker compose up --scale claude-runner=0`. The Claude plan card then says the runner is not set up. `Drover__Models__SignInOff__0=anthropic_signin` hides the kind instead. The models offered are the ones each person's plan offers, as the tool lists them, unless `Drover__Models__ClaudeRunner__Models__0` and onward name others. Without compose, set `Drover__Models__ClaudeRunner__Address` (an absolute `http` or `https` address) and `Drover__Models__ClaudeRunner__SecretFile` (or `Secret`) on the server and `ClaudeRunner__SecretFile` (or `ClaudeRunner__Secret`, at least 32 characters) on the runner.

Upgrading from a release where the Claude plan signed in by itself removes those older Claude sign-ins and their tokens from the server; each person signs in with their plan again.

## Use Google AI developer credits with Gemini

Eligible Google AI Pro and Ultra plans include monthly Google Cloud developer credits. Apply them to the billing account for your Gemini API project to cover eligible usage. Once the credits run out, API usage draws from your Prepay balance or is billed through Postpay. [Google Developer Program benefits](https://developers.google.com/profile/help/benefits)

1. Claim your cloud credits and apply them to a Cloud Billing account. Select **Always use this billing account** to apply future monthly credits to it. [Google Developer Program benefits page](https://me.developers.google.com/benefits)
2. In Google AI Studio, use a project linked to that billing account and create a Gemini API key for it. If the account uses Prepay, Google requires a positive prepaid balance before it applies eligible cloud credits. [Gemini API keys](https://aistudio.google.com/docs/api-key) · [Gemini API billing](https://aistudio.google.com/docs/billing#cloud-credits-prepay)
3. In DroverHand, open **Models → Add a model connection**. Select **Google Gemini**, enter a connection name, paste the key, and choose **Add connection**.
4. Open **More** on the saved connection and choose **Test connection**.

## Memory service

A bot with **Memory** on learns from its private conversations with a person and is given what fits when they talk again. Mem0 does this. It is part of the stack and starts with everything else. It learns nothing until the server owner chooses a chat model and an embedding model for it in [Memory models](#memory-models). Bots answer when it is away.

**What it is sent.** After a run, the person's new messages that run read, then the bot's final reply. Each message is sent with one run only. The reply is left out when the run read untrusted text. Attachments, tool calls, tool results and approval answers are never sent. Only conversations private to one person count. Mem0 is given ids for the person, the bot and the conversation, never a name or an address.

**What a bot is given back.** Before a run, DroverHand asks with the first 4,000 characters of the person's last message. Mem0 looks only in the conversations it is given: up to 1,000 of the most recent ones that person had with that bot, in that space. Facts come with the day they were learned, the newest first. Mem0 adds facts and never replaces one, so when two disagree the newer one is above. What does not fit is counted.

**A person's lead is given more.** It also recalls what the person's other bots learned from them, in the same space. It does not get anything from a bot the person keeps private, from one with **Memory** or the memory service off, or when their initiative is off or may not read conversations. Nobody else's conversations are ever included.

**Forgetting.** Deleting a conversation, or removing a member, asks the service to forget it within a minute, and again every half hour until it does. Turning off **Memory** for a bot stops both sending and recalling.

**Status** says whether the service is working, waiting for models, or can't be reached. DroverHand waits at most five seconds to recall and five to send. When the service does not answer, bots go on without it for 30 seconds before it is asked again, so an outage does not slow every message. What was said while it was away is not sent later.

| `.env` variable | Server environment variable | Default | What it does |
| --- | --- | --- | --- |
| `DROVER_MEMORY_PROVIDER` | `Drover__Memory__Provider` | `mem0` | `mem0`, `honcho`, or empty for no memory service. Without Docker Compose it is `mem0` once the address below is set. |
| | `Drover__Memory__Mem0__BaseUrl` | `http://mem0:8000` in Docker Compose | Where the service is. |
| | `Drover__Memory__Mem0__ApiKeyFile` | Made at first start in Docker Compose | A file with the service's key. `Drover__Memory__Mem0__ApiKey` takes the key itself. |
| | `Drover__Memory__RecallTimeoutSeconds` | `5` | The longest a reply waits for it. |
| | `Drover__Memory__RememberTimeoutSeconds` | `5` | The longest a write or a deletion waits. |
| | `Drover__Memory__RecallMaxCharacters` | `4000` | The most text a run is given. |

A server that had no memory service before it was updated uses Mem0 from then on. Set `DROVER_MEMORY_PROVIDER=` in `.env` to have none. A server that uses Honcho goes on using it. The hosted deployment policy allows no memory service, whatever is set.

### The service that ships

`docker compose up` also starts `mem0`, which holds Mem0 ([ADR 0072](adr/0072-mem0-is-the-memory-service-that-ships.md)). There is nothing to set. Its secrets are made at the first start, and it keeps what it learns in a database of its own, `mem0`, on the same PostgreSQL. Its login cannot open DroverHand's database, and DroverHand's logins cannot open this one.

It has no way to the internet and no port on the host. It reaches models only through the address in [Memory models](#memory-models), so it learns nothing until you choose them there. What was said waits for that, up to seven days.

DroverHand does not wait for it and answers without it. To run without it, set `DROVER_MEMORY_PROVIDER=` in `.env` and start with `docker compose up --scale mem0=0`.

| `.env` variable | Default | What it does |
| --- | --- | --- |
| `DROVER_MEM0_MEMORY` | `512m` | The most memory the service may take. |

What it keeps is in the four volumes of a [backup](#backup). A forgotten conversation is gone from its database at once, and stays in the backups you made before. To start again with nothing learned, stop the service and drop its database; the next `docker compose up` makes an empty one:

```sh
docker compose stop mem0
docker compose exec db dropdb --username postgres mem0
docker compose up -d
```

### Memory models

A memory service that you run beside DroverHand needs a chat model and an embedding model. It does not get a provider key. It calls a private address on the DroverHand server, and the server calls the model you chose with the connection's own key. Honcho uses the models configured on its own instance and does not use this address.

1. Sign in with the account you made at first setup. On a server that is older than this feature, it is the oldest account.
2. In a space you own or administer, add a connection with an API key, if there is none.
3. Open **Settings**, then **Memory models**, and choose a chat model and an embedding model. No one else sees this row. The embedding model needs an OpenAI connection or a compatible endpoint.

**What leaves your server.** Text of private conversations from every space on this server goes to the provider of the models you choose. Choose a provider you trust with that, or a model on your own computer ([local model servers](#local-model-servers)).

**What it costs.** The provider bills for every call. The spend is in **Usage** as memory, in the space that owns the connection.

Another embedding model means that the memory service builds what it recalls again. DroverHand asks you to confirm that.

| Server environment variable | Default | What it does |
| --- | --- | --- |
| `Drover__Memory__Relay__Port` | Off; `8082` in Docker Compose | The port of the private address. It must differ from the public port. |
| `Drover__Memory__Relay__SecretFile` | Made at first start in Docker Compose | A file with the secret a memory service sends as `Authorization: Bearer <secret>`. |
| `Drover__Memory__Relay__Secret` | None | The secret itself, at least 32 characters, where a file is not possible. |

In Docker Compose the address is `http://drover:8082/v1`, and the secret is on the `drover-memory-relay` volume. Compose does not publish the port. Never add it to `ports` or to a reverse proxy: whoever has the address and the secret can spend on your connection. The secret opens nothing else. To replace it, stop the server, remove that volume and start again.

### Honcho instead

DroverHand can use [Honcho](https://honcho.dev/docs/v3/documentation/introduction/overview) in place of Mem0. It is sent the same words under the same rules. What Mem0 has learned is not moved to it, or back.

1. Use Honcho Cloud or [run Honcho](https://honcho.dev/docs/v3/documentation/introduction/overview) on an address reachable from the DroverHand server. For self-hosting, use Honcho v3.6.2 or later, with session allowlists on the representation endpoint. If authentication is enabled, use a key that can create and delete DroverHand's workspaces.
2. For Docker Compose, set these variables in the deployment's `.env` and recreate the DroverHand server container. Use the URL as seen by the container. If both services run in Docker, this can be a service address on a shared network.
3. For other installations, set the corresponding environment variables and restart the server.

| Docker Compose | Server environment variable | Value |
| --- | --- | --- |
| `DROVER_MEMORY_PROVIDER` | `Drover__Memory__Provider` | `honcho` |
| `DROVER_HONCHO_BASE_URL` | `Drover__Memory__Honcho__BaseUrl` | The server URL, for example `https://api.honcho.dev`, without `/v3`. |
| `DROVER_HONCHO_API_KEY` | `Drover__Memory__Honcho__ApiKey` | The Honcho key. Leave this empty for a self-hosted instance with authentication disabled. |

Honcho uses the models configured on that instance. DroverHand uses a separate Honcho workspace for each person in each DroverHand space. A bot recalls only what it was told itself, and a person's lead is given no more than any other bot. Honcho blends a bounded share of relevant and frequent facts with recent ones, and may take time to derive facts after receiving a message.

Honcho accepts a deletion before it has finished it, and does not say when it has. DroverHand asks only about conversations that still exist, so what is being deleted is not recalled meanwhile. To remove data directly as an operator, [delete the session or workspace in Honcho](https://honcho.dev/docs/v3/documentation/features/advanced/deleting-data). A workspace belongs to one person in one DroverHand space.

Each HTTP request also has its own timeout (`Drover__Memory__Honcho__RequestTimeoutSeconds`, default 10 seconds) and response limit (`Drover__Memory__Honcho__MaxResponseBytes`, default 1 MiB). **Status** says that Honcho can't be reached when the last call in that space within an hour failed.

## Search by meaning

A bot can find what it was told in other words: "the invoice layout we agreed on" finds a message that says "put the logo at the top". It searches its past conversations with the person who asks, its notes about them, and the pages of its knowledge bases. It is off until you choose a model for it.

1. The database needs the `vector` extension of [pgvector](https://github.com/pgvector/pgvector). The PostgreSQL image in `compose.yaml` has it, and database setup turns it on. On a PostgreSQL of your own, install pgvector and run `CREATE EXTENSION vector SCHEMA public;` in the DroverHand database as a superuser. Without the extension everything else works, and **Status** says that search by meaning is off.
2. Open a model connection of the kind **Another compatible server** (or a named provider that speaks the same way), choose a model that makes embeddings, and say so in its model settings. The first model marked is the one the space uses. A model on your own computer works too ([local model servers](#local-model-servers)).
3. **Status** says how many messages still wait. A new index is filled in the background, newest first.

**What leaves your server.** The text of the messages, notes and knowledge pages in the space, private conversations included, is sent to the connection you chose, once for each text, and so is every question a bot searches with. Files, tool results and removed messages are not sent. Take the mark off the model to stop: the numbers are deleted, and the messages stay.

**What it costs.** The provider bills for every text. The spend is in **Usage**, under the bot whose text was read. Another model means that everything is read again.

| Server environment variable | Default | What it does |
| --- | --- | --- |
| `Drover__Models__Embeddings__BatchSize` | 96 | How many texts one request holds. Lower it when your model server refuses a request as too large. |
| `Drover__Models__Embeddings__MaxTextCharacters` | 8000 | The most characters of one text. |
| `Drover__Policy__Rules__AllowMemorySearch` | `true` | `false` turns the search off for every space. |
| `Drover__Policy__Rules__MaxIndexedMessagesPerSpace` | no limit | The newest messages of a space that are kept searchable. A search compares every vector it may read, so this also bounds how long one takes. |

## Backup

Back up four volumes together. Compose prefixes volume names with the project name, so list them first:

```sh
docker volume ls --filter name=drover
```

Look for `drover_drover-db`, `drover_drover-keys`, `drover_drover-files`, and `drover_drover-secrets`.

| Volume | Holds |
| --- | --- |
| `drover-db` | The database: accounts, bots, threads, connections, and the memory service's database |
| `drover-keys` | The key ring that encrypts every stored model key, tool header, and sign-in |
| `drover-files` | Files that bots and people add |
| `drover-secrets` | The database passwords. A physical database restore needs the original PostgreSQL password. |

A copy of the database without `drover-keys` cannot be read for stored secrets. Keep the key ring copy somewhere other than where the database copy lives.

`drover-app-secrets` and `drover-mem0-database` are generated again from `drover-secrets` on startup, and `drover-mem0-key` and `drover-memory-relay` are made new. Keep a copy of any Compose overrides, `.env` settings, and separately mounted secrets needed on the new machine.

Stop the stack so the copies are consistent, then copy each volume to an archive. Use the same Compose project name throughout. The commands default to `drover`. Set `COMPOSE_PROJECT_NAME` first if you use another name. Run from the checkout and use the same Compose files you started with.

```sh
(
  set -eu
  export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-drover}"
  umask 077
  backup_dir=$(mktemp -d "$HOME/drover-backup.XXXXXX")
  printf 'Backup directory: %s\n' "$backup_dir"
  docker compose down
  for volume in drover-db drover-keys drover-files drover-secrets; do
    source_volume="${COMPOSE_PROJECT_NAME}_${volume}"
    docker volume inspect "$source_volume" > /dev/null
    docker run --rm -v "$source_volume:/data:ro" alpine tar czf - -C /data . > "$backup_dir/${volume}.tar.gz"
    tar tzf "$backup_dir/${volume}.tar.gz" > /dev/null
  done
  docker compose up -d
)
```

`docker compose down` keeps the volumes. Keep the archives together in encrypted storage.

## What is lost if the key volume is lost

Every stored secret becomes unreadable: model keys, tool server headers, tool server sign-ins, and client secrets. Threads, bots, and settings stay in the database.

To recover, start DroverHand and enter each model key and tool credential again. There is no way to recover the old values.

## Restore onto a fresh machine

1. Install Docker with Compose, check out the same version, and copy the four archives to a private directory outside the checkout. Set `DROVER_BACKUP_DIR` to its absolute path.
2. Apply your deployment settings. Run the commands below with the same Compose files and project name you will use to start DroverHand. The project name must be unused on the destination machine.

```sh
(
  set -eu
  export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-drover}"
  : "${DROVER_BACKUP_DIR:?Set DROVER_BACKUP_DIR to the archive directory}"
  for volume in drover-db drover-keys drover-files drover-secrets; do
    if docker volume inspect "${COMPOSE_PROJECT_NAME}_${volume}" > /dev/null 2>&1; then
      echo "Restore requires a new volume for ${volume}." >&2
      exit 1
    fi
    tar tzf "$DROVER_BACKUP_DIR/${volume}.tar.gz" > /dev/null
  done

  docker compose create --build
  for volume in drover-db drover-keys drover-files drover-secrets; do
    target_volume="${COMPOSE_PROJECT_NAME}_${volume}"
    docker volume inspect "$target_volume" > /dev/null
    docker run --rm -i -v "$target_volume:/data" alpine \
      sh -eu -c 'test -z "$(ls -A /data)"; tar xzpf - -C /data' < "$DROVER_BACKUP_DIR/${volume}.tar.gz"
  done
  docker compose up -d
)
```

3. Open `/status`, sign in, and check a thread with an attachment and a model or tool connection that uses a stored credential.

A full restore is tracked in [#17](https://github.com/Forrest-Technologies/droverhand/issues/17).

## Moving to another machine

Moving is a backup on the old machine and a restore on the new one. Use the same version on both. If the address changes, set `DROVER_PUBLIC_URL` (or `DROVER_DOMAIN`) to the new one, and sign in to tool servers again if they signed in against the old address.

## Upgrading

Check out a newer tag or commit and run the same `docker compose up --build`. Pending database migrations apply before the server starts. An install from before the memory service gets its login and database in the same step. Take a backup first. If a release needs a manual step, its notes say so.

The first `up` on an older install backs up the database and key ring and converts them, with nothing to do by hand. Everyone signs in again and paired devices pair again. [Upgrading an older install](python-backend/upgrade.md) says what happens, where the backup is and how to restore it.

Upgrading a server that runs the `hosted` preset, or sets `ModelProviders` to `OperatorList`, to a version that enforces `AllowedModelProviderKinds`: until you list the kinds to offer (`Drover:Policy:Rules:AllowedModelProviderKinds:0`, `:1`, and so on, for example `venice`), no kind is offered, every existing model connection fails with "The operator of this server switched {kind} off.", and no new one can be made. The server logs a warning at start when that is the case. A self-hosted server on the default `All` is not affected.

`docker compose down` keeps your data. `docker compose down --volumes` deletes every volume, including the key ring.

## Related

- [Deployment design](architecture/13-deployment-and-push.md)
- [Secrets and the key ring](architecture/08-auth-and-secrets.md)


## Live avatars

1. Copy an API key from the [Simli dashboard](https://app.simli.com/). In DroverHand, open **Voice → Simli live avatars** and select **Connect Simli**. A space owner or admin can connect, replace, or disconnect the key. The server checks and encrypts the key for that space.
2. Open the bot’s **Look → Live avatar** settings and paste a [default face ID](https://docs.simli.com/api-reference/preset-faces). To use a face you created, let it finish in Simli, then choose **Load Simli faces** and select it. Save the bot. Repeat for each bot that should have an avatar.
3. Configure a live voice model in the space, then choose **Call** in that bot’s conversation.

**Talking Avatar.** Get an API key from [Talking Avatar](https://app.talking-avatar.dev/) and connect it under **Voice → Talking Avatar live avatars**. Its Realistic Avatars API bills by usage and requires no subscription. In the bot's **Look → Live avatar** settings, select **Talking Avatar**, enter an ID from its [face library](https://docs.talking-avatar.dev/realistic-avatars/avatars), and save the bot.

The expanded call shows the selected face when the provider starts returning video. DroverHand sends the bot’s speech audio to the selected provider for lip sync and plays the original audio from the voice model. The server needs outbound HTTPS, secure WebSockets, and WebRTC UDP connectivity to the provider. Simli also uses its ICE servers for media setup. There is one active avatar session per server process.

An empty face ID, a disconnected account, a provider failure, or reduced motion leaves the call audio-only with the bot’s still picture or character. The hosted preset keeps live avatars off. The Look card still supports static pictures.
