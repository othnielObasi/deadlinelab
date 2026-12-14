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
