#!/bin/sh
# run-adas.sh - run the ADAS pipeline ON THE QNX TARGET, recorded from outside by DeadlineLab.
#
# None of these programs contains DeadlineLab code. They are recorded the way you would
# record your own system: dlab-recorder --all, and LD_PRELOAD=libdlab_preload.so.
#
#   sh run-adas.sh                    # 900 frames at 30 fps, about 30 s
#   MAP_THREADS=2 sh run-adas.sh      # the same with the fix: map-server gets a second thread
#
# Results: $OUT/adas.dlr (the recording) and brake-summary.txt (the brake ECU's own
#          count, to check DeadlineLab's measurement against).
# Tunables: FRAMES=900  BUDGET_US=10000  MAP_THREADS=1  OUT=/tmp/dlab/adas
#           BIN=<script dir>  DLAB=/tmp/dlab-bin
#
# SPDX-License-Identifier: Apache-2.0

FRAMES=${FRAMES:-900}
BUDGET_US=${BUDGET_US:-10000}
MAP_THREADS=${MAP_THREADS:-1}
BIN=${BIN:-$(dirname "$0")}
DLAB=${DLAB:-/tmp/dlab-bin}
OUT=${OUT:-/tmp/dlab/adas}
PRE="env LD_PRELOAD=$DLAB/libdlab_preload.so DLAB_QUIET=1"

rm -rf "$OUT"; mkdir -p "$OUT" || exit 1
rm -f "$OUT/recorder.ready"
PIDS=""
cleanup() { for p in $PIDS; do kill "$p" 2>/dev/null; done; }
trap cleanup EXIT INT TERM

"$DLAB/dlab-recorder" --all --out "$OUT/adas.dlr" --label "adas-pipeline map-threads=$MAP_THREADS" --priority 8 --ready "$OUT/recorder.ready" &
REC=$!
n=0
while [ ! -f "$OUT/recorder.ready" ]; do
    n=$((n + 1))
    if [ $n -gt 10 ] || ! kill -0 $REC 2>/dev/null; then echo "error: dlab-recorder did not start" >&2; exit 1; fi
    sleep 1
done

echo "ADAS pipeline: $FRAMES frames, budget ${BUDGET_US} us, map-server threads $MAP_THREADS, recorded with LD_PRELOAD (no code changes)"
$PRE "$BIN/map-server" "$MAP_THREADS" & PIDS="$PIDS $!"
$PRE "$BIN/brake-ecu" "$BUDGET_US" "$OUT/brake-summary.txt" & BRAKE=$!; PIDS="$PIDS $BRAKE"
$PRE "$BIN/planner" & PIDS="$PIDS $!"
$PRE "$BIN/perception" & PIDS="$PIDS $!"
$PRE "$BIN/hmi" & PIDS="$PIDS $!"
if ! $PRE "$BIN/camera" "$FRAMES"; then
    echo "error: camera failed; no results kept" >&2; exit 1
fi

# The camera sent STOP down the pipeline; wait for the brake ECU's summary.
t=0
while kill -0 $BRAKE 2>/dev/null; do
    t=$((t + 1)); [ $t -gt 15 ] && { echo "error: brake-ecu did not finish" >&2; exit 1; }
    sleep 1
done
cleanup; PIDS=""
kill -TERM $REC; wait $REC; rc=$?
[ $rc -ne 0 ] && echo "WARNING: dlab-recorder exited $rc: the recording may be incomplete"
cat "$OUT/brake-summary.txt"
echo "Done. Copy $OUT to the host and run: dlab deadlines examples/adas-pipeline/adas-deadlines.toml adas.dlr"
