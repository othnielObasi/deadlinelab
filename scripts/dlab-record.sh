#!/bin/sh
# dlab-record.sh - record a QNX program, or a whole system, as it is. ON THE QNX TARGET.
#
#   sh dlab-record.sh [-o FILE] [-l LABEL] [-t SECONDS] [--components NAMES] [--live] -- COMMAND [ARGS...]
#   sh dlab-record.sh --self-test
#
# Starts dlab-recorder with discovery or an explicit component list, then runs COMMAND with
# LD_PRELOAD=libdlab_preload.so. Supported calls in compatible dynamically linked programs
# are captured, including observed device I/O. Recording stops when COMMAND exits, after
# -t SECONDS (COMMAND is then stopped), or on Ctrl-C.
#
#   -o FILE      where the recording goes (default /tmp/dlab-<your user>/run-<pid>.dlr)
#   -l LABEL     a label kept in the recording (default: the command's name)
#   -t SECONDS   record for this long; use it when COMMAND starts your system and returns
#   --components NAMES  require these comma-separated component names in the recording
#   --live      publish a provisional status sidecar for a separate live relay
#
# --self-test records `ls /dev` and checks that its events arrived: run it once on a new
# target (scripts/target-install.sh does).
#
# Finds dlab-recorder and libdlab_preload.so next to this script, or in $DLAB. Recording needs
# no root; your programs may, if they set real-time priorities.
#
# Exit status: COMMAND's, or the recorder's if incomplete (3: missing, empty or lost events).
# SPDX-License-Identifier: Apache-2.0

DLAB=${DLAB:-$(dirname "$0")}
ME=${LOGNAME:-${USER:-$(id -un 2>/dev/null || echo user)}}
OUT=/tmp/dlab-$ME/run-$$.dlr                       # distinct default output for each wrapper invocation
LABEL=""
SECONDS_MAX=""
COMPONENTS=""
LIVE_FLAG=""
SELF_TEST=0

usage() {
    echo "usage: sh dlab-record.sh [-o FILE] [-l LABEL] [-t SECONDS] [--components NAMES] [--live] -- COMMAND [ARGS...]" >&2
    echo "       sh dlab-record.sh --self-test" >&2
    exit 2
}

while [ $# -gt 0 ]; do
    case "$1" in
        -o) [ $# -ge 2 ] || usage; OUT=$2; shift 2 ;;
        -l) [ $# -ge 2 ] || usage; LABEL=$2; shift 2 ;;
        -t) [ $# -ge 2 ] || usage; SECONDS_MAX=$2; shift 2
            case "$SECONDS_MAX" in ''|*[!0-9]*) echo "error: -t needs a whole number of seconds" >&2; exit 2 ;; esac ;;
        --components) [ $# -ge 2 ] && [ -n "$2" ] || usage; COMPONENTS=$2; shift 2 ;;
        --live) LIVE_FLAG=--live; shift ;;
        --self-test) SELF_TEST=1; shift ;;
        --) shift; break ;;
        -*) usage ;;
        *) break ;;
    esac
done

for f in dlab-recorder libdlab_preload.so; do
    if [ ! -f "$DLAB/$f" ]; then
        echo "error: $DLAB/$f not found: copy it from target/bin/<arch>/ (scripts/target-install.sh does), or set DLAB" >&2
        exit 2
    fi
done
if [ $SELF_TEST -eq 1 ]; then
    if [ -n "$COMPONENTS" ] || [ -n "$LIVE_FLAG" ]; then echo "error: --components or --live cannot be combined with --self-test" >&2; exit 2; fi
    OUT=/tmp/dlab-$ME/self-test-$$.dlr
    LABEL=self-test
    set -- ls /dev
fi
[ $# -gt 0 ] || usage
[ -n "$LABEL" ] || LABEL=$(basename "$1")

# Distinct wrappers must not reuse a PID-derived namespace after a previous
# recorder exits. Fail closed if operating-system randomness is unavailable.
new_dlab_session() {
    random_bytes=$(LC_ALL=C od -An -tx1 -N8 /dev/urandom) || return 1
    random_hex=$(printf '%s' "$random_bytes" | tr -d '[:space:]') || return 1
    [ "${#random_hex}" -eq 16 ] || return 1
    case "$random_hex" in *[!0123456789abcdef]*) return 1 ;; esac
    printf '%s' "$random_hex"
}
if [ "${DLAB_SESSION+x}" != x ]; then
    DLAB_SESSION=$(new_dlab_session) || { echo "error: cannot generate a recording session from /dev/urandom" >&2; exit 2; }
fi
export DLAB_SESSION

OUTDIR=$(dirname "$OUT")
mkdir -p "$OUTDIR" 2>/dev/null
if [ ! -d "$OUTDIR" ] || [ ! -w "$OUTDIR" ]; then
    echo "error: cannot write to $OUTDIR (it may belong to another user): choose a place you can write with -o" >&2
    exit 2
fi
READY="$OUT.$$.ready"
LOG="$OUT.$$.recorder.txt"
rm -f "$READY"

# A caller may set DLAB_SESSION explicitly to coordinate independent producers.
if [ -n "$COMPONENTS" ]; then
    "$DLAB/dlab-recorder" --components "$COMPONENTS" $LIVE_FLAG --out "$OUT" --label "$LABEL" --ready "$READY" 2> "$LOG" &
else
    "$DLAB/dlab-recorder" --all $LIVE_FLAG --out "$OUT" --label "$LABEL" --ready "$READY" 2> "$LOG" &
fi
REC=$!
n=0
while [ ! -f "$READY" ]; do
    n=$((n + 1))
    if [ $n -gt 20 ] || ! kill -0 $REC 2>/dev/null; then
        echo "error: dlab-recorder did not start:" >&2
        cat "$LOG" >&2
        exit 2
    fi
    sleep 1
done
rm -f "$READY"

CMD=""
stop_all() {
    [ -n "$CMD" ] && kill -TERM "$CMD" 2>/dev/null
    kill -TERM $REC 2>/dev/null
}
trap 'stop_all' INT TERM

echo "dlab-record: recording to $OUT; running: $*" >&2
if [ -n "$LIVE_FLAG" ]; then echo "dlab-record: provisional live status: $OUT.live.json" >&2; fi
if [ $SELF_TEST -eq 1 ]; then
    LD_PRELOAD="$DLAB/libdlab_preload.so" DLAB_QUIET=1 DLAB_COMPONENT=dlab-self-test "$@" > /dev/null &
else
    LD_PRELOAD="$DLAB/libdlab_preload.so" DLAB_QUIET=1 "$@" &
fi
CMD=$!
if [ -n "$SECONDS_MAX" ]; then
    t=0
    while [ $t -lt "$SECONDS_MAX" ] && kill -0 $CMD 2>/dev/null; do sleep 1; t=$((t + 1)); done
    # Keep recording for the whole time even if COMMAND (a launcher, say) returned early.
    while [ $t -lt "$SECONDS_MAX" ]; do sleep 1; t=$((t + 1)); done
    kill -TERM $CMD 2>/dev/null
fi
wait $CMD
status=$?
CMD=""
sleep 1                                            # let the recorder drain the last events
kill -TERM $REC 2>/dev/null
wait $REC
rc=$?
cat "$LOG" >&2
rm -f "$LOG"

if [ $SELF_TEST -eq 1 ]; then
    if [ $rc -eq 0 ] && grep -q '"c":"dlab-self-test"' "$OUT" && grep -q '"k":"open"' "$OUT"; then
        echo "dlab-record: self-test passed: ls /dev was recorded, with its open() and I/O, and nothing was lost." >&2
        exit 0
    fi
    echo "dlab-record: self-test FAILED (recorder exit $rc): no events from ls arrived in $OUT." >&2
    echo "  Is libdlab_preload.so built for this target's architecture, and is /dev/shmem writable?" >&2
    exit 1
fi
if [ $rc -ne 0 ]; then
    echo "dlab-record: WARNING: the recording is incomplete (dlab-recorder exit $rc); see dlab inspect-recording" >&2
    exit $rc
fi
echo "dlab-record: done. Copy $OUT to your computer, then: dlab inspect-recording $(basename "$OUT"); dlab deadlines --suggest $(basename "$OUT")" >&2
exit $status
