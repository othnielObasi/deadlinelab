#!/bin/sh
# run-io.sh - ON THE QNX TARGET: record QNX's own dd, unmodified, reading a disk and writing
# a serial port, with LD_PRELOAD=libdlab_preload.so and dlab-recorder --all.
#
# dd is not ours and knows nothing of DeadlineLab: its open(), read() and write() reach the
# recording because QNX's C library sends them as I/O messages with MsgSend, and the preload
# library records open() with its path so each message is named by its device.
#
#   sh run-io.sh                        # results in /tmp/dlab/io/
# Tunables: DISK=/dev/hd0  SERIAL=/dev/ser1  BLOCKS=2000  SERIAL_BLOCKS=100  DLAB=/tmp/dlab-bin
#
# SPDX-License-Identifier: Apache-2.0

DISK=${DISK:-/dev/hd0}
SERIAL=${SERIAL:-/dev/ser1}
BLOCKS=${BLOCKS:-2000}
SERIAL_BLOCKS=${SERIAL_BLOCKS:-100}
DLAB=${DLAB:-/tmp/dlab-bin}
OUT=/tmp/dlab/io

rm -rf "$OUT"; mkdir -p "$OUT" || exit 1
for d in "$DISK" "$SERIAL"; do
    [ -e "$d" ] || { echo "error: $d does not exist on this target (set DISK or SERIAL)" >&2; exit 1; }
done
"$DLAB/dlab-recorder" --all --out "$OUT/io.dlr" --label "posix-io dd" --priority 8 --ready "$OUT/recorder.ready" &
REC=$!
n=0
while [ ! -f "$OUT/recorder.ready" ]; do
    n=$((n + 1))
    if [ $n -gt 10 ] || ! kill -0 $REC 2>/dev/null; then echo "error: dlab-recorder did not start" >&2; exit 1; fi
    sleep 1
done

echo "dd: $(command -v dd) reading $BLOCKS blocks of 4 KiB from $DISK, then writing $SERIAL_BLOCKS of 64 bytes to $SERIAL"
LD_PRELOAD="$DLAB/libdlab_preload.so" DLAB_QUIET=1 DLAB_COMPONENT=dd-disk \
    dd if="$DISK" of=/dev/null bs=4096 count="$BLOCKS" 2> "$OUT/dd-disk.txt"
LD_PRELOAD="$DLAB/libdlab_preload.so" DLAB_QUIET=1 DLAB_COMPONENT=dd-serial \
    dd if=/dev/zero of="$SERIAL" bs=64 count="$SERIAL_BLOCKS" 2> "$OUT/dd-serial.txt"
sleep 1
kill -TERM $REC; wait $REC; rc=$?
[ $rc -ne 0 ] && echo "WARNING: dlab-recorder exited $rc: the recording may be incomplete"
cat "$OUT/dd-disk.txt" "$OUT/dd-serial.txt"
echo "Done. Copy $OUT to the host and run: dlab deadlines examples/posix-io/io-deadlines.toml io.dlr"
