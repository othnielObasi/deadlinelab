# AGENTS.md: getting DeadlineLab to production

Instructions for any coding agent (Claude, Codex, Copilot or another) working on this repository. Read this file before changing anything. Its job is to make sure DeadlineLab reaches production, meaning:

1. **A submission the QNX Global Hackathon 2026 will accept** (due 15 December 2026), in the Developer Tooling & Host Tools category.
2. **A tool an engineer can run on a real QNX 8.0 target and trust**: every number it shows was measured, and every verdict follows from that evidence.

One command checks everything that can be checked automatically:

```sh
make check            # code gates; QNX evidence shows as PENDING
make check-release    # the same, but PENDING items fail: use this before submitting
```

`make check` must end with `0 failed` after every change you make. Never report a change as done otherwise.

## What the project is

DeadlineLab tests *when* real-time software responds, not just *what* it does. Pipeline: record → replay → shrink → propose → prove → lock. Written so far: recording (linked in, or preloaded into unmodified programs), deadline measurement for any system (`dlab deadlines`), replay of the e-stop scenario, the dashboard and shareable reports. Built with `qcc`, measured, recorded (linked in and preloaded), replayed, shrunk to its causes (`dlab shrink`), fixes proposed (`dlab propose`), put through the evidence gate (`dlab gate`) and locked as regression tests run in CI (`dlab lock`) on a QNX 8.0 QEMU target (gates 5 to 7c, see `evidence/`); replay for any system has not been written yet.

**Real-world use comes first.** A QNX engineer must be able to point DeadlineLab at their own system, without changing their code, and learn something within an hour ([docs/YOUR-SYSTEM.md](docs/YOUR-SYSTEM.md)). Judge every change by whether it makes that path shorter, safer or more trustworthy. Winning the hackathon follows from that, not the other way round.

| Path | What it is | Runs on |
| --- | --- | --- |
| `target/workload/` | E-stop scenario: sensor, controller, actuator, log server | QNX 8.0 |
| `target/dlab-fault/` | Seeded CPU-hog fault injector | QNX 8.0 |
| `target/libdlab_ipc/` | Message-recording wrappers, lock-free ring, replay-plan parser | QNX 8.0 (portable parts tested on Linux) |
| `target/libdlab_preload/` | `libdlab_preload.so`: records unmodified programs via `LD_PRELOAD` | QNX 8.0 (tested on Linux against a shared fake kernel) |
| `target/dlab-recorder/`, `target/dlab-replay/` | Recorder and replayer | QNX 8.0 |
| `target/tests/` | C unit tests, plus `qnx_stub/`: fake QNX headers so the C code builds and runs on Linux | Linux only |
| `host/dlab/` | `dlab` CLI: doctor, deadlines, analyze, compare, report, serve, replay-plan, fidelity, inspect-recording | Linux, macOS, Windows (Python 3.11+) |
| `examples/` | Deadline files, starting with the e-stop scenario's | |
| `dashboard/index.html` | The whole app in one file; `host/dlab/web/index.html` is a copy (`make web`) | Any browser |
| `scripts/` | Run scripts used on the target; `check-release.sh` is the release check | QNX (`sh`) / Linux |
| `docs/` | Runbooks: `PHASE1.md`, `PHASE2.md`, `DASHBOARD.md` | |
| `evidence/` | Proof that it builds for and runs on QNX 8.0: committed, see `evidence/README.md` | |

## Rules that are never broken

These protect the project's credibility. A judge or an engineer who finds one broken stops trusting everything else.

1. **No invented numbers.** Every latency, miss rate, overhead or fidelity figure in the README, docs, app, video or description comes from a file in `evidence/` whose meta says `"source": "qnx-target"`. If there is no such file, write "not yet measured".
2. **Verdict labels are fixed.** Reproduced, Minimal cause confirmed, Fix accepted, Bounded by analysis, Partial, Unconfirmed. A live before/after comparison is always Unconfirmed. Reproduced needs a ≥ 95% miss rate over **at least 100** replays. Do not loosen a threshold to make a result pass.
3. **Status claims match reality.** Do not write "works on QNX", "tested", "production-ready" or "built" for anything without evidence in `evidence/`. Keep the README status line, the app's `PIPELINE` list and `pipeline-note` in step with the code.
4. **The app stays self-contained.** No external scripts, fonts, styles, images or network calls. It must work on an isolated lab network. Served by `dlab serve` it shows live data only, never demo data.
5. **Fail loudly, never quietly.** A program that cannot get its priority or CPU, write its output, or record every event must say so and exit non-zero. A partial result must never look like a complete one.
6. **Every bug fix has a regression test that fails before the fix.** Run the new test against the old code and say that you did.
7. **Every file says where it came from.** Only a build for QNX writes `"source": "qnx-target"` (`DLAB_SOURCE` in `dlab_common.h`); Linux test builds write `linux-test-build`. Derived files (`dlab deadlines`) copy the recording's source and never upgrade it.
8. **Nothing leaves the machine, except one explicit request.** The app, reports and CLI make no network requests. A report contains the run files and nothing else. The one exception is `dlab propose` run without `--no-ai` or `--dry-run`: it sends the evidence summary that `--dry-run` prints to the AI provider the user chose (Anthropic or OpenAI), with the user's own key. Keep it that way: no other command may call out, and `--no-ai` must keep working on an isolated network.
9. **The host and the target agree.** The plan format is parsed in C (`dlab_plan.c`) and in Python (`replay.py`) with identical rules. Change both together and extend the parity tests in `host/tests/test_replay.py`. The same goes for the fix catalogue (`host/dlab/catalogue.py`) and the variants `scripts/replay-estop.sh` and `scripts/gate-estop.sh` accept (`host/tests/test_catalogue.py`).
10. **Keep the app copy in sync.** Edit `dashboard/index.html`, then run `make web`. Never edit `host/dlab/web/index.html` directly.
11. **An AI answer is a hypothesis.** `dlab propose` may only name fixes in `host/dlab/catalogue.py`; anything else is refused. Its text is labelled as the proposer's reading, never shown as a measurement, and never decides a verdict. Only `dlab gate` decides, from replays.

## Build and test

```sh
make test                 # C unit tests (Linux, against qnx_stub) + host test suite
make -C target host-test  # C tests only
cd host && python3 -m pytest -q tests
make target               # real QNX build: needs QNX SDP 8.0 and `source qnxsdp-env.sh`
```

The C code is built on Linux with `-Wall -Wextra -Werror`. Keep it warning-free.

## Production gates

`scripts/check-release.sh` checks gates 1 to 4 and reports gates 5 to 7 as PENDING until their evidence exists. Gate 8 is manual: confirm each item and say how you confirmed it.

### Gate 1: Code health (automatic)
- `make test` passes.
- C tests pass under AddressSanitizer, UndefinedBehaviorSanitizer and ThreadSanitizer.
- Every target program compiles against the stub with `-Werror`.
- Every shell script passes `sh -n`.

### Gate 2: App (automatic, plus a manual look)
- The packaged copy matches `dashboard/index.html`.
- No external resources: no `src=`, `href=`, `url()` or `@import` pointing off-site, and no `fetch` to anything but the page's own server.
- `dlab serve` smoke test: page returns 200 with a Content-Security-Policy, `/api/health` answers, and a foreign `Host` header gets 421.
- Manual, in a real browser at desktop and phone width (375 px), light and dark mode: no console errors; no "NaN", "undefined" or "null" on screen; keyboard focus visible; live mode updates when a file in `runs/` changes.

### Gate 3: Repository (automatic)
- `LICENSE` is Apache-2.0, and `third_party/fonts/Archivo-OFL.txt` is present.
- The README states the QNX version, the target (QEMU or hardware) and the toolchain, as the hackathon requires.
- No secrets or personal data: no private keys, tokens, `.env` files or personal email addresses.
- `.gitignore` keeps `runs/` and build output out of the repository.

### Gate 4: Honesty (automatic)
- Every results file in `evidence/` says `"source": "qnx-target"`.
- The README status line does not claim QNX results unless gate 6 passes.

### Gate 5: Builds for QNX 8.0 (evidence)
- `evidence/qnx-build.log`: the output of `make target`, showing all seven programs and `libdlab_preload.so` built with `qcc` and no errors.

### Gate 6: Runs on QNX 8.0, Phase 1 (evidence)
- `evidence/results-fixed.jsonl` and `evidence/results-inherit.jsonl`, from `scripts/run-estop.sh` on the target.
- Each has at least 1,000 trials; `fixed` has at least one late stop.
- `evidence/target.txt` says where they were measured: QEMU or hardware, CPU, and QNX build (`uname -a`).

### Gate 6b: Works on a system it was not built into (evidence)
- `evidence/preload-run.dlr`: a recording made with `LD_PRELOAD=libdlab_preload.so` and `dlab-recorder --all`, of programs not built with DeadlineLab (the e-stop programs with recording left off count; a real third-party system is better).
- `evidence/preload-deadlines.toml` and the `results-*.jsonl` that `dlab deadlines` made from it.
- For the e-stop scenario, `examples/estop-deadlines.toml` on a recording must give the same late stops as the actuator's own results file. This is the check that `dlab deadlines` measures correctly.
- `evidence/adas/bug/` and `evidence/adas/fix/`: the ADAS example (`examples/adas-pipeline`, no DeadlineLab code), recorded from outside with map-server's bug and with its fix. `make check` recomputes every results file from its recording; the late-frame count must equal the brake ECU's own count in `brake-summary.txt`, and every late frame must be explained by a late map query (the frame's time minus the query's wait is within budget).
- `evidence/io/`: QNX's own `dd`, unmodified, recorded doing I/O to real drivers. `make check` recomputes its results from the recording, and `dd`'s own reported time for each copy must agree with the recorded span of its reads and writes. POSIX I/O is recorded because QNX 8.0's C library sends it through `MsgSend`; if a QNX release stops doing so, this gate is how we find out.

### Gate 7: Record and replay, Phase 2 (evidence)
- `evidence/recording-fixed.dlr`: `dlab inspect-recording` says complete.
- `evidence/results-fixed-norecord.jsonl`: an unrecorded run of the same scenario, so the recording overhead can be stated.
- `evidence/plan.txt` and `evidence/results-replay-fixed.jsonl`: `dlab fidelity` gives Reproduced.

If gate 7 cannot pass by the deadline, the Build Plan's fallback applies: submit with gates 1 to 6, and say plainly in the README and the video that replay is written but not yet proven.

### Gate 7b: A fix proven on replay evidence, Phase 3 (evidence)
- `evidence/gate-<variant>/`: the folder `scripts/gate-estop.sh` wrote on the target, with every replay's results and wake-up log.
- `evidence/gate-fix-<variant>.json` and its two `results-fix-*.jsonl` from `dlab gate`; `make check` recomputes each verdict from the folder (`dlab gate --check`) and fails if a file claims more than its replays.
- `evidence/proposal.json` from `dlab propose`, if a proposer chose the fix.
- At least one gate says *Fix accepted*.
- Every lock in `locks/` (`dlab lock`) has `evidence/lock-<name>/pass` (a passing `lock-check.sh` run on the committed build) and `evidence/lock-<name>/injected-regression` (a failing run on a deliberately broken build, with its diff). `make check` recomputes both: a lock that cannot fail protects nothing.
- CI (`.github/workflows/qnx-timing.yml`) replays every lock on the self-hosted `qnx` runner on each push to `main`. Never add a `pull_request` trigger to a job that runs on that runner.

### Gate 7c: The late stop cut down to its causes, Phase 3 (evidence)
- `evidence/minimal-<mode>.json` and `margin-<mode>.json` from `dlab shrink`, and `evidence/shrink-trial<N>/` with every experiment's results and wake-up log. `make check` recomputes the minimal cause from those files (`dlab shrink --check`).
- *Minimal cause confirmed* needs the failure to reproduce, each cause to be shown necessary and together sufficient, and every run measured on QNX with faithful timing. Margins near an edge may be mixed (QEMU jitter); report them with their counts, never round them away.

### Gate 8: Submission (manual)
- The public GitHub repository shows the Apache-2.0 licence in its About section.
- `LINKS.repo` and `LINKS.video` are filled in near the end of `dashboard/index.html` (the check flags them while empty).
- A demo video under 3 minutes, public on YouTube, showing DeadlineLab running on the QNX target, with no third-party trademarks or copyrighted music.
- The text description names the QNX-specific files and APIs (the README's "How it uses QNX" table) so reviewers can verify the connection.
- The category on the form is Developer Tooling & Host Tools.

## How to audit the code

When asked to review or audit, read every file in the area: do not skim. Look for these, which are the bugs this project has actually had:

- **C, target:**
  - Ignored return values: `pthread_setschedparam`, `ThreadCtl`, `MsgSend`, `fclose`, `fprintf` on output files.
  - Unchecked bounds and shifts.
  - Integer narrowing before range checks.
  - Strings written into JSON without `dlab_json_str`.
  - Copying a buffer's size instead of the received length.
  - Anything that drops data without counting it.
- **Concurrency:** the ring's ordering (`head`, `tail`, per-slot `ready`). Any change there needs the ThreadSanitizer run and `test_no_drops_when_ring_has_room`.
- **Python, host:**
  - Tracebacks where a clear `error:` message belongs.
  - Host and target disagreeing (plan parsing, how a late stop is decided).
  - Files from different runs or clocks mixed together.
- **Statistics:** degenerate inputs (zero trials, all values equal, tiny samples) and verdicts that claim more than the sample size supports.
- **Server:** path handling, the `Host` check, exceptions that drop a connection without a reply.
- **App:**
  - Empty and single-trial runs.
  - A request that never answers.
  - Wording that overstates what was measured.
  - Anything that shows a verdict a file merely claims.
- **Scripts:**
  - Background processes left running after a failure.
  - Exit codes not checked.
  - Fixed sleeps where the script should wait for a process.
- **Docs:** claims that no longer match the code (binary counts, features, status).
- **Wording:** e-stop words ("stop", "arm") shown for a run that measures someone else's system. The app's `words(run)` decides.

Report findings ranked by severity. For each, give what goes wrong, how you confirmed it (a test that failed, a sanitizer report, a reproduced run), and the fix. Say what you could not verify, above all anything that only QNX can confirm.

## Things only QNX can confirm

Linux tests use `target/tests/qnx_stub/`, which imitates QNX; its declarations and field types now match the QNX SDP 8.0 headers. These assumptions needed a real target. Confirmed on the QNX 8.0 QEMU target (see `evidence/`):

- `struct _msg_info` has a `msglen` field (used by the `MsgReceive` wrapper).
- `_NTO_CHF_FIXED_PRIORITY` behaves as documented: the `fixed` run shows the inversion and `inherit` does not.
- `sleep` in the target's `sh` accepts whole seconds.
- `LD_PRELOAD` and `dlsym(RTLD_NEXT, "MsgSend")` work for QNX's libc as they do for glibc, and `MsgSend` and friends are called through the dynamic symbol table.
- `/proc/self/exefile` gives the program's path (the preload library's default component name).
- Shared-memory objects appear as files in `/dev/shmem` (what `dlab-recorder --all` watches).

Still open:

- Timing under QEMU is not hardware timing. Say which one every result came from; hardware results need a board such as a Raspberry Pi 5.
- The QNX SDP 8.0 Quick Start QEMU image refuses root over SSH (`PermitRootLogin no`): copy files as `qnxuser` and run the scripts with `sudo`.
- Ordinary timers (`clock_nanosleep`) expire on the clock tick, 1 ms by default, and QNX 8.0's `ClockPeriod()` can no longer change it (it returns "Not supported"). Anything that must wake at a sub-tick offset uses a high-resolution timer (`timer_create`, `timer_settime(TIMER_TOLERANCE)` below one tick; root has `PROCMGR_AID_HIGH_RESOLUTION_TIMER`). Under QEMU these still wake up to about 300 µs late; a thread's measured start delay also includes waiting for the CPU behind higher-priority threads.

## R0 continuity checkpoint (2026-12-13)
Read `docs/continuity/IMPLEMENTATION_STATUS.md`, `PENDING_IMPLEMENTATIONS.md` and `MERGE_INSTRUCTIONS.md` before new work. This checkpoint is documentation only; R0 is partial and R1 has not started. Preserve all prior instructions above. Complete baseline gates before extending recording. Native verification must use the licensed QNX environment; Linux stub results are not native evidence.

## R1 checkpoint integration (2026-12-13)
Read docs/continuity/R1.md before merging. Apply the accompanying patch against R0 on an isolated branch; do not overwrite newer work. Rebuild all target binaries and preload libraries together: ring ABI 2 is incompatible with ABI 1. Preserve old JSONL recordings. Run make test, make check and make check-release, then QNX native tests and overhead measurements. Do not mark R1 complete: connection identity, dynamic slot sizing, native scheduling semantics and verification remain open. Do not replay hardware I/O or incomplete payloads. Never publish opted-in payloads without review.

## R1b integration checkpoint
Shared-memory ABI is now 3 (recording file format remains 2). Rebuild and deploy all producers and recorder together; stop old processes and remove stale rings first. Variable slots are sized by DLAB_CAPTURE (48..1024), and oversized events are counted as dropped. Do not claim native overhead improvement without QNX benchmarks. See docs/continuity/R1b.md. DL-002 destination lifecycle remains open; do not advance to replay stand-ins.

## R1c integration checkpoint
Base is the complete R1b archive. Read docs/continuity/R1c.md before merging. Rebuild recorder, linked wrappers and preload together. New lifecycle kinds extend JSONL v2; old readers cannot read new kinds. Verify QNX SDK signatures and native name_open/ConnectAttach interposition, including nested libc calls, concurrent reuse, fork/dup/close and failures. Do not use raw recorded IDs or observed names as replay authorization. DL-002 remains partial; do not advance to R2. Earlier unresolved gates remain mandatory.

## R1d continuity
Read docs/continuity/R1d.md before integration. Merge from R1c cumulatively; preserve historical evidence. Run focused tests and full make check, then native verification. `dlab replay-preflight` is an offline prerequisite check only, not permission to send IPC; do not connect it to a native executor until lifecycle races, scheduling semantics and isolation are resolved. Retain all prior pending items.

## R1e continuity
Read docs/continuity/R1e.md. Preserve R1d and all earlier functionality. Preflight is intentionally restricted to observed same-thread ownership, not native replay authorization. Complete locally implementable R0/R1 work before R2; intermediate checkpoints do not require separate user approval. Do not count historical or stub evidence as native verification.

## R1f continuity
Read docs/continuity/R1f.md and all earlier pending entries. ABI 4 requires coordinated native rebuild. Verify policy semantics on QNX; do not equate pthread_getschedparam with effective inherited priority. Offline-plan output is explicitly non-executable; do not feed it to a native executor without validated isolation, destination mapping and execution authorization. Continue independent locally implementable tasks sequentially without requesting approval at intermediate checkpoints; retain all unresolved dependencies and evidence gates.

## Offline experiment increment
Preserve R1f and its unresolved register. New experiment and fidelity modules are offline library components only; never treat a synthetic oracle or observation comparison as native evidence. Integrate on an isolated branch after checking the R1f baseline. Run host/tests/test_experiment.py and host/tests/test_fidelity.py, then all existing gates. No authorization to execute recorded IPC is introduced.

## Cumulative takeover instructions

Read `DeadlineLab-AGENT-HANDOVER.md` and `docs/continuity/MERGE_INSTRUCTIONS.md` before integration. Continue independent implementation without intermediate approval; preserve all safety and evidence gates. The handover snapshot hash identifies the original R2-offline archive, not this repackaged handover bundle.
