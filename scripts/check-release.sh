#!/usr/bin/env bash
# check-release.sh - is DeadlineLab ready for production?
#
# Runs automated code and evidence checks on a Linux host. Checks that
# need QNX 8.0 target evidence show as PENDING until evidence is available.
# See docs/VERIFICATION.md for scope and manual review.
#
#   scripts/check-release.sh            PENDING is allowed (day-to-day use)
#   scripts/check-release.sh --release  PENDING counts as a failure (before submitting)
#
# Exit status: 0 if nothing failed, 1 otherwise.
# SPDX-License-Identifier: Apache-2.0

set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
RELEASE=0
[ "${1:-}" = "--release" ] && RELEASE=1

WORK="$(mktemp -d)"
SERVER_PID=""
trap '[ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null; rm -rf "$WORK"' EXIT

PASS=0; FAIL=0; PEND=0
if [ -t 1 ]; then G=$'\033[32m' R=$'\033[31m' Y=$'\033[33m' N=$'\033[0m'; else G="" R="" Y="" N=""; fi
pass() { PASS=$((PASS + 1)); printf '  %sPASS%s     %s\n' "$G" "$N" "$1"; }
fail() { FAIL=$((FAIL + 1)); printf '  %sFAIL%s     %s\n' "$R" "$N" "$1"; [ -n "${2:-}" ] && printf '           %s\n' "$2"; return 0; }
pend() {
    if [ $RELEASE -eq 1 ]; then fail "$1" "${2:-}"; return; fi
    PEND=$((PEND + 1)); printf '  %sPENDING%s  %s\n' "$Y" "$N" "$1"; [ -n "${2:-}" ] && printf '           %s\n' "$2"
    return 0
}
gate() { printf '\n%s\n' "$1"; }
# Run a command quietly; keep its output for the report if it fails.
quiet() { "$@" >"$WORK/out" 2>&1; }
last_lines() { tail -n "${1:-5}" "$WORK/out" | sed 's/^/           | /'; }

PY=python3
DLAB=("$PY" -m dlab.cli)
export PYTHONPATH="$ROOT/host${PYTHONPATH:+:$PYTHONPATH}"
CC_FLAGS=(-std=gnu11 -O1 -g -Wall -Wextra -Werror -Itarget/include -Itarget/tests/qnx_stub -Itarget/tests -pthread)
LIB=(target/libdlab_ipc/dlab_ring.c target/libdlab_ipc/dlab_ipc.c target/libdlab_ipc/dlab_plan.c target/tests/qnx_stub/fake_neutrino.c -lrt)

# ---------------------------------------------------------------- Gate 1
gate "Gate 1: code health"
if quiet make test; then pass "make test (C unit tests and host test suite)"; else fail "make test"; last_lines 8; fi

if ! command -v gcc >/dev/null; then
    fail "sanitizer builds" "gcc not found"
else
    ok=1
    for t in test_ipc test_plan; do
        if ! quiet gcc "${CC_FLAGS[@]}" -fsanitize=address,undefined -fno-sanitize-recover -o "$WORK/$t" "target/tests/$t.c" "${LIB[@]}" \
           || ! quiet "$WORK/$t"; then ok=0; fail "AddressSanitizer + UBSan: $t"; last_lines; fi
    done
    if ! quiet gcc "${CC_FLAGS[@]}" -fsanitize=address,undefined -fno-sanitize-recover -o "$WORK/ring_asan" target/tests/test_ring.c target/libdlab_ipc/dlab_ring.c -lrt \
       || ! quiet "$WORK/ring_asan"; then ok=0; fail "AddressSanitizer + UBSan: test_ring"; last_lines; fi
    [ $ok -eq 1 ] && pass "AddressSanitizer + UndefinedBehaviorSanitizer"
    if quiet gcc "${CC_FLAGS[@]}" -fsanitize=thread -o "$WORK/ring_tsan" target/tests/test_ring.c target/libdlab_ipc/dlab_ring.c -lrt \
       && quiet "$WORK/ring_tsan" && ! grep -q "WARNING: ThreadSanitizer" "$WORK/out"; then
        pass "ThreadSanitizer on the recording ring"
    else
        fail "ThreadSanitizer on the recording ring"; last_lines
    fi
    ok=1
    for f in target/workload/*/*.c target/dlab-fault/dlab-fault.c target/dlab-recorder/dlab-recorder.c target/dlab-replay/dlab-replay.c; do
        if ! quiet gcc "${CC_FLAGS[@]}" -o /dev/null "$f" "${LIB[@]}"; then ok=0; fail "compile $f with -Werror"; last_lines; fi
    done
    [ $ok -eq 1 ] && pass "all seven target programs compile with -Werror (against the QNX stub)"
fi

# The QNX build's own rules must cover every program. A dry run needs no QNX
# tools, so this catches a broken target/Makefile before anyone reaches a target.
# -B: list every build command even when the binaries are already up to date.
if quiet make -n -B -C target QCC_VARIANT=gcc_ntox86_64 ARCH=x86_64 all \
   && [ "$(grep -c -- '-o bin/x86_64/' "$WORK/out")" -eq 8 ]; then
    pass "QNX build rules cover all seven programs and libdlab_preload.so (make -n)"
else
    fail "QNX build rules (make -n -C target all)"; last_lines
fi

ok=1
for s in scripts/*.sh; do
    shell=sh; head -n 1 "$s" | grep -q bash && shell=bash      # target scripts are plain sh
    "$shell" -n "$s" 2>"$WORK/out" || { ok=0; fail "shell syntax: $s"; last_lines; }
done
[ $ok -eq 1 ] && pass "shell scripts parse"

# ---------------------------------------------------------------- Gate 2
gate "Gate 2: app"
if cmp -s dashboard/index.html host/dlab/web/index.html; then
    pass "packaged app matches dashboard/index.html"
else
    fail "packaged app differs from dashboard/index.html" "run: make web"
fi

# Resources that would load from elsewhere: src/href/url()/@import/fetch to an absolute URL.
if grep -nE '(src|href)=["'"'"']https?://|url\(["'"'"']?https?://|@import|fetch\(["'"'"'`]https?://' dashboard/index.html >"$WORK/out"; then
    fail "app loads something from another site" "$(head -n 3 "$WORK/out")"
else
    pass "app is self-contained (no external resources)"
fi

PORT=$("$PY" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
mkdir -p "$WORK/runs"
"${DLAB[@]}" serve --dir "$WORK/runs" --port "$PORT" >"$WORK/serve.log" 2>&1 &
SERVER_PID=$!
up=0
for _ in $(seq 1 50); do
    curl -s -o /dev/null "http://127.0.0.1:$PORT/api/health" && { up=1; break; }
    sleep 0.1
done
if [ $up -eq 0 ]; then
    fail "dlab serve starts" "$(tail -n 3 "$WORK/serve.log")"
else
    code=$(curl -s -D "$WORK/headers" -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/")
    if [ "$code" = 200 ] && grep -qi '^content-security-policy:' "$WORK/headers"; then
        pass "dlab serve: page returns 200 with a Content-Security-Policy"
    else
        fail "dlab serve: page returned $code or no Content-Security-Policy"
    fi
    code=$(curl -s -o /dev/null -w '%{http_code}' -H "Host: rebind.example:$PORT" "http://127.0.0.1:$PORT/api/runs")
    if [ "$code" = 421 ]; then pass "dlab serve: foreign Host header refused (421)"; else fail "dlab serve: foreign Host header got $code, expected 421"; fi
fi
kill "$SERVER_PID" 2>/dev/null; wait "$SERVER_PID" 2>/dev/null; SERVER_PID=""
pend "app checked by eye in a browser: desktop and 375 px, light and dark, no console errors, no NaN" \
     "manual: see docs/VERIFICATION.md (dashboard review)"

# ---------------------------------------------------------------- Gate 3
gate "Gate 3: repository"
if head -n 3 LICENSE 2>/dev/null | grep -q "Apache License"; then pass "LICENSE is Apache-2.0"; else fail "LICENSE missing or not Apache-2.0"; fi
if [ -f third_party/fonts/Archivo-OFL.txt ]; then pass "embedded font licence present"; else fail "third_party/fonts/Archivo-OFL.txt missing"; fi
missing=""
grep -q "QNX SDP 8.0" README.md || missing="$missing QNX-version"
grep -qiE "QEMU|Raspberry Pi" README.md || missing="$missing target"
grep -q "qcc" README.md || missing="$missing toolchain"
if [ -z "$missing" ]; then pass "README states QNX version, target and toolchain"; else fail "README is missing:$missing"; fi

if grep -rIlE -- '-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}' \
     --exclude-dir=.git --exclude-dir=build --exclude=check-release.sh . >"$WORK/out" 2>/dev/null; then
    fail "possible secrets in:" "$(tr '\n' ' ' <"$WORK/out")"
elif find . -name ".env*" -not -path "./.git/*" | grep -q .; then
    fail ".env file in the repository"
else
    pass "no keys, tokens or .env files"
fi
if grep -rIlE '[A-Za-z0-9._%+-]+@(gmail|yahoo|hotmail|outlook|icloud)\.com' --exclude-dir=.git --exclude-dir=build . >"$WORK/out" 2>/dev/null; then
    fail "personal email address in:" "$(tr '\n' ' ' <"$WORK/out")"
else
    pass "no personal email addresses"
fi
if grep -q '^runs/\*' .gitignore && grep -q '^target/build/' .gitignore; then pass ".gitignore keeps runs and build output out"; else fail ".gitignore does not exclude runs/ and target/build/"; fi

# ---------------------------------------------------------------- Gate 4
gate "Gate 4: honesty"
"$PY" - "$ROOT/evidence" >"$WORK/out" 2>&1 <<'EOF'
import json, pathlib, sys
bad = []
for path in sorted(pathlib.Path(sys.argv[1]).glob("results-*.jsonl")):
    try:
        meta = json.loads(path.read_text().splitlines()[0])["meta"]
    except Exception as exc:
        bad.append(f"{path.name}: unreadable ({exc})"); continue
    if meta.get("source") != "qnx-target":
        bad.append(f"{path.name}: source is {meta.get('source')!r}, not 'qnx-target'")
print("\n".join(bad))
sys.exit(1 if bad else 0)
EOF
if [ $? -eq 0 ]; then pass "every results file in evidence/ was measured on a QNX target"; else fail "evidence/ holds results not measured on QNX"; last_lines; fi
HAVE_QNX_RESULTS=0
[ -f evidence/results-fixed.jsonl ] && [ -f evidence/results-inherit.jsonl ] && HAVE_QNX_RESULTS=1
status_line=$(grep -m1 '^> \*\*Status:' README.md || true)
if [ $HAVE_QNX_RESULTS -eq 0 ] && echo "$status_line" | grep -qiE 'measured on QNX|runs on QNX|tested on QNX|production[- ]ready' \
   && ! echo "$status_line" | grep -qiE 'not yet run on QNX|not yet measured'; then
    fail "README status claims QNX results, but evidence/ has none" "$status_line"
else
    pass "README status line matches the evidence"
fi
# The overview's evidence table comes from dlab ledger, which recomputes every headline
# result from evidence/ and exits 1 if anything does not add up or was not measured on QNX.
if [ $HAVE_QNX_RESULTS -eq 0 ]; then
    pend "evidence ledger (dlab ledger)" "needs the QNX evidence in evidence/"
elif quiet "${DLAB[@]}" ledger evidence --locks locks -o "$WORK/ledger-qnx.json"; then
    pass "evidence ledger: the overview's headline results recompute from evidence/ with no problems"
else
    fail "evidence ledger does not add up"; last_lines
fi
# Each recording has a readable view beside it (<recording>.dlr.txt), made by dlab from it.
if quiet "$PY" scripts/readable-recordings.py --check; then
    pass "readable views of the recordings in evidence/ match the recordings"
else
    fail "a readable view in evidence/ does not match its recording" "run: python3 scripts/readable-recordings.py"; last_lines
fi

# ---------------------------------------------------------------- Gate 5
gate "Gate 5: builds for QNX 8.0"
if [ ! -f evidence/qnx-build.log ]; then
    pend "evidence/qnx-build.log" "run on a machine with QNX SDP 8.0: make target 2>&1 | tee evidence/qnx-build.log"
elif grep -qiE '(^|[^-])error[: ]' evidence/qnx-build.log; then
    fail "evidence/qnx-build.log shows errors"
elif [ "$(grep -c 'qcc' evidence/qnx-build.log)" -lt 8 ] || ! grep -q 'libdlab_preload.so' evidence/qnx-build.log; then
    fail "evidence/qnx-build.log does not show all seven programs and libdlab_preload.so built with qcc"
else
    pass "QNX build log: seven programs and the preload library built with qcc, no errors"
fi

# ---------------------------------------------------------------- Gate 6
gate "Gate 6: runs on QNX 8.0 (Phase 1)"
if [ $HAVE_QNX_RESULTS -eq 0 ]; then
    pend "evidence/results-fixed.jsonl and results-inherit.jsonl" "follow docs/PHASE1.md on the target"
else
    "$PY" - "$ROOT/evidence" >"$WORK/out" 2>&1 <<'EOF'
import sys, pathlib
from dlab.results import load_results
ev = pathlib.Path(sys.argv[1]); bad = []
for name in ("fixed", "inherit"):
    run = load_results(ev / f"results-{name}.jsonl")
    if len(run.trials) < 1000: bad.append(f"{name}: only {len(run.trials)} trials (need 1,000)")
    if name == "fixed" and not any(t.miss for t in run.trials): bad.append("fixed: no late stops, so there is nothing to reproduce")
print("\n".join(bad)); sys.exit(1 if bad else 0)
EOF
    if [ $? -eq 0 ]; then pass "Phase 1 results: 1,000+ trials each, late stops in fixed"; else fail "Phase 1 results"; last_lines; fi
fi
if [ -f evidence/target.txt ]; then pass "evidence/target.txt says where results were measured"; else pend "evidence/target.txt (uname -a, QEMU or hardware, CPU)"; fi

# ---------------------------------------------------------------- Gate 6b
gate "Gate 6b: works on a system it was not built into"
if [ ! -f evidence/preload-run.dlr ] || [ ! -f evidence/preload-deadlines.toml ]; then
    pend "evidence/preload-run.dlr and preload-deadlines.toml" "record unmodified programs with LD_PRELOAD and dlab-recorder --all (docs/YOUR-SYSTEM.md)"
elif ! quiet "${DLAB[@]}" inspect-recording evidence/preload-run.dlr; then
    fail "preload recording is incomplete"; last_lines
else
    "${DLAB[@]}" deadlines evidence/preload-deadlines.toml evidence/preload-run.dlr -o "$WORK/deadlines" >"$WORK/out" 2>&1
    rc=$?
    if [ $rc -eq 0 ] || [ $rc -eq 3 ]; then
        pass "dlab deadlines measures the preloaded recording"
    else
        fail "dlab deadlines on the preloaded recording (exit $rc)"; last_lines
    fi
fi

# A second system, written without DeadlineLab: the ADAS example (examples/adas-pipeline).
# Recomputed from each recording: DeadlineLab's count must equal the brake ECU's own, and
# every late frame must be explained by a map query that waited behind a tile update.
if [ ! -f evidence/adas/adas-deadlines.toml ]; then
    pend "evidence/adas/: the ADAS example recorded from outside" "see examples/adas-pipeline/README.md"
elif ! quiet "${DLAB[@]}" inspect-recording evidence/adas/bug/adas.dlr || ! quiet "${DLAB[@]}" inspect-recording evidence/adas/fix/adas.dlr; then
    fail "an ADAS recording is incomplete"; last_lines
else
    "$PY" - "$ROOT/evidence/adas" >"$WORK/out" 2>&1 <<'EOF'
import json, pathlib, re, sys
from dlab.deadlines import load_deadlines, measure
from dlab.recording import load_recording
ev = pathlib.Path(sys.argv[1]); bad = []; said = []
spec = load_deadlines(ev / "adas-deadlines.toml")
for v in ("bug", "fix"):
    rec = load_recording(ev / v / "adas.dlr")
    if rec.meta.get("source") != "qnx-target":
        bad.append(f"{v}/adas.dlr: source is {rec.meta.get('source')!r}, not 'qnx-target'")
    res = {d.name: measure(rec, d) for d in spec}
    for name, r in res.items():
        lines = (ev / v / f"results-{name}.jsonl").read_text().splitlines()[1:]
        if [json.loads(l) for l in lines if l.strip()] != r.trials:
            bad.append(f"{v}/results-{name}.jsonl differs from what {v}/adas.dlr gives")
    m = re.search(r"(\d+) frames, (\d+) over", (ev / v / "brake-summary.txt").read_text())
    if not m:
        bad.append(f"{v}/brake-summary.txt: unreadable"); continue
    frames, late = int(m[1]), int(m[2])
    f, q = res["frame-to-brake"], res["map-query-wait"].trials
    if (len(f.trials), f.misses) != (frames, late):
        bad.append(f"{v}: DeadlineLab counts {f.misses} late of {len(f.trials)}, the brake ECU {late} of {frames}")
    unexplained = sum(1 for t in f.trials if t["miss"] and not any(
        x["miss"] and t["response_us"] - x["response_us"] <= f.deadline.budget_us
        for x in q if t["t_signal"] <= x["t_signal"] <= t["t_arrive"]))
    if unexplained:
        bad.append(f"{v}: {unexplained} late frames not explained by a map-query wait")
    said.append(f"{v} {f.misses}/{len(f.trials)} late, brake ECU {late}/{frames}")
print("; ".join(said)); print("\n".join(bad)); sys.exit(1 if bad else 0)
EOF
    if [ $? -eq 0 ]; then
        pass "ADAS example measured from outside matches the brake ECU ($(head -n 1 "$WORK/out")); every late frame explained by a map-query wait"
    else
        fail "ADAS example"; last_lines
    fi
fi

# Recompute the new QNX ADAS application and private stand-in evaluation.
if [ ! -d evidence/adas-replay ]; then
    pend "evidence/adas-replay/: application and private stand-in evaluation" "see docs/continuity/STAND_IN_REPLAY.md"
elif quiet "$PY" scripts/check-adas-replay.py; then
    pass "ADAS QNX application and stand-in evaluation recomputes from captured evidence"
else
    fail "ADAS QNX application and stand-in evaluation"; last_lines 8
fi

# POSIX I/O to real drivers, on a program we did not write: QNX's own dd (examples/posix-io).
# Recomputed by the evidence ledger: its results from the recording, and dd's own clock.
if [ ! -f evidence/io/io.dlr ]; then
    pend "evidence/io/: QNX's own dd recorded doing I/O to drivers" "see examples/posix-io/README.md"
elif ! quiet "${DLAB[@]}" inspect-recording evidence/io/io.dlr; then
    fail "the dd I/O recording is incomplete"; last_lines
else
    "$PY" - "$ROOT/evidence" "$ROOT/locks" >"$WORK/out" 2>&1 <<'EOF'
import sys
from dlab.ledger import build
led = build(sys.argv[1], sys.argv[2])
step = next((s for s in led["steps"] if s["id"] == "real-drivers"), None)
bad = [p for p in led["problems"] if p.startswith("real drivers")]
if step: print(step["result"])
print("\n".join(bad)); sys.exit(1 if bad or not step else 0)
EOF
    if [ $? -eq 0 ]; then
        pass "I/O to real drivers measured on an unmodified program ($(head -n 1 "$WORK/out")); its own clock agrees"
    else
        fail "I/O to real drivers"; last_lines
    fi
fi

# ---------------------------------------------------------------- Gate 7
gate "Gate 7: record and replay (Phase 2)"
if [ ! -f evidence/recording-overhead-qemu/manifest.json ]; then
    pend "paired QNX recording-overhead evidence" "see docs/RECORDING-OVERHEAD.md"
elif quiet "$PY" scripts/check-overhead.py; then
    pass "paired QNX QEMU recording-overhead report and source snapshot recompute"
else
    fail "paired QNX recording-overhead evidence"; last_lines
fi
if [ ! -f evidence/recording-overhead-qemu/native-session-check.json ]; then
    pend "native QNX recorder session and reply evidence" "run target/tests/qnx_session_test.sh"
elif quiet "$PY" scripts/check-native-recorder.py; then
    pass "native QNX QEMU recorder session, collision and reply evidence"
else
    fail "native QNX recorder session and reply evidence"; last_lines
fi
if [ ! -f evidence/recording-fixed.dlr ]; then
    pend "evidence/recording-fixed.dlr" "follow docs/PHASE2.md"
elif quiet "${DLAB[@]}" inspect-recording evidence/recording-fixed.dlr; then
    pass "recording is complete: no drops, no gaps"
else
    fail "recording is incomplete"; last_lines
fi
if [ -f evidence/results-fixed-norecord.jsonl ]; then pass "unrecorded run present, so recording overhead can be stated"; else pend "evidence/results-fixed-norecord.jsonl (to measure recording overhead)"; fi
if [ ! -f evidence/plan.txt ] || [ ! -f evidence/results-replay-fixed.jsonl ]; then
    pend "evidence/plan.txt and results-replay-fixed.jsonl" "follow docs/PHASE2.md steps 4 to 6"
else
    verdict=$("${DLAB[@]}" fidelity evidence/results-replay-fixed.jsonl --plan evidence/plan.txt --json 2>"$WORK/out" \
              | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["verdict"])' 2>/dev/null)
    if [ "$verdict" = "Reproduced" ]; then pass "replay fidelity: Reproduced"; else fail "replay fidelity: ${verdict:-could not be computed}"; last_lines; fi
fi

# ---------------------------------------------------------------- Gate 7b
gate "Gate 7b: a fix proven on replay evidence (Phase 3)"
accepted=0
found=0
for g in evidence/gate-fix-*.json; do
    [ -f "$g" ] || continue
    found=1
    v=${g#evidence/gate-fix-}; v=${v%.json}
    prop=()
    if [ -f evidence/proposal.json ] && grep -q "\"variant\": \"$v\"" evidence/proposal.json; then
        prop=(--proposal evidence/proposal.json)
    fi
    if [ ! -d "evidence/gate-$v" ]; then
        fail "$g has no evidence folder evidence/gate-$v"
    elif quiet "${DLAB[@]}" gate "evidence/gate-$v" "${prop[@]}" --check "$g"; then
        pass "$g matches the replays in evidence/gate-$v"
    else
        fail "$g does not match the replays in evidence/gate-$v"; last_lines
    fi
    grep -q '"verdict": "Fix accepted"' "$g" && accepted=1
done
if [ $found -eq 0 ]; then
    pend "evidence/gate-fix-<variant>.json" "follow docs/PHASE3.md"
elif [ $accepted -eq 1 ]; then
    pass "at least one fix accepted on replay evidence"
else
    pend "no fix accepted yet" "see the gate files' reasons"
fi

# Every lock must have QNX evidence that it passes on the real build and fails when the
# fix is broken: a lock that cannot fail protects nothing.
nlocks=0
for lock in locks/*.json; do
    [ -f "$lock" ] || continue
    nlocks=$((nlocks + 1))
    name=$(basename "$lock" .json)
    ev="evidence/lock-$name"
    if quiet "${DLAB[@]}" lock-check "$ev/pass" --lock "$lock"; then
        pass "lock $name passes on the committed build ($ev/pass)"
    else
        fail "lock $name: no passing check in $ev/pass"; last_lines
    fi
    quiet "${DLAB[@]}" lock-check "$ev/injected-regression" --lock "$lock"
    if [ $? -eq 1 ]; then
        pass "lock $name fails when the fix is broken ($ev/injected-regression)"
    else
        fail "lock $name: no evidence it catches a regression ($ev/injected-regression)"; last_lines
    fi
done
[ $nlocks -eq 0 ] && pend "locks/<name>.json" "lock an accepted fix: dlab lock (docs/PHASE3.md)"

# ---------------------------------------------------------------- Gate 7c
gate "Gate 7c: the late stop cut down to its causes (Phase 3)"
nmin=0
for m in evidence/minimal-*.json; do
    [ -f "$m" ] || continue
    nmin=$((nmin + 1))
    if quiet "${DLAB[@]}" shrink --check "$m"; then
        pass "$m matches its experiments ($(tail -n 1 "$WORK/out" | sed 's/.*: //'))"
    else
        fail "$m does not match its experiments"; last_lines
    fi
done
[ $nmin -eq 0 ] && pend "evidence/minimal-<mode>.json" "dlab shrink (docs/PHASE3.md)"

# ---------------------------------------------------------------- Gate 8
gate "Gate 8: submission"
links=$(grep -m1 '^const LINKS' dashboard/index.html)
if echo "$links" | grep -q 'repo: ""'; then pend "LINKS.repo in dashboard/index.html is empty" "add the public GitHub URL"; else pass "LINKS.repo is set"; fi
if echo "$links" | grep -q 'video: ""'; then pend "LINKS.video in dashboard/index.html is empty" "add the YouTube URL of the demo video"; else pass "LINKS.video is set"; fi
pend "public repo with licence in About; video under 3 min on YouTube; description; category" "manual: see docs/VERIFICATION.md (submission review)"

# ---------------------------------------------------------------- summary
printf '\n%d passed, %d failed, %d pending\n' "$PASS" "$FAIL" "$PEND"
if [ $FAIL -gt 0 ]; then
    echo "Not ready: fix the failures above."
elif [ $PEND -gt 0 ]; then
    echo "Code gates pass. Not ready for production until the pending items are done (scripts/check-release.sh --release)."
else
    echo "Ready for production."
fi
[ $FAIL -eq 0 ]
