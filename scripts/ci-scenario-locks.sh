#!/usr/bin/env bash
# Check every scenario lock against its supplied evidence directory.
# Each locks/scenarios/NAME.json uses DLAB_SCENARIO_EVIDENCE/NAME.
# The producer must collect fresh evidence for each check.
# SPDX-License-Identifier: Apache-2.0
set -uo pipefail

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd) || exit 2
shopt -s nullglob
locks=("$root"/locks/scenarios/*.json)
if [ "${#locks[@]}" -eq 0 ]; then
    echo 'No scenario locks to check.'
    exit 0
fi

if [ -z "${DLAB_SCENARIO_EVIDENCE:-}" ] || [ ! -d "$DLAB_SCENARIO_EVIDENCE" ]; then
    echo 'error: DLAB_SCENARIO_EVIDENCE must name the evidence directory for scenario locks' >&2
    exit 2
fi

worst=0
for lock in "${locks[@]}"; do
    name=$(basename -- "$lock" .json)
    evidence="$DLAB_SCENARIO_EVIDENCE/$name"
    if [ ! -d "$evidence" ]; then
        echo "error: no evidence directory for scenario lock $name" >&2
        if [ "$worst" -eq 0 ]; then worst=2; fi
        continue
    fi
    echo "Checking scenario lock $name"
    bash "$root/scripts/ci-scenario-lock.sh" "$lock" "$evidence"
    result=$?
    if [ "$result" -eq 1 ]; then
        worst=1
    elif [ "$result" -ne 0 ] && [ "$worst" -eq 0 ]; then
        worst=$result
    fi
done
exit "$worst"
