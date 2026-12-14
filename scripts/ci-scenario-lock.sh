#!/usr/bin/env bash
# Check a scenario lock against a supplied evidence directory in CI.
# Usage: bash scripts/ci-scenario-lock.sh LOCK.json EVIDENCE_DIR
# The lock checker rejects run IDs from the evidence used to create the lock.
# The caller must collect fresh runs for every subsequent check.
# Exit codes: 0 pass, 1 regression, 2 inconclusive or invalid evidence.
# SPDX-License-Identifier: Apache-2.0
set -u

if [ "$#" -ne 2 ]; then
    echo "error: usage: $0 LOCK.json EVIDENCE_DIR" >&2
    exit 2
fi
if [ ! -f "$1" ] || [ ! -d "$2" ]; then
    echo "error: expected a scenario lock file and an evidence directory" >&2
    exit 2
fi

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd) || exit 2
export PYTHONPATH="$root/host${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m dlab.cli scenario-lock-check "$2" --lock "$1"
