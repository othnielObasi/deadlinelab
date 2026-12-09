#!/usr/bin/env bash
# site-data.sh - assemble the folder `dlab serve` shows, from evidence/ only: copies of the
# QNX results and their companion files, the ADAS runs under distinct names, and the
# evidence ledger (dlab ledger) that the overview's headline results come from.
#
#   scripts/site-data.sh OUT_DIR        then: dlab serve --dir OUT_DIR
#
# Fails, and leaves no ledger, if the ledger does not add up (dlab ledger exits 1).
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:?usage: scripts/site-data.sh OUT_DIR}"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
cd "$ROOT"

# Only run files are replaced; anything else in the folder is left alone.
rm -f "$OUT"/results-*.jsonl "$OUT"/faults-*.jsonl "$OUT"/gate-*.json "$OUT"/minimal-*.json \
      "$OUT"/margin-*.json "$OUT"/ledger-*.json
cp evidence/results-*.jsonl evidence/faults-*.jsonl "$OUT"/
for f in evidence/gate-fix-*.json evidence/minimal-*.json evidence/margin-*.json; do
    [ -f "$f" ] && cp "$f" "$OUT"/
done
for v in bug fix; do
    for d in frame-to-brake map-query-wait; do
        f="evidence/adas/$v/results-$d.jsonl"
        [ -f "$f" ] && cp "$f" "$OUT/results-adas-$v-$d.jsonl"
    done
done
# QNX's own dd, recorded unmodified: each read and write timed by device.
for f in evidence/io/results-*.jsonl; do
    [ -f "$f" ] && cp "$f" "$OUT/results-io-$(basename "$f" .jsonl | sed 's/^results-//').jsonl"
done
PYTHONPATH="$ROOT/host" python3 -m dlab.cli ledger evidence --locks locks -o "$OUT" > /dev/null
echo "site data: $(ls "$OUT" | wc -l) files in $OUT"
