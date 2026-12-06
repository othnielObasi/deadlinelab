#!/usr/bin/env bash
# shrink-run.sh PLAN VARIANT OUT WAKEUPS - replay one candidate plan on the QNX target, for
# `dlab shrink --run 'bash scripts/shrink-run.sh {plan} {variant} {out} {wakeups}'`.
#
# Copies PLAN to the target, replays it there with replay-estop.sh (the binaries and scripts
# must already be in /tmp/dlab-bin), and copies back the results (OUT) and the wake-up log
# (WAKEUPS). Talks to the target through DLAB_TARGET, the same helper as ci-qnx-lock.sh
# (put / root / ssh / get); default $HOME/ops/qnx-target.sh.
#
# SPDX-License-Identifier: Apache-2.0
set -uo pipefail
if [ $# -ne 4 ]; then echo "usage: $0 PLAN VARIANT OUT WAKEUPS" >&2; exit 2; fi
PLAN=$1 VARIANT=$2 OUT=$3 WAKEUPS=$4
case "$VARIANT" in
  fixed|inherit|ceiling|log-after-stop|controller-up) ;;
  *) echo "error: unknown variant '$VARIANT'" >&2; exit 2 ;;
esac
T="${DLAB_TARGET:-$HOME/ops/qnx-target.sh}"
t() { bash "$T" "$@" < /dev/null; }

t put "$PLAN" /tmp/dlab-bin/shrink-plan.txt || exit 1
if ! t root "rm -f /tmp/dlab/results-replay-$VARIANT.jsonl /tmp/dlab/replay-log-$VARIANT.jsonl; cd /tmp/dlab-bin && sh replay-estop.sh shrink-plan.txt $VARIANT > /tmp/dlab/shrink-run.log 2>&1"; then
    echo "error: the replay failed on the target:" >&2
    t ssh 'tail -n 5 /tmp/dlab/shrink-run.log' >&2
    exit 1
fi
t get "/tmp/dlab/results-replay-$VARIANT.jsonl" "$OUT" || exit 1
t get "/tmp/dlab/replay-log-$VARIANT.jsonl" "$WAKEUPS" || exit 1
