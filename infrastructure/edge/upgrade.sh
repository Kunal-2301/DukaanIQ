#!/bin/sh
# Upgrade (or roll back) a DukaanIQ local business server.
#   ./upgrade.sh <new version>                 backup -> stop -> migrate -> start -> health check
#   ./upgrade.sh rollback <backup dir> <old version>   restore the pre-upgrade backup and run the old version
# Upgrade the cloud first: sync pauses (schema_mismatch) while the local schema differs from the cloud's; the shop
# keeps billing locally meanwhile and the queued bills upload after the upgrade.
set -eu
cd "$(dirname "$0")"
dc() { docker compose "$@"; }
setver() {  # persist the version in .env so restarts keep it
  if grep -q '^DUKAANIQ_VERSION=' .env; then sed -i.bak "s/^DUKAANIQ_VERSION=.*/DUKAANIQ_VERSION=$1/" .env; else echo "DUKAANIQ_VERSION=$1" >> .env; fi
}
wait_healthy() {
  i=0
  while [ $i -lt 60 ]; do
    s=$(docker inspect -f '{{.State.Health.Status}}' "$(dc ps -q api)" 2>/dev/null || echo starting)
    [ "$s" = healthy ] && return 0
    i=$((i + 1)); sleep 3
  done
  return 1
}

if [ "${1:-}" = "rollback" ]; then
  [ $# -eq 3 ] || { echo "usage: ./upgrade.sh rollback <backup dir under /backups> <old version>"; exit 2; }
  echo "rollback: stopping API and sync agent"
  dc stop api sync-agent
  dc run --rm --entrypoint sh backup /scripts/restore.sh "$2" dukaaniq --replace --objects-dir /tmp/objects-restore
  setver "$3"
  dc up -d api sync-agent web
  if wait_healthy; then
    echo "rollback: running $3"
  else
    echo "rollback: API not healthy - check 'docker compose logs api'"
    exit 1
  fi
  exit 0
fi

[ $# -eq 1 ] || { echo "usage: ./upgrade.sh <new version>"; exit 2; }
new="$1"
old=$(grep '^DUKAANIQ_VERSION=' .env | cut -d= -f2 || echo local)
echo "upgrade: $old -> $new"
echo "upgrade: taking a pre-upgrade backup"
dc run --rm --entrypoint sh backup /scripts/backup.sh
bk=$(dc run --rm --entrypoint sh backup -c 'ls -1d /backups/20*Z | tail -1' | tr -d '\r')
echo "upgrade: backup $bk"
setver "$new"
if [ "$new" = "local" ]; then dc build api web; else dc pull api migrate sync-agent web; fi
echo "upgrade: stopping API and sync agent (POS devices queue bills meanwhile)"
dc stop api sync-agent
if ! dc run --rm migrate; then
  echo "upgrade: MIGRATION FAILED. Roll back with: ./upgrade.sh rollback $bk $old" >&2
  exit 1
fi
dc up -d api sync-agent web
if wait_healthy; then
  echo "upgrade: done, running $new"
else
  echo "upgrade: API not healthy after upgrade. Roll back with: ./upgrade.sh rollback $bk $old" >&2
  exit 1
fi
