# Persistent backlog
All items below remain open. Partial means an existing foundation, not completed new implementation.

| ID | Scope | State | Acceptance evidence |
|---|---|---|---|
| R0 | Full audit, requirements, baseline gates | Partial | make check zero failed, complete inventory and traceability |
| DL-001 | Opt-in bounded full payload capture | Partial | contiguous and vector sends, truncation, memory limits, native tests |
| DL-002 | Connection destination tracking | Partial | name_open/ConnectAttach lifecycle, reuse, unresolved rejection |
| DL-003 | Sender priority | Open | capture actual policy/priority, failure handling, QNX tests |
| DL-004 | Versioned recording | Open | v1 compatibility, v2 parity, malformed input rejection |
| DL-005 | Software stand-ins | Open | isolated allowlisted destinations, native replay |
| DL-006 | General planner | Partial | dependency-aware input selection, no hardware writes |
| DL-007 | General fidelity | Partial | existing verdict thresholds, native timing and state evidence |
| DL-008 | ADAS replay | Open | >=100 replays, >=95% reproduction, fix gate |
| DL-009 | Causal reduction | Partial | dependency-preserving experiments |
| DL-010 | General evidence gate | Partial | interleaved trials and unchanged thresholds |
| DL-011 | Diagnosis | Audit pending | evidence-backed diagnoses |
| DL-012 | Overhead | Partial | baseline vs capture P50/P99 on target |
| DL-013 | Kernel scheduling capture | Open | native trace correlation |
| DL-014 | Statistical enhancement | Partial | valid confidence assumptions and tests |
| DL-015 | General regression locks | Partial | CI native replay |
| DL-016 | Evidence signing | Audit pending | provenance and tamper tests |
| DL-017 | HIL adapters | Audit pending | isolated integration tests |
| DL-018 | Physical hardware | External | board measurements |
| DL-019 | Independent industrial validation | External | independent report |
| DL-020 | Certification | External | applicable independent assessment |

R1 checkpoint: DL-001 dynamic slot sizing and native tests; DL-002 destination identity/lifecycle; DL-003 effective priority semantics/native tests; DL-004 strict version validation and replay eligibility; full release gates and regression-before-fix evidence. See R1.md.

R1b: dynamic ring slot sizing implemented and Linux tested; DL-001 remains partial pending native verification. DL-002 unchanged. See R1b.md.

R1c: DL-002 partial, linked/preload lifecycle wrappers and host correlation implemented; native and concurrency/lifecycle gaps remain. See R1c.md.

R1d: DL-004 partial, strict host parsing and offline named-service preflight host tested (52 tests). DL-002/DL-003 native and lifecycle gaps remain. See R1d.md.

R1e: DL-004 hardened parser and DL-002 conservative thread ownership checks host tested. No native lifecycle race fix or effective scheduling policy capture yet. All prior unresolved requirements remain.

R1f: DL-003 raw configured scheduling policy captured in ABI 4; host parser and C suites tested, effective native scheduling unresolved. DL-006 restricted offline planner implemented and host tested; dependency selection, execution and fidelity remain open. All R0/R1 lifecycle and release gates remain open. Native-only verification is deferred, not waived.

Offline experiment increment: DL-007 offline observation comparison and DL-009 dependency-closed oracle reduction added and unit tested. Native oracle, experiment integration, repeated statistical reproduction, CLI integration and all prior unresolved requirements remain open. R0/R1 not closed.

## Expanded integration and release requirements

DL-021 through DL-032 track the work needed to turn the existing components into an integrated product. All remain open. Preserve the original IDs and acceptance criteria above. Record the source, tests and evidence for each requirement as implementation progresses.

| ID | Area | Acceptance evidence |
|---|---|---|
| DL-021 | Unified workflow | An end-to-end run connects Record, Replay, Shrink, Diagnose, Propose, Prove, Lock and Attest and preserves run identity and provenance at each stage. |
| DL-022 | CLI integration | Each capability has a documented command, consistent error reporting and integration coverage. |
| DL-023 | Dashboard integration | Replay, causal analysis, diagnosis, verification and evidence views show provenance and incomplete results. Validate keyboard use, desktop and mobile layouts, and offline operation. |
| DL-024 | Scenario configuration | A worked example outside emergency-stop and ADAS runs from configuration without application-specific code changes to the workflow. Invalid configuration fails with a clear error. |
| DL-025 | Safety and security | Isolation, explicit authorization, allowed destinations, resource bounds and fail-closed behavior are covered by negative tests. |
| DL-026 | Operational reliability | Failure, timeout, cancellation, recovery and cleanup scenarios have tests and leave incomplete results visibly incomplete. |
| DL-027 | Automated testing | Unit, integration, concurrency, negative, security and regression tests cover applicable acceptance criteria. Record skips and external dependencies. |
| DL-028 | Build and deployment | Documented builds reproduce release artifacts, and QNX deployment automation validates compatibility and supports rollback. CI records the checks it ran. |
| DL-029 | Requirements documentation | Product, business and technical requirements documents cover the agreed scope and identify external dependencies. |
| DL-030 | Traceability | Each requirement maps to source, tests, acceptance criteria, evidence and verification status. |
| DL-031 | Developer documentation | Installation, configuration and integration guides include worked examples validated in their stated environments. |
| DL-032 | Release engineering | Release version, manifest, merge and rollback procedures and agent handover identify the source revision and verification status. |

Completion requires an integrated CLI and dashboard workflow, passing applicable host checks, traceable evidence, and verified documentation and deployment automation. Report external verification separately and retain pending status for any unverified native or certification claim.

## Local host baseline

On Windows, the integration branch passed 203 host tests with 29 skips after correcting shrink runner argument quoting. The revised regression exercised an output path containing spaces and an ampersand and failed before the fix. Linux C tests, make check, and native QNX verification remain pending.

## Offline fidelity command

DL-007 and DL-022 remain partial. Compare a JSON observation array against an offline plan with:

```sh
dlab offline-fidelity plan.json observations.json --tolerance-ns 1000
```

Each observation supplies component, pid, tid, sequence, status, payload_hex, destination, offset_ns and duration_ns. The program returns 0 for a complete comparison, 1 for discrepancies, and 2 for invalid input files. The JSON report describes the supplied data only. Native execution, provenance, required state observations and target verification remain open. See [the external verification register](EXTERNAL_VERIFICATION_REGISTER.md).

## Repeated offline causal experiments

DL-009 remains partial. The dependency-preserving reducer can now repeat each candidate within a shared trial budget. It reports an inconclusive result if trial outcomes disagree or the budget cannot cover the next group. An inconsistent baseline is rejected. These tests exercise the offline oracle contract; native experiments and statistical reproduction evidence remain outstanding.

The full Windows host suite passed with 209 tests and 29 skips. Ubuntu WSL reported passing make test (Linux C and Python) and AddressSanitizer plus UndefinedBehaviorSanitizer. The WSL release invocation ended before the ThreadSanitizer result and final summary; a stand-alone retry also exited without a result. The release gate remains open.

## Private echo replay increment

DL-005, DL-006, and DL-007 remain partial. On a licensed QNX 8.0 SDK workstation, build with `make -C target isolated-replay`. Place the resulting binary and the Python CLI on the same isolated QNX instance. Produce a plan with `offline-plan`, then run:

```sh
dlab isolated-replay plan.json --executor ./dlab-isolated-replay \
  --echo-destination service --authorize-private-echo --tolerance-ns 1000000
```

The recorded service name is an explicit logical mapping to an in-process private echo channel. The native executor checks configured scheduling before sending, uses a fresh side-channel connection, and bounds the request size, schedule and IPC wait. The host compares measured offsets, durations, reply status and echoed payload. Timing and echoed bytes describe the stand-in only. Application responses and required state, multi-sender ordering, effective scheduling, and native SDK/runtime verification remain open.

Focused verification: 39 Python tests passed, including explicit authorization, rejected mappings, bounded inputs, missing output and timing mismatch. A Linux build against temporary QNX API stubs passed with warnings treated as errors, rejected six requests before IPC, and completed a two-operation echo round trip. The QNX make rule passed a dry run. A licensed SDK build and QNX runtime check remain pending.
Full Windows verification passed with 217 tests and 29 skips. A subsequent focused run passed 11 tests, including a new test that feeds an actual planner-generated recording plan into the executor integration.

## Multi-sender application stand-ins

DL-005, DL-006, and DL-007 remain partial. The isolated executor supports separate sender threads and process-private, stateful service models. Response and post-request state observations are checked against independent per-operation expectations. See [configuration and usage](STAND_IN_REPLAY.md). Native QNX SDK and runtime verification remain open. Physical hardware verification is deferred.
The Windows host suite passed with 224 tests and 29 skips. Linux IPC-stub tests built the C sources with warnings treated as errors and exercised two senders, two services, response and state fidelity through the Python adapter, failed transitions, scheduler rejection, and the legacy echo path. The stub checks also passed under AddressSanitizer and UndefinedBehaviorSanitizer. The QNX build target passed a dry run.
Ubuntu WSL make check finished with 38 passed, 0 failed and 3 pending manual checks after refreshing the component order in the generated recording view. The underlying recording is byte-for-byte unchanged.

## Scenario experiments and locks

DL-009, DL-010 and DL-015 remain partial. The private reduction command executes repeated selected plans with fidelity checks. The scenario collector records interleaved runs with target timer evidence, plan and arm digests, per-run identities, and response/state observations. The gate recomputes trial measurements and rejects incomplete or mixed evidence. Scenario lock checks bind the plan and configuration and reject original gate run IDs; the QNX CI workflow checks supplied evidence for locks in locks/scenarios.

A five-trial synthetic collector-to-gate run passed on QNX 8.0 QEMU and returned Unconfirmed. The native logs are in the operations workspace. Private stand-in results cannot establish application equivalence or a confirmed fix. Scenario lock acceptance, independently verified application equivalence, CI evidence provisioning, larger native trials and target deployment remain open. Physical hardware testing is deferred.
Final integrated verification on Windows: 263 passed and 47 skipped. Linux make check: 38 passed, 0 failed, 3 manual checks pending. The QNX 8.0 QEMU high-resolution executor and a five-trial collector-to-gate smoke test passed. Logs are retained in D:/My_project/deadlinelab-ops/qnx-native-highres-final.log and qnx-native-collector-check.log.
