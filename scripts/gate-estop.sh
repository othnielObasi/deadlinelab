#!/bin/sh
# gate-estop.sh - the evidence gate for one proposed fix, ON THE QNX TARGET.
#
# Replays one recorded late stop (plan.txt from `dlab replay-plan`) against
# the failing configuration and the fix, then hands the files to the host:
#
#   sh gate-estop.sh plan.txt inherit
#   dlab gate /tmp/dlab/gate-inherit ...      (on the host, after copying)
#
# Stages, each a fresh start of the workload through replay-estop.sh:
#   smoke  SMOKE replays of each arm, baseline first
#   full   BLOCKS blocks of PER_BLOCK replays of each arm, interleaved: odd
#          blocks run the baseline first, even blocks the fix first, so a
#          slow drift in the machine cannot favour one arm
#   solo   SOLO replays of the fix alone
#
# Variants: fixed, inherit, ceiling, log-after-stop, controller-up (see
# replay-estop.sh). The baseline is fixed.
#
# Results: /tmp/dlab/gate-<variant>/ holding smoke-<arm>.jsonl,
#          full-<NN>-<arm>.jsonl, solo-<variant>.jsonl, the plans used and
#          order.txt. Copy the whole folder to the host.
#
# Tunables: SMOKE=10  BLOCKS=10  PER_BLOCK=100  SOLO=200  BIN=<script dir>
#
# SPDX-License-Identifier: Apache-2.0

PLAN=$1
VARIANT=$2
BASELINE=fixed
SMOKE=${SMOKE:-10}
BLOCKS=${BLOCKS:-10}
PER_BLOCK=${PER_BLOCK:-100}
SOLO=${SOLO:-200}
BIN=${BIN:-$(dirname "$0")}

USAGE="usage: $0 plan.txt inherit|ceiling|log-after-stop|controller-up"
if [ ! -f "$PLAN" ] || [ -z "$VARIANT" ]; then
    echo "$USAGE" >&2; exit 2
fi
case "$VARIANT" in
  inherit|ceiling|log-after-stop|controller-up) ;;
  fixed) echo "error: the fix must differ from the baseline (fixed)" >&2; exit 2 ;;
  *) echo "$USAGE" >&2; exit 2 ;;
esac
for n in "$SMOKE" "$BLOCKS" "$PER_BLOCK" "$SOLO"; do
    case "$n" in
      ''|*[!0-9]*) echo "error: SMOKE, BLOCKS, PER_BLOCK and SOLO must be whole numbers" >&2; exit 2 ;;
    esac
    if [ "$n" -lt 1 ]; then echo "error: SMOKE, BLOCKS, PER_BLOCK and SOLO must be at least 1" >&2; exit 2; fi
done
"$BIN/dlab-replay" --plan "$PLAN" --dry-run > /dev/null || exit 1

OUT=/tmp/dlab/gate-$VARIANT
rm -rf "$OUT"
mkdir -p "$OUT" || { echo "error: cannot create $OUT" >&2; exit 1; }

# The same plan with a different repetition count.
plan_with() {
    sed "s/^repeat .*/repeat $1/" "$PLAN" > "$OUT/plan-$1.txt" || exit 1
    echo "$OUT/plan-$1.txt"
}

# One replay run; its results file is moved to $3. Stops the gate on any failure.
replay() {
    rm -f "/tmp/dlab/results-replay-$2.jsonl"
    if ! sh "$BIN/replay-estop.sh" "$1" "$2" > "$OUT/log-$(basename "$3" .jsonl).txt" 2>&1; then
        echo "error: replay of $2 failed; see $OUT/log-$(basename "$3" .jsonl).txt. The gate is incomplete." >&2
        exit 1
    fi
    if [ ! -s "/tmp/dlab/results-replay-$2.jsonl" ]; then
        echo "error: replay of $2 wrote no results. The gate is incomplete." >&2
        exit 1
    fi
    mv "/tmp/dlab/results-replay-$2.jsonl" "$3" || exit 1
    # Keep each run's wake-up lateness log: a run that does not reproduce is diagnosed from it.
    if [ -f "/tmp/dlab/replay-log-$2.jsonl" ]; then
        cp "/tmp/dlab/replay-log-$2.jsonl" "$OUT/wakeups-$(basename "$3")" || exit 1
    fi
    echo "  $(basename "$3"): $(grep -c '"miss":true' "$3") late of $(grep -c '"trial"' "$3")"
}

cp "$PLAN" "$OUT/plan.txt" || exit 1
{
    echo "baseline $BASELINE"
    echo "variant $VARIANT"
    echo "smoke $SMOKE"
    echo "blocks $BLOCKS"
    echo "per_block $PER_BLOCK"
    echo "solo $SOLO"
} > "$OUT/order.txt"

echo "DeadlineLab gate: $BASELINE against $VARIANT, plan=$PLAN smoke=$SMOKE full=${BLOCKS}x$PER_BLOCK solo=$SOLO"

echo "smoke:"
P=$(plan_with "$SMOKE")
replay "$P" "$BASELINE" "$OUT/smoke-$BASELINE.jsonl"
replay "$P" "$VARIANT" "$OUT/smoke-$VARIANT.jsonl"

echo "full:"
P=$(plan_with "$PER_BLOCK")
b=1
while [ $b -le "$BLOCKS" ]; do
    NN=$(printf '%02d' "$b")
    if [ $((b % 2)) -eq 1 ]; then first=$BASELINE; second=$VARIANT; else first=$VARIANT; second=$BASELINE; fi
    echo "block $NN $first $second" >> "$OUT/order.txt"
    replay "$P" "$first" "$OUT/full-$NN-$first.jsonl"
    replay "$P" "$second" "$OUT/full-$NN-$second.jsonl"
    b=$((b + 1))
done

echo "solo:"
P=$(plan_with "$SOLO")
replay "$P" "$VARIANT" "$OUT/solo-$VARIANT.jsonl"

echo "complete" >> "$OUT/order.txt"
echo "Done. Copy $OUT to the host and run: dlab gate $(basename "$OUT") --proposal proposal.json"
