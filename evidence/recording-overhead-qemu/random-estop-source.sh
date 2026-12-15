#!/bin/sh
# run-estop.sh - run one e-stop scenario ON THE QNX TARGET.
#
# Copy this script and the binaries from target/bin/<arch>/ to the target
# (for example /tmp/dlab-bin), then run:
#
#   sh run-estop.sh inherit    # default QNX behaviour: server inherits priority
#   sh run-estop.sh fixed      # fixed-priority server: inversion possible
#
# Results:  /tmp/dlab/results-<mode>.jsonl    (one line per trial)
#           /tmp/dlab/faults-<mode>.jsonl     (every CPU-hog burst)
#           /tmp/dlab/recording-<mode>.dlr    (every message, when RECORD=1)
#           /tmp/dlab/preload-run-<mode>.dlr  (every message, when RECORD=preload)
#
# Tunables (environment variables):
#   TRIALS=10000  PERIOD_MS=10  DEADLINE_US=5000  CPU=0
#   HOG_BURST_US=6000  HOG_PPM=10000 (1% of periods)  SEED=42  BIN=<script dir>
#   RECORD=0           set to 1 to record every message with dlab-recorder
#                      (the wrappers built into each program), or to preload to
#                      record the programs from outside, as if they were not built
#                      with DeadlineLab: their own recording stays off,
#                      libdlab_preload.so records them, dlab-recorder --all collects
#
# SPDX-License-Identifier: Apache-2.0

MODE=${1:-inherit}
TRIALS=${TRIALS:-10000}
PERIOD_MS=${PERIOD_MS:-10}
DEADLINE_US=${DEADLINE_US:-5000}
CPU=${CPU:-0}
HOG_BURST_US=${HOG_BURST_US:-6000}
HOG_PPM=${HOG_PPM:-10000}
SEED=${SEED:-42}
BIN=${BIN:-$(dirname "$0")}
RECORD=${RECORD:-0}

case "$MODE" in
  inherit) SERVER_FLAGS="" ;;
  fixed)   SERVER_FLAGS="--fixed-priority" ;;
  *) echo "usage: $0 inherit|fixed" >&2; exit 2 ;;
esac

# Fault injector runs a little longer than the trials themselves.
DURATION_S=$(( TRIALS * PERIOD_MS / 1000 + 5 ))

# The e-stop workload has single-run service/output paths. Its recorder still
# needs a collision-resistant namespace that cannot be reused after PID reuse.
new_dlab_session() {
    random_bytes=$(LC_ALL=C od -An -tx1 -N8 /dev/urandom) || return 1
    random_hex=$(printf '%s' "$random_bytes" | tr -d '[:space:]') || return 1
    [ "${#random_hex}" -eq 16 ] || return 1
    case "$random_hex" in *[!0123456789abcdef]*) return 1 ;; esac
    printf '%s' "$random_hex"
}
if [ "$RECORD" != 0 ]; then
    if [ "${DLAB_SESSION+x}" != x ]; then
        DLAB_SESSION=$(new_dlab_session) || { echo "error: cannot generate a recording session from /dev/urandom" >&2; exit 2; }
    fi
    export DLAB_SESSION
fi

mkdir -p /tmp/dlab
rm -f /tmp/dlab/controller /tmp/dlab/actuator /tmp/dlab/log-server /tmp/dlab/recorder.ready

# If anything fails part-way, stop every component we started: a leftover
# priority-40 process pinned to the test CPU would distort the next run.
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

echo "DeadlineLab e-stop: mode=$MODE trials=$TRIALS deadline=${DEADLINE_US}us cpu=$CPU hog=${HOG_BURST_US}us@${HOG_PPM}ppm seed=$SEED record=$RECORD"

# Start the components only once the recorder is listening.
wait_recorder_ready() {
    n=0
    while [ ! -f /tmp/dlab/recorder.ready ]; do
        n=$((n + 1))
        if [ $n -gt 10 ] || ! kill -0 "$REC_PID" 2>/dev/null; then
            echo "error: dlab-recorder did not start" >&2; exit 1
        fi
        sleep 1
    done
}

# PRE goes in front of the four e-stop programs only (not this script or its
# helpers), so RECORD=preload records exactly what the built-in wrappers would.
PRE=""
case "$RECORD" in
  1)
    export DLAB_RECORD=1
    # Low priority and not pinned: the recorder must never compete with the workload.
    "$BIN/dlab-recorder" --components estop-sensor,estop-controller,estop-actuator,log-server \
        --out "/tmp/dlab/recording-$MODE.dlr" --label "estop-$MODE" --priority 8 \
        --ready /tmp/dlab/recorder.ready &
    REC_PID=$!
    wait_recorder_ready ;;
  preload)
    unset DLAB_RECORD
    PRELOAD_LIB="$(cd "$BIN" && pwd)/libdlab_preload.so"
    if [ ! -f "$PRELOAD_LIB" ]; then echo "error: $PRELOAD_LIB not found" >&2; exit 1; fi
    PRE="env LD_PRELOAD=$PRELOAD_LIB DLAB_QUIET=1"
    "$BIN/dlab-recorder" --all --out "/tmp/dlab/preload-run-$MODE.dlr" --label "preload-estop-$MODE" \
        --priority 8 --ready /tmp/dlab/recorder.ready &
    REC_PID=$!
    wait_recorder_ready ;;
  0)
    unset DLAB_RECORD ;;
  *)
    echo "error: RECORD must be 0, 1 or preload, not '$RECORD'" >&2; exit 2 ;;
esac

# Priorities: sensor 45 > controller 40 = actuator 40 > CPU hog 30 > log server 10
$PRE "$BIN/log-server" --priority 10 --cpu "$CPU" --work-us 200 $SERVER_FLAGS &
PIDS="$PIDS $!"
$PRE "$BIN/estop-actuator" --priority 40 --cpu "$CPU" --deadline-us "$DEADLINE_US" \
    --max-trials "$TRIALS" --label "estop-$MODE" --out "/tmp/dlab/results-$MODE.jsonl" &
ACT_PID=$!
PIDS="$PIDS $ACT_PID"
$PRE "$BIN/estop-controller" --priority 40 --cpu "$CPU" --compute-us 300 &
PIDS="$PIDS $!"
# The hog's 7 ms period deliberately differs from the sensor's 10 ms, so
# bursts drift across every phase of the control cycle.
"$BIN/dlab-fault" --priority 30 --cpu "$CPU" --period-ms 7 --burst-us "$HOG_BURST_US" \
    --probability-ppm "$HOG_PPM" --seed "$SEED" --duration-s "$DURATION_S" \
    --log "/tmp/dlab/faults-$MODE.jsonl" &
FAULT_PID=$!
PIDS="$PIDS $FAULT_PID"

if ! $PRE "$BIN/estop-sensor" --trials "$TRIALS" --period-ms "$PERIOD_MS" --priority 45 --cpu "$CPU"; then
    echo "error: estop-sensor failed; stopping the run. No results were kept." >&2
    exit 1
fi

# The workload shuts itself down after the last trial: wait for the
# actuator to write its results, then for the fault injector to finish.
wait_for "$ACT_PID" 30
rc=$?
if [ $rc -eq 124 ]; then
    echo "error: estop-actuator did not finish; its results were not written." >&2
    exit 1
elif [ $rc -ne 0 ]; then
    echo "error: estop-actuator failed (exit $rc); do not use its results file." >&2
    exit 1
fi
if ! wait "$FAULT_PID"; then
    echo "error: dlab-fault failed; without its log the misses cannot be explained. Run again." >&2
    exit 1
fi
PIDS=""
if [ -n "$REC_PID" ]; then
    kill -TERM "$REC_PID"
    wait "$REC_PID"
    rc=$?
    REC_PID=""
    if [ "$rc" -ne 0 ]; then
        [ "$rc" -eq 3 ] && echo "ERROR: the recording lost events; raise DLAB_RING_SLOTS and run again." >&2
        [ "$rc" -eq 4 ] && echo "ERROR: the recording file could not be fully written (disk full?); do not use it." >&2
        echo "error: dlab-recorder failed (exit $rc); do not use this recording." >&2
        exit "$rc"
    fi
fi
echo "Done. Copy /tmp/dlab/*-$MODE.* to the host."
