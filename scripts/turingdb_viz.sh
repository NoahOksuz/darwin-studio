#!/usr/bin/env bash
# TuringDB visualizer for the Darwin Studio gene bank.
#
# The embedded engine used by the backend holds an EXCLUSIVE lock on its data dir, so we start
# the TuringDB server + built-in UI on a COPY (snapshot) of the data dir. Re-run `start` to refresh.
#
#   scripts/turingdb_viz.sh start     # copy .turingdb -> snapshot, start server + UI, print URL
#   scripts/turingdb_viz.sh stop      # stop the server started by this script
#   scripts/turingdb_viz.sh status
#
# Env overrides: TURINGDB_DIR (source, default <repo>/.turingdb), VIZ_DIR (snapshot dir,
# default /tmp/darwin-turingdb-viz), VIZ_UI_PORT (8099), VIZ_DB_PORT (6677), VIZ_GRAPH (darwin).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="${TURINGDB_DIR:-$ROOT/.turingdb}"
DST="${VIZ_DIR:-/tmp/darwin-turingdb-viz}"
UI_PORT="${VIZ_UI_PORT:-8099}"
DB_PORT="${VIZ_DB_PORT:-6677}"
GRAPH="${VIZ_GRAPH:-darwin}"

TDB="$ROOT/.venv/bin/turingdb"
[ -x "$TDB" ] || TDB="$(command -v turingdb || true)"
[ -n "$TDB" ] || { echo "turingdb binary not found (pip install turingdb puts it in .venv/bin)"; exit 1; }

case "${1:-start}" in
  start)
    [ -d "$SRC/graphs" ] || { echo "no gene bank at $SRC (run the app or scripts/backfill_genebank.py first)"; exit 1; }
    "$TDB" stop -turing-dir "$DST" >/dev/null 2>&1 || true
    rm -rf "$DST"
    mkdir -p "$DST"
    # snapshot without the lock/socket of the live process
    (cd "$SRC" && tar --exclude=./turingdb.lock --exclude=./turingdb.sock -cf - .) | (cd "$DST" && tar -xf -)
    "$TDB" start -demon -i 127.0.0.1 -p "$DB_PORT" -ui -ui-port "$UI_PORT" -turing-dir "$DST" -load "$GRAPH"
    for _ in $(seq 1 30); do
      curl -fs -o /dev/null "http://127.0.0.1:$UI_PORT/" && break
      sleep 0.5
    done
    echo
    echo "TuringDB visualizer: http://127.0.0.1:$UI_PORT/   (graph: $GRAPH, snapshot of $SRC)"
    echo "Server for SDK/native clients: 127.0.0.1:$DB_PORT   logs: $DST/logs/turingdb.log"
    echo "Family-tree Cypher to paste: see docs/GENEBANK.md"
    echo "Stop with: scripts/turingdb_viz.sh stop"
    ;;
  stop)
    "$TDB" stop -turing-dir "$DST" && echo "stopped TuringDB viz server ($DST)" || echo "no viz server running for $DST"
    ;;
  status)
    if curl -fs -o /dev/null "http://127.0.0.1:$UI_PORT/"; then echo "UI up: http://127.0.0.1:$UI_PORT/"; else echo "UI down"; fi
    ;;
  *)
    echo "usage: $0 start|stop|status"; exit 2;;
esac
