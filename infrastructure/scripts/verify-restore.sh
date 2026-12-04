#!/bin/sh
# Recovery test: back up a database, restore it into a scratch database and prove the copy is usable.
#   verify-restore.sh <source db> [--allow-drift] [--keep]
# Checks: restore succeeds with --exit-on-error; same schema revision; same row-level-security tables, policies,
# triggers (append-only guards, sync capture) and functions; identical row counts per table (use --allow-drift on a
# live database, where writes after the dump make counts differ); stock_levels cache equals the stock_movements
# ledger; every sale has at least one item. Exit code 0 = recoverable.
set -eu
[ $# -ge 1 ] || { echo "usage: verify-restore.sh <source db> [--allow-drift] [--keep]" >&2; exit 2; }
SRC="$1"; shift
drift=0; keep=0
for a in "$@"; do case "$a" in --allow-drift) drift=1 ;; --keep) keep=1 ;; *) echo "unknown option $a" >&2; exit 2 ;; esac; done
here=$(dirname "$0")
work=$(mktemp -d)
scratch="${SRC}_restore_check"
fail=0
# shellcheck disable=SC2329  # invoked by the EXIT trap below
cleanup() { rm -rf "$work"; [ "$keep" -eq 1 ] || dropdb --if-exists --no-password "$scratch" 2>/dev/null || true; }
trap cleanup EXIT

PGDATABASE="$SRC" BACKUP_DIR="$work" OBJECTS_DIR="${OBJECTS_DIR:-/nonexistent}" RETENTION_DAYS=0 sh "$here/backup.sh"
bk=$(find "$work" -mindepth 1 -maxdepth 1 -type d -name '20*Z' | head -1)
sh "$here/restore.sh" "$bk" "$scratch" --replace

q() { psql -X -At -d "$1" -c "$2"; }
check() {  # name, sql (must return the same value in source and copy)
  a=$(q "$SRC" "$2"); b=$(q "$scratch" "$2")
  if [ "$a" = "$b" ]; then echo "  ok    $1 ($b)"; else echo "  FAIL  $1: source=$a restored=$b"; fail=1; fi
}
echo "verify: comparing $SRC with restored copy $scratch"
check "schema revision" "SELECT version_num FROM alembic_version"
check "tables with row-level security" "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relrowsecurity"
check "RLS policies" "SELECT count(*) FROM pg_policies WHERE schemaname = 'public'"
check "triggers" "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND NOT t.tgisinternal"
check "functions" "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public'"
check "app role grants" "SELECT count(*) FROM information_schema.role_table_grants WHERE table_schema = 'public' AND grantee NOT IN ('postgres', current_user)"

tables=$(q "$scratch" "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY 1")
diffs=0
for t in $tables; do
  a=$(q "$SRC" "SELECT count(*) FROM public.\"$t\""); b=$(q "$scratch" "SELECT count(*) FROM public.\"$t\"")
  if [ "$a" != "$b" ]; then diffs=$((diffs + 1)); echo "  diff  $t: source=$a restored=$b"; fi
done
n=$(echo "$tables" | wc -w | tr -d ' ')
if [ "$diffs" -eq 0 ]; then echo "  ok    row counts identical in all $n tables"
elif [ "$drift" -eq 1 ]; then echo "  note  $diffs of $n tables differ (allowed: live database)"
else echo "  FAIL  $diffs of $n tables have different row counts"; fail=1; fi

bad=$(q "$scratch" "SELECT count(*) FROM stock_levels l LEFT JOIN (SELECT store_id, product_id, sum(qty) AS q FROM stock_movements GROUP BY 1, 2) m USING (store_id, product_id) WHERE l.qty_on_hand <> coalesce(m.q, 0)")
if [ "$bad" = "0" ]; then echo "  ok    stock_levels match the stock_movements ledger"; else echo "  FAIL  $bad stock levels differ from the ledger"; fail=1; fi
empty=$(q "$scratch" "SELECT count(*) FROM sales s WHERE NOT EXISTS (SELECT 1 FROM sale_items i WHERE i.sale_id = s.id)")
if [ "$empty" = "0" ]; then echo "  ok    every sale has items"; else echo "  FAIL  $empty sales without items"; fail=1; fi

if [ "$fail" -eq 0 ]; then echo "verify: RECOVERABLE - backup of $SRC restored and checked"; else echo "verify: FAILED" >&2; fi
exit "$fail"
