#!/bin/sh
# DukaanIQ restore: verify checksums, restore a backup into a database, optionally restore the object store.
#   restore.sh <backup dir> <target database> [--replace] [--objects-dir DIR]
# Refuses to touch an existing database unless --replace is given (then it is dropped and recreated: stop the API,
# worker and sync agent first). Connection settings come from PGHOST/PGPORT/PGUSER/PGPASSWORD (an admin role).
set -eu
usage() { echo "usage: restore.sh <backup dir> <target db> [--replace] [--objects-dir DIR]" >&2; exit 2; }
[ $# -ge 2 ] || usage
src="$1"; target="$2"; shift 2
replace=0; objects_dir=""
while [ $# -gt 0 ]; do
  case "$1" in
    --replace) replace=1 ;;
    --objects-dir) objects_dir="$2"; shift ;;
    *) usage ;;
  esac
  shift
done
case "$target" in *[!a-zA-Z0-9_]*|"") echo "restore: invalid database name '$target'" >&2; exit 2 ;; esac
[ -f "$src/db.dump" ] || { echo "restore: $src/db.dump not found" >&2; exit 1; }

echo "restore: verifying checksums in $src"
(cd "$src" && sha256sum -c SHA256SUMS >/dev/null) || { echo "restore: CHECKSUM MISMATCH - backup is corrupt" >&2; exit 1; }

exists=$(psql -X -At -d postgres -c "SELECT 1 FROM pg_database WHERE datname = '$target'")
if [ "$exists" = "1" ]; then
  if [ "$replace" -ne 1 ]; then
    echo "restore: database $target exists; pass --replace to drop and recreate it" >&2; exit 1
  fi
  echo "restore: dropping existing database $target"
  psql -X -q -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$target' AND pid <> pg_backend_pid()" >/dev/null
  dropdb --no-password "$target"
fi
createdb --no-password "$target"
echo "restore: restoring $src/db.dump into $target"
pg_restore --no-password --exit-on-error --dbname "$target" "$src/db.dump"

if [ -n "$objects_dir" ] && [ -f "$src/objects.tar.gz" ]; then
  echo "restore: restoring object store into $objects_dir"
  mkdir -p "$objects_dir"
  tar -xzf "$src/objects.tar.gz" -C "$objects_dir"
fi
echo "restore: done. schema revision $(psql -X -At -d "$target" -c 'SELECT version_num FROM alembic_version')" \
     "(backup recorded $(cat "$src/schema_rev"))"
