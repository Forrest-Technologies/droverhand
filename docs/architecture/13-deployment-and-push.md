# 13. Deployment and push notifications

## Easy to stand up

Goal: clone, `docker compose up`, open the browser, chat. No file to edit.

### Compose services

| Service | Image | Role |
| --- | --- | --- |
| `init` | The same pinned PostgreSQL image as `db` | Runs once. Generates secrets onto the `drover-secrets` volume if absent, then exits. It uses the database image because that image is already pulled and has the shell tools needed; the `drover` image is built in the same `up` and cannot be ordered before it. |
| `db` | The official PostgreSQL image with the `pgvector` extension, pinned by digest | Database. Reads its password from the secrets volume. `database-init` creates the extension, which search by meaning needs; on another PostgreSQL without it everything else works ([02-data-model.md](02-data-model.md#search-by-meaning)). |
| `database-init` | Built from source | Runs `--initialize-database` once as root with bootstrap and owner secrets, then exits. |
| `drover` | Built from source | Serves API and web UI on localhost port 8080 as non-root, using only the application role. |

`docker-proxy` and `sandbox-image` start with the rest: the first is how the server reaches the host's Docker engine for sandboxes without holding its socket, and the second builds the image a sandbox starts from, then exits ([07-sandbox.md](07-sandbox.md#docker-adapter)). Optional pieces are off by default. `ntfy`, a self-hosted notification server for Android push, sits behind the `push` profile (`docker compose --profile push up`); DroverHand sends to it once push lands in Phase 1. The HTTPS reverse proxy is an override file, `compose.proxy.yaml`, rather than a profile, because it must change the `drover` service too: see [Reaching DroverHand from another device](#reaching-drover-from-another-device).

Every service drops every Linux capability and adds back only what its job needs, cannot gain privileges (`no-new-privileges`), and runs on a read-only root filesystem with `tmpfs` where it needs scratch space. `drover` runs as uid 1654 with no capability at all. `init` keeps `CHOWN`, `FOWNER`, and `DAC_OVERRIDE` to hand each password file to its reader; `database-init` keeps `DAC_READ_SEARCH` to read them; `db` keeps what the PostgreSQL image needs to drop from root to its own user. Every image from elsewhere is pinned by digest, and every port of `compose.yaml` is bound to `127.0.0.1`. `ComposeFileTests` in `Drover.Server.Tests` reads both compose files and fails the build when one of these rules breaks.

Start order is expressed with `depends_on` conditions: `db` waits for `init` to complete successfully, `database-init` waits for `db` to be healthy, and `drover` waits for initialization to complete successfully.

The project builds and hosts no images. `db` and the .NET base images are pulled from their publishers; `drover` is built locally.

### Secrets without a config file

`init` creates, once, with random values:

| File on `drover-secrets` | Used by |
| --- | --- |
| `postgres_password` | `db` through `POSTGRES_PASSWORD_FILE`; `database-init` for role creation only |
| `owner_password` | `database-init`, migration step |
| `app_password` | `drover`, request serving |

`init` creates these three files. The application generates a temporary setup code and logs it when there are no users. Each password file is written once and left alone on later starts, so `docker compose down` then `up` keeps the same secrets. The Data Protection key ring lives on a separate volume, `drover-keys`. The runtime mounts only `drover-app-secrets`, containing a copy of the app password readable by uid 1654. It never mounts the bootstrap or owner secrets. Existing secret permissions are corrected on each start without rotating values. Volumes: `drover-db`, `drover-secrets`, `drover-app-secrets`, `drover-keys`, `drover-files`.

New images use `/data` for [local files](file-storage.md). An existing `/var/lib/drover/files` directory remains the default on upgrade unless `Files__Root` is set. Compose mounts a named volume there. Other deployments
must provide a persistent writable mount. At startup the server creates the configured directory if needed, then
writes and removes a private probe file. A failed write logs `Files directory not writable: <path>`. The server
continues serving requests and reports storage failures to the uploader.

### Database initialization and application startup

1. The one-shot `database-init` command waits for database health, then calls `DatabaseBootstrap` as the PostgreSQL superuser to create or reconcile the roles and grants in the existing `postgres` database.
2. It calls `DatabaseMigrator` as `drover_owner`, applying pending migrations, and exits. Bootstrap uses an advisory lock; EF Core serializes migrations with its migration lock. Both steps are safe to repeat.
3. Only after successful initialization does the non-root application start. It builds its connection as `drover_app` from `Database:Host`, optional port/database/timeout settings, and the application password: either a file named by `Database:AppPasswordFile` (Compose) or the value `Database:AppPassword` (environment variable `Database__AppPassword`, for a platform that gives settings only as variables). Both forms are checked alike: setting both, a missing file, or an empty value stops the server, and no message carries the value. `Database:SslMode` sets TLS for every connection the server and the initializer make: `Prefer` (the default: TLS when the database offers it, certificate not checked), `Require`, or `VerifyFull`. It performs no role or schema changes.
4. `ConnectionStrings:Drover` overrides the file-based connection for custom deployments and tests. Missing or empty connection fields fail startup. An explicit custom role is allowed only when the validated self-hosted policy permits migration credentials in the server. Hosted and tightened self-hosted policies require the actual low-privilege application role, verified against PostgreSQL before startup services access application data. File-based connections, including Compose, always use `drover_app`. Custom deployments must initialize their database separately.
5. Data Protection uses `DataProtection:KeyPath`, set to `/var/lib/drover/keys` in Compose. If there are no users, the server logs the setup address and code once it listens: the public address when one is set, otherwise each address it listens on, with a wildcard host printed as `localhost`.
6. At start, the server asks PostgreSQL which role its connection really is. A role that is a superuser or can bypass row-level security stops the server where the deployment keeps the migration credential out of it, and is logged as an error everywhere else.

Where `AllowMigrationCredentialInServer` is on (the self-hosted default) and the server was given `Database:OwnerPassword` (or its `File` form) with the application connection built from `Database:*` settings, the server also applies its own migrations at start, before it serves any request, so an upgrade needs no separate step. With the superuser password too (`Database:Password`) it runs the whole initialization, as `--initialize-database` does; with the owner password alone it runs only the migrator as `drover_owner`. That is sound because the roles, the `sys` schema and the grants already exist after the first initialization, every later change is a migration run by the owner, and the owner password is the only one a migration needs; the superuser password is needed once, to create the roles, and a server given only the owner password on a database that was never initialized fails with a critical error that says so. Both are safe to repeat and to run from several instances at once (advisory lock, EF Core migration lock). The passwords are read from configuration for that one connection and kept nowhere else; the server then serves as `drover_app` with the role guard as before. If applying fails, the server logs one critical line naming the kind of failure and PostgreSQL's SQL state, never a password or a message, sets exit code 1 and does not start, so a platform keeps the old build serving. A custom connection (`ConnectionStrings:Drover`) is never migrated this way. Where the rule is off, behaviour is unchanged: holding those settings stops the server, and migrations are applied by the separate step.

| `AllowMigrationCredentialInServer` | Owner (and superuser) password given | At start |
| --- | --- | --- |
| on | no | Serves. Not ready, and one logged error, if the database is behind |
| on | owner only | Applies pending migrations as `drover_owner`, then serves |
| on | owner and superuser | Runs the whole initialization, then serves |
| on | superuser only, or `ConnectionStrings:DroverOwner` | Serves, unused; logs an error naming the setting |
| off | no | Serves. Not ready, and one logged error, if the database is behind |
| off | yes | Does not start, naming the setting |

Web search is optional. Bots granted `web.fetch` can read a page by its address on every server; `web.search` needs a search service. Give the server the address of a SearXNG instance whose JSON output is on (`search.formats` lists `json` in its settings) as `Drover:WebSearch:SearXng:BaseUrl` (environment `Drover__WebSearch__SearXng__BaseUrl`); `compose.yaml` has a commented example. It needs no account and no key. The address is the operator's own, so it may be on the server's private network where the deployment allows private addresses; under the `hosted` preset it must be public, and the web tools are off there (`AllowWebTools`). An address that is not http or https stops the server and names the setting; no address means no `web.search`.

Voice needs no setup of its own where a space has a speech model: any compatible connection whose models listen, speak or hold live calls is used ([15-model-providers.md](15-model-providers.md#voice)). For read aloud with no account anywhere, `docker compose -f compose.yaml -f compose.voice.yaml up -d` runs a speech container beside the server and names it as the server's own speech service (`Drover__Voice__Speech__BaseUrl`). An operator with a speech server of their own sets `Drover__Voice__Speech__BaseUrl` (and `__Model`, `__Voice`) for reading aloud and `Drover__Voice__Transcription__BaseUrl` with `Drover__Voice__Transcription__Model` for writing down recordings. Like the search address these are the operator's own, so they may be private where the deployment allows private addresses; a value that is not an http or https address, or a transcription address without a model, stops the server and names the setting. A live call is a WebSocket on the server's own address, so a reverse proxy in front of DroverHand must pass WebSocket upgrades for `/api/spaces/*/threads/*/call`.

Sandboxes are optional. Put `E2B_API_KEY=...` in `.env` beside `compose.yaml` and run `docker compose up -d`; the value reaches the server as `Drover__Sandbox__E2B__ApiKey`, and people who prefer a file can set `Drover__Sandbox__E2B__ApiKeyFile` instead, never both. A server uses exactly one sandbox provider: Docker on this machine by default, or E2B when its key is set; `Drover__Sandbox__Provider` names it only when keys for two are set, or is `none` to turn sandboxes off with a key still in place ([07-sandbox.md](07-sandbox.md#operator-key)). After a change of provider, each bot gets a new sandbox on its next use, and the status page counts the sandboxes left at the previous provider, which the operator removes there. The steps, the other settings and the limits are in [the self-hosting guide](../self-hosting.md#sandboxes).

The initializer additionally requires the superuser and owner passwords, as files (`Database:PasswordFile`, `Database:OwnerPasswordFile`) or values (`Database:Password`, `Database:OwnerPassword`). Run it only as the standalone `--initialize-database` command; never give its secrets to the request-serving process. Where `AllowMigrationCredentialInServer` is off, a serving process given any of the four settings does not start; where it is on, the server starts and logs an error naming each one. Running on a platform that builds the image and fronts it with its own proxy is in [../platform-deploy.md](../platform-deploy.md).

Account mail uses one instance-wide sender because password recovery starts before sign-in. The API reads [SMTP or Resend settings](../self-hosting.md#account-email) at startup. Worker containers receive no mail credentials. The Email row under server status reports configuration and the last delivery result in this process. It shows only the sending domain or a failure category. Status requests never contact the provider.

`--reset-password person@example.com` is the other standalone command. It connects as the server does (`drover_app`, with the same deployment policy), prints a one-time password reset code for that account to the log, and exits with 1 when no account has the email. In compose: `docker compose run --rm drover --reset-password person@example.com`. See [08-auth-and-secrets.md](08-auth-and-secrets.md).

Upgrading is `git pull` to the new tag and the same `docker compose up --build`. The one-shot initialization command applies pending migrations before the application starts. Migrations are forward-only and written to be safe with existing data; a release that needs a manual step says so in its notes and refuses to start until it is done.

### First run in the browser

Three steps, one decision each: create the owner account, add a model connection (base address and key, with a test button), meet a starter bot. The starter bot is ordinary data, created through the same API as any bot, with no tools granted.

Everything optional stays off until configured. Each feature has a single "is it ready" check on the server, and the UI uses it to say what is missing in plain words: "Add a sandbox provider to let this bot run code."

### Status page

`/status` for a space's owners and admins (`GET /api/spaces/{spaceId}/status`), and `/health/live` and `/health/ready` for the container. Built on ASP.NET Core health checks, used directly.

`/health/ready` runs two checks. The first opens a fresh PostgreSQL connection using the same resolved application connection as the server. The second compares the newest migration the database has (`sys.applied_migration()`, the same reading as the status page's Migrations row) with the newest this build carries, and is unhealthy, with a description that says the database's migrations are behind this build and that the `--initialize-database` step must be run, when they differ. When the database is *ahead* of the build (an older build started after a rollback) it is unhealthy too, as the status page shows a problem for it: the older build was not written for a schema it does not know, and failing at the load balancer beats a 500 on whichever request first touches it; the description says to deploy the build that carries the migrations, because running the initialization cannot undo one. Neither description carries a connection detail, a secret, a migration name or tenant data. At start the server logs the same condition once as an error (with the two migration names) and keeps running, because a platform would restart a server that exits in a loop; readiness keeps traffic off it. `/health/live` checks nothing and is unchanged. The database commands of EF Core are logged at `Warning` by default (`appsettings.json`, which `dotnet publish` copies into the image; the setting `Logging__LogLevel__Microsoft.EntityFrameworkCore.Database.Command` overrides it), so the run queue's poll every few seconds does not bury the real error. It touches no tenant data. The `drover` container's compose health check asks this endpoint, with bash over a plain socket, since the runtime image has no `curl`.

The page calls nothing to build itself: each row says what was last seen. Each row has a state said in words (working, needs attention, not working, off) and a sentence saying what to do when it is not working. The server's rows are shown to a space's owners and admins only where the deployment rule `SpaceAdminsSeeServerStatus` allows it: on by default for a self-hosted server, whose admins are its operator, and off in the hosted preset, where they are strangers.

| Row | Check |
| --- | --- |
| Database | Asks PostgreSQL which role the connection is; red when it is a superuser or can bypass row-level security |
| Migrations | The newest applied migration, read through `sys.applied_migration()`, equals the newest the build carries |
| Key ring | The folder is there and writable, how many keys it holds, and a reminder to back it up with the database |
| Public address | Whether `DROVER_PUBLIC_URL` is set, and a warning when it is plain HTTP on a non-loopback name. Tool server sign-ins and push need it. |
| Background work | Queued, running, and waiting runs, and runs whose worker lease expired, across every space as counts (`sys.health()`) |
| Sandboxes | Whether a sandbox provider is configured: "configured" or "not configured" (off), with the setting to use when it is off. The configured row names no provider and shows nothing of the key. |
| Each model connection | Its state and when it was last checked |
| Each tool connection | Its state and when it last listed its tools; what the server said is on the Tools screen |

Not yet: a "test now" button per connection, whether the public address is reachable from outside, a worker heartbeat, a confirmed key ring backup, whether the sandbox provider answers, and rows for push, search, and voice, each of which arrives with its feature.

The first database row is worth its place: if someone points DroverHand at a superuser connection, isolation silently stops working. The status page turns red and the server logs an error at start.

### Reaching DroverHand from another device

`compose.yaml` binds the server to `127.0.0.1:8080`, so only the machine it runs on can open it. To reach it from a phone or another computer, put HTTPS in front:

```sh
DROVER_DOMAIN=drover.example.org docker compose -f compose.yaml -f compose.proxy.yaml up --build
```

`compose.proxy.yaml` adds a `proxy` service (Caddy, pinned by digest) that obtains and renews a certificate for `DROVER_DOMAIN`, redirects HTTP to HTTPS, and forwards to `drover:8080` with `X-Forwarded-For` and `X-Forwarded-Proto`. The same file gives the compose network a fixed subnet (`DROVER_PROXY_SUBNET`, default `172.30.80.0/24`) and the proxy a fixed address in it (`DROVER_PROXY_ADDRESS`, default `172.30.80.250`), and tells Drover to trust exactly that address (`Drover:Proxy:TrustedAddresses`) and that its public address is `https://DROVER_DOMAIN`. Drover then counts the real client for the sign-in limit, sees the request as HTTPS, and sends tool server sign-ins back to the right address. Nothing else on the network can claim an address or a scheme. The proxy publishes 80 and 443 on every interface; DroverHand's own port stays on `127.0.0.1`.

With a proxy of your own: set `DROVER_PUBLIC_URL` to the address people open, and `Drover__Proxy__TrustedAddresses__0` to the proxy's address or network as DroverHand sees it. Leaving the proxy untrusted still works, but every person then shares the proxy's address for the sign-in limit. Never turn on `ASPNETCORE_FORWARDEDHEADERS_ENABLED`; the server refuses to start with it.

### Build cost

The image is built on the self-hoster's machine, so the build must fit a modest VPS.

The root `Dockerfile` now builds the Python server (ADR 0057): a `uv` layer for dependencies, a Node stage that builds the browser client via `client/`'s `browser` script, and a `platform` last stage for platforms that build one image. The list below describes the .NET server's Dockerfile, now `src/Drover.Server/Dockerfile`, which only CI builds. Design choices that keep it down:

- Multi-stage Dockerfile: SDK image to build, the ASP.NET runtime image to run. Only the published output is copied.
- The Docker build compiles `Drover.Server` and its references, and the browser target of `Drover.Native`, which it copies into the server's web root. Tests, analyzers' tests, the AppHost, and the desktop and Android targets are not in the build.
- No ahead-of-time compilation of the WebAssembly client. The client is trimmed. Its build needs the `wasm-tools` workload and `python3`, which the build stage installs.
- No Node, no CSS build tool.
- Restore is a separate layer keyed on `Directory.Packages.props` and the project files, so a rebuild after a small change skips it. (There are no lock files.)
- The build server and parallelism are limited inside the Dockerfile (`-maxcpucount:1`, shared compilation off) to cap peak memory at the cost of some time.

**Budget, enforced in CI:** the image must build inside a container limited to 2 GB of memory, and the job reports build time, image size, and the builder's peak memory on every run. BuildKit ignores a memory flag on `docker build`, so CI sets the limit on the builder container (`docker buildx create --driver-opt memory=2g`), which runs every build step; the peak is read from that container's cgroup and includes page cache. The README records the measured numbers. If the build cannot hold 2 GB, that is reported as an adoption risk ([12-risks.md](12-risks.md)), and the answer is not image hosting.

### Local development

`dotnet run --project src/Drover.AppHost` starts PostgreSQL and the server together through Aspire, with the dashboard for logs and traces. Aspire is development-time only (verified: it is not a production runtime and does not replace a compose file). Nothing that ships references it.

---

## Push notifications

### Principle

A push is a wake-up. Its payload contains the event kind, thread identifier, and intended user identifier when
available. The app wakes and asks the person's own server what to show. Message text, bot names, and conversation
titles stay out of the payload. A chat channel crosses a separate boundary. The messaging app sees the messages sent
through it, so only the bot's words and a working line cross. See [Chat channels](19-chat-channels.md).

### Interface

```csharp
namespace Drover.Domain.Push;

public interface IPushChannel
{
    string Kind { get; }

    Task<PushOutcome> Send(PushSubscription subscription, PushWakeUp wakeUp, CancellationToken cancellationToken);
}


public sealed record PushWakeUp(string Kind, Guid ThreadId);


public enum PushOutcome
{
    Delivered,
    SubscriptionGone,
    RetryLater,
}
```

`SubscriptionGone` deletes the subscription. `RetryLater` is retried with backoff by the notifier. The notifier decides when to push: a run finished or needs approval, and the user has no live stream open.

### Adapters

| Target | Adapter | Account needed | Phase |
| --- | --- | --- | --- |
| Browsers, installed PWA | Web Push | None | 1 |
| Android, through a UnifiedPush distributor or the embedded distributor | **The same Web Push adapter** | None | 1 |
| iPhone and iPad, as an installed web app | The same Web Push adapter | None | 1, see below |
| iOS native app | Apple relay | Paid Apple developer account | 2, last |
| Android store build | Google's push service | Google account | Later |
| Published phone app on an independent server | Expo, opt-in | Operator turns `AllowExpoPush` on; the person registers an installation | This slice, server only |

**One adapter covers every target that needs no publisher account.** UnifiedPush's server side is plain Web Push: an encrypted POST to the subscription's endpoint (verified against the current UnifiedPush specification). Some distributors require VAPID, so the adapter always signs. The library is `Lib.Net.Http.WebPush` (MIT), referenced only by `Drover.Adapters.WebPush`.

The VAPID key pair belongs to the whole server, not to a space: a browser holds one subscription per site, made with the server's public key, whatever space its person works in. So it is not a space secret in the vault, whose ciphertext is bound to one space. It is generated at first start, encrypted with the key ring's Data Protection keys, and kept beside the key ring as `web-push-keys` (readable by its owner only), so the backup that holds the key ring holds it too and a database dump alone never reveals it. An existing file is never replaced, because a new pair would cut off every device subscribed with the old one. A new pair is written to a file of its own and then linked under the stored name, which fails when a pair is already there, so the stored file is whole from the moment it exists; every server reads the stored file after its attempt, so servers that start at once all use the one that won. A key ring folder the server cannot write, or a file the current key ring cannot read, turns push off, logs an error, and puts the fix on the status page (restore the key ring it was made with, or delete the file and have every device turn notifications on again); the server never makes a new pair on its own. The private key is never logged or returned; `GET /api/push/key` serves the public half. VAPID needs a contact for the push service, and DroverHand's is its public https address (`DROVER_PUBLIC_URL`): without one, push is off, and the status page and the notifications control say so.

### How DroverHand decides to push

| Rule | Where |
| --- | --- |
| A root run that completes, fails, or waits on its person wakes that person's devices. A cancelled run wakes nobody. A child run's need surfaces on its root, so the wake-up names the root's thread. | `PushNotifier`, called where the run's status change was written, so one end is one push |
| No push while the person has a live stream of that space open on any screen | `UserSignalHub.IsWatched` |
| A person can stop one bot from notifying them, from the conversation's menu. The choice is theirs alone (`bot_push_mutes`, audience = the person). | `PushService.SetNotifies` |
| Devices are read in one short tenant transaction as the run's person; the push services are asked with no transaction open; devices reported gone are deleted in another | `PushNotifier.Deliver` |
| A device that answers try again later is tried again after 1 second and then 5, then dropped. The device, the thread and the person's access are read again before each retry. | `PushQueue`, `drover/push/jobs.py` |
| Each device has a line of its own, so one that does not answer delays no other, and it gets its pushes one at a time in the order they were made. A push that had to wait is read again before it is sent. At most 16 sends are under way at once, and at most 4 of them to one person's devices, so that one or two people whose devices do not answer cannot hold them all. One device holds 8 unsent pushes, the one being sent included: a further one drops the oldest that is still waiting, with a warning. While the worker holds 256 or more unsent pushes in all it takes no more, and they wait in the queue of 512; one that finds that queue full is dropped with a warning. | `PushQueue` |
| A worker that is told to stop sends what is queued for up to 8 seconds, without waiting between retries. What is still unsent then is dropped and counted in the log, and a killed worker drops what it holds: pushes are not stored. A push whose devices cannot be read while it stops is dropped and logged, and no failure keeps the worker from stopping. | `PushQueue` |
| A Web Push device the service reports gone (404 or 410), whose key no payload can be encrypted to, or whose address the outbound policy refuses is deleted. An Expo installation reported as `DeviceNotRegistered` is also deleted. | `Channel`, `Devices.send`, `ExpoPushChannel`, `PushQueue` |
| A request or credentials refused by Web Push or Expo (400, 401, or 403, or an Expo send ticket with `InvalidCredentials`) ends that wake without a retry and preserves the registration. | `Channel`, `ExpoPushChannel`, `PushQueue` |
| A person keeps at most 10 devices; a new one replaces the oldest. Each wake-up is a request to an address a device handed in, so the number is bounded. A person's devices change one at a time (an advisory lock per person), so the cap holds and the same device registered twice at once is one row. | `PushService.MaxDevicesPerPerson`, `PushRepository.SaveSubscription` |
| A device is refused at registration unless its address is https and not plainly private (loopback or a private address literal) and its key is a point on the P-256 curve | `PushService.TurnOn` |
| Signing out turns the device off first, so the next person on that browser is never woken for the last one's bots. Turning a device on when the browser already holds a subscription that is not this person's ends it and makes a new one: the old address stops working, and its push service reports it gone, which deletes the other person's row. One address belongs to one person at a time without any lookup across people. | `AccountMenu`, `DevicePush` |
| Push requests use the checked outbound client and never follow a redirect. They never say they may reach a private address, so one is refused in every deployment. | `PushServiceExtensions` |

The wake-up is encrypted to the device. It carries `kind`, `thread`, and `user`, where `user` identifies the
person whose subscription received it. The browser worker (`src/Shared/Web/push-worker.js`) reads
`GET /api/push/wake?kind=&thread=&user=` with the person's own cookie and sends its subscription address in the
`Push-Endpoint` header. Keeping the address in a header keeps it out of request URLs.

The server checks that the signed-in person holds that subscription first (`PushService.IsOn`, 403 on failure).
It then checks that they are the intended recipient (409 for another or missing person). The server searches only
spaces the person belongs to and reads the conversation under that person's access. The response uses
`Cache-Control: no-store`. The browser worker uses the generic sentence from the response. On 403 it removes the
subscription and shows nothing. On 409 it keeps the subscription and shows nothing. With no subscription or no
recipient in the wake, the worker makes no request. If the wake text is unavailable, the worker shows only
"Something changed. Open DroverHand to see it." The browser can show its own notice with no bot or thread details.
A cached worker that sends no subscription header still gets the generic sentence.

The desktop's live signal follows the signed-in account and asks without a subscription address. Android sends the
subscription header and checks the wake recipient against the locally registered account. A legacy Android wake
without a recipient is bound to that local account. A network failure or timeout of the session check or wake read
still shows "Something changed. Open DroverHand to see it." while the registration is current. A refused session,
subscription, or recipient shows nothing. The log names only the exception type (`PushWakeFlow`).

### Notification actions and live status

The wake response includes the bot's current notification setting. Desktop uses this to avoid a second request
and falls back to reading the setting separately with an older server. Headerless desktop reads skip the reply
query. Android and the browser suppress an already queued wake when the bot has since been muted. The browser
offers open or review and dismiss where notification buttons are available.

On macOS a finished run can take a reply through the system notification. The app checks the session generation
and signed-in account before queuing it. Linux can quiet a conversation's completions for one hour in this
desktop session. Approval requests still appear. Windows identifies the type of update in the tray title.
Review always opens the conversation. The wake identifies a thread and cannot authorize a specific tool call.

A mounted conversation reports its live phase without sending message content to the status bar.
Android 16 and later request promotion of an ongoing notification. The system decides whether to promote it.
The notice expires after two minutes without a phase change, or ends when the conversation closes, work stops
or the thread receives a push. The iOS 16.2+ widget displays a local Live Activity on the Lock Screen and
Dynamic Island where available. It marks the state stale after two minutes without updates. A suspended
client has no remote ActivityKit update channel. Simulator builds include the widget. Signed iOS device
builds require a separate profile for the app identifier with the suffix `.RunWidget`. Pass its absolute
path in `DROVER_APPLE_RUN_WIDGET_PROFILE`. Without it, device and TestFlight builds omit the extension.
Mac Catalyst has no Live Activity surface. It posts one local notice through the existing notification
center, with the same two-minute expiry, and a tap opens the app without a wake payload.

The shared React Native client drives that surface through the optional `DroverRunStatus` module
(`client/src/runStatus.ts`). A watched authorized run may call `show(runId, state)` with `running` or
`waiting`, `end(runId)` when the run finishes, expires, or a wake arrives, and `clear()` on sign-out,
space change, or when notifications are turned off. The module receives only the run UUID and that
enum. The client never prompts for permission and never starts this surface unless the account has
already turned notifications on and the watched run's bot still notifies that person. A mute, a
session change, a finish, a two-minute expiry without a phase change, or a wake ends the surface.
A missing module is a no-op. Native Android and iOS presentation is separate. A tap on the Android
ongoing notice carries only `{ kind: "wake" }` and opens through the signed-in `openNotification`
path. Reply, approve, deny, and react never send or grant from the notification.

### Android client

The Android client receives encrypted wake-ups through a UnifiedPush distributor: one the person installed, or the one embedded in the app over the phone's platform push service (path 2 below). It never relies on a connection of its own surviving in the background: the live streams close when the app leaves the screen (`StreamPresence` in `Drover.Client`), because the server sends no push while the person has a live stream open (`PushNotifier`), and open again, from where they were, when it comes back. Every wake-up is sent with high urgency, because a phone in deep idle holds a normal one until its next maintenance window. It uses the signed-in account for wake text and inline replies, and only offers replies to finished runs. The test action sends a wake-up to the current account’s registered endpoint through the same outbound policy as a run notification. The app opens Android settings for troubleshooting and leaves the battery setting to the user.


For a finished run, the authenticated wake read checks the signed-in person and their subscription before it returns
the bot's name, the conversation title, and a bounded preview of the latest visible reply. The encrypted push payload
carries only the event kind and identifiers. A wake request without a subscription receives the generic sentence.

Android uses an expandable conversation notification. While it is in the shade, updates replace it in place and
keep the last five messages, oldest first. When several conversations have updates, they share a group summary.
A tap opens the conversation in its own space. On Android 12 or later, quick reply requires an unlocked device and
the current user, registration, and session. The server renders a bounded Markdown excerpt as plain text before
cutting it on a grapheme boundary. Good and Love react to the last visible bot reply by message id, with
the same identity and unlock checks as a reply. Older actions are ignored when the target changes.
A registered device can also receive the title and id of a single pending tool call. Android offers Deny
only for that exact call, with the same authentication checks. Multiple calls, secret entry and screen
handovers require opening the app. No tool arguments are included.
A confirmed send joins the stack. If the send cannot be confirmed,
the stack keeps the draft with a message to check the conversation. An open conversation refreshes when its
messages change, including after the app reconnects.

**Show message text on the lock screen** is under **Notifications** and defaults to off. With it off, Android receives
a private notification and a public version with only the bot name and "New reply" or "Approval requested". With it on, Android can show the
conversation text on the lock screen according to the device's settings.

Registration and its upkeep, on the device (`AndroidPushRegistration`):

- A distributor can rotate the address it gave. The device keeps the new address at once, so a message sent to it can be opened, and remembers the address the server was last told (`AndroidPushSubscription.Reported`). If the server cannot be reached, the difference stays, and the notifications control, when it reads the device's state, tells the server and then stops it using the old address. Until then the control still says On, and the server holds an address that no longer works.
- When the distributor says the registration is gone (`UNREGISTERED`) or could not be made (`REGISTRATION_FAILED`), the device forgets it and asks the server to stop sending to it. If the server cannot be reached then, it learns from the distributor's answer to its next message, which removes a device whose subscription is gone.
- A write of the device's registration to the server (reporting a rotated address, removing the old one, telling the server to stop) is bound to the person and the server it belongs to at the moment it is made (`OwnerBoundWrite`): the person must be signed in on that server before the write and still after it. The server takes a write as coming from whoever is signed in when it arrives, so a write found to have landed for another person, or on another server, is undone, and a removal that would be made after the person signed out is not made. An undo that cannot reach the server is left to the server's own removal of an address nobody uses.
- A tapped notification opens a conversation only if its intent carries the person and the registration it was made for (`IncomingIntents`). The activity is open to every app, since it is the launcher and takes shares and sign-in returns, so an intent from another app without them goes nowhere. The notification also names the space of its conversation, and the app works in that space for the tap (`SessionState.ChooseSpace`, until sign-out or the next start), so a conversation outside the person's own space opens and is not shown as not found.
- The delivery service (`PushDeliveryService`) is exported because a distributor binds to it to keep the app running while it delivers. Android gives a service no way to learn who binds it, and its binder offers nothing to call, so another app can do no more than hold the process alive while it stays bound. This is the one finding DroverHand does not close.

UnifiedPush stays. Alternatives were checked (the app holding its own connection in a foreground service, publishing to a notification app's topics, Google's push service directly, web push inside the app's web view) and none is a better open option: each either costs battery and a permanent notification, does not wake the DroverHand app, needs the publisher's credentials and a relay, or is not supported by the Android web view (verified).

What changes is how the app speaks it. There is no .NET binding for the official connector, and the connector pulls in a Kotlin runtime and a crypto library. The protocol itself is small, so DroverHand implements it directly in the Android platform project:

| Piece | What it is |
| --- | --- |
| Registration | Three broadcasts to the distributor: register, unregister, acknowledge |
| Receiver | One exported broadcast receiver for: new endpoint, message, unregistered, registration failed |
| Distributor choice | One activity call that lets the user pick among installed distributors |
| Decryption | The Web Push payload, using the platform's elliptic-curve and AES-GCM primitives. No extra library. |

A few hundred lines of C#, in `src/Shared/Android`, behind `IPushRegistration`, compiled into the native client's Android build (`Drover.Native`). It was written for the Android shell retired on 2026-11-20. One other .NET app is known to do the same, which shows it is feasible.

The app picks a path at run time, in this order:

| # | Path | When | User effort | Google involved |
| --- | --- | --- | --- | --- |
| 1 | **A UnifiedPush distributor app** (such as ntfy, or one backed by a browser vendor's push service) | One is installed | Install one app once, allow it to run in the background | No |
| 2 | **Embedded distributor over the phone's built-in push transport** | No distributor installed, and Google Play services is present | None | Transport only. No Google account, no Firebase project, no proprietary library: it registers a standard Web Push endpoint using the server's own VAPID key (verified in the distributor's documentation). |
| 3 | **In-app connection** with a foreground service | Neither of the above, and the user opts in | A permanent notification and a battery exemption | No |

Path 2 is the important find: most Android phones get working push with zero setup, and the server still needs only its Web Push adapter. It is an Apache-2.0 library (`org.unifiedpush.android:embedded-fcm-distributor` 3.1.0) added to the native Android build as an unbound Maven artifact: its manifest brings its own receivers, the app's connector finds it as a distributor in its own package, and no project file, key, or account of DroverHand's is involved. `DroverEmbeddedPush=false` leaves it out for a build that must not use the platform service. A distributor app the person installed always wins over the embedded one; with neither, or with the embedded one on a phone without the platform service, the app says a distributor is needed.

The library ships an optional default gateway, the UnifiedPush project's own relay, for apps that register without a VAPID key of their own. It is not used here. The connector sends the server's own VAPID public key as the `vapid` extra in its register broadcast, so the distributor registers directly with the platform push service and returns that service's own endpoint; the relay is only for an app that passes no key. The relay, when an app does use it, is run by the UnifiedPush project and sees nothing of a wake-up: the payload is AES-GCM encrypted to the device key and carries only `{ kind, thread }`, the same two fields everywhere. A build with `DroverEmbeddedPush=false`, or one where the person installed a distributor app, does not use the embedded distributor at all.

If no path is available, the app says so in plain words and offers a one-tap link to install a distributor.

Paths 1 and 2 are built. Path 3 is built only if users ask.

### iPhone before the Apple account exists

Web Push works for web apps added to the home screen on iOS and iPadOS, with no Apple developer membership (verified against the browser engine's own announcements). So an iPhone user can install the DroverHand PWA and receive pushes in Phase 1, through the adapter that already exists. This does not replace the native app, but it means iOS is not a dead end while the Apple account is pending.

### Shared React hosts and Expo push (#1856)

The shared React client can use Expo's push service so a self-hosted server does not need each operator to hold Apple or Firebase credentials. The publisher holds those credentials in one Expo project. Existing Web Push stays in place.

The custom Apple and Android hosts pin React Native 0.88.2 and prebuilt frameworks. They do not use CocoaPods, Expo autolinking, or the `expo` package. `expo-notifications` is therefore not installed. The Apple host registers with `UserNotifications` in `client/apple/Push` and exchanges the device token at `https://exp.host/--/api/v2/push/getExpoPushToken`. JavaScript hooks live in `client/src/expoNative.ts` and `client/src/expoNativeRegistration.ts`. The Apple live entry binds those hooks to typed transport actions. Permission is requested only after the person turns notifications on. A build with no Expo project UUID stays disabled. The current unsigned Apple development host has no `aps-environment` entitlement and no `DroverExpoProjectId`, so registration reports unavailable and does not prompt. Unsigned TestFlight packaging for `ai.droverhand.client` stays unconfigured by default. A publisher may opt in with the Expo project UUID and production `aps-environment`; a partial UUID, entitlement, or profile set fails closed. License review gates stay in place. Setup is in [client/apple/RELEASE.md](../../client/apple/RELEASE.md).

On a physical iOS device, a distributed app may lack both the embedded provisioning profile and the executable entitlement section. In that case the production bundle identity and packaged Expo UUID let the person request permission. The signer checks production push entitlements before upload, and APNs must still issue a device token.

Mac Catalyst uses the Apple Expo registration and wake path. The release workflow supplies the same project UUID and production setting as iOS. The Mac signer checks the Developer ID profile for the macOS production push entitlement and verifies the resulting signature. The running app reads that entitlement from its own signature. Local run-status notices remain separate and never trigger an inbox wake.

The Android host has a native `DroverPush` module in `client/android/app` and a `FirebaseMessagingService`, built on `com.google.firebase:firebase-messaging`. It builds the `FirebaseApp` by hand from build-time options; there is no Google Services plugin and no `google-services.json` in the tree. Android Expo push is opt-in for the release build type only: the Expo project UUID and four Firebase options (app id, API key, project id, sender id) come from `DROVER_ANDROID_PUSH_*` environment variables or the gitignored `client/android/push.properties`. A partial or malformed set fails the build, and with none the build is unchanged and registration reports unavailable. The debug id never reads them. Launch does not prompt, start Firebase token generation, or register. `POST_NOTIFICATIONS` is requested only from `requestPermission` after the person turns notifications on. A wake message is reduced to `{ kind }`; links and thread ids are ignored, and a tap refreshes the inbox through the signed-in session. On-device delivery is not verified: it needs a signed build with real Firebase and Expo values. The [Android distribution policy](05-dependencies.md#android-play-internal) covers the reviewed push dependencies. The `android-play-internal` workflow and local builds share [the signed bundle script](../../client/android/README.md#push-enabled-internal-test-build). Only the workflow uploads to Play Internal after distribution preflight. On pushes to `develop`, a separate job retrieves and verifies the universal APK signed by Play. A job without Google credentials then publishes it as a public GitHub prerelease. Setup is in [client/android/Push/README.md](../../client/android/Push/README.md) and [client/apple/Push/README.md](../../client/apple/Push/README.md). Server send, tickets, and receipts are a separate channel.

### Apple relay (designed now, built last)

Apple's push service authenticates the app's developer key. A self-hosted server cannot hold that key, because the key belongs to whoever publishes the app. So native iOS push needs a small relay run by the app's publisher.

| Aspect | Design |
| --- | --- |
| What it is | A separate small open source service, `Drover.PushRelay`, in the same repository, deployable on its own |
| What it holds | The Apple signing key for the published app. Nothing else. |
| What it receives | `{ device_token, wake_up }` from a DroverHand server. The wake-up is the same two-field payload. |
| What it does | Signs a provider token, forwards a background notification to Apple over HTTP/2, returns the outcome |
| What it never sees | Message content, user identity, server address beyond the connection itself |
| Abuse control | Each DroverHand server registers once and gets a relay credential; per-server and per-device rate limits; device tokens are only useful for the DroverHand app |
| Apple client | A small HTTP/2 client with a signed token, owned in `Drover.Adapters.Apns`. The maintained libraries either pull in old dependencies or bring a larger surface than the one call needed. |

On the DroverHand server it is one more `IPushChannel` that posts to the relay. A self-hoster who builds their own iOS app can run their own relay with their own key.

### Expo, for an independent server

Expo is not Web Push. It is off until the operator sets `AllowExpoPush` ([ADR 0054](../adr/0054-expo-push-is-an-opt-in-channel-for-independent-servers.md)). A person then registers with authenticated `PUT /api/push/expo` `{ token, installationId }` and revokes with `DELETE /api/push/expo/{installationId}`. The installation id is a UUID bound to the signed-in person. The token is stored, never returned, and never logged. One token belongs to one person: registering it releases any other person's row through `sys.release_expo_push_token`.

The server posts only to `https://exp.host/--/api/v2/push/send` and reads receipts from `https://exp.host/--/api/v2/push/getReceipts`. Delivery is token-only. The visible alert is generic. Data is `{ "kind": "wake" }` with an optional sealed reference for the iPhone extension. After a wake the app asks the person's own server what to show. Tickets are kept and receipts are read after Expo has had time to write them. `DeviceNotRegistered` deletes the registration.

The shared TypeScript transport can register, restore-sync, rotate, and treat a tapped wake as an authenticated inbox refresh. In Settings → Notifications, the shared React client reads the account’s choice on this device across spaces on the current server. The control distinguishes device permission from saved consent. Opening the dialog and checking again after a failure only read status. **Turn on notifications** requests permission for Expo. On Android this is the default action and requires no distributor.

On iOS, Mac Catalyst, Android and supported browsers, the first signed-in workspace, including a restored session, checks notification status. **Enable notifications** starts the same opt-in as Settings. **Maybe later** leaves permission untouched and offers one reminder when the server accepts a chat message and returns a run ID. Dismissing that reminder leaves Settings available. The app remembers the choice per installation or browser origin. Registration still belongs to the signed-in account on its server.

The invitation skips unavailable delivery, failed checks and existing registrations. Android can already allow alerts without a runtime prompt, so it still offers account opt-in when permission is granted. Apple and browser clients skip the invitation when permission is already granted. After a denial, Android and the browser explain where to change permission and offer **Check again**. Windows already shows local alerts while the app is open and has no push enrollment.

**Notification previews** are a local choice for the signed-in account on this server, shared across its spaces. Standard shows a bot name and an event. Private hides the bot, portrait and event. Detailed can include a short reply or conversation detail. An unreadable preference falls back to Private. Message text never goes into a delivery payload or click target.

The active app updates its inbox silently. On iOS and Mac Catalyst the notification delegate suppresses foreground presentation. Android checks whether the activity is resumed before posting either Expo or UnifiedPush alerts. Background system alerts stay generic on Android, Mac Catalyst and builds without the iPhone extension. Windows uses the same inbox changes while open and can show a system alert when another app is in front. A click can open only the current alert in the same workspace. The browser worker checks the subscription and recipient through the wake endpoint and uses bundled portraits. It checks access again before opening the conversation.

The [iPhone notification service](../adr/0066-private-notification-previews.md) can enrich an alert while the host is closed. It registers a random `Push-Preview-Key` over HTTPS and stores it in the Keychain. Only its digest and session binding are stored on the server. The worker sends Expo a mutable alert with a sealed reference. The extension uses `GET /api/push/preview` with `Push-Reference` and `Push-Preview-Key` on the saved origin. Detailed adds `?detailed=true`. The lookup checks the one-hour expiry, registration, session, account security stamp, membership and bot mute. A failed lookup leaves the generic alert intact. See [release setup](../../client/apple/RELEASE.md#iphone-notification-service).

A signed-in browser with push consent reports focus to `POST /api/push/device/focus` for its subscription. Each visible, focused tab renews a 30-second pause every 15 seconds. Blur or hiding the page releases the pause only if that tab still owns it. The worker excludes paused subscriptions when selecting delivery targets, so other devices stay active and the browser can display every push it receives. An abrupt close can leave up to 30 seconds of quiet time. A push already in transit can still arrive.

The server also accepts an optional `threadId` query parameter. An active report naming a conversation the person can access pauses delivery only for that conversation on that subscription. An unavailable conversation returns 404. A blur with `threadId` also has to match the paused conversation. Reports without `threadId`, including those from the current browser client, keep the endpoint-wide behavior. The native clients do not report focus.

One tab owns the pause on each subscription at a time. When tabs share a subscription, the last active report processed by the server wins, and an earlier tab's blur cannot clear it. A delayed active report can take ownership again. A delayed blur from the same tab for the same conversation can clear a newer lease. Ordering those reports would require information from the client.

On iOS and Mac Catalyst, a previous denial replaces the one-time permission prompt with **Open notification settings**. The app rechecks permission on return and continues that opt-in only for the same session. Leaving alerts off, changing accounts or exceeding the two-minute return window stops the attempt. A person can still revoke an existing registration while the device blocks alerts.

For a new Expo registration the native host generates a random installation UUID. The client keeps it in secure storage and reuses it across token changes and revocation. This is separate from the device identifier used for the Expo exchange. The app records consent only after the signed-in server accepts the token and installation UUID.

Android also offers **Turn on with UnifiedPush**. This is the only other action that can request permission. The app looks for installed distributors when the person chooses that option or when UnifiedPush is already active. This option remains available for discovery even when the build lacks Expo configuration. Switching providers requires turning notifications off first. Removing the selected distributor does not switch delivery to Expo. Browser Web Push is independent. Hosted Expo delivery stays off. Native delivery still needs a device check.

Android also offers optional UnifiedPush for a distributor the person already installed. Expo remains the default: launch, restore, and **Turn on notifications** never pick a distributor and never switch channels. The person lists installed distributors with `unifiedPushOptions`, then turns UnifiedPush on with `enableUnifiedPush({ distributor })`. Switching from Expo to UnifiedPush, or the reverse, requires **Turn off notifications** first. The Android host speaks the UnifiedPush connector broadcasts directly, decrypts the Web Push payload with platform cryptography, and stores the device keys in the session-scoped Keystore-backed store. Registration uses the existing `PUT /api/push/device` routes. A wake is authorized with `GET /api/push/wake` and the `Push-Endpoint` header. Sign-out unregisters the distributor and forgets the local keys. The embedded distributor is not part of this slice. See `client/src/push/UNIFIEDPUSH.md`.

### Client registration

`IPushRegistration` in `Drover.Presentation` has a web implementation (`BrowserPushRegistration` in the native browser build, over `src/Shared/Web/push.js`: the service worker and the Push API) and the Android one above. Both report a platform failure as `DeviceCallFailedException`. It asks for permission only after the user turns notifications on, never at first launch, and explains what the notification will and will not contain. The control is "Notifications" in the account menu. On an iPhone or iPad outside the Home Screen web app, it says the web app must be added to the Home Screen first.

The shared React browser client uses the same v1 routes through `createWebPush` in `client/src/push/web.ts`. The existing notification actions are the UI port; see `client/src/push/WEB.md`. Permission is requested only from `enableNotifications`. The adapter reads an existing service worker registration and never registers one. Wave 47 registers `/service-worker.js` and includes the classic fragment `client/browser/pushWorker.js`, which handles `push` and `notificationclick`. A tap opens only an authorized same-origin `/chats/{threadId}` route. Native Expo registration is unchanged.
