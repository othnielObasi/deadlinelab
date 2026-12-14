# R0 — baseline checkpoint (2026-12-13)
Baseline: 02d37feff5763939480684873bb8909193277e0f. Uploaded archive has 684 files; every original file matched its extracted bytes before documentation changes. Archive provenance is recorded, not independently Git-object verified.

## Evidence
- Linux stub C ring, IPC and plan suites completed with zero failed checks (see host-baseline.log).
- Full make test timed out during Python tests; no final result. A second Python run excluding serve tests also timed out. Do not infer a test failure or success from either timeout.
- Focused recording, replay and statistics tests: 47 passed.
- make check, make check-release, native QNX compilation, manual UI checks: not executed in this environment. Historical evidence is preserved, not newly reproduced.
- R0 remains partial: full source audit, complete test run, CI status, requirements documentation and release gates outstanding. R1 has not started. No runtime source changes.

## Source findings
The shared ring has fixed 48-byte payload slots and version 1 (target/include/dlab_ring.h); recorder emits JSONL version 1 (target/dlab-recorder/dlab-recorder.c). Host recording.py parses payloads and labels paths from open events; replay.py builds e-stop interference plans. gate.py is coupled to the e-stop catalogue and wakeup logs. stats.py already implements Wilson and Newcombe intervals and Mann–Whitney tests. Existing native and host components must be extended rather than replaced.

## R1 checkpoint
Runtime changes now exist; see R1.md for exact scope, test evidence and unresolved work. R0 remains partial. R1 remains partial; no R2 work started.

R1b: variable slots host tested; full release gates and native validation pending. See R1b.md.

R1c: host build and C suites passed; 56 focused Python tests passed. DL-002 partial; R0/R1 outstanding gates retained.

R1d: 52 focused Python tests passed; host schema and preflight added. No native or full release gate execution. R0/R1 partial.

R1e: parser resource bounds and strict JSON, explicit loss accounting and conservative thread ownership preflight; 40 focused tests passed. Native lifecycle and scheduling gaps remain; R0/R1 partial. See R1e.md.

R1f: configured scheduling policy capture and non-executable offline named-service plan implemented; 78 focused Python tests passed, C host suites passed. R0/R1 remain partial; DL-006 independent offline component partial. See R1f.md.

Offline experiment increment: new host/dlab/experiment.py and fidelity.py with focused tests. These are independent offline components, not native replay or verified causal evidence. See R2-offline-experiment.log. No prior open item is closed by this increment.
