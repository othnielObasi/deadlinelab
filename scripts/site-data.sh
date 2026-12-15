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
OUT="$(cd "$OUT" && pwd -P)"
ROOT="$(cd "$ROOT" && pwd -P)"
cd "$ROOT"

# Never use the input evidence folder as output: the flat-file refresh below
# removes files from OUT before copying and must not remove its source files.
case "$OUT/" in
    "$ROOT/evidence/"*) echo "site data: output must be outside evidence/" >&2; exit 1 ;;
esac

# The local server independently checks a gate claim using its matching folder.
# Preflight the entire bundle before touching any existing output. Reuse an
# existing directory only when it is a safe, exact copy; never merge old and
# new replay evidence or follow symlinks to an unrelated location.
safe_gate_tree() {
    local dir="$1" count unsafe oversized
    [ -d "$dir" ] && [ ! -L "$dir" ] || return 1
    unsafe="$(find "$dir" ! -type d ! -type f -print -quit)" || return 1
    [ -z "$unsafe" ] || return 1
    count="$(find "$dir" -type f | wc -l)" || return 1
    [ "$count" -le 500 ] || return 1
    oversized="$(find "$dir" -type f -size +32768k -print -quit)" || return 1
    [ -z "$oversized" ] || return 1
}
gate_dirs=()
for claim in evidence/gate-fix-*.json; do
    [ -e "$claim" ] || [ -L "$claim" ] || continue
    [ -f "$claim" ] && [ ! -L "$claim" ] || { echo "site data: unsafe gate claim: $claim" >&2; exit 1; }
    variant="${claim##*/gate-fix-}"
    variant="${variant%.json}"
    [[ "$variant" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "site data: invalid gate name" >&2; exit 1; }
    src="evidence/gate-$variant"
    dst="$OUT/gate-$variant"
    safe_gate_tree "$src" || { echo "site data: missing or unsafe gate evidence: $src" >&2; exit 1; }
    if [ -e "$dst" ] || [ -L "$dst" ]; then
        safe_gate_tree "$dst" && diff -qr "$src" "$dst" >/dev/null || {
            echo "site data: existing gate evidence differs or is unsafe: $dst; choose a fresh output directory" >&2
            exit 1
        }
    fi
    gate_dirs+=("$variant")
done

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
# These directories are deliberately not recursively removed or merged. The
# preflight above refuses stale copies and permits safe identical copies.
for variant in "${gate_dirs[@]}"; do
    dst="$OUT/gate-$variant"
    if [ ! -e "$dst" ] && [ ! -L "$dst" ]; then
        # Claim a fresh directory atomically. Never merge into a destination
        # that appeared since preflight or follow a destination symlink.
        mkdir "$dst" || { echo "site data: gate destination already exists: $dst" >&2; exit 1; }
        (
            cd -P "$dst"
            [ "$PWD" = "$dst" ] && [ ! -L "$dst" ] || exit 1
            cp -R "$ROOT/evidence/gate-$variant/." .
        ) || { echo "site data: could not copy gate evidence: $dst" >&2; exit 1; }
    fi
    safe_gate_tree "$dst" && diff -qr "evidence/gate-$variant" "$dst" >/dev/null || {
        echo "site data: gate evidence changed during assembly: $dst" >&2; exit 1
    }
done
PYTHONPATH="$ROOT/host" python3 -m dlab.cli ledger evidence --locks locks -o "$OUT" > /dev/null
echo "site data: $(ls "$OUT" | wc -l) files in $OUT"
