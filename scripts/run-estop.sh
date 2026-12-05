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
#
# Tunables (environment variables):
#   TRIALS=10000  PERIOD_MS=10  DEADLINE_US=5000  CPU=0
#   HOG_BURST_US=6000  HOG_PPM=10000 (1% of periods)  SEED=42  BIN=<script dir>
#   RECORD=0           set to 1 to record every message with dlab-recorder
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

if [ "$RECORD" = "1" ]; then
    export DLAB_RECORD=1
    # Low priority and not pinned: the recorder must never compete with the workload.
    "$BIN/dlab-recorder" --components estop-sensor,estop-controller,estop-actuator,log-server \
        --out "/tmp/dlab/recording-$MODE.dlr" --label "estop-$MODE" --priority 8 \
        --ready /tmp/dlab/recorder.ready &
    REC_PID=$!
    # Start the components only once the recorder has cleared old rings and is listening.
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

# Priorities: sensor 45 > controller 40 = actuator 40 > CPU hog 30 > log server 10
"$BIN/log-server" --priority 10 --cpu "$CPU" --work-us 200 $SERVER_FLAGS &
PIDS="$PIDS $!"
"$BIN/estop-actuator" --priority 40 --cpu "$CPU" --deadline-us "$DEADLINE_US" \
    --max-trials "$TRIALS" --label "estop-$MODE" --out "/tmp/dlab/results-$MODE.jsonl" &
ACT_PID=$!
PIDS="$PIDS $ACT_PID"
"$BIN/estop-controller" --priority 40 --cpu "$CPU" --compute-us 300 &
PIDS="$PIDS $!"
# The hog's 7 ms period deliberately differs from the sensor's 10 ms, so
# bursts drift across every phase of the control cycle.
"$BIN/dlab-fault" --priority 30 --cpu "$CPU" --period-ms 7 --burst-us "$HOG_BURST_US" \
    --probability-ppm "$HOG_PPM" --seed "$SEED" --duration-s "$DURATION_S" \
    --log "/tmp/dlab/faults-$MODE.jsonl" &
FAULT_PID=$!
PIDS="$PIDS $FAULT_PID"

if ! "$BIN/estop-sensor" --trials "$TRIALS" --period-ms "$PERIOD_MS" --priority 45 --cpu "$CPU"; then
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
    [ $rc -eq 3 ] && echo "WARNING: the recording lost events; raise DLAB_RING_SLOTS and run again."
    [ $rc -eq 4 ] && echo "WARNING: the recording file could not be fully written (disk full?); do not use it."
fi
echo "Done. Copy /tmp/dlab/*-$MODE.* to the host."
