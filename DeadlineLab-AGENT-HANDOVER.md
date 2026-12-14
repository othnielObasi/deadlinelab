# DeadlineLab — autonomous engineering takeover

**Authority:** Othniel has authorised the entire sequential implementation programme. This is an execution assignment, not a request for another roadmap. Work on the repository in VS Code, implement and test all locally achievable tasks, and continue automatically between milestones. Do not ask for approval after each increment. Do not stop merely because QNX or hardware is unavailable. Never claim background execution or completion without evidence.

## 1. Authoritative baseline and integration

- Repository: `https://github.com/othnielObasi/deadlinelab`.
- Original baseline commit: `02d37feff5763939480684873bb8909193277e0f`.
- Latest cumulative snapshot: `DeadlineLab-R2-offline.zip` (722 reported files).
- Snapshot SHA-256: `5f02282060837ee69b6a74dda54a3b13399026a4d6fb60d58a2bfaa8213a5886`.
- Read the root `AGENTS.md`, `CLAUDE.md`, README, `docs/NEXT-REPLAY-ANY-SYSTEM.md`, `docs/continuity/IMPLEMENTATION_STATUS.md`, `PENDING_IMPLEMENTATIONS.md`, `MERGE_INSTRUCTIONS.md`, all R1–R1f notes and R2 logs. Inspect actual code and tests; historical status entries are chronological, not current truth.
- This handover updates the sequencing instructions in earlier checkpoints: independent work may proceed while native verification is deferred. It does not waive any safety or evidence gate. The old merge instructions describe R0 as documentation-only; **do not follow their docs-only copy instruction for R2**.

Inspect `git status --short`, `git log -1 --oneline`, and `git cat-file -t 02d37feff5763939480684873bb8909193277e0f`. Preserve dirty files and newer commits; never reset or force-push. Extract the ZIP outside the working tree, verify its SHA-256 and run `sha256sum -c RELEASE_SHA256SUMS` from its extracted root. Create an isolated integration branch. Compare original baseline, snapshot and current branch using a three-way diff; integrate all cumulative runtime, test, build and documentation changes, not just docs. Preserve historical evidence byte-for-byte. Resolve conflicts by inspecting semantics, not blindly choosing either side. Keep main untouched until release gates and owner merge policy permit integration. Do not commit SDK credentials, secrets or sensitive captured payloads. The shared-memory ABI is now 4; rebuild and deploy all native producers, preload libraries and recorder together, stopping old processes and removing only confirmed stale rings. Preserve historical JSONL v1/v2 compatibility; verify current schema against actual source.

## 2. Starting evidence — not a fresh certification

R0: 684 original archive files retained before documentation changes; 47 focused Python tests and three Linux-stub C suites reported passing; complete suite timed out. R1: bounded opt-in capture up to 1024 bytes, default 48; R1b dynamic slots and variable-length copying; R1c named/direct IPC lifecycle and generation correlation; R1d strict parsing and named-service preflight; R1e duplicate-key rejection, bounded input, loss accounting and conservative same-thread ownership; R1f configured scheduling policy/priority and offline plan (78 focused Python tests and three C suites reported passing); R2-offline adds `host/dlab/experiment.py` and `fidelity.py` (six tests passed in 0.04s in archived log). These counts are not additive. No complete current regression, native compilation or release certification is established. Existing e-stop replay, ADAS demonstration, statistics, catalogue, gate, locks, ledger, CLI and dashboard predate these increments and must survive.

## 3. Execution queue — implement sequentially, continue automatically

Use the original DL identifiers; the L identifiers below are work packages, not replacements. Audit dependencies before each package. For each: inspect source, reproduce defects with failing tests, implement complete code, run focused and relevant regression tests, record actual results, update traceability and proceed to the next unblocked package. If a target-only dependency blocks a portion, isolate it behind a tested interface and record it in the external register; continue independent work. Do not silently redefine a requirement or mark a conservative rejection as full support.

| Package | Original IDs | Implementation and acceptance criteria |
|---|---|---|
| L01 | R0 | Inventory source, dependencies, CI, evidence and requirements; diagnose hanging tests with verbose per-test runs and bounded subprocesses; preserve logs. Establish full host baseline and defect register. |
| L02 | DL-001–004 | Finish bounded contiguous/vectored capture, concurrent lifecycle ordering, generation reuse, inherited/duplicated descriptors, complete destination identity, failure handling, configured scheduling capture, schema bounds and compatibility. Unsupported or ambiguous cases fail closed. Add concurrency, malformed-input and compatibility tests. Do not equate configured with effective inherited priority. |
| L03 | DL-005–006 | Extend `replay_plan.py`, `eligibility.py`, existing native timer/plan infrastructure; dependency-aware selection, versioned plan with C/Python parser parity, explicit logical destination mapping, isolated software stand-ins and native executor source. Validate payload, timing, scheduling, resource bounds and authorization before sending. No raw recorded connection IDs or hardware I/O. Test portable executor logic using stub/fake transport. |
| L04 | DL-007–008 | Integrate `fidelity.py` with experiment orchestration; compare timing, payload, destination, status and required state observations. Reject missing, duplicate, unexpected or mixed-run observations. Prepare ADAS replay harness and map-server variant gate; actual QNX experiments deferred if unavailable. |
| L05 | DL-009 | Integrate `experiment.py` with repeatable executor/oracle, dependency closure, bounded experiments, repeated reproduction, necessary/sufficient checks and explicit inconclusive outcomes. Synthetic oracles only prove algorithm behaviour. |
| L06 | DL-011 | Evidence-backed diagnostics for priority inversion, contention, starvation, deadlock, IPC delay, jitter and deadline propagation where observable. Separate hypotheses from confirmed causes, cite event IDs and report uncertainty. Extend `catalogue.py`/`propose.py` with validated fixes and offline mode; AI cannot decide verdicts. |
| L07 | DL-012 | Profile host allocations/copies; improve hot path, bounded buffers, selective capture and loss accounting; concurrency and sanitizer tests. Native P50/P99 overhead and jitter remain unmeasured until target experiments. |
| L08 | DL-013 | Implement kernel trace ingestion/correlation adapters, clock-domain validation and fixtures. Reject missing or incompatible clocks; native trace acquisition and validation remain external if target unavailable. |
| L09 | DL-014 | Extend `stats.py` rather than replace it: confidence bounds, comparative tests, independent-trial assumptions, degenerate inputs, sample sufficiency and reproducible interleaved experiments. Zero observed failures is not zero risk. |
| L10 | DL-010 | Generalise `gate.py` to scenario-configured deadlines, variants, provenance, fidelity, functional checks and statistical acceptance. Preserve original thresholds and e-stop behaviour; reject absent wakeup evidence rather than treating it as zero lateness. |
| L11 | DL-015 | Extend `lock.py` and CI scripts for scenario-independent regression locks with immutable plan/configuration digests, replay and acceptance checks; verify known failures are detected. Preserve existing locks and runner security. |
| L12 | DL-016 | Extend `ledger.py` with canonical evidence manifests, cryptographic signatures (e.g. Ed25519 using a maintained library), key identifiers, verification and tamper tests. Keep private keys outside repo. Signatures establish integrity/provenance, not truth or certification. |
| L13 | DL-017 | Hardware integration interfaces, lifecycle, timeouts, safe teardown, mock adapters and isolated tests. Default no physical actuation; real hardware tests separate. |
| L14 | All | Integrate CLI, reports and dashboard with new pipeline; clear partial/unconfirmed labels, offline operation, errors and accessibility. Edit `dashboard/index.html`, run `make web`; test desktop/mobile and light/dark. Preserve existing commands. |
| L15 | R0/all | Complete PRD, BRD, TRD, architecture, security/threat model, requirements-to-source-to-test-to-evidence matrix and operational runbooks. Reconcile every DL ID and historical pending entry. |
| L16 | R0/all | Run comprehensive host regression, C warning-free builds, sanitizer/concurrency checks, parser parity, shell checks, dashboard tests and `make check`. Investigate failures/timeouts; never delete tests or weaken gates. |
| L17 | All | Consolidated cumulative ZIP, Git patch or commit series, merge/rollback automation, release manifest, exact test logs, external verification register and updated AGENTS.md. Verify source continuity and archive integrity. |

## 4. External verification register — defer only when unavailable

Create `docs/continuity/EXTERNAL_VERIFICATION_REGISTER.md` with these stable IDs, dependencies, owner, commands, expected evidence, acceptance criteria, actual result and status. If the licensed QNX environment is available in VS Code, execute applicable tasks after host checks; otherwise leave them explicitly pending and continue local work.

| ID | Dependency and task |
|---|---|
| EXT-01 | QNX SDP 8.0: compile/link all native components; validate actual SDK signatures and ABI. |
| EXT-02 | QNX runtime: native IPC lifecycle, interposition, nested libc calls, concurrent reuse, fork/dup/close and failure behaviour. |
| EXT-03 | QNX scheduler: effective priority, inheritance, policy and timer behaviour. |
| EXT-04 | Isolated QNX target: native replay and fidelity, software stand-ins, response/state verification. |
| EXT-05 | QNX ADAS: reproduction and corrective variant experiments. |
| EXT-06 | QNX target: baseline vs capture latency, jitter, P50/P99 and loss benchmarks. |
| EXT-07 | QNX trace facilities: kernel scheduling acquisition and correlation validation. |
| EXT-08 | Physical board/hardware: HIL and actual hardware timing (DL-018). |
| EXT-09 | Independent industrial validation (DL-019). |
| EXT-10 | Applicable formal safety certification by competent authority (DL-020). |

External verification is not an excuse to leave portable code, tests or scripts unwritten. Conversely, do not label uncompiled target source as native-verified. If native semantics cannot be safely determined without SDK/runtime, record the specific unresolved implementation dependency, fail closed and continue independent tasks.

## 5. Mandatory engineering and safety gates

Preserve all original AGENTS.md rules: no invented evidence; only genuine QNX builds emit `qnx-target`, Linux stubs emit `linux-test-build`; no provenance upgrades. Verdict labels remain Reproduced, Minimal cause confirmed, Fix accepted, Bounded by analysis, Partial, Unconfirmed. Reproduced requires at least 100 replays and at least 95% misses; preserve existing fix-gate thresholds, interleaved trials and necessary/sufficient causal evidence. Never infer native performance from synthetic tests. No external network requests except the existing explicit AI proposal request; preserve `--no-ai` and `--dry-run`. No autonomous patch application to live systems or replay against production services. Explicit isolated execution authorization and destination mapping required; offline preflight is not authorization. Bound resources, reject malformed/truncated/lost/ambiguous data, preserve errors, check return values and clean up processes. Protect opt-in payloads and signing keys. Keep self-hosted QNX CI free of pull_request triggers.

Run from repository root (Linux or appropriate WSL host for stub tests):

```sh
make web
make -C target host-test
(cd host && python3 -m pytest -q tests)
make test
make check
```

Use actual configured sanitizer targets and scripts in `scripts/check-release.sh` and `target/Makefile`; inspect before invocation. Diagnose timeouts rather than marking pass. Record command, exit code, duration, commit, environment, counts and log path. Run `make check` after each change; original rule requires zero failed checks. If environment blocks a check, record the precise blocker, keep status unverified and proceed only with independent work. With licensed SDK sourced, run `make target`, then configured deployment and target scripts per existing runbooks; collect genuine evidence and run `make check-release`. Never weaken release checks to obtain a green result. No production-ready or certification claim until all applicable release gates pass.

## 6. Persistent state and stopping rule

Update `docs/continuity/IMPLEMENTATION_STATUS.md`, `PENDING_IMPLEMENTATIONS.md`, `EXTERNAL_VERIFICATION_REGISTER.md`, traceability, test logs and root `AGENTS.md` after every milestone. Maintain separate columns for implementation (not started/partial/implemented), host verification (not run/pass/fail/blocked), native verification (not run/pass/fail/blocked/not applicable), evidence paths and next action. Retain stable IDs and all unresolved historical items; record why a requirement is closed. Do not count fixtures, mock implementations or documentation as delivered runtime functionality. Regenerate release checksums without including the manifest itself; verify against previous snapshot and explain intentional file removals or changes.

**Do not return to the owner for permission to continue between packages.** Keep working through the queue until all locally achievable requirements are implemented and host-verified, or a real execution limit prevents further work. If blocked, move to the next independent item; if execution must end, persist exact next task, failing command, branch/commit and remaining queue so another agent can resume without re-planning. Ask the owner only for a genuinely necessary missing decision, credential through a secure mechanism, or authorization for an external/destructive action. Do not promise unattended execution if the agent runtime cannot support it.

Final delivery must include the complete cumulative codebase, source continuity report, actual test results, open defects, external register, merge instructions and explicit distinction between local completion and native/release readiness. The existing hackathon baseline and evidence must remain protected. No push to main or formal certification claim is authorised by this handover.
