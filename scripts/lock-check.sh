#!/bin/sh
# lock-check.sh - check that a locked timing fix still holds, ON THE QNX TARGET.
#
# A lock (`dlab lock`, in locks/) is a recorded late stop plus the fix the
# evidence gate accepted for it. On every new build, replay it:
#
#   sh lock-check.sh trial1839-log-after-stop.plan.txt log-after-stop
#   dlab lock-check /tmp/dlab/lock-log-after-stop --lock locks/...json   (host)
#
# Runs, each a fresh start of the workload through replay-estop.sh:
#   sanity  SANITY replays without the fix (fixed): the failure must still
#           come back, or the lock cannot tell whether the fix holds
#   locked  REPLAYS replays with the fix
#
# Results: /tmp/dlab/lock-<variant>/ holding sanity-fixed.jsonl,
#          locked-<variant>.jsonl, their wake-up logs, plan.txt and order.txt.
#
# Tunables: REPLAYS=200  SANITY=20  BIN=<script dir>
#
# SPDX-License-Identifier: Apache-2.0

PLAN=$1
VARIANT=$2
REPLAYS=${REPLAYS:-200}
SANITY=${SANITY:-20}
BIN=${BIN:-$(dirname "$0")}

USAGE="usage: $0 lock.plan.txt inherit|ceiling|log-after-stop|controller-up"
if [ ! -f "$PLAN" ] || [ -z "$VARIANT" ]; then
    echo "$USAGE" >&2; exit 2
fi
case "$VARIANT" in
  inherit|ceiling|log-after-stop|controller-up) ;;
  *) echo "$USAGE" >&2; exit 2 ;;
esac
for n in "$REPLAYS" "$SANITY"; do
    case "$n" in
      ''|*[!0-9]*) echo "error: REPLAYS and SANITY must be whole numbers" >&2; exit 2 ;;
    esac
    if [ "$n" -lt 1 ]; then echo "error: REPLAYS and SANITY must be at least 1" >&2; exit 2; fi
done
"$BIN/dlab-replay" --plan "$PLAN" --dry-run > /dev/null || exit 1

OUT=/tmp/dlab/lock-$VARIANT
rm -rf "$OUT"
mkdir -p "$OUT" || { echo "error: cannot create $OUT" >&2; exit 1; }
cp "$PLAN" "$OUT/plan.txt" || exit 1

# One replay run of $3 repetitions of variant $2; results moved to $1.
run() {
    sed "s/^repeat .*/repeat $3/" "$PLAN" > "$OUT/plan-$3.txt" || exit 1
    rm -f "/tmp/dlab/results-replay-$2.jsonl"
    if ! sh "$BIN/replay-estop.sh" "$OUT/plan-$3.txt" "$2" > "$OUT/log-$(basename "$1" .jsonl).txt" 2>&1; then
        echo "error: replay of $2 failed; see $OUT/log-$(basename "$1" .jsonl).txt. The check is incomplete." >&2
        exit 1
    fi
    if [ ! -s "/tmp/dlab/results-replay-$2.jsonl" ]; then
        echo "error: replay of $2 wrote no results. The check is incomplete." >&2
        exit 1
    fi
    mv "/tmp/dlab/results-replay-$2.jsonl" "$1" || exit 1
    if [ -f "/tmp/dlab/replay-log-$2.jsonl" ]; then
        cp "/tmp/dlab/replay-log-$2.jsonl" "$OUT/wakeups-$(basename "$1")" || exit 1
    fi
    echo "  $(basename "$1"): $(grep -c '"miss":true' "$1") late of $(grep -c '"trial"' "$1")"
}

{
    echo "variant $VARIANT"
    echo "replays $REPLAYS"
    echo "sanity $SANITY"
} > "$OUT/order.txt"

echo "DeadlineLab lock check: $VARIANT, plan=$PLAN replays=$REPLAYS sanity=$SANITY"
run "$OUT/sanity-fixed.jsonl" fixed "$SANITY"
run "$OUT/locked-$VARIANT.jsonl" "$VARIANT" "$REPLAYS"
echo "complete" >> "$OUT/order.txt"
echo "Done. Copy $OUT to the host and run: dlab lock-check $(basename "$OUT") --lock <the lock's .json>"
