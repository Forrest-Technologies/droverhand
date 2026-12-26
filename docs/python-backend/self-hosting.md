# Running the Python server

```sh
docker compose up --build
```

This builds the Python server from `backend/` and starts it at http://localhost:8080, with nothing to edit and no secret to type. Open the address and enter the setup code from the log (`docker compose logs drover`).

HTTPS in front works as before:

```sh
DROVER_DOMAIN=drover.example.org docker compose -f compose.yaml -f compose.proxy.yaml up --build
```

The optional settings read the same `.env` variables the .NET server's compose file read (`DROVER_PUBLIC_URL`, `E2B_API_KEY`, `DROVER_GITHUB_*`, `DROVER_MEMORY_PROVIDER`, `DROVER_HONCHO_*`, `DROVER_CLAUDE_RUNNER_URL`, `DROVER_CLAUDE_CODE_VERSION`, `DROVER_CLAUDE_RUNNER_MEMORY`, `DOCKER_SOCKET`).

## Upgrading from the .NET server

`compose.yaml` used to run the .NET server. Pulling and running `docker compose up --build` again moves an existing install to this server on the same volumes. It backs up the .NET data first and converts the stored secrets and the Web Push key. [upgrade.md](upgrade.md) describes what happens, where the backup is and how to restore it.

`compose.dotnet.yaml` still starts the .NET server, for CI only, as a separate project (`drover-dotnet`) with its own volumes. It never touches an install's data.

## Services

| Service | Image target | What it does |
| --- | --- | --- |
| `init` | PostgreSQL image | Runs once. Creates the database passwords, the server's three key files, the Claude runner secret and the memory service's secrets if they are missing. A later start keeps them. |
| `db` | PostgreSQL with pgvector | The database. See [database connections](#database-connections). |
| `upgrade-backup` | PostgreSQL image | Runs at every start. Does nothing unless the database holds .NET data not yet upgraded; then backs it up to `drover-upgrade-backup` and proves the backup restores. See [upgrade.md](upgrade.md). |
| `upgrade` | `worker` | Runs at every start. Does nothing unless `upgrade-backup` has just backed up .NET data; then converts the stored secrets and the Web Push key in one transaction. |
| `database-init` | `worker` | Runs once. Creates the roles and the memory service's database, and applies migrations with the superuser and owner passwords, which no serving process holds. |
| `drover` | `api` | The API, live calls, and the sandbox egress proxy. Named `drover`, as the .NET server was, so `compose.proxy.yaml` applies unchanged. It is the only image with the avatar media stack. |
| `worker` | `worker` | Claims and runs runs, and runs schedules, renewals, push and clean-up. `--scale worker=2` adds workers. Raise `max_connections` first. |
| `claude-runner` | `claude-runner` | The Claude plan sidecar, on its own networks, with no way to the database. |
| `mem0` | `mem0` | The memory service, on a network with only the database, `drover` and `worker`, with no way out. Nothing waits for it. See [ADR 0072](../adr/0072-mem0-is-the-memory-service-that-ships.md). |
| `docker-gate` | `engine-gate` | Reads every Docker request body and forwards only the sandbox adapter's requests. It answers `drover` and `worker` only. |
| `docker-proxy` | socket-proxy | The only service that mounts the Docker socket. It answers `docker-gate` only. |
| `sandbox-image`, `sandbox-desktop-image` | `sandbox-images/` | Run once. Build the sandbox images. |

The API and the worker share the `drover-run` volume at `/run/drover` (owner 1654, mode 0700). It holds the sockets `cellular.sock` (phone relay) and `pictures.sock` (screen pictures). No other service mounts it. Both processes also mount the keys volume, because each reads the vault and either may write the push key on first start.

The key files on `drover-keys` are `tickets` (sign-in tickets), `vault` (stored secrets) and `egress` (sandbox egress tokens). Each holds one 256-bit key per line, owned by uid 1654 with mode 0400. Back up this volume with the database: without `vault`, stored secrets cannot be read.

## Database connections

Each process has its own pool. Sandbox command locks use a separate pool of up to 24 sessions in each process (`backend/drover/sandboxes/locks.py`), opened on first use. They count against `max_connections` too.

| Process | Pool | Command locks | Total |
| --- | --- | --- | --- |
| API | 20 | 24 | 44 |
| Worker | 2 × `Runs__Workers` + 8 (24 at the default of 8) | 24 | 48 |
| Memory service | 5 | | 5 |
| PostgreSQL reserve (`superuser_reserved_connections`) | | | 3 |

`Database__MaxPoolSize` replaces a process's pool size, but not its 24 command lock sessions. One API, one worker and the memory service need 100, which is PostgreSQL's default, so a second worker exceeds it. `compose.yaml` sets `max_connections=200` (`DROVER_POSTGRES_MAX_CONNECTIONS` in `.env` changes it). That covers one API and three workers at the default `Runs__Workers`. On your own PostgreSQL, set `max_connections` to at least the sum of the totals for every process plus the reserve, and include anything else that connects.

A request to the API that waits 10 seconds for a connection from its pool is answered 503, and a WebSocket opened then is refused. A live stream that is already open stays open. It writes nothing while it cannot check access, and ends after three tries in a row, for its client to open again.

PostgreSQL keeps each session's prepared statements and their plans in that session's memory. Each API and worker pool connection keeps up to 512 of them. A cached run query takes about 136 KB, so a connection that has run many heavy queries can hold tens of megabytes.

## Open connections

With 4,096 connections open, or requests in progress, the API answers each further request 503, health checks included. This does not cap connections: idle keep-alive connections are accepted past it, and a WebSocket upgrade is never refused by it, though an open WebSocket counts towards it.

Live streams are limited to half of that (an open tab holds up to two), and one more is answered 503. WebSockets (screens, terminals, calls) and paired connectors' long polls are outside that half, so they share the rest with requests and health checks. A quiet stream costs about 40 KB of memory. A reverse proxy in front of the API needs room for the same streams.

At start the API raises its open-file limit to 5,120, or as near as the hard limit (`ulimit -Hn`) allows, which leaves room for database sessions, sandboxes and files beside the connections. Where the hard limit is below 4,352, it takes fewer connections instead.

A stop ends live streams at once. A client that has stopped reading its stream still holds the stop for up to the graceful timeout of 30 seconds.

## Git for bots

The worker gives the GitHub App's credentials to sandbox git commands, and the API uses them to sign in. Both need the app's settings. Compose passes the same `.env` variables to both (`DROVER_GITHUB_CLIENT_ID`, `DROVER_GITHUB_APP_SLUG`, `DROVER_GITHUB_PRIVATE_KEY`). They are optional. Leave them empty and Git for bots stays off. To use a key file instead, mount it into both services and set `DROVER__GIT__GITHUB__PRIVATEKEYFILE`.

## Setting names

At start, the API and the worker accept the .NET server's environment names (`accept_reference_names` in `backend/drover/config.py`), so an existing environment keeps working where the setting exists here. As in .NET, the letter case of a name does not matter. If both names are set, the Python name wins. An empty value is passed through unchanged.

### .NET names that are translated

| .NET name | Python name | Notes |
| --- | --- | --- |
| `Files__Path` | `Files__Root` | |
| `DROVER_PREVIEW_URL`, `Drover__PreviewUrl` | `Preview__Origin` | Only the scheme and host are kept. `App__Origin` is then taken from `DROVER_PUBLIC_URL` unless set, and the page may frame only the preview site (`frame-src`), as in .NET. |
| `Drover__Sandbox__Docker__Endpoint` | `DROVER_ENGINE_GATE_URL` | `tcp://` is read as `http://`. Any other scheme stops the start with an error naming the setting. |
| `Drover__Sandbox__Docker__Image` | `DROVER_SANDBOX_IMAGE` | |
| `Drover__Sandbox__Docker__DesktopImage` | `DROVER_SANDBOX_DESKTOP_IMAGE` | Empty means no desktops, as in .NET. |
| `Drover__Sandbox__Docker__Runtime` | `DROVER_SANDBOX_RUNTIME` | |
| `Drover__Sandbox__Docker__MemoryMb` | `DROVER_SANDBOX_MEMORY_MB` | |
| `Drover__Sandbox__Docker__DesktopMemoryMb` | `DROVER_SANDBOX_DESKTOP_MEMORY_MB` | |
| `Drover__Sandbox__Docker__DesktopSharedMemoryMb` | `DROVER_SANDBOX_DESKTOP_SHM_MB` | |
| `Drover__Sandbox__Docker__Cpus` | `DROVER_SANDBOX_CPUS` | Must be a whole number here. A fractional value stops the start. Rounding it would change a limit the operator chose. |
| `Drover__Sandbox__Docker__PidsLimit` | `DROVER_SANDBOX_PIDS` | |
| `Drover__Sandbox__Docker__Subnet` | `DROVER_SANDBOX_SUBNET` | |
| `Drover__Sandbox__Docker__ServerContainer` | `DROVER_SERVER_CONTAINER` | The default is `drover`. In .NET, the default is the container's host name. |
| `Drover__SecretBroker__Port` | `DROVER_EGRESS_PORT` | Not applied when `Drover__SecretBroker__Listen` is `false`. |
| `Drover__SecretBroker__CertificatePath`, `__CertificateKeyPath` | `DROVER_EGRESS_CERTIFICATE`, `DROVER_EGRESS_CERTIFICATE_KEY` | |
| `Drover__SecretBroker__IdleSeconds`, `__ConnectSeconds`, `__SignInFailuresPerMinute`, `__Ports` | `DROVER_EGRESS_IDLE_SECONDS`, `DROVER_EGRESS_CONNECT_SECONDS`, `DROVER_EGRESS_SIGN_IN_FAILURES_PER_MINUTE`, `DROVER_EGRESS_ALLOWED_PORTS` | |
| `Drover__Models__ClaudeRunner__Address` | `DROVER_CLAUDE_RUNNER_URL` | |
| `Drover__Models__ClaudeRunner__Secret` | `DROVER_CLAUDE_RUNNER_SECRET` | |
| `Drover__Models__ClaudeRunner__SecretFile` | `DROVER_CLAUDE_RUNNER_SECRET` | The file is read with the key file checks: owner-only, at most 4 KiB. The Python name has no file form. |
| `Drover__Models__SignIn__copilot_signin__ClientId`, `__ClientSecret` | `DROVER_COPILOT_CLIENT_ID`, `DROVER_COPILOT_CLIENT_SECRET` | |
| `Drover__Models__SignIn__xai_signin__ClientId` | `DROVER_XAI_CLIENT_ID` | |
| `Drover__Models__SignIn__poe_signin__ClientId` | `DROVER_POE_CLIENT_ID` | |
| `Drover__Models__SignIn__openai_signin__Code__ClientId` | `DROVER_OPENAI_CODE_CLIENT_ID` | |
| `Drover__Voice__Speech__BaseUrl`, `__Model`, `__Voice` | `DROVER_VOICE_SPEECH_BASE_URL`, `_MODEL`, `_VOICE` | |
| `Drover__Voice__Transcription__BaseUrl`, `__Model` | `DROVER_VOICE_TRANSCRIPTION_BASE_URL`, `_MODEL` | |
| `Drover__Git__GitHub__*` | `DROVER__GIT__GITHUB__*` | Only the letter case differs. |
| `ClaudeRunner__Secret`, `__SecretFile`, `__CliPath`, `__InstallerPath`, `__InstallHome`, `__ProfilesPath`, `__WorkPath`, `__MostTurns`, `__MostTurnsPerProfile`, `__MostQueuedPerProfile`, `__MostSignIns` (in the runner) | `CLAUDE_RUNNER_SECRET`, `CLAUDE_RUNNER_SECRET_FILE`, and so on | The runner reads either name, in any letter case; the Python name wins. Its timeouts and output limits are fixed. |
| `Database__*`, `Files__UnsentUploadDays`, `Runs__*`, `Drover__Memory__*` | the same | Accepted in any letter case. |

These names are the same in both servers and are read in any letter case: `DROVER_PUBLIC_URL`, `DROVER_POLICY`, `Drover__Policy__*`, `Drover__Proxy__TrustedAddresses__N`, the rate limit sections, `Drover__Sandbox__Provider`, `DataProtection__CertificatePath` and `__CertificateKeyPath`, and every `DROVER_GATE_*` name the engine gate reads.

### .NET names with no Python equivalent

| .NET name | What to do |
| --- | --- |
| `DataProtection__KeyPath` | The .NET key ring cannot be read by the serving processes. Set `DROVER_VAULT_KEYS_FILE` and `DROVER_TICKET_KEYS_FILE`; if this setting is present and those two are not, the start stops with an error naming them. The single image the root `Dockerfile` builds sets them itself, in this folder, and converts the stored secrets at its first start ([platform-deploy.md](../platform-deploy.md#moving-an-app-that-ran-the-net-server)). |
| `ConnectionStrings__Drover`, `Database__ConnectionString` | Not read. Use `Database__Host` and `Database__AppPassword` or `Database__AppPasswordFile`. `ConnectionStrings__Drover` without `Database__Host` stops the start with an error naming them. |
| `ASPNETCORE_URLS` | Use `DROVER_BIND` and `DROVER_PORT`. The images set `DROVER_BIND=0.0.0.0` and the port is 8080. |
| `Drover__Sandbox__E2B__DesktopTemplate` | Read, but a desktop sandbox at E2B is not ported yet: asking for one is refused. `Drover__Sandbox__E2B__ApiKey` (or `ApiKeyFile`), `Domain` and `Template` are read as in the .NET server, and an E2B key is chosen over a Docker gate. |
| `Drover__Models__ClaudeRunner__Models__N`, `Drover__Models__SignInOff__N`, `Drover__Sandbox__PersonCommandSeconds`, `Drover__Cellular__*`, `Drover__Pilot__*` other than `WatchEvery` and `WatchTimeout`, `Drover__Git__GitHub__ClientSecret` | Not read yet. The defaults apply. |

### Python-only names

| Name | What it is |
| --- | --- |
| `DROVER_TICKET_KEYS_FILE`, `DROVER_VAULT_KEYS_FILE` | Required by the API, and the vault keys by the worker. One base64url 256-bit key per line, at most eight, owner-only. The first line is the current key. |
| `DROVER_EGRESS_PORT`, `DROVER_EGRESS_KEYS_FILE` | Sandbox egress. .NET listens on 8081 by default. Here egress is on only when the port is set, and then it needs the key file. Without it, sandboxes get no network. Set both in the API and the worker. Compose sets them. |
| `DROVER_EGRESS_HOST`, `DROVER_EGRESS_REVALIDATE_SECONDS` | The egress listener address and how often a connection's rules are checked again. |
| `DROVER_PUSH_KEY_FILE` | Where the Web Push key is kept. The default is beside the vault keys. |
| `DROVER_CELLULAR_SOCKET`, `DROVER_PICTURE_SOCKET` | The API and worker sockets. They must be absolute paths in a directory the service account owns with mode 0700. |
| `DROVER_SETUP_CODE`, `DROVER_SETUP_CODEFile` | A first-run setup code you choose, instead of the one printed to the log. |
| `Database__MaxPoolSize` | One process's pool size, from 2 to 1000. |
| `DROVER_OPENH264_LIBRARY` | The video decoder library, set in the API image. |

## Differences from the .NET server

- If `DROVER_ENGINE_GATE_URL` is set and the engine does not answer, the API and the worker stop at start. Compose restarts them. The .NET server starts without Docker and reports it on its status page.
- The engine gate learns the addresses of `drover` and `worker` on its first request and keeps them for 30 seconds. For this reason the two services do not depend on each other and start together.
- The API's container is named `drover-api` (`DROVER_SERVER_CONTAINER`), so the sandbox networks can be joined to it. Only one API runs.
