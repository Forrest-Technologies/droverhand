# 0055. compose.yaml runs the Python server and upgrades a .NET install in place

- Status: Proposed in its pull request
- Date: 2026-12-19
- Source: the owner's instruction for the Python backend branch: an install that runs the repository's compose files must move to the Python server when it pulls, safely and without steps, with no way back to .NET except recovering data from a backup.
- Supersedes the last decision bullet of [0053](0053-the-server-is-written-in-python.md) ("`compose.yaml` runs it unchanged; `compose.python.yaml` runs the Python server as its own compose project") and its rejected alternative "Replace the services in `compose.yaml`".

## Context

0053 kept the .NET server in `compose.yaml` and put the Python server in a separate compose project, because an existing .NET database would otherwise start under a server whose keys cannot read it. The owner then decided the move is one way: when this work reaches `develop`, a self-hoster who pulls and runs `docker compose up --build` gets the Python server on their existing data.

Two things block a plain swap. The .NET server sealed stored secrets and the Web Push key with ASP.NET Core Data Protection, which the Python vault does not read. A conversion that fails part way, or that runs without a backup, could lose those secrets.

## Decision

- `compose.yaml` runs the Python server under the same project name (`drover`) and volume names as before, so `up` reuses the database, keys, files and secrets. The service the proxy overlay names stays `drover`, and the engine gate keeps the name `docker-gate`.
- Two one-shot services run before the migrations:
  - `upgrade-backup` (`backend/drover/upgrade/backup.sh`) acts only on a database with .NET history and no finished upgrade. It stops the .NET server's database role from signing in and takes a `pg_dump` and a copy of the key ring onto the `drover-upgrade-backup` volume. It proves the dump restores with equal row counts, writes checksums and marks the database `backed-up`. Any failure undoes the sign-in change and stops the start.
  - `upgrade` (`python -m drover.upgrade`) converts only a database marked `backed-up` whose backup still matches its checksums. It re-seals every stored secret and the Web Push key in one transaction and marks the database `converted`.
- The serving processes refuse a database that holds .NET data without the `converted` mark.
- Data Protection's unprotect is ported to Python (`backend/drover/upgrade/dataprotection.py`) and checked against payloads that .NET 11 itself produced. The upgrade needs neither PowerShell nor .NET.
- Sign-ins and paired devices start again, as 0053 recorded.
- Platforms with no compose file (CapRover builds the root `Dockerfile` through `captain-definition`) get the same upgrade from one image. Its last stage, `platform`, runs `python -m drover.standalone`: a start step that, before the API and the worker start, runs the same `backup.sh` and conversion under PostgreSQL's advisory lock, so one container upgrades while others wait. It refuses, changing nothing, unless the backup directory `/var/lib/drover/upgrade-backup` is a persistent volume with room for the database. It needs the superuser password (`Database__Password`) for that start only. `captain-definition-docker-gate` and `captain-definition-claude-runner` build the Python gate and runner. The .NET server's Dockerfile moved to `src/Drover.Server/Dockerfile`, for CI only.
- The conversion removes direct tool grants a bot issued, inside its transaction and after the verified backup, and logs their number and the bots that issued them. Only a space admin may issue a direct grant; removing one only narrows access, and the backup keeps it.
- The Python server serves the browser client from the folder the image builds (`NativeClient__Path`), under the .NET server's security headers, when the repository holds the client (`client/` with a `build:browser` script).
- `compose.dotnet.yaml` keeps the .NET stack only so that CI can build and start the .NET code while it is in the repository. It is a separate project (`drover-dotnet`) with its own volumes. Nothing runs it against an install's data.

## Alternatives considered

- Keep the separate compose project. Rejected: an install that pulls would silently stay on .NET, and the owner wants it moved.
- Convert inside the serving process at start. Rejected: the backup needs the superuser and the .NET key ring, which no serving process holds. The platform image converts in a separate step before its serving processes start, and only when it is given the superuser password for that start.
- Convert without a backup and rely on the transaction alone. Rejected: the owner requires that data can always be recovered. A backup also covers the Web Push file, which is outside the transaction.
- A rollback path to .NET. Not built: the owner ruled it out. The backup is for recovering data.

## Consequences

- An install moves to the Python server on its next `up`, with one backup of its .NET data kept on a volume that Drover never deletes. [upgrade.md](../python-backend/upgrade.md) describes the backup, recovery and retry.
- Direct grants a bot issued are removed by the upgrade; the log names the bots. The Python server's grant rules do not allow them.
- A platform app moved from .NET needs a persistent directory at `/var/lib/drover/upgrade-backup` and `Database__Password` for the deploy that upgrades, or it stops without changing anything ([platform-deploy.md](../platform-deploy.md)).
- A .NET key ring protected by a certificate needs that certificate mounted into `upgrade`, and the new vault key protected by it. Compose does not do this by itself.
- The browser client: the .NET image built and served it. The Python image serves it only once the repository's `client/` has a `build:browser` script; until then `/` answers 404 while the API works.

## Reopen when

A self-hosted install cannot be upgraded by `up` alone for a reason other than those listed above.
