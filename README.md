# DeadlineLab

**Your tests check *what* your software does. DeadlineLab checks *when*.**

[![QNX timing](https://github.com/othnielObasi/deadlinelab/actions/workflows/qnx-timing.yml/badge.svg)](https://github.com/othnielObasi/deadlinelab/actions/workflows/qnx-timing.yml)

DeadlineLab is a crash-test lab for real-time software on QNX 8.0. It records a rare late response with no code changes, replays it on demand, cuts it down to the events that cause it, and accepts a fix only when replays on the target prove it.

**[Live dashboard](https://deadlinelab.151-115-99-165.sslip.io)** · **[Codelab](docs/CODELAB.md)** · **[Use it on your system](docs/YOUR-SYSTEM.md)** · **[All results](docs/RESULTS.md)** · **[How it uses QNX](#how-it-uses-qnx)**

[![The DeadlineLab overview: 100 of 100 replays brought a recorded late stop back, 2 of 14 recorded events were its cause, the fix took late replays from 1,000 to 0, and a second system's count matched its own, 43 = 43. Below, the recorded stop arriving 1.62 ms past its 5 ms deadline.](docs/img/overview.png)](https://deadlinelab.151-115-99-165.sslip.io)

> **Status: runs on QNX 8.0 (QEMU target).** All six steps, record → replay → shrink → propose → prove → lock, have run on a QNX 8.0 target, and CI replays the locked fix there on every push. Recording and measuring work on any QNX 8.0 system; replay for any system comes next ([the design](docs/NEXT-REPLAY-ANY-SYSTEM.md)). Every number here names its evidence file.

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

[![The lab: every stop of a recorded run on QNX, the late ones in red past the 5 ms deadline, and any one replayed.](docs/img/lab.png)](https://deadlinelab.151-115-99-165.sslip.io/#lab)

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

All on a QNX 8.0 target in QEMU with KVM ([setup](evidence/target.txt)). Every measurement in full, with trial counts and overheads: [docs/RESULTS.md](docs/RESULTS.md).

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

```sh
make check      # on any computer, no QNX needed
```

This recomputes every verdict above from the raw files measured on QNX, and fails if any file claims more than its evidence shows.

On a QNX 8.0 target, the locked failure replays in about 20 seconds: late in 20 of 20 replays without the fix, and in 0 of 200 with it. Build with `make target`, copy `target/bin/x86_64/*`, `scripts/run-estop.sh`, `scripts/replay-estop.sh`, `scripts/lock-check.sh` and `locks/*.plan.txt` to `/tmp/dlab-bin/`, then as root on the target:

```sh
cd /tmp/dlab-bin && sh lock-check.sh trial1839-log-after-stop.plan.txt log-after-stop
```

CI does the same on every push: [scripts/ci-qnx-lock.sh](scripts/ci-qnx-lock.sh).

## Get started

- **QNX version:** QNX SDP 8.0, free for non-commercial use through QNX Everywhere
- **Target:** a QNX 8.0 target in QEMU x86_64, where everything here was measured; the Makefile also builds for a Raspberry Pi 5 (aarch64le), not yet run on a board
- **Toolchain:** `qcc -Vgcc_ntox86_64` (or `-Vgcc_ntoaarch64le`), and Python 3.11+ for the `dlab` command

```sh
source ~/qnx800/qnxsdp-env.sh                                  # your QNX SDP 8.0 install
make target                                                    # the target programs, built with qcc
python3 -m venv .venv && . .venv/bin/activate && make host     # the dlab command
dlab doctor                                                    # checks your setup
scripts/target-install.sh -i ~/.ssh/my-key qnxuser@my-target   # onto the target, with a self-test
```

Then record on the target and measure on your computer:

```sh
sh /tmp/dlab-bin/dlab-record.sh -o /tmp/run.dlr -- ./your-program   # on the target, no code changes
dlab deadlines --suggest run.dlr                 # what talks to what, and how often
dlab deadlines deadlines.toml run.dlr -o runs    # every response timed against its budget
dlab serve --dir runs                            # the dashboard, at http://127.0.0.1:8765/
```

Step by step, with the output you should see: [the codelab](docs/CODELAB.md). Your own system: [docs/YOUR-SYSTEM.md](docs/YOUR-SYSTEM.md). The e-stop scenario end to end: [phase 1](docs/PHASE1.md), [phase 2](docs/PHASE2.md), [phase 3](docs/PHASE3.md). The dashboard: [docs/DASHBOARD.md](docs/DASHBOARD.md).

## Why it matters

Robots, vehicles, medical devices and factory controllers run on QNX because they must respond in time, not only correctly. Their timing failures are the hardest bugs to work on: rare, gone when someone looks, and a passing test run says nothing about the next one. DeadlineLab makes such a failure a bug like any other, one you can reproduce, fix and keep fixed. Three things about QNX make that possible:

- **One place to watch the whole system.** QNX programs cooperate by passing messages through the kernel, so recording at that one point sees every program's timing, with no code changes.
- **A system that does what it was told, when.** Fixed priorities and high-resolution timers let a replay bring a recorded failure back on demand, so a fix is proven on the failure itself instead of hoped for.
- **It carries over.** The [ADAS pipeline](examples/adas-pipeline/README.md) is a different domain with a different bug (a short urgent request stuck behind a long one) and different QNX calls (multi-part messages, `MsgError`, `name_attach`), measured from outside with the same tool.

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

## Under the hood

<details>
<summary><b>What runs where</b>: the programs on the target, the <code>dlab</code> command, CI, the AI diagnostician and the dashboard</summary>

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

</details>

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
