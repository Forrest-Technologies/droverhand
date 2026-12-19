#!/bin/sh
# Backs up the .NET server's data before the one-time upgrade to this server, and proves the backup restores.
# Runs at every `docker compose up` in the PostgreSQL image (compose.yaml, service upgrade-backup), and in the platform
# image before it converts (drover/upgrade/inplace.py, run by drover.standalone or --initialize-database there). It
# does nothing unless the database holds .NET data that has not been converted yet. docs/python-backend/upgrade.md
# has the steps and how to restore.
#
# Settings: Database__Host, __Port, __Database, and the superuser password as Database__PasswordFile or
# Database__Password. DROVER_UPGRADE_BACKUP is the backup folder (/backup), DROVER_DOTNET_KEY_RING the .NET key ring
# folder (/dotnet-keys).
#
# What it writes, under <backup folder>/dotnet-<UTC time>/, owner-only (0700 folders, 0600 files):
#   database.dump    pg_dump --format=custom of the whole database
#   roles.sql        the cluster's roles, without passwords
#   keys/            a copy of the .NET key ring folder (key-*.xml, web-push-keys): with database.dump it opens every
#                    stored secret, so the folder is as sensitive as the secrets themselves
#   row-counts.txt   every table's row count, equal in the live database and in a scratch restore of database.dump
#   MANIFEST         what was backed up; SHA256SUMS of every file
# Then it marks the database backed-up with the folder's name. The upgrade step converts nothing without that mark
# and a folder whose checksums still match.
set -eu
umask 077

database="${Database__Database:-postgres}"
export PGHOST="${Database__Host:-db}" PGPORT="${Database__Port:-5432}" PGUSER=postgres PGDATABASE="$database"
export PGCONNECT_TIMEOUT=10 PGAPPNAME=drover-upgrade-backup PGOPTIONS='-c client_min_messages=warning'
root="${DROVER_UPGRADE_BACKUP:-/backup}"
keys="${DROVER_DOTNET_KEY_RING:-/dotnet-keys}"
marker="$(dirname "$0")/marker.sql"

# The password goes into a private file on tmpfs, never into an argument or the log. Its value form is dropped from
# the environment of every command below.
PGPASSFILE=$(mktemp /tmp/pgpass.XXXXXXXX)
export PGPASSFILE
if [ -n "${Database__PasswordFile:-}" ]; then
  { printf '*:*:*:postgres:'; sed 's/[\\:]/\\&/g' "$Database__PasswordFile"; } > "$PGPASSFILE"
else
  { printf '*:*:*:postgres:'; printf '%s\n' "${Database__Password:?Set Database__PasswordFile or Database__Password}" |
    sed 's/[\\:]/\\&/g'; } > "$PGPASSFILE"
fi
unset Database__Password

sql() { psql -X -q -v ON_ERROR_STOP=1 -At -c "$1"; }

# Wait for the database: the db service is healthy, but its first start may still be settling.
tries=0
until sql 'SELECT 1' > /dev/null 2>&1; do
  tries=$((tries + 1))
  if [ "$tries" -ge 30 ]; then
    echo "PostgreSQL at $PGHOST does not answer. Nothing was changed." >&2
    exit 1
  fi
  sleep 2
done

if [ "$(sql "SELECT to_regclass('public.\"__EFMigrationsHistory\"') IS NOT NULL")" != t ] ||
  [ "$(sql 'SELECT EXISTS (SELECT 1 FROM "__EFMigrationsHistory")')" != t ]; then
  echo "A new database: there is no earlier data to back up."
  exit 0
fi
if [ "$(sql "SELECT to_regclass('sys.dotnet_upgrade') IS NOT NULL")" = t ]; then
  state=$(sql 'SELECT state FROM sys.dotnet_upgrade')
  case "$state" in
    fresh | python | converted)
      echo "The database is already this server's ($state): nothing to back up."
      exit 0
      ;;
  esac
elif [ "$(sql "SELECT to_regclass('sys.python_migrations') IS NOT NULL")" = t ]; then
  echo "This server made the database: nothing to back up."
  exit 0
fi

# A verified backup taken by an earlier start whose conversion then stopped. The .NET server's role has not signed in
# since (it is still NOLOGIN), so the data is as backed up: use it rather than take another at every restart.
if [ "${state:-}" = backed-up ] && [ "$(sql "SELECT NOT rolcanlogin FROM pg_roles WHERE rolname = 'drover_app'")" = t ]; then
  previous=$(sql 'SELECT backup FROM sys.dotnet_upgrade')
  case "$previous" in
    */* | '') previous= ;;
    dotnet-*) ;;
    *) previous= ;;
  esac
  if [ -n "$previous" ] && [ -f "$root/$previous/SHA256SUMS" ] &&
    (cd "$root/$previous" && sha256sum -c --quiet --strict SHA256SUMS > /dev/null 2>&1); then
    echo "Backed up and verified already: $previous. Nothing has changed since, so it is used again."
    exit 0
  fi
fi

echo "The database holds data from the .NET server. Backing it up before the upgrade."
name="dotnet-$(date -u +%Y%m%dT%H%M%SZ)"
work="$root/.$name.partial"
verify="drover_upgrade_verify"
done=no

finish() {
  status=$?
  if [ "$done" != yes ]; then
    # Nothing was converted. Let the .NET server, if it still runs, sign in again, and leave no half backup.
    sql 'ALTER ROLE drover_app LOGIN' > /dev/null 2>&1 || true
    sql "DROP DATABASE IF EXISTS $verify" > /dev/null 2>&1 || true
    rm -rf "$work"
    echo "The backup failed, so nothing was converted and the .NET data is as it was. The upgrade stops here." >&2
  fi
  rm -f "$PGPASSFILE"
  exit "$status"
}
trap finish EXIT
trap 'exit 1' INT TERM

# The .NET server signs in as drover_app. Stop it from signing in and close its sessions, so nothing changes
# after the copy. This server's database step turns sign-in back on (roles.sql) once the upgrade is done.
sql 'ALTER ROLE drover_app NOLOGIN' > /dev/null
tries=0
while [ "$(sql "SELECT count(*) FROM pg_stat_activity WHERE usename = 'drover_app' AND datname = current_database()")" != 0 ]; do
  sql "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE usename = 'drover_app' AND datname = current_database()" > /dev/null
  tries=$((tries + 1))
  if [ "$tries" -ge 30 ]; then
    echo "The .NET server's database sessions did not close." >&2
    exit 1
  fi
  sleep 1
done

# In KiB, as whole numbers: awk would print a large product in exponent form, which the shell cannot compare.
size=$(( $(sql 'SELECT pg_database_size(current_database())') / 1024 + 1 ))
free=$(df -Pk "$root" | awk 'NR == 2 { print $4 }')
case "$free" in
  '' | *[!0-9]*)
    echo "Could not read the free space on the backup volume." >&2
    exit 1
    ;;
esac
if [ "$free" -le "$size" ]; then
  echo "The backup volume has $free KiB free and the database takes $size KiB. Free space, then start again." >&2
  exit 1
fi

rm -rf "$work"
mkdir -p "$work/keys"
pg_dump --format=custom --file="$work/database.dump"
pg_dumpall --roles-only --no-role-passwords --file="$work/roles.sql"
if [ -d "$keys" ]; then
  cp -R "$keys/." "$work/keys/"
fi

counts() {
  psql -X -q -v ON_ERROR_STOP=1 -At -d "$1" <<'SQL'
SELECT format('SELECT %L || '' '' || count(*) FROM %I.%I', n.nspname || '.' || c.relname, n.nspname, c.relname)
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema')
   AND n.nspname NOT LIKE 'pg\_%'
 ORDER BY 1
\gexec
SQL
}

# Prove the dump restores: into a scratch database, every table with the same number of rows.
sql "DROP DATABASE IF EXISTS $verify" > /dev/null
sql "CREATE DATABASE $verify TEMPLATE template0" > /dev/null
pg_restore --exit-on-error --dbname="$verify" "$work/database.dump"
counts "$database" > "$work/row-counts.txt"
counts "$verify" > "$work/.restored-counts"
if ! cmp -s "$work/row-counts.txt" "$work/.restored-counts"; then
  echo "The backup did not restore with the same rows." >&2
  exit 1
fi
rm "$work/.restored-counts"
sql "DROP DATABASE $verify" > /dev/null

{
  echo "database=$database"
  echo "system_identifier=$(sql 'SELECT system_identifier FROM pg_control_system()')"
  echo "server_version=$(sql 'SHOW server_version')"
  echo "dotnet_migration=$(sql 'SELECT max(migration_id) FROM "__EFMigrationsHistory"')"
  echo "secrets=$(sql 'SELECT count(*) FROM secrets')"
  echo "taken_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > "$work/MANIFEST"
sums=$(mktemp /tmp/sums.XXXXXXXX)
(cd "$work" && find . -type f | LC_ALL=C sort | sed 's|^\./||' | while IFS= read -r file; do
  sha256sum "$file"
done) > "$sums"
cp "$sums" "$work/SHA256SUMS"
rm -f "$sums"
sync
mv "$work" "$root/$name"
sync

psql -X -q -v ON_ERROR_STOP=1 -f "$marker" > /dev/null
sql "INSERT INTO sys.dotnet_upgrade (id, state, backup) VALUES (true, 'backed-up', '$name')
     ON CONFLICT (id) DO UPDATE SET state = 'backed-up', backup = EXCLUDED.backup, changed_at = now()" > /dev/null
done=yes
echo "Backed up and verified: $name in $root ($(du -sh "$root/$name" | cut -f1))."
