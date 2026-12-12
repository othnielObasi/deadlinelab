# DeadlineLab

[![QNX timing](https://github.com/othnielObasi/deadlinelab/actions/workflows/qnx-timing.yml/badge.svg)](https://github.com/othnielObasi/deadlinelab/actions/workflows/qnx-timing.yml)

**Your tests check *what* your software does. DeadlineLab checks *when*.**

DeadlineLab is a crash-test lab for real-time software on QNX 8.0. It captures a rare timing failure once, replays it on demand, shrinks it to the few events that cause it, and accepts a fix only when replayed evidence proves it.

**Pipeline:** record → replay → shrink → propose → prove → lock.

> **Status: runs on QNX 8.0 (QEMU target).** Building with `qcc`, recording (with or without rebuilding your programs), deadline measurement, replay of the e-stop scenario, shrinking a late stop down to its causes, an AI diagnostician that proposes fixes, the evidence gate that accepts a fix only on replays, and a lock that replays the fixed failure on every push in CI have run on a QNX 8.0 target. A second system, an ADAS pipeline written without any DeadlineLab code, was measured from outside and gave the same late-frame count as its own brake ECU. QNX's own `dd`, unmodified, was recorded reading the disk driver and writing a serial port, with every call timed and named by its device. The results are [below](#what-it-showed-on-qnx-80). Replay for any system comes next: [the design](docs/NEXT-REPLAY-ANY-SYSTEM.md). Every measured number in this repository comes from a QNX 8.0 target and names its evidence file.

## How you use it

DeadlineLab is a tool you run beside your QNX system, not a service or a library to build against. It has three parts, joined by plain files and exit codes:

| Part | Runs on | What it does |
| --- | --- | --- |
| **Recorder** (`dlab-recorder`, `libdlab_preload.so`) | the QNX 8.0 target | records every message between your programs, and every `read`, `write` and `devctl` to a driver, with no code changes |
| **`dlab`** | your computer or CI (Python 3.11+, `make host`) | times every response against its budget; replays, shrinks, proposes, proves and locks |
| **Dashboard and report** | a browser | the live dashboard, or one HTML file to share that makes no network requests |

```sh
sh dlab-record.sh -o run.dlr -- ./start-my-system.sh    # on the target: record, no code changes
dlab deadlines deadlines.toml run.dlr -o runs            # on your computer: time every response
dlab report runs/results-*.jsonl -o report.html          # one file to share (or: dlab serve --dir runs)
```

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

| Step | Result |
| --- | --- |
| **Measure** | 19 of 10,000 stops late, worst 6,992.8 µs · [evidence](evidence/results-fixed-norecord.jsonl) |
| **Replay** | *Reproduced*: one recorded late stop came back in 100 of 100 replays · [evidence](evidence/results-replay-fixed.jsonl) |
| **Shrink** | *Minimal cause confirmed*: of 14 recorded events, the two planted causes, the priority-30 burst and the controller's blocking call to the log server. Shrink was not told the answer; it found them in 26 experiments on the target · [evidence](evidence/minimal-fixed.json) |
| **Prove** | *Fix accepted*: sending the stop command before logging. Late in 1,000 of 1,000 replays before, 0 of 1,000 after · [evidence](evidence/gate-fix-log-after-stop.json) |
| **Reject** | *Unconfirmed*: raising the controller's priority, the fix that looks obvious. Still late in 1,000 of 1,000 · [evidence](evidence/gate-fix-controller-up.json) |
| **Lock** | Holds on the committed build (0 of 200 replays late) and fails on a build broken on purpose (200 of 200 late). Replayed in CI on every push · [evidence](evidence/lock-trial1839-log-after-stop) |
| **A second system** | An [ADAS pipeline](examples/adas-pipeline/README.md) with a different planted bug and no DeadlineLab code, recorded from outside: 43 of 900 frames late, the same count its brake ECU kept itself · [evidence](evidence/adas/bug) |
| **Real drivers** | [QNX's own `dd`](examples/posix-io/README.md), unmodified: 2,000 reads from the disk driver timed one by one, 3 over 1 ms, worst 4,497.0 µs; each call named by its device. `dd`'s own clock agrees with the recording · [evidence](evidence/io) |

All on a QNX 8.0 target in QEMU with KVM. Every measurement in full, with trial counts and overheads: [docs/RESULTS.md](docs/RESULTS.md).

## How we know it works

DeadlineLab was checked against answers it was not given, against counts the systems keep themselves, and against failures made on purpose:

| Check | Result |
| --- | --- |
| **A known answer.** The e-stop bug was planted on purpose; shrink was not told what it was | It named exactly the two planted events, out of 14 recorded, in 26 experiments on the target · [evidence](evidence/minimal-fixed.json) |
| **An independent count.** The ADAS brake ECU counts its own late frames | Recording from outside, DeadlineLab counted the same: 43 of 900, and 0 of 900 with the fix · [evidence](evidence/adas) |
| **A second independent count.** The e-stop actuator writes its own results | Recorded with `LD_PRELOAD`, DeadlineLab found the same 27 late stops · [evidence](evidence/results-preload-estop.jsonl) |
| **The program's own clock.** `dd` reports how long each copy took | 0.093 s and 0.194 s, against 92.2 ms and 193.7 ms recorded · [evidence](evidence/io) |
| **Faithful replay** | A recorded late stop came back in 100 of 100 replays, against a 95% target. On ordinary 1 ms timers 4 of 56 runs did not, which is why replays use QNX high-resolution timers · [evidence](evidence/tick-1ms) |
| **A wrong fix is turned down** | Raising the controller's priority stayed late in 1,000 of 1,000 replays: not accepted · [evidence](evidence/gate-fix-controller-up.json) |
| **A regression is caught** | The lock fails on a build broken on purpose: late in 200 of 200 replays · [evidence](evidence/lock-trial1839-log-after-stop) |
| **Its own cost** | Recording moved the median stop from 563.6 to 575.4 µs and the slowest 1% from 769.9 to 1,410.2 µs, so recorded and unrecorded runs are never compared as equals · [evidence](docs/RESULTS.md#the-e-stop-scenario) |
| **Recomputed, not trusted** | `make check` recomputes every verdict above from the raw files, alongside the unit tests; CI replays the lock on a QNX target on every push · [workflow](.github/workflows/qnx-timing.yml) |

Limits: every number comes from a QNX 8.0 target in QEMU, not hardware. Replay, shrink and the evidence gate run on the e-stop scenario so far; recording and measuring have run on two systems and on QNX's own `dd`.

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

Every measurement in full, grouped by scenario, with trial counts, overheads and the evidence file for each: [docs/RESULTS.md](docs/RESULTS.md). The setup: a QNX 8.0 target in QEMU with KVM, 2 vCPUs, on an Intel Xeon E3-1230 v3 host ([evidence/target.txt](evidence/target.txt)).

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
