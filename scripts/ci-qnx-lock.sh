#!/usr/bin/env bash
# ci-qnx-lock.sh - the QNX half of CI: build this commit for QNX, put it on the target, and
# check every lock in locks/. Fails (exit 1) if a locked late stop is back.
#
# Runs on a machine with QNX SDP 8.0 and a QNX target it can reach (the self-hosted runner,
# .github/workflows/qnx-timing.yml). It talks to the target through DLAB_TARGET, a command
# that must support:
#   $DLAB_TARGET put FILE... DEST    copy files to the target
#   $DLAB_TARGET root 'COMMAND'      run a command as root on the target
#   $DLAB_TARGET getdir SRC DEST     copy a folder back
# Defaults: DLAB_TARGET=$HOME/ops/qnx-target.sh  QNX_SDP_ENV=$HOME/qnx800/qnxsdp-env.sh
#
# Exit status: 0 every lock passes, 1 a lock fails (regression), 2 a lock is inconclusive
# or the run could not be completed.
#
# SPDX-License-Identifier: Apache-2.0
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 2
DLAB_TARGET="${DLAB_TARGET:-$HOME/ops/qnx-target.sh}"
QNX_SDP_ENV="${QNX_SDP_ENV:-$HOME/qnx800/qnxsdp-env.sh}"
OUT="${OUT:-$ROOT/runs/ci-lock}"
SUMMARY="${GITHUB_STEP_SUMMARY:-/dev/null}"
target() { bash "$DLAB_TARGET" "$@" < /dev/null; }
dlab() { PYTHONPATH="$ROOT/host" python3 -m dlab.cli "$@"; }

shopt -s nullglob
locks=(locks/*.json)
if [ ${#locks[@]} -eq 0 ]; then
    echo "No locks in locks/: nothing to check."
    exit 0
fi
[ -f "$QNX_SDP_ENV" ] || { echo "error: QNX SDP environment not found at $QNX_SDP_ENV" >&2; exit 2; }
[ -f "$DLAB_TARGET" ] || { echo "error: target helper not found at $DLAB_TARGET" >&2; exit 2; }

echo "=== build for QNX"
# shellcheck disable=SC1090
source "$QNX_SDP_ENV" > /dev/null
make -s -C target clean
make target || { echo "error: the QNX build failed" >&2; exit 2; }

echo "=== copy to the target"
# Clear the previous build as root (a stale binary can be busy), then copy as the login user.
target root 'mkdir -p /tmp/dlab-bin && rm -f /tmp/dlab-bin/* && chown qnxuser /tmp/dlab-bin' || exit 2
target put target/bin/x86_64/* scripts/run-estop.sh scripts/replay-estop.sh scripts/lock-check.sh locks/*.plan.txt \
    /tmp/dlab-bin/ || { echo "error: cannot copy to the target" >&2; exit 2; }

rm -rf "$OUT"; mkdir -p "$OUT"
worst=0
{
    echo "### QNX timing locks for $(git rev-parse --short HEAD 2>/dev/null)"
    echo ""
    echo "| Lock | Outcome | Detail |"
    echo "| --- | --- | --- |"
} >> "$SUMMARY"
for lock in "${locks[@]}"; do
    name=$(basename "$lock" .json)
    variant=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["variant"])' "$lock")
    echo "=== lock $name ($variant)"
    if ! target root "cd /tmp/dlab-bin && sh lock-check.sh $name.plan.txt $variant"; then
        echo "error: lock-check.sh failed for $name" >&2
        echo "| $name | error | lock-check.sh did not complete |" >> "$SUMMARY"
        worst=2; continue
    fi
    target getdir "/tmp/dlab/lock-$variant" "$OUT/" || { worst=2; continue; }
    mv "$OUT/lock-$variant" "$OUT/$name"
    dlab lock-check "$OUT/$name" --lock "$lock" -o "$OUT/$name/lock-check.json"
    rc=$?
    reason=$(python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); print(r["outcome"].upper() + " | " + r["reason"])' \
             "$OUT/$name/lock-check.json" 2>/dev/null || echo "error | no result")
    echo "| $name | $reason |" >> "$SUMMARY"
    if [ $rc -eq 1 ]; then worst=1; elif [ $rc -ne 0 ] && [ $worst -ne 1 ]; then worst=2; fi
done
echo "QNX timing locks: exit $worst"
exit $worst
