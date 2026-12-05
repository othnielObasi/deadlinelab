# DeadlineLab

**Your tests check *what* your software does. DeadlineLab checks *when*.**

DeadlineLab is a crash-test lab for real-time software on QNX 8.0. It captures a rare timing failure once, replays it on demand, shrinks it to the few events that cause it, and accepts a fix only when replayed evidence proves it.

**Pipeline:** record → replay → shrink → propose → prove → lock.

> **Status: written, not yet run on QNX.** Recording (with or without rebuilding your programs), deadline measurement for any system, replay of the e-stop scenario, the dashboard and shareable reports are written; their portable parts are tested on Linux. Minimization, the evidence gate and the AI agent come next. No results are published yet: every number in this repository will come from a real QNX 8.0 target.

## Try it on your own system

No code changes and no rebuild. On the target:

```sh
dlab-recorder --all --out /tmp/run.dlr &
LD_PRELOAD=/tmp/dlab-bin/libdlab_preload.so ./your-program &
```

On your computer:

```sh
dlab deadlines --suggest run.dlr                 # what talks to what, and how often
dlab deadlines deadlines.toml run.dlr -o runs    # every response timed against its budget
dlab report runs/results-*.jsonl -o report.html  # one file to share: no server, no network
```

`deadlines.toml` names where a response starts, where it ends and its budget: a few lines, shown in [docs/YOUR-SYSTEM.md](docs/YOUR-SYSTEM.md).

## The one story

A robot arm must stop within 5 ms of an emergency signal. Under rare interference, it occasionally stops late.

| Without DeadlineLab | With DeadlineLab |
| --- | --- |
| A late stop happens once in thousands of runs | The same late stop happens |
| Engineers re-run tests, hoping to see it again | It was recorded and replays on demand |
| They study logs and guess at the cause | It is shrunk to the few events that cause it |
| They try a fix; a passing run may be luck | The fix is replayed 1,000 times and accepted on the numbers |
| The bug can quietly return later | It is locked in as a regression test |

## What runs where

| Part | Runs on | Language |
| --- | --- | --- |
| E-stop workload: `estop-sensor`, `estop-controller`, `estop-actuator`, `log-server` | QNX 8.0 target | C, built with `qcc` |
| Fault injector: `dlab-fault` | QNX 8.0 target | C |
| Recording library `libdlab_ipc`, preload library `libdlab_preload.so`, and `dlab-recorder` | QNX 8.0 target | C |
| Replayer: `dlab-replay` | QNX 8.0 target | C |
| `dlab` CLI: `doctor`, `deadlines`, `analyze`, `compare`, `report`, `serve`, `replay-plan`, `fidelity`, `inspect-recording` | Host (Linux, macOS, Windows) | Python 3.11+ |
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

Then follow [docs/YOUR-SYSTEM.md](docs/YOUR-SYSTEM.md) to measure your own system, or the e-stop scenario in [docs/PHASE1.md](docs/PHASE1.md) and [docs/PHASE2.md](docs/PHASE2.md) to record a late stop and replay it on demand.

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
| `MsgSend`, `MsgReceive`, `MsgReply`, `MsgSendPulse` | Whole control path; wrapped for recording in `target/libdlab_ipc/dlab_ipc.c` |
| `_NTO_CHF_FIXED_PRIORITY` vs client-driven priority | Priority-inversion scenario: `target/workload/log-server/log-server.c` |
| `ClockCycles`, system page `qtime->cycles_per_sec` | Response-time measurement: `dlab_now`, `dlab_cycles_to_us` |
| `ThreadCtl(_NTO_TCTL_RUNMASK)` | CPU pinning: `dlab_pin_cpu` |
| `pthread_setschedparam` (`SCHED_FIFO`) | Priorities for every component: `dlab_set_priority` |
| `clock_nanosleep(TIMER_ABSTIME)` | Drift-free periodic release: sensor and fault injector |
| QNX dynamic linker: `LD_PRELOAD`, `dlsym(RTLD_NEXT)` | Recording unmodified programs: `target/libdlab_preload/dlab_preload.c` |
| POSIX shared memory (`shm_open`, `/dev/shmem`) | Lock-free per-program recording buffers, and `--all` discovery: `target/libdlab_ipc/dlab_ring.c`, `target/dlab-recorder/dlab-recorder.c` |

## Honesty rules

- Every result carries one verdict label: *Reproduced*, *Minimal cause confirmed*, *Fix accepted*, *Bounded by analysis*, *Partial* or *Unconfirmed*.
- Live before/after comparisons are always *Unconfirmed* until replay exists.
- Every number states where it was measured, how many trials, and with what overhead. QEMU timing is not hardware timing.
- Results files not produced on a QNX target are flagged by the CLI and are never reported.

## For contributors and coding agents

[AGENTS.md](AGENTS.md) sets the rules and the production gates. `make check` runs every gate a machine can check; `make check-release` must pass before submission. QNX results go in [evidence/](evidence/README.md).

## Licence

Apache-2.0. See [LICENSE](LICENSE).
