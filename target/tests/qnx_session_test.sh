#!/bin/sh
set -eu
dir=$1
rec=$dir/dlab-recorder
probe=$dir/native-reply-probe
a=qa$$a
b=qa$$b
c=qa$$c
p1=""
p2=""
cleanup() {
    [ -z "$p1" ] || kill -TERM "$p1" 2>/dev/null || true
    [ -z "$p2" ] || kill -TERM "$p2" 2>/dev/null || true
}
trap cleanup EXIT INT TERM
DLAB_SESSION="$a" "$rec" --all --out "$dir/native-a.dlr" --ready "$dir/native-a.ready" 2>"$dir/native-a.log" &
p1=$!
DLAB_SESSION="$b" "$rec" --all --out "$dir/native-b.dlr" --ready "$dir/native-b.ready" 2>"$dir/native-b.log" &
p2=$!
i=0
while [ ! -f "$dir/native-a.ready" ] || [ ! -f "$dir/native-b.ready" ]; do
    i=$((i + 1))
    if [ "$i" -gt 15 ] || ! kill -0 "$p1" 2>/dev/null || ! kill -0 "$p2" 2>/dev/null; then
        echo 'Recorder failed to become ready' >&2; exit 1
    fi
    sleep 1
done
if DLAB_SESSION="$a" "$rec" --all --out "$dir/duplicate.dlr" >"$dir/duplicate.log" 2>&1; then
    echo 'Duplicate session was accepted' >&2; exit 1
fi
if DLAB_SESSION="$c" "$rec" --all --out "$dir/native-a.dlr" >"$dir/output-collision.log" 2>&1; then
    echo 'Duplicate output was accepted' >&2; exit 1
fi
for session in "$a" "$b"; do
    DLAB_SESSION="$session" DLAB_RECORD=1 DLAB_CAPTURE=128 "$probe" &
    child=$!
    (sleep 15; kill -TERM "$child" 2>/dev/null || true) &
    watchdog=$!
    if ! wait "$child"; then kill "$watchdog" 2>/dev/null || true; echo 'Native probe failed' >&2; exit 1; fi
    kill "$watchdog" 2>/dev/null || true
    wait "$watchdog" 2>/dev/null || true
done
sleep 1
kill -TERM "$p1" "$p2"
wait "$p1"
wait "$p2"
p1=""
p2=""
check_empty() {
    session=$1
    label=$2
    shift 2
    DLAB_SESSION="$session" "$rec" "$@" --out "$dir/$label.dlr" --ready "$dir/$label.ready" 2>"$dir/$label.log" &
    p1=$!
    i=0
    while [ ! -f "$dir/$label.ready" ]; do
        i=$((i + 1))
        if [ "$i" -gt 15 ] || ! kill -0 "$p1" 2>/dev/null; then echo "$label recorder did not become ready" >&2; exit 1; fi
        sleep 1
    done
    kill -TERM "$p1"
    rc=0
    wait "$p1" || rc=$?
    p1=""
    if [ "$rc" -ne 3 ]; then echo "$label must return exit 3, got $rc" >&2; exit 1; fi
}
check_empty "qa$$d" empty-discovery --all
check_empty "qa$$e" missing-component --components never_joined
echo 'Concurrent session and output collision checks passed'
