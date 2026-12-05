#!/bin/sh
# replay-estop.sh - replay one recorded late stop ON THE QNX TARGET.
#
# Make the plan on the host (`dlab replay-plan`), copy it here, then:
#
#   sh replay-estop.sh plan.txt fixed     # same log server as the failing run
#   sh replay-estop.sh plan.txt inherit   # with priority inheritance (the fix)
#
# Variants (the fix catalogue in host/dlab/catalogue.py names these; keep both
# in step, test_catalogue.py checks):
#   fixed           the failing configuration: log server at fixed priority 10
#   inherit         log server takes its client's priority (QNX default)
#   ceiling         log server at fixed priority 40, its highest client's
#   log-after-stop  controller sends the stop command before the log call
#   controller-up   controller at priority 44 (log server unchanged)
#
# dlab-replay takes the place of the sensor and the fault injector; the
# real controller, log server and actuator run as usual.
#
# Results:  /tmp/dlab/results-replay-<variant>.jsonl   (one line per repetition)
#           /tmp/dlab/replay-log-<variant>.jsonl       (how late each wake-up was)
#
# Tunables: CPU=0  DEADLINE_US=5000  BIN=<script dir>
#           RECORD=0   set to 1 to record the replay too (recording-replay-<variant>.dlr)
#
# SPDX-License-Identifier: Apache-2.0

PLAN=$1
VARIANT=${2:-fixed}
CPU=${CPU:-0}
DEADLINE_US=${DEADLINE_US:-5000}
RECORD=${RECORD:-0}
BIN=${BIN:-$(dirname "$0")}

USAGE="usage: $0 plan.txt fixed|inherit|ceiling|log-after-stop|controller-up"
if [ ! -f "$PLAN" ]; then
    echo "$USAGE" >&2; exit 2
fi
SERVER_PRIORITY=10
CONTROLLER_PRIORITY=40
CONTROLLER_FLAGS=""
case "$VARIANT" in
  fixed)          SERVER_FLAGS="--fixed-priority" ;;
  inherit)        SERVER_FLAGS="" ;;
  ceiling)        SERVER_FLAGS="--fixed-priority"; SERVER_PRIORITY=40 ;;
  log-after-stop) SERVER_FLAGS="--fixed-priority"; CONTROLLER_FLAGS="--log-after-stop" ;;
  controller-up)  SERVER_FLAGS="--fixed-priority"; CONTROLLER_PRIORITY=44 ;;
  *) echo "$USAGE" >&2; exit 2 ;;
esac

# Check the plan before starting anything.
"$BIN/dlab-replay" --plan "$PLAN" --dry-run > /dev/null || exit 1
REPEAT=$(awk '$1 == "repeat" { print $2 }' "$PLAN")

mkdir -p /tmp/dlab
rm -f /tmp/dlab/controller /tmp/dlab/actuator /tmp/dlab/log-server /tmp/dlab/recorder.ready

PIDS=""
REC_PID=""
cleanup() {
    for pid in $PIDS $REC_PID; do kill "$pid" 2>/dev/null; done
}
trap cleanup EXIT INT TERM

# Wait up to $2 seconds for process $1 to exit. Returns its exit status,
# or 124 if it is still running.
wait_for() {
    t=0
    while kill -0 "$1" 2>/dev/null; do
        t=$((t + 1))
        [ $t -gt "$2" ] && return 124
        sleep 1
    done
    wait "$1" 2>/dev/null
}

echo "DeadlineLab replay: plan=$PLAN variant=$VARIANT repetitions=$REPEAT cpu=$CPU record=$RECORD"

if [ "$RECORD" = "1" ]; then
    export DLAB_RECORD=1
    "$BIN/dlab-recorder" --components dlab-replay,estop-controller,estop-actuator,log-server \
        --out "/tmp/dlab/recording-replay-$VARIANT.dlr" --label "replay-$VARIANT" --priority 8 \
        --ready /tmp/dlab/recorder.ready &
    REC_PID=$!
    n=0
    while [ ! -f /tmp/dlab/recorder.ready ]; do
        n=$((n + 1))
        if [ $n -gt 10 ] || ! kill -0 "$REC_PID" 2>/dev/null; then
            echo "error: dlab-recorder did not start" >&2; exit 1
        fi
        sleep 1
    done
else
    unset DLAB_RECORD
fi

"$BIN/log-server" --priority "$SERVER_PRIORITY" --cpu "$CPU" --work-us 200 $SERVER_FLAGS &
PIDS="$PIDS $!"
"$BIN/estop-actuator" --priority 40 --cpu "$CPU" --deadline-us "$DEADLINE_US" \
    --max-trials "$REPEAT" --label "replay-$VARIANT" --out "/tmp/dlab/results-replay-$VARIANT.jsonl" &
ACT_PID=$!
PIDS="$PIDS $ACT_PID"
"$BIN/estop-controller" --priority "$CONTROLLER_PRIORITY" --cpu "$CPU" --compute-us 300 $CONTROLLER_FLAGS &
PIDS="$PIDS $!"

if ! "$BIN/dlab-replay" --plan "$PLAN" --cpu "$CPU" --signal-priority 45 --log "/tmp/dlab/replay-log-$VARIANT.jsonl"; then
    echo "error: dlab-replay failed; stopping the replay." >&2
    exit 1
fi

wait_for "$ACT_PID" 30
rc=$?
if [ $rc -eq 124 ]; then
    echo "error: estop-actuator did not finish; its results were not written." >&2
    exit 1
elif [ $rc -ne 0 ]; then
    echo "error: estop-actuator failed (exit $rc); do not use its results file." >&2
    exit 1
fi
PIDS=""
if [ -n "$REC_PID" ]; then
    kill -TERM "$REC_PID"
    wait "$REC_PID"
    rc=$?
    REC_PID=""
    [ $rc -eq 3 ] && echo "WARNING: the recording lost events; raise DLAB_RING_SLOTS and run again."
    [ $rc -eq 4 ] && echo "WARNING: the recording file could not be fully written (disk full?); do not use it."
fi
echo "Done. Copy /tmp/dlab/results-replay-$VARIANT.jsonl to the host and run: dlab fidelity results-replay-$VARIANT.jsonl --plan plan.txt"
