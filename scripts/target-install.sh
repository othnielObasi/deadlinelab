#!/usr/bin/env bash
# target-install.sh - put DeadlineLab's target side on a QNX 8.0 target over SSH, and prove it works.
#
#   scripts/target-install.sh [-i KEY] [-p PORT] [-a ARCH] [-d DIR] [--sudo] user@host
#
# Copies dlab-recorder and libdlab_preload.so (from `make target`) and dlab-record.sh to DIR on
# the target (default /tmp/dlab-bin) as an ordinary user, since the QNX images refuse root over
# SSH. Then runs `dlab-record.sh --self-test` there: it records `ls /dev` with the preload
# library and checks its events arrived. With --sudo the self-test runs under sudo.
#
#   -i KEY    SSH private key          -p PORT  SSH port (default 22)
#   -a ARCH   x86_64 (default) or aarch64le, as built by `make target`
#
# After it passes, record anything on the target with:
#   sh DIR/dlab-record.sh -o /tmp/my-run.dlr -- ./your-program
#
# Exit status: 0 installed and self-test passed; 1 self-test failed; 2 could not install.
# SPDX-License-Identifier: Apache-2.0
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ARCH=x86_64
DIR=/tmp/dlab-bin
PORT=22
SUDO=""
SSH_OPTS=(-o StrictHostKeyChecking=accept-new -o ConnectTimeout=10)

usage() { sed -n '3,9p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
while [ $# -gt 0 ]; do
    case "$1" in
        -i) [ $# -ge 2 ] || usage; SSH_OPTS+=(-i "$2"); shift 2 ;;
        -p) [ $# -ge 2 ] || usage; PORT=$2; shift 2 ;;
        -a) [ $# -ge 2 ] || usage; ARCH=$2; shift 2 ;;
        -d) [ $# -ge 2 ] || usage; DIR=$2; shift 2 ;;
        --sudo) SUDO="sudo "; shift ;;
        -h|--help) usage ;;
        -*) echo "error: unknown option $1" >&2; usage ;;
        *) break ;;
    esac
done
[ $# -eq 1 ] || usage
TARGET=$1
BIN="$ROOT/target/bin/$ARCH"

for f in dlab-recorder libdlab_preload.so; do
    if [ ! -f "$BIN/$f" ]; then
        echo "error: $BIN/$f not found: run 'make target' with the QNX SDP environment sourced (ARCH $ARCH)" >&2
        exit 2
    fi
done
case "$(od -An -tx1 -N4 "$BIN/dlab-recorder" | tr -d ' ')" in
    7f454c46) ;;                                   # an ELF binary: built for a QNX target, not a script
    *) echo "error: $BIN/dlab-recorder is not an ELF binary" >&2; exit 2 ;;
esac

echo "Installing to $TARGET:$DIR"
ssh "${SSH_OPTS[@]}" -p "$PORT" "$TARGET" "mkdir -p '$DIR'" < /dev/null || { echo "error: cannot reach $TARGET over SSH" >&2; exit 2; }
scp -q "${SSH_OPTS[@]}" -P "$PORT" "$BIN/dlab-recorder" "$BIN/libdlab_preload.so" "$ROOT/scripts/dlab-record.sh" "$TARGET:$DIR/" \
    || { echo "error: copying to $TARGET:$DIR failed" >&2; exit 2; }
ssh "${SSH_OPTS[@]}" -p "$PORT" "$TARGET" "chmod +x '$DIR/dlab-recorder' '$DIR/dlab-record.sh'" < /dev/null || exit 2

echo "Self-test on the target:"
if ssh "${SSH_OPTS[@]}" -p "$PORT" "$TARGET" "${SUDO}sh '$DIR/dlab-record.sh' --self-test" < /dev/null; then
    echo
    echo "Ready. On the target, record any program or start-up script with:"
    echo "  sh $DIR/dlab-record.sh -o /tmp/my-run.dlr -- ./your-program"
    echo "Then copy it here (scp ${TARGET}:/tmp/my-run.dlr .) and run: dlab deadlines --suggest my-run.dlr"
    exit 0
fi
echo "Self-test failed: the files are installed, but no recording arrived. See the message above." >&2
exit 1
