# Upgrading from the .NET server

`compose.yaml` runs the Python server. A server started from an earlier `compose.yaml` ran the .NET server. To move it to the Python server, pull and run the same command as before:

```sh
git pull
docker compose up --build
```

Use the same Compose files and project name as before, for example `-f compose.yaml -f compose.proxy.yaml`. The project is still named `drover`, and the volumes keep their names (`drover_drover-db`, `drover_drover-keys`, `drover_drover-files`, `drover_drover-secrets`), so the new server starts on the same data. There is no way back to the .NET server. The backup described below is for recovering data, not for running the .NET server again.

## What happens

Two services run once before the database is migrated. On a new install, and on every start after the upgrade, both find nothing to do and exit.

1. `upgrade-backup` checks the database. If it holds .NET data that has not been converted, the service does the following:
   - Stops the .NET server's database access. It turns off sign-in for the `drover_app` role and ends its sessions on this database, so the old container, which Compose replaces later in the same `up`, cannot write during the backup.
   - Checks that the backup volume has room for the database.
   - Writes a full backup and restores it into a scratch database. It compares the row count of every table there with the live database, then drops the scratch database.
   - Marks the database `backed-up` with the backup's folder name.

   If any step fails, it turns `drover_app` sign-in back on, removes the partial folder, and exits with an error. Nothing else starts.
2. `upgrade` runs only if the database is marked `backed-up` and that folder's checksums still match. It converts the following in one transaction:
   - Every stored secret (model keys, tool server headers and sign-ins, client secrets). The .NET key ring opens each one, it is sealed again with this server's vault key, and the new value is checked.
   - The Web Push identity in `web-push-keys` on the keys volume. The .NET file is kept beside it as `web-push-keys.dotnet`. The public key does not change, so existing push subscriptions keep working.
   - Tool grants a bot issued that are marked direct (`tool_grants.is_direct` with `granted_by_bot_id` set) are removed. Only a space admin may issue a direct grant; one a bot issued would keep a tool for a bot whatever an admin later narrows above it. Removing it only narrows access. The log gives the number removed and the ids of the bots that issued them, and the backup keeps the rows.

   It then marks the database `converted`. A failure rolls everything back and nothing starts. Fix the cause and run `docker compose up` again. It starts over: `upgrade-backup` takes a new backup of the unchanged data, in a new folder beside the first, and `upgrade` converts again.
3. `database-init` applies the migrations as on any start. Then `drover` and `worker` start.

`drover` and `worker` refuse to start on a database that holds .NET data and is not marked `converted`. The log says how to finish the upgrade. Running the new server any other way, without these two services, cannot read .NET data by mistake.

## What does not carry over

- Everyone signs in again. Browser sessions, app and connector refresh tokens, and tool server proxy credentials issued by the .NET server are not accepted.
- Paired devices (phones, desktops and the local connector) pair again.
- Stored secrets, threads, bots, grants, files and settings carry over unchanged, except direct tool grants a bot issued, which are removed (see step 2).

## Without Compose (CapRover, or one container)

The root `Dockerfile` builds the same server as one image that runs the API and the worker together. It does the upgrade itself on start, with the same backup and conversion code:

1. Mount a persistent directory at `/var/lib/drover/upgrade-backup` (on CapRover: App Configs, Persistent Directories), beside the keys directory the .NET app already had at the path in `DataProtection__KeyPath`.
2. Set `Database__Password`, the `postgres` superuser's password, for the start that upgrades. The image needs it to back up, convert and stop the .NET server's database access. You can remove it once the log says the upgrade finished.
3. Deploy. The first container to start takes PostgreSQL's advisory lock, checks that the backup directory is a persistent volume with room for the database, takes and verifies the backup there, and converts. Any other container waits for the lock and then finds nothing to do.

If the backup directory is not a persistent volume, the container stops with "is not a persistent volume … Nothing was changed." and the .NET data stays as it was. If the conversion fails, the `drover_app` role stays unable to sign in, so nothing changes the data; the next start uses the same verified backup instead of taking another. To let the .NET server back in instead, run `ALTER ROLE drover_app LOGIN` as `postgres`.

## When the upgrade stops

Read the two logs:

```sh
docker compose logs upgrade-backup upgrade
```

| Message | What to do |
| --- | --- |
| The backup volume has N KiB free and the database takes M KiB | Free disk space on the Docker host, then `docker compose up` again. |
| The .NET key ring is encrypted to a certificate | The .NET server used `DataProtection__CertificatePath`. Mount the same certificate and key into the `upgrade` service and set `DataProtection__CertificatePath` and `DataProtection__CertificateKeyPath` there. The new vault key must then be protected by the same certificate. Read the certificate section of `backend/cutover/README.md` first. |
| A stored secret does not open with the .NET key ring | The keys volume is not the one this database was used with. Restore the right `drover-keys` volume. |

None of these leaves the database half converted.

## Where the backup is

The backup is on the `drover_drover-upgrade-backup` volume, in a folder named `dotnet-<UTC time>`, for example `dotnet-20261219T134500Z`. Drover never deletes it. Everything in it is owned by root and can only be read by its owner.

| File | Contents |
| --- | --- |
| `database.dump` | `pg_dump --format=custom` of the whole database, taken before any change. |
| `roles.sql` | The cluster's roles, without passwords. |
| `keys/` | A copy of the keys volume as it was: the .NET key ring (`key-*.xml`), the .NET `web-push-keys`, and this server's key files. |
| `row-counts.txt` | Every table's row count. The scratch restore had the same counts. |
| `MANIFEST` | The database, its PostgreSQL version, the last .NET migration, the number of stored secrets and the time of the backup. |
| `SHA256SUMS` | A checksum of each file above. |

`database.dump` and `keys/` together open every stored secret. Treat the folder like the secrets themselves.

To copy it off the machine into a private folder:

```sh
(
  set -eu
  umask 077
  out=$(mktemp -d "$HOME/drover-dotnet-backup.XXXXXX")
  docker run --rm -v drover_drover-upgrade-backup:/backup:ro -v "$out:/out" alpine \
    sh -euc 'cp -R /backup/. /out/ && chown -R "$(stat -c %u:%g /out)" /out'
  (cd "$out"/dotnet-* && sha256sum -c SHA256SUMS)
  echo "Copied to $out"
)
```

Keep it until you have checked the upgraded server. After that, keep it in encrypted storage or delete the volume with `docker volume rm drover_drover-upgrade-backup` while the stack is stopped.

## Recovering data from the backup

Run these from the checkout, with the same Compose files you start Drover with. Each block finds the newest backup folder.

### To look at the old data

Restore the dump into a scratch PostgreSQL container. This does not touch the running server.

```sh
(
  set -eu
  image=$(docker compose config --images | grep pgvector | head -n 1)
  backup=$(docker run --rm --entrypoint sh -v drover_drover-upgrade-backup:/backup:ro "$image" \
    -c 'ls -d /backup/dotnet-* | tail -n 1')
  docker run -d --name drover-scratch -e POSTGRES_PASSWORD="$(openssl rand -hex 24)" \
    -v drover_drover-upgrade-backup:/backup:ro "$image"
  until docker exec drover-scratch pg_isready -U postgres > /dev/null 2>&1; do sleep 1; done
  sleep 2
  docker exec drover-scratch psql -U postgres -q -f "$backup/roles.sql" > /dev/null 2>&1 || true
  docker exec drover-scratch pg_restore -U postgres -d postgres --exit-on-error "$backup/database.dump"
)
docker exec -it drover-scratch psql -U postgres    # look around
docker rm -fv drover-scratch                       # when done
```

`roles.sql` reports the roles that already exist; that is expected.

### To run the upgrade again from the backup

This replaces the current database and the .NET files on the keys volume with the backup, then upgrades again. Changes made on the new server since the upgrade are lost. Back up the current volumes first, as [the self-hosting guide](../self-hosting.md#backup) describes.

```sh
(
  set -eu
  image=$(docker compose config --images | grep pgvector | head -n 1)
  backup=$(docker run --rm --entrypoint sh -v drover_drover-upgrade-backup:/backup:ro "$image" \
    -c 'ls -d /backup/dotnet-* | tail -n 1')
  docker run --rm --entrypoint sh -v drover_drover-upgrade-backup:/backup:ro "$image" \
    -euc 'cd "$1" && sha256sum -c --quiet SHA256SUMS' sh "$backup"
  docker compose down
  docker compose up -d --wait db
  docker compose exec -T db dropdb -U postgres --maintenance-db=template1 --force postgres
  docker compose exec -T db createdb -U postgres --maintenance-db=template1 postgres
  docker run --rm --entrypoint cat -v drover_drover-upgrade-backup:/backup:ro "$image" "$backup/database.dump" |
    docker compose exec -T db pg_restore -U postgres -d postgres --exit-on-error
  docker run --rm --user 0:0 --entrypoint sh -v drover_drover-upgrade-backup:/backup:ro \
    -v drover_drover-keys:/keys "$image" -euc '
      rm -f /keys/web-push-keys /keys/web-push-keys.dotnet
      cp "$1"/keys/key-*.xml /keys/
      # A retried upgrade may have backed up the converted file beside the .NET one; restore the .NET one.
      for file in "$1/keys/web-push-keys.dotnet" "$1/keys/web-push-keys"; do
        if [ -e "$file" ]; then
          cp "$file" /keys/web-push-keys
          break
        fi
      done
      chown 1654:1654 /keys/key-*.xml /keys/web-push-keys 2>/dev/null || chown 1654:1654 /keys/key-*.xml
      chmod 0600 /keys/key-*.xml
      if [ -e /keys/web-push-keys ]; then chmod 0600 /keys/web-push-keys; fi' sh "$backup"
  docker compose up -d
)
```

This server's own key files on the keys volume (`vault`, `tickets`, `egress`) stay as they are. `up` finds unconverted .NET data, takes a new backup and converts it again.

## What was checked

`backend/tests/test_dotnet_upgrade.py` covers the following:

- The Python port of Data Protection opens what .NET 11 sealed, with plain and certificate-protected key rings and after a key rotation. The payloads in `backend/tests/fixtures/dotnet_dataprotection.json` were made by the .NET server's own code.
- A database in the .NET schema with sample rows is refused, then upgraded. The application role then reads every secret, bot, thread, message and user through the normal tenant scope.
- A second run changes nothing.
- A failure part way, or at commit, leaves the .NET data as it was, and the next run finishes.
- A missing or changed backup stops the upgrade.
- A new database needs no upgrade.
- Direct tool grants a bot issued are removed by the conversion and kept when it fails.

`backend/tests/test_standalone_upgrade.py` covers the single-image path: a backup directory that is not a persistent volume or lacks room changes nothing; two containers starting together take one backup and convert once; a failed conversion keeps the .NET server out and reuses its backup; a new database needs no backup; the .NET app's setting names start the image.
