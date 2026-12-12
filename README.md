# DeadlineLab

[![QNX timing](https://github.com/othnielObasi/deadlinelab/actions/workflows/qnx-timing.yml/badge.svg)](https://github.com/othnielObasi/deadlinelab/actions/workflows/qnx-timing.yml)

**Your tests check *what* your software does. DeadlineLab checks *when*.**

DeadlineLab is a crash-test lab for real-time software on QNX 8.0. It captures a rare timing failure once, replays it on demand, shrinks it to the few events that cause it, and accepts a fix only when replayed evidence proves it.

**Pipeline:** record → replay → shrink → propose → prove → lock.

> **Status: runs on QNX 8.0 (QEMU target).** Building with `qcc`, recording (with or without rebuilding your programs), deadline measurement, replay of the e-stop scenario, shrinking a late stop down to its causes, an AI diagnostician that proposes fixes, the evidence gate that accepts a fix only on replays, and a lock that replays the fixed failure on every push in CI have run on a QNX 8.0 target. A second system, an ADAS pipeline written without any DeadlineLab code, was measured from outside and gave the same late-frame count as its own brake ECU. QNX's own `dd`, unmodified, was recorded reading the disk driver and writing a serial port, with every call timed and named by its device. The results are [below](#measured-on-qnx-80). Replay for any system comes next: [the design](docs/NEXT-REPLAY-ANY-SYSTEM.md). Every measured number in this repository comes from a QNX 8.0 target and names its evidence file.

## How you use it

DeadlineLab is a tool you run beside your QNX system, not a service or a library to build against. It has three parts, joined by plain files and exit codes:

| Part | Runs on | What it does | Command |
| --- | --- | --- | --- |
| Recorder (`dlab-recorder`, `libdlab_preload.so`) | the QNX 8.0 target | records every message between your programs, and every `read`, `write` and `devctl` to a driver, with no code changes | `sh dlab-record.sh -o run.dlr -- ./start-my-system.sh` |
| `dlab` | your computer or CI (Python 3.11+, `make host`) | times every response against its budget; replays, shrinks, proposes, proves and locks | `dlab deadlines deadlines.toml run.dlr -o runs` |
| Dashboard and report | a browser | the live dashboard, or one HTML file to share that makes no network requests | `dlab serve --dir runs` · `dlab report runs/results-*.jsonl -o report.html` |

What connects them: `.dlr` recordings, a `deadlines.toml` of a few lines, JSON results, and exit codes (`dlab deadlines` exits with 3 when a response is late; `dlab lock-check` exits with 1 when a locked fix no longer holds). For a program that cannot be preloaded (linked statically), or to mark an event inside one program, there is one C header, `dlab_ipc.h`.

| Use case | How | Works on |
| --- | --- | --- |
| Find the rare late response in a soak test | Record the soak test, then `dlab deadlines`: every response over its budget, with its time | Any QNX 8.0 system |
| Fail CI on a timing regression | Record in the CI job; `dlab deadlines` exits with 3 when a response is late ([recipe](docs/YOUR-SYSTEM.md#6-fail-ci-on-a-late-response)) | Any QNX 8.0 system |
| Time your drivers | Every `read`, `write` and `devctl`, timed and named by its device, such as `read /dev/hd0` | Any QNX 8.0 system |
| Prove a fix before it ships | Replay the recorded failure with and without the fix, accept it only when the replays agree, then lock it as a test CI replays on every push | The e-stop scenario today; any system is [next](docs/NEXT-REPLAY-ANY-SYSTEM.md) |
| Evidence for a safety case or a review | Every number names its evidence file and `make check` recomputes each verdict; one HTML report for an isolated lab | Any QNX 8.0 system |

New to it? [The 35-minute codelab](docs/CODELAB.md) records QNX's own `dd` and a four-program pipeline on a QNX target, step by step, with the output you should see. On your own system: [docs/YOUR-SYSTEM.md](docs/YOUR-SYSTEM.md).

## The one story

A robot arm must stop within 5 ms of an emergency signal. The arm in this repository has a timing bug built in on purpose, so there is a known answer to check DeadlineLab against. The controller logs each stop to a log server that runs at a fixed low priority (10). A CPU burst at priority 30 sometimes holds that log server up while the controller waits for it. That is a priority inversion, and the stop arrives late.

| Without DeadlineLab | With DeadlineLab |
| --- | --- |
| A late stop happens once in thousands of runs | The same late stop happens |
| Engineers re-run tests, hoping to see it again | It was recorded and replays on demand |
| They study logs and guess at the cause | It is shrunk to the few events that cause it |
| They try a fix; a passing run may be luck | The fix is replayed 1,000 times and accepted on the numbers |
| The bug can quietly return later | It is locked in as a regression test |

## What it showed on QNX 8.0

| Step | Result | Evidence |
| --- | --- | --- |
| Measure | 19 of 10,000 stops late, worst 6,992.8 µs | [results-fixed-norecord.jsonl](evidence/results-fixed-norecord.jsonl) |
| Replay | *Reproduced*: one recorded late stop came back in 100 of 100 replays | [results-replay-fixed.jsonl](evidence/results-replay-fixed.jsonl) |
| Shrink | *Minimal cause confirmed*: of 14 recorded events, the two planted causes, the priority-30 burst and the controller's blocking call to the log server. Shrink was not told the answer; it found them in 26 experiments on the target | [minimal-fixed.json](evidence/minimal-fixed.json) |
| Prove | *Fix accepted*: sending the stop command before logging. Late in 1,000 of 1,000 replays before, 0 of 1,000 after | [gate-fix-log-after-stop.json](evidence/gate-fix-log-after-stop.json) |
| Reject | *Unconfirmed*: raising the controller's priority, the fix that looks obvious. Still late in 1,000 of 1,000 | [gate-fix-controller-up.json](evidence/gate-fix-controller-up.json) |
| Lock | Holds on the committed build (0 of 200 replays late) and fails on a build broken on purpose (200 of 200 late). Replayed in CI on every push | [lock-trial1839-log-after-stop/](evidence/lock-trial1839-log-after-stop) |
| A second system | An [ADAS pipeline](examples/adas-pipeline/README.md) with a different planted bug and no DeadlineLab code, recorded from outside: 43 of 900 frames late, the same count its brake ECU kept itself | [adas/bug/](evidence/adas/bug) |
| Real drivers | [QNX's own `dd`](examples/posix-io/README.md), unmodified: 2,000 reads from the disk driver timed one by one, 3 over 1 ms, worst 4,497.0 µs; each call named by its device. `dd`'s own clock agrees with the recording | [io/](evidence/io) |

All on a QNX 8.0 target in QEMU with KVM. Every row in full, with trial counts and overheads: [Measured on QNX 8.0](#measured-on-qnx-80).

## Check the claims yourself

On any computer, with no QNX needed:

```sh
make check
```

This recomputes every verdict above from the raw files measured on QNX: the evidence gate's replays, the shrink experiments, the locks, the ADAS counts against the brake ECU's, and `dd`'s timings against its own clock. It fails if any file claims more than its evidence shows.

On a QNX 8.0 target, to replay the failure and its fix (about 20 seconds). Build with `make target`, then copy `target/bin/x86_64/*`, `scripts/run-estop.sh`, `scripts/replay-estop.sh`, `scripts/lock-check.sh` and `locks/*.plan.txt` to `/tmp/dlab-bin/` on the target. As root on the target:

```sh
cd /tmp/dlab-bin && sh lock-check.sh trial1839-log-after-stop.plan.txt log-after-stop
```

Without the fix, the recorded stop is late in 20 of 20 replays; with it, in 0 of 200. CI does all of this on every push: [scripts/ci-qnx-lock.sh](scripts/ci-qnx-lock.sh).

## Try it on your own system

No code changes and no rebuild. It records the messages between your programs, and every `read`, `write` and `devctl` they make to a driver, named by its device.

Put it on the target once (an ordinary SSH user is enough; it ends with a self-test on the target):

```sh
make target && scripts/target-install.sh -i ~/.ssh/my-key qnxuser@my-target
```

On the target, record your program, or the script that starts your system:

```sh
sh /tmp/dlab-bin/dlab-record.sh -o /tmp/run.dlr -- ./your-program
```

On your computer:

```sh
dlab deadlines --suggest run.dlr                 # what talks to what, and how often
dlab deadlines deadlines.toml run.dlr -o runs    # every response timed against its budget
dlab report runs/results-*.jsonl -o report.html  # one file to share: no server, no network
```

`deadlines.toml` names where a response starts, where it ends and its budget: a few lines, shown in [docs/YOUR-SYSTEM.md](docs/YOUR-SYSTEM.md).

## Why it matters

Robots, vehicles, medical devices and factory controllers run on QNX because they must respond in time, not only correctly. Their timing failures are the hardest bugs to work on: rare, gone when someone looks for them, and a passing test run says nothing about the next one. They tend to surface late, in long soak tests or in the field, and fixing one usually means guessing at the cause and hoping.

DeadlineLab turns a timing failure into a bug like any other: one you can see, reproduce, cut down, fix and keep fixed. Three things about QNX make that possible, and each is measured here:

- **One place to watch the whole system.** QNX programs work together by passing messages through the kernel, so recording at that one point sees every program's timing with no code changes and no rebuild. Two systems recorded from outside: 120,032 events from the e-stop programs and 15,044 per run from the ADAS pipeline, none dropped.
- **A system that does what it was told, when it was told.** Fixed priorities and high-resolution timers let a replay make the recorded failure happen again: late in 100 of 100 replays. That is what lets a fix be proven instead of hoped for: the accepted fix took the same failure from 1,000 of 1,000 replays late to 0 of 1,000.
- **It carries over to a different system.** The [ADAS pipeline](examples/adas-pipeline/README.md) is a different domain, with a different bug (a short urgent request stuck behind a long one, not priority inversion) and different QNX calls (multi-part messages, `MsgError`, `name_attach`). Measured from outside, DeadlineLab counted 43 of 900 frames late, exactly what the brake ECU counted itself, and a second deadline on one hop showed where the time went: every late frame's map query had waited behind a map-tile update.

Who it is for:

- **Engineers with deadlines on QNX** (robotics, automotive, medical, industrial): run your usual soak test with the recorder on, and get every late response with its time, not a feeling.
- **Teams who must show evidence for timing**, as safety cases under standards such as ISO 26262 or IEC 61508 ask: every number here names its evidence file, and the release check recomputes each verdict from the raw replays.
- **CI**: a fixed timing bug becomes a regression test replayed on a real QNX target on every push. The lock in this repository fails when the fix is broken: late in 200 of 200 replays.
- **Isolated labs**: the report is one HTML file that makes no network requests, and nothing leaves the machine unless you run `dlab propose`.

Not yet done: replay for any system (it works for the e-stop scenario today; [the design](docs/NEXT-REPLAY-ANY-SYSTEM.md)), and measurement on hardware rather than QEMU.

## Measured on QNX 8.0

The e-stop scenario, and the ADAS pipeline as a second system, on a QNX 8.0 target in QEMU with KVM, 2 vCPUs, on an Intel Xeon E3-1230 v3 host ([evidence/target.txt](evidence/target.txt)). E-stop deadline 5,000 µs; 10,000 trials per run, 100 per replay.

| What | Result | Evidence |
| --- | --- | --- |
| Build | Seven programs and `libdlab_preload.so` built with `qcc`, no errors | [qnx-build.log](evidence/qnx-build.log) |
| Log server at fixed low priority, unrecorded | 19 of 10,000 stops late; p99 769.9 µs, worst 6,992.8 µs | [results-fixed-norecord.jsonl](evidence/results-fixed-norecord.jsonl) |
| QNX default client-driven priority, unrecorded | 0 of 10,000 late; p99 613.2 µs, worst 872.5 µs. A live comparison: *Unconfirmed* | [results-inherit.jsonl](evidence/results-inherit.jsonl) |
| Recording, wrappers built in | 130,012 events, none dropped; 30 of 10,000 stops late in that run | [recording-fixed.dlr](evidence/recording-fixed.dlr), [results-fixed.jsonl](evidence/results-fixed.jsonl) |
| Recording overhead | Median 563.6 → 575.4 µs, p99 769.9 → 1,410.2 µs (unrecorded run against recorded run) | the two files above |
| Replay of a late stop (trial 1839, one CPU burst) | *Reproduced*: late in 100 of 100 replays | [plan.txt](evidence/plan.txt), [results-replay-fixed.jsonl](evidence/results-replay-fixed.jsonl) |
| The same replay, client-driven priority | 0 of 100 late; worst 604.0 µs. *Unconfirmed* until the evidence gate | [results-replay-inherit.jsonl](evidence/results-replay-inherit.jsonl) |
| Replay of the worst late stop (trial 81), which no recorded burst overlapped | *Unconfirmed*: late in 0 of 100 replays, so something the recording does not capture made it late | [plan-trial81.txt](evidence/plan-trial81.txt), [results-replay-fixed-trial81.jsonl](evidence/results-replay-fixed-trial81.jsonl) |
| Recording unmodified programs (`LD_PRELOAD`) | 120,032 events, none dropped; `dlab deadlines` found the same 27 late stops as the actuator's own results | [preload-run.dlr](evidence/preload-run.dlr), [results-preload-estop.jsonl](evidence/results-preload-estop.jsonl), [results-preload-fixed.jsonl](evidence/results-preload-fixed.jsonl) |
| Shrink: the late stop cut down to its causes | *Minimal cause confirmed*: 2 causes out of 14 recorded events. The 6 ms priority-30 burst (without it, on time in 10 of 10 replays) and the controller's blocking call to the fixed-priority log server (with either accepted fix, on time in 10 of 10). Margins: a 4,600 µs burst is reliably late (10 of 10), a 4,500 µs one leaves the stop on time (0 of 10); a full-length burst is reliably late only when it starts between 1,441 µs before and 209 µs after the signal, with mixed results at the edges | [minimal-fixed.json](evidence/minimal-fixed.json), [margin-fixed.json](evidence/margin-fixed.json), all 26 experiments in [shrink-trial1839/](evidence/shrink-trial1839) |
| AI diagnostician (OpenAI `gpt-6-luna`) on trial 1839 | Found the controller's log call waiting until 6,074.4 µs for the log server (48.7 µs in a typical stop) behind the priority-30 burst; ranked "send the stop command before logging" first and rejected raising the controller's priority. A hypothesis, not a verdict | [proposal.json](evidence/proposal.json), and exactly what was sent: [proposal-request.json](evidence/proposal-request.json) |
| Evidence gate: the AI's fix, stop command before logging | *Fix accepted*: late in 1,000 of 1,000 interleaved replays before, 0 of 1,000 after; 0 of 200 with the fix alone | [gate-fix-log-after-stop.json](evidence/gate-fix-log-after-stop.json), [gate-log-after-stop/](evidence/gate-log-after-stop) |
| Evidence gate: priority inheritance; priority ceiling | *Fix accepted*, each: 1,000 of 1,000 before, 0 of 1,000 after; 0 of 200 alone | [gate-fix-inherit.json](evidence/gate-fix-inherit.json), [gate-fix-ceiling.json](evidence/gate-fix-ceiling.json) |
| Evidence gate: raising the controller's priority | *Unconfirmed*: late in 1,000 of 1,000 before and 1,000 of 1,000 after; 200 of 200 alone | [gate-fix-controller-up.json](evidence/gate-fix-controller-up.json) |
| Lock: the AI's accepted fix as a regression test | Passes on the committed build: late in 0 of 200 replays with the fix, 20 of 20 without it. Fails on a controller deliberately broken to log first again: late in 200 of 200 | [locks/](locks), [lock-trial1839-log-after-stop/](evidence/lock-trial1839-log-after-stop) |
| Replay timing | On ordinary 1 ms-tick timers, 4 of the 56 replay runs that should have reproduced came out entirely on time: the burst, recorded 59 µs after the signal, sometimes woke a whole tick late. With QNX high-resolution timers, 56 of 56 reproduced; latest stop-signal wake-up 334 µs | [tick-1ms/](evidence/tick-1ms), the `wakeups-*.jsonl` in each gate folder |
| A second system: the [ADAS pipeline](examples/adas-pipeline/README.md), six programs with no DeadlineLab code, recorded from outside | 15,044 events, none dropped. 43 of 900 frames over their 10 ms budget, worst 19,468.6 µs: the same count as the brake ECU's own. 61 of 900 map queries waited over 1 ms (up to 14,986.9 µs) behind map-tile updates, and those waits explain every late frame | [adas/bug/](evidence/adas/bug) |
| The same, map-server given a second thread | 0 of 900 frames late, worst 4,713.5 µs; the brake ECU agrees. Longest map-query wait 210.3 µs. A live comparison: *Unconfirmed* | [adas/fix/](evidence/adas/fix) |
| I/O to real drivers: [QNX's own `dd`](examples/posix-io/README.md), unmodified, reading the disk (`/dev/hd0`) and writing a serial port (`/dev/ser1`) | 8,670 events, none dropped, each read and write named by its device. Disk reads: 3 of 2,000 over 1 ms; typical 12.8 µs, slowest 1% 489.8 µs, worst 4,497.0 µs. Serial writes of 64 bytes: typical 1,764.3 µs, worst 3,015.9 µs. `dd` reports 0.093 s and 0.194 s for the two copies; the recorded spans of its I/O are 92.2 ms and 193.7 ms | [io/](evidence/io) |

## What runs where

| Part | Runs on | Language |
| --- | --- | --- |
| E-stop workload: `estop-sensor`, `estop-controller`, `estop-actuator`, `log-server` | QNX 8.0 target | C, built with `qcc` |
| Fault injector: `dlab-fault` | QNX 8.0 target | C |
| ADAS example: `camera`, `perception`, `planner`, `map-server`, `hmi`, `brake-ecu` (no DeadlineLab code) | QNX 8.0 target | C, built with `qcc` |
| Recording library `libdlab_ipc`, preload library `libdlab_preload.so`, and `dlab-recorder` | QNX 8.0 target | C |
| Replayer: `dlab-replay`; evidence gate and lock runners: `scripts/gate-estop.sh`, `scripts/lock-check.sh` | QNX 8.0 target | C, `sh` |
| `dlab` CLI: `doctor`, `deadlines`, `analyze`, `compare`, `report`, `serve`, `replay-plan`, `fidelity`, `inspect-recording`, `shrink`, `propose`, `gate`, `lock`, `lock-check` | Host (Linux, macOS, Windows) | Python 3.11+ |
| CI: `.github/workflows/qnx-timing.yml` (`make check`, then every lock replayed via `scripts/ci-qnx-lock.sh`) | GitHub Actions, on a self-hosted runner with QNX SDP 8.0 and a QNX target | YAML, `bash` |
| AI diagnostician (`dlab propose`): Claude or OpenAI, answers limited to the fix catalogue | Host; the only part that makes a network request, and only when asked | Python |
| Dashboard: `dashboard/index.html` | Any browser; served live by `dlab serve` | One self-contained HTML file |

## Quick start

Requirements: QNX SDP 8.0 (free via QNX Everywhere), a QEMU x86_64 target or Raspberry Pi 5, Python 3.11+.

```sh
source ~/qnx800/qnxsdp-env.sh      # adjust to your SDP install path
make host                          # install the dlab CLI
dlab doctor                        # check the environment
make target                        # build target binaries with qcc
make test                          # C unit tests (Linux) and host test suite
make check                         # every production gate; see AGENTS.md
```

Then follow [docs/YOUR-SYSTEM.md](docs/YOUR-SYSTEM.md) to measure your own system, or the e-stop scenario in [docs/PHASE1.md](docs/PHASE1.md) and [docs/PHASE2.md](docs/PHASE2.md) to record a late stop and replay it on demand, and [docs/PHASE3.md](docs/PHASE3.md) to have a fix proposed and proven.

To see results in the dashboard, copy the target's files into `runs/` and run:

```sh
dlab serve --dir runs              # open http://127.0.0.1:8765/
```

The app is one self-contained HTML file with no external requests, so it also works on isolated lab networks. Served by `dlab serve` it runs in production mode: live data only, never demo data, and a strict security policy. Opened directly, it shows clearly labelled synthetic demo data, and its **Load files** button reads result files with no server at all. Formats, endpoints and production behaviour: [docs/DASHBOARD.md](docs/DASHBOARD.md).

- **QNX version:** QNX SDP 8.0
- **Target:** QEMU x86_64 (primary); Raspberry Pi 5 / aarch64le supported by the Makefile
- **Toolchain:** `qcc -Vgcc_ntox86_64` (or `-Vgcc_ntoaarch64le`)

## How it uses QNX

| QNX mechanism | Where |
| --- | --- |
| `ChannelCreate`, `ConnectAttach` | Service setup: `target/include/dlab_common.h` (`dlab_publish`, `dlab_connect`) |
| `MsgSend`, `MsgReceive`, `MsgReply`, `MsgError`, `MsgSendPulse`, `MsgReceivePulse`; multi-part `MsgSendv`, `MsgSendvs`, `MsgSendsv`, `MsgReceivev`, `MsgReplyv` (`iov_t`, `SETIOV`) | Whole control path; wrapped for recording in `target/libdlab_ipc/dlab_ipc.c`, and interposed for unmodified programs in `target/libdlab_preload/dlab_preload.c` |
| `name_attach`, `name_open`, two threads receiving on one channel | The ADAS example's services, and its fix: `examples/adas-pipeline/` |
| I/O messages (`_IO_READ`, `_IO_WRITE`, `_IO_DEVCTL`, `sys/iomsg.h`) sent by the C library through `MsgSend`; `open`, `openat` | Each `read`, `write` and `devctl` to a driver recorded and named by its device: `dlab_rec_open` in `target/libdlab_ipc/dlab_ipc.c`, `open`/`openat` in `target/libdlab_preload/dlab_preload.c`, `pair = "call"` in `host/dlab/deadlines.py` |
| `_NTO_CHF_FIXED_PRIORITY` vs client-driven priority | Priority-inversion scenario: `target/workload/log-server/log-server.c` |
| `ClockCycles`, system page `qtime->cycles_per_sec` | Response-time measurement: `dlab_now`, `dlab_cycles_to_us` |
| `ThreadCtl(_NTO_TCTL_RUNMASK)` | CPU pinning: `dlab_pin_cpu` |
| `pthread_setschedparam` (`SCHED_FIFO`) | Priorities for every component: `dlab_set_priority` |
| `clock_nanosleep(TIMER_ABSTIME)` | Drift-free periodic release: sensor and fault injector |
| High-resolution timers: `timer_create`, `timer_settime(TIMER_TOLERANCE)` below one tick, pulses (`SIGEV_PULSE_INIT`, `MsgReceivePulse`) on a `_NTO_CHF_FIXED_PRIORITY` channel; `ClockPeriod` to read the tick | Replay wake-ups that land where the recording says, not on the 1 ms tick: `target/dlab-replay/dlab-replay.c` |
| QNX dynamic linker: `LD_PRELOAD`, `dlsym(RTLD_NEXT)` | Recording unmodified programs: `target/libdlab_preload/dlab_preload.c` |
| POSIX shared memory (`shm_open`, `/dev/shmem`) | Lock-free per-program recording buffers, and `--all` discovery: `target/libdlab_ipc/dlab_ring.c`, `target/dlab-recorder/dlab-recorder.c` |

## Honesty rules

- Every result carries one verdict label: *Reproduced*, *Minimal cause confirmed*, *Fix accepted*, *Bounded by analysis*, *Partial* or *Unconfirmed*.
- Live before/after comparisons are always *Unconfirmed* until replay exists.
- Every number states where it was measured, how many trials, and with what overhead.
- Results files not produced on a QNX target are flagged by the CLI and are never reported.
- An AI diagnosis is a hypothesis, labelled as such. Only the evidence gate's replays give *Fix accepted*, and the release check recomputes every gate verdict from its replay files.

## For contributors and coding agents

[AGENTS.md](AGENTS.md) sets the rules and the production gates. `make check` runs every gate a machine can check; `make check-release` must pass before submission. QNX results go in [evidence/](evidence/README.md).

## Licence

Apache-2.0. See [LICENSE](LICENSE).
