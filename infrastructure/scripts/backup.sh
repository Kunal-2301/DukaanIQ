#!/bin/sh
# DukaanIQ backup: consistent PostgreSQL dump (custom format) + local object store (uploaded documents) + checksums.
# Runs inside the postgres image (pg_dump matches the server version):
#   docker compose --profile ops run --rm ops backup.sh
# Environment: PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE (libpq), BACKUP_DIR (default /backups),
#   OBJECTS_DIR (default /data/objects; skipped if absent), RETENTION_DAYS (default 14; 0 keeps everything).
# Output: $BACKUP_DIR/<UTC timestamp>/ {db.dump, objects.tar.gz, schema_rev, row_counts.csv, SHA256SUMS, meta.txt}
# A backup directory appears only when complete (written as .<ts>.partial, then renamed).
set -eu
: "${PGDATABASE:?PGDATABASE is required}"
BACKUP_DIR="${BACKUP_DIR:-/backups}"
OBJECTS_DIR="${OBJECTS_DIR:-/data/objects}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

ts=$(date -u +%Y%m%dT%H%M%SZ)
tmp="$BACKUP_DIR/.$ts.partial"
final="$BACKUP_DIR/$ts"
mkdir -p "$tmp"
trap 'rm -rf "$tmp"' EXIT

echo "backup: dumping database $PGDATABASE on ${PGHOST:-local}"
pg_dump --format=custom --compress=6 --no-password --file "$tmp/db.dump"
psql -X -At -c "SELECT version_num FROM alembic_version" > "$tmp/schema_rev" 2>/dev/null || echo "none" > "$tmp/schema_rev"

if [ -d "$OBJECTS_DIR" ]; then
  echo "backup: archiving object store $OBJECTS_DIR"
  tar -czf "$tmp/objects.tar.gz" -C "$OBJECTS_DIR" .
fi

# Row counts from the restored-equivalent view of the dump are checked by verify-restore.sh; these counts are
# informational (taken just after the dump, so a busy database may have moved on).
psql -X -At -F, -c "SELECT format('%s', table_name) FROM information_schema.tables
  WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY 1" | while read -r t; do
  printf '%s,%s\n' "$t" "$(psql -X -At -c "SELECT count(*) FROM public.\"$t\"")"
done > "$tmp/row_counts.csv"

{
  echo "created_utc=$ts"
  echo "database=$PGDATABASE"
  echo "host=${PGHOST:-local}"
  echo "schema_rev=$(cat "$tmp/schema_rev")"
  echo "pg_dump=$(pg_dump --version)"
} > "$tmp/meta.txt"
(
  cd "$tmp"
  set -- db.dump schema_rev row_counts.csv meta.txt
  [ -f objects.tar.gz ] && set -- "$@" objects.tar.gz
  sha256sum "$@" > SHA256SUMS
)

mv "$tmp" "$final"
trap - EXIT
echo "backup: complete -> $final ($(du -sh "$final" | cut -f1))"

if [ "$RETENTION_DAYS" -gt 0 ] 2>/dev/null; then
  find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20*Z' -mtime +"$RETENTION_DAYS" -print -exec rm -rf {} + \
    | sed 's/^/backup: pruned /'
fi
