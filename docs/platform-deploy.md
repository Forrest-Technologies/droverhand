# Running on a platform that builds the image

Some servers run apps through a platform: it builds the app from the repository's `Dockerfile`, starts one container
per app, and serves it behind its own HTTPS proxy. DroverHand runs there without `docker compose`, but the platform must be
told to do the things the compose files do for you. This page lists them. The compose path
([architecture/13-deployment-and-push.md](architecture/13-deployment-and-push.md)) is unchanged and still the simplest.

CapRover reads `captain-definition` and builds the root `Dockerfile`, the Python server. The image runs the API and
the worker together in one container and listens on port 8080. It serves the browser client at `/` from the static
bundle built by `client/`'s `browser` script inside the image. Other platforms build the same file: its last stage is
the one to run.

## Moving an older install

The same app keeps its database, its files and its keys volume, and the first start converts what the older server
left. There is no way back to the older server; the backup is for recovering data.

1. Add a persistent directory at `/var/lib/drover/upgrade-backup`. The upgrade writes a full backup of the database
   and the older key ring there before it changes anything. Without it the container stops, says the directory is not
   a persistent volume, and changes nothing.
2. Give the app `Database__Password` (the superuser password) for this deploy. It backs up, converts and stops the
   older server's database access with it. Remove it once the log says "Upgraded from the .NET server", unless you use
   the simple migration path below.
3. Keep the variables the older app had. `DataProtection__KeyPath` names the keys directory: the older key ring stays
   there, and the new server's own key files (`vault`, `tickets`, `egress`) are created beside it at the first start,
   only on a persistent volume. `Files__Path`, the `Drover__Sandbox__Docker__*` settings and the Claude runner settings
   keep working under their legacy names. A start without a needed setting stops with a line that names it, such as
   "Not set: Database__Host".
4. Deploy. The first container takes a lock in the database, checks the directory has room, takes and verifies the
   backup, and converts the stored secrets and the Web Push key in one transaction. Direct tool grants a bot issued
   are removed, and the log names the bots (only an admin may issue one). Another container starting at the same time
   waits for the lock and then finds nothing to do. Later starts find the database converted and take no backup.

Everyone signs in again and paired devices pair again; everything else is kept. If the conversion fails, nothing is
changed and the older server's role stays unable to sign in; fix the cause and deploy again, and the same backup is
used. [python-backend/upgrade.md](python-backend/upgrade.md) describes the backup and how to restore from it.

The sandbox and Claude runner apps below build from `captain-definition-docker-gate` and
`captain-definition-claude-runner`, which now build the Python gate and runner; their settings are unchanged.

## What you set up

Three apps are enough for the simplest path, four for the stricter one. All are built from this repository or a pinned
image:

| App | Image | Runs |
| --- | --- | --- |
| Database | The PostgreSQL image `compose.yaml` pins (`pgvector/pgvector`, PostgreSQL 17, by digest) | Always |
| Initialization (stricter path only) | Built from the `Dockerfile`, command `--initialize-database` | Once at install, and once before each upgrade starts |
| DroverHand | Built from the `Dockerfile`, no command | Always |
| Memory service (`drover-mem0`) | Built from `captain-definition-mem0`, see [section 8](#8-the-memory-service) | Always |

There are two ways to apply migrations. Choose one.

**Simple: the serving app migrates itself.** Give the serving app the owner password
(`Database__OwnerPassword`) once, and leave `AllowMigrationCredentialInServer` at its self-hosted default (`true`). At
every start, before it serves a request, the app applies any pending migrations as `drover_owner`, then serves as
`drover_app` as ever. Every later deploy migrates itself, and several instances starting together are safe. The first
install also needs the superuser password (`Database__Password`) once, so the roles can be created; afterwards you
may remove it, and the app migrates with the owner password alone. If the migration fails, the app logs one critical
line (no password) and exits with a non-zero code. A single-replica, stop-first deployment takes the site offline in that case. To keep serving during an upgrade, start the candidate alongside the current version and switch traffic only after the candidate returns HTTP 200 from `/health/ready`. Keep the previous image available for rollback. The passwords stay
in the app's variables, so anyone who breaks into that process holds a way around the rules that keep one space's data
from another. For a service shared with other people use the stricter path: the hosted preset refuses to start with
them.

**Stricter: a separate initialization.** Keep the initialization separate from the serving app. Its passwords can change roles and the schema; the serving
app never needs them, and should not hold them in case it is ever broken into. If the platform offers a "run once"
command on the serving app, check whether that command inherits the serving app's variables. If it does, put the
initialization passwords only on the one-off command, never on the app. A separate app or job on the same image is the
safer choice.

## 1. The database

Use the image `compose.yaml` pins, with the `pgvector` extension, rather than the platform's stock PostgreSQL. Give it
a persistent volume for `/var/lib/postgresql/data` and a superuser password (`POSTGRES_PASSWORD`).

The extension is for one feature, [search by meaning](self-hosting.md#search-by-meaning). A stock PostgreSQL migrates and
runs without it, with that search off and a line on the status page that says so. Whoever has the superuser password
creates the extension at setup; the later migrations need no right to it. Moving a database to another image later means
a dump and restore, so start on the right one.

### Encryption to the database

By default DroverHand uses TLS to PostgreSQL when the database offers it, without checking its certificate
(`Database__SslMode=Prefer`). That keeps out someone who only listens, not someone who can pretend to be the database.
It is enough when the database and DroverHand share a private network no other app joins. Otherwise set the same value on
both the one-off initialization and the serving app:

| `Database__SslMode` | Means |
| --- | --- |
| `Require` | Refuse a connection without TLS. The certificate is not checked. |
| `VerifyFull` | Refuse a connection without TLS, and check the certificate and the host name against the authorities the image trusts. |

The database must then serve a certificate. A certificate from your own private authority is not supported yet: the
image has no setting to trust it, so use `Require` there.

## 2. Passwords

Make three more long random passwords: one for the migration owner, one for the application and one for the memory
service. Store all four in the
platform's secret settings. DroverHand reads each password either as a value or as a file:

| Password | Value | File |
| --- | --- | --- |
| PostgreSQL superuser | `Database__Password` | `Database__PasswordFile` |
| Migration owner (`drover_owner`) | `Database__OwnerPassword` | `Database__OwnerPasswordFile` |
| Application (`drover_app`) | `Database__AppPassword` | `Database__AppPasswordFile` |
| Memory service (`mem0`) | `Database__Mem0Password` | `Database__Mem0PasswordFile` |

Give each password one way only: setting both forms stops the program, as do a missing file and an empty value.
Password files and `DROVER_SETUP_CODEFile` must be regular files owned by root or the service user, with no group or other permissions, at most 4096 bytes, and no final symlink.
Surrounding spaces and line breaks are removed from both forms. No log line, status row, health answer or error
message carries a password.

## 3. Initialization

Skip this section on the simple path. Run the image once with the command `--initialize-database` and these variables:

| Variable | Value |
| --- | --- |
| `Database__Host` | The database app's name on the platform's network |
| `Database__Port` | Only if it is not 5432 |
| `Database__Password` | The superuser password |
| `Database__OwnerPassword` | The owner password |
| `Database__AppPassword` | The application password |
| `Database__Mem0Password` | The memory service's password |
| `Database__SslMode` | Only to require TLS, see above |

It creates the roles and the memory service's database, sets their passwords, applies every migration, and exits. It is safe to run again. Run it again
before each upgrade starts serving, so the new build finds its migrations applied.

## 4. The serving app

Run the image with no command and only these variables. This table is the stricter path. On the simple path, drop the
`AllowMigrationCredentialInServer` row and add `Database__OwnerPassword` (and, at first install, `Database__Password`):

| Variable | Value |
| --- | --- |
| `Database__Host` | The database app's name |
| `Database__Port` | Only if it is not 5432 |
| `Database__AppPassword` | The application password, and no other |
| `Database__SslMode` | Only to require TLS, the same value as the initialization |
| `Drover__Policy__Rules__AllowMigrationCredentialInServer` | `false` |
| `DataProtection__KeyPath` | `/var/lib/drover/keys` |
| `Files__Path` | `/data` |
| `DROVER_PUBLIC_URL` | The HTTPS address people open DroverHand at, such as `https://drover.example.org` |
| `Drover__Proxy__TrustedAddresses__0` | The platform proxy's network, see below |

Do not give it `Database__Password`, `Database__OwnerPassword`, `Database__Mem0Password` or their file forms. These step around the rules that
keep one space's data from another, and the serving app is the process facing the internet. If it is given any of
them, it logs an error at start naming each one. With `AllowMigrationCredentialInServer` set to `false`, as above, it
refuses to start instead, so a password that leaks into the app's variables (for example from a "run once" command
that shares them) cannot go unnoticed. That setting also makes the server check at start that it connects as
`drover_app` and nothing more powerful. Do not set `ASPNETCORE_FORWARDEDHEADERS_ENABLED`: the server refuses to start
with it on.

Volumes, both writable by the image's user:

| Path | Holds |
| --- | --- |
| `/var/lib/drover/keys` | The key ring used by web cookies, native sessions, and stored secrets. Reuse the same mounted volume on every deploy. Back it up along with the database. |
| `/var/lib/drover/upgrade-backup` | The backup taken when an older install is upgraded. Written once; Drover never deletes it. Needed only for that move, and harmless to keep. |
| `/data` | Files people attach to messages. New images default to this directory. Keep existing mounts at `/var/lib/drover/files` or explicitly set `Files__Root`. See [storage and recovery](architecture/file-storage.md). Mount persistent storage here, or set `Files__Path` to the existing writable file volume. Back it up with the database: a message's file is read from here. Nothing scans these files for viruses. |

The image runs as a non-root user (uid 1654) and owns these paths. Leave the user as it is. If the platform lets you,
also make the root file system read-only (with `/tmp` writable), drop every Linux capability, and set
`no-new-privileges`, as `compose.yaml` does.

Readiness is `GET /health/ready` and liveness is `GET /health/live`. Ready means the database answers as `drover_app`
and has every migration this build carries.

### When the initialization was skipped

When startup detects a migration mismatch, the API keeps its health probes available.
It returns 503 for application requests and rejects new WebSocket connections until
a successful `GET /health/ready`. Keep probing each replica. The worker and the
password-reset command exit with an error while the schema is incompatible.

Run initialization (section 3) for a database behind the build. If the database is
ahead, deploy the matching build or a newer one. Initialization cannot undo migrations.
A failed readiness probe closes application traffic again until the next successful
probe. Drain old replicas before applying migrations. A running replica learns of a
schema change at its next probe, and existing streams are not interrupted.

On first start with no accounts, use the setup code announced by the server or supplied through the deployment settings.

## 5. The proxy

The platform's proxy ends HTTPS and passes the request on, saying in `X-Forwarded-For` and `X-Forwarded-Proto` who
the client is and that the request came over HTTPS. DroverHand believes those headers only from an address you name, so
nobody else can claim to be someone they are not. Without it, every person shares the proxy's address for the sign-in
limit, and the server thinks every request came over plain HTTP.

A platform's proxy usually reaches the app over an internal network from an address that changes between restarts.
Name that network in CIDR form instead of one address, for example `Drover__Proxy__TrustedAddresses__0=10.0.1.0/24`.
More entries go in `__1`, `__2`, and so on, and exact addresses still work. To find the network, look at the
platform's network settings, or at the address a request arrives from in the app's own network.

Every address in a trusted range can claim to be any client and to have used HTTPS. If a range also holds other apps,
a broken or hostile app there can make its requests look as if they came from anyone, and get past the sign-in limit.
In order of preference:

1. Put the proxy and DroverHand on a network no other app joins, and name that network.
2. If the proxy's address does not change, name that one address.
3. Only otherwise, name the narrowest range that holds the proxy, knowing that every app in it is trusted as much.

The server refuses a range wider than /8 for IPv4 or /32 for IPv6, a range written with a host address such as
`10.0.1.7/24`, an IPv6 range that takes in IPv4 addresses (write those as the IPv4 range), and anything not written in
plain decimal form (`010.0.0.0/8`), and says why.

### More than one proxy in front

DroverHand believes one proxy: the one that reaches it. If another proxy sits in front of the platform's, such as a content
network, DroverHand sees the outer proxy's address as the client. Every person then shares one sign-in allowance (by default
10 sign-in attempts a minute), so anyone making attempts can keep everyone else, the owner included, from signing in.
This is not supported yet. Until it is, let people reach the platform's proxy directly, with nothing in front of it.


## 6. Docker sandboxes

Bots get a computer of their own from Docker on the same host. Each sandbox is a container the server makes through the
host's Docker engine, with its own home volume and, when its network is on, its own private network.

### How the pieces fit

```
drover (serving app) --tcp 2375--> drover-docker-gate --tcp 2375--> drover-docker-proxy --socket--> Docker engine
       ^                                                                                                   |
       +------ egress proxy, port 8081 <------ sandbox container (drover-<id>) <------ made by the engine ---+
```

- **The serving app never holds the Docker socket.** It sends its engine calls to the gate. The gate reads every call
  that makes something (a container, an exec, a volume, a network) and passes only the exact sandbox profile: a
  read-only root, every capability dropped, no host mounts, limits on memory, CPU and processes, and one of the two
  sandbox images. The proxy is the only app that mounts the socket, and it forwards only the calls the server needs, on
  names that start with `drover-`. Each of the three answers only the one before it.
- **A sandbox reaches the internet only through the serving app.** A sandbox with its network on sits on its own
  internal Docker network with no route out. The serving app joins that network under the name `drover-egress`, and
  the sandbox's `HTTP_PROXY` and `HTTPS_PROXY` point at the egress proxy on port 8081 with a login made for that
  sandbox. The egress proxy checks the bot's network setting on every connection and refuses private addresses. A
  sandbox with its network off has no network at all.
- **Idle sandboxes stop, and their files stay.** A stopped sandbox starts again on the bot's next command, from the
  same home volume. CapRover removes every stopped container on the host during each app build ("Pruning
  containers..." in the build log), stopped sandboxes included. The home volume is not removed, and the server makes
  the sandbox's container again around it on its next use, with the same settings, network and files. A sandbox is
  only made new when its home volume is gone too.
- **Network settings wait for the server to find itself.** Just after the serving app starts, and while the engine
  does not answer, a bot whose sandbox has a network is told to try again in a moment rather than to change its
  setting. Only a server that is found not to be running in a container offers no network.

### The apps

Four apps besides the serving app, each built from this repository so a push to the tracked branch updates it like
the serving app:

| App | How it is built | Instances | What it does |
| --- | --- | --- | --- |
| `drover-sandbox-image` | `captain-definition-sandbox-image` | 0 | Builds the image a plain sandbox starts from |
| `drover-sandbox-desktop-image` | `captain-definition-sandbox-desktop-image` | 0 | Builds the image a sandbox with a screen starts from |
| `drover-docker-gate` | `captain-definition-docker-gate` | 1 | Reads every call that makes a container and passes only the sandbox profile |
| `drover-docker-proxy` | The pinned `socket-proxy` image named in `compose.yaml` | 1 | The only app that holds the Docker socket |

On each built app, set the captain definition path to its file and connect the repository and branch the serving app
uses. Then add the app's webhook URL (from its deployment settings) to the repository's webhooks for push events,
alongside the serving app's: without it, a push rebuilds the serving app and leaves the sandbox images and the gate as
they were. An app with 0 instances only builds; its image stays as `img-captain-<app>:latest`, and the cleanup below
keeps it because it is the app's deployed version.

The gate and the proxy must see each caller's own address, so give both the service update override
`EndpointSpec: {Mode: dnsrr}`. Run both read-only with every capability dropped and `NoNewPrivileges`. The proxy takes
the arguments of the `docker-proxy` service in `compose.yaml`, with `-allowfrom=tasks.drover-docker-gate` in place of
`-allowfrom=docker-gate`, runs as `0:0` (the socket belongs to root), and has the host path `/var/run/docker.sock`
mounted at the same path. Give the gate:

| Variable | Value |
| --- | --- |
| `DROVER_GATE_ALLOW_FROM` | `tasks.drover`, the serving app's tasks |
| `DROVER_GATE_UPSTREAM` | `drover-docker-proxy:2375` |
| `DROVER_GATE_IMAGES` | `img-captain-drover-sandbox-image:latest,img-captain-drover-sandbox-desktop-image:latest` |

And the serving app:

| Variable | Value |
| --- | --- |
| `Drover__Sandbox__Docker__Endpoint` | `tcp://drover-docker-gate:2375` |
| `Drover__Sandbox__Docker__Image` | `img-captain-drover-sandbox-image:latest` |
| `Drover__Sandbox__Docker__DesktopImage` | `img-captain-drover-sandbox-desktop-image:latest` |

The engine address is the operator's own setting, so it is reached even where `AllowPrivateAddresses` is `false`. The
server joins each sandbox's private network itself; its subnet, `10.213.0.0/16` by default
(`Drover__Sandbox__Docker__Subnet`), must not overlap a network already on the host.

### Updates reach sandboxes by themselves

A push rebuilds both sandbox images under the same `:latest` names. The server compares the image a stopped sandbox
was made from with the one its name stands for now; when they differ, it makes the sandbox again from the new image
when it resumes, with the same home folder, settings and network login. It does the same when a new version of the
server changes the container's own settings (such as the options of its `/tmp` folder), so older sandboxes pick them up. A sandbox that is running keeps its image until
it next goes idle, so a rebuild never cuts off work in progress. When a new version of the server changes how the desktop starts, a
sandbox whose session is already up restarts that session the next time its screen is used. Nothing needs restarting
by hand.

### Disk

The images are large because they carry the developer toolchains: about 2.6 GB on disk for the plain one and 3.2 GB for
the one with a screen, and every push builds them again. Each build leaves the previous image behind. Turn on the
platform's cleanup of old images and run it often, not nightly: on CapRover, the dashboard's disk cleanup settings: keep 1
recent version, with a schedule such as `15 * * * *` (every hour). It keeps each app's deployed image and one before it, and
never touches volumes, so an app scaled to 0 keeps its image and its data. Leave room for two builds of each image at
once, about 12 GB, besides the rest of the host.

## 7. The Claude plan

The Claude plan (`anthropic_signin`) needs the Claude runner, a service of its own that `docker compose` starts for you
and a platform does not. Without it, the Models screen says the runner is not set up
([self-hosting](self-hosting.md#claude-plan)). It is one more app built from this repository, so a push to the tracked
branch updates it like the others.

| App | How it is built | Instances | What it does |
| --- | --- | --- | --- |
| `drover-claude-runner` | `captain-definition-claude-runner` | 1 | Runs the Claude Code command line tool for each person who signs in with a Claude plan |

On the app, set the captain definition path to its file, connect the repository and branch the serving app uses, and
add its webhook URL to the repository's push webhooks. Do not expose it to the internet: leave the HTTP setting off and
give it no domain. The serving app reaches it on the platform's private network.

Persistent directories, both writable by the image's user (uid 1654, which owns them in the image, so a new volume
starts out writable):

| Path | Holds |
| --- | --- |
| `/var/lib/claude-runner/profiles` | One private folder for each Claude sign-in. Losing it signs everyone out of the Claude plan. Reuse the same volume on every deploy. |
| `/opt/claude` | The command line tool, which the runner installs at the first sign-in. Losing it only makes the next sign-in install it again. |

Make one long random secret (at least 32 characters) and give it to both apps. Never set it in more than those two
places:

| App | Variable | Value |
| --- | --- | --- |
| `drover-claude-runner` | `ClaudeRunner__Secret` | The secret |
| `drover` (serving app) | `Drover__Models__ClaudeRunner__Secret` | The same secret |
| `drover` (serving app) | `Drover__Models__ClaudeRunner__Address` | `http://srv-captain--drover-claude-runner:8080` |

The runner holds no database password, and the serving app holds no runner login. Optionally set `CLAUDE_CODE_VERSION`
on the runner to pick the release it installs (see self-hosting). The runner answers `GET /health` for the
platform's health check. Its way out to the internet is the platform's ordinary network, so block your private
addresses from it with the host's firewall if that matters (see self-hosting).

## 8. The memory service

`drover-mem0` keeps what bots learn about people ([self-hosting](self-hosting.md#the-service-that-ships)). DroverHand answers without it, so an existing install can add it at any time. It holds no provider key: it reaches the models you chose through a private port of the serving app ([Memory models](self-hosting.md#memory-models)).

1. Make two long random secrets, each at least 32 characters: the **service key** and the **models key**.
2. Give the memory service a database. Set `Database__Mem0Password` where the superuser password is: on the initialization app, or on the simple path on the serving app together with `Database__Password`. Deploy once. It creates the login `mem0` and the database `mem0`. After that you may remove both variables from the serving app.
3. Create the app `drover-mem0` with 1 instance and without persistent data. Set its captain definition path to `./captain-definition-mem0` and connect the repository and branch the serving app uses. Turn on **Do not expose as web-app externally**.
4. Set these variables:

| App | Variable | Value |
| --- | --- | --- |
| `drover-mem0` | `MEMORY_DATABASE_HOST` | The database app's name, such as `srv-captain--drover-db` |
| `drover-mem0` | `MEMORY_DATABASE_PASSWORD` | The value of `Database__Mem0Password` |
| `drover-mem0` | `MEMORY_API_KEY` | The service key |
| `drover-mem0` | `MEMORY_MODELS_URL` | `http://srv-captain--drover:8082/v1` |
| `drover-mem0` | `MEMORY_MODELS_KEY` | The models key |
| `drover` (serving app) | `Drover__Memory__Relay__Port` | `8082` |
| `drover` (serving app) | `Drover__Memory__Relay__Secret` | The models key |
| `drover` (serving app) | `Drover__Memory__Mem0__BaseUrl` | `http://srv-captain--drover-mem0:8000` |
| `drover` (serving app) | `Drover__Memory__Mem0__ApiKey` | The service key |

Each secret can be a file instead: add `_FILE` to a name of `drover-mem0`, or `File` to a name of `drover`, and give the path. `MEMORY_DATABASE_PORT`, `MEMORY_DATABASE_NAME` and `MEMORY_DATABASE_USER` are needed only when they differ from `5432`, `mem0` and `mem0`.

With the last two set, DroverHand uses the service unless `Drover__Memory__Provider` says otherwise. An install that has `honcho` there goes on using Honcho until you remove that variable or set it to `mem0`. What Honcho learned is not moved. If the workers are an app of their own, give it the same two variables.

Then sign in with the account made at first setup and choose the models in **Settings**, **Memory models**. **Status** says when the service is working.

The platform publishes the serving app's container port 8080 only. Do not map port 8082 to the host or to a domain. The server does not start when both ports are the same.

**The network is more open than with Docker Compose.** Compose puts the service on a network with no way out. CapRover puts every app on one network that can reach the internet, and every other app there can reach the memory service's port, where only its key protects it. The service has no reason to connect to anything but the database and the serving app. To make sure that it cannot, take the way out from its container on the host, as root:

```sh
id=$(docker ps --quiet --filter name=srv-captain--drover-mem0)
nsenter --target "$(docker inspect --format '{{.State.Pid}}' "$id")" --net ip route del default
```

The apps still reach each other, because their own network needs no default route. A new container has the route again, so run this after each deploy and restart, for example from a timer.

## Checking it

1. The serving app becomes ready, and its log shows no error about the database role.
2. The status page shows the database connected as `drover_app`, migrations up to date, the key ring writable, and
   the public address on HTTPS.
3. Sign-in works over the public address, and failed sign-ins by two different people count against separate limits.
4. An Android session opened before replacing the serving container can still open the app afterward. Keep the
   database and key-ring volumes attached across the replacement, as the Compose CI check does.
