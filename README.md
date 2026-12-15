# DeadlineLab

**Your tests check *what* your software does. DeadlineLab checks *when*.**

DeadlineLab records and evaluates the timing of real-time software on QNX 8.0. It helps engineers find late responses, investigate their causes and check proposed fixes against recorded evidence. It includes a target recorder, a host CLI, an offline HTML report and replay tools.

[![QNX timing](https://github.com/othnielObasi/deadlinelab/actions/workflows/qnx-timing.yml/badge.svg)](https://github.com/othnielObasi/deadlinelab/actions/workflows/qnx-timing.yml)

**[Codelab](docs/CODELAB.md)** · **[Use it on your system](docs/YOUR-SYSTEM.md)** · **[Live monitoring](docs/LIVE-MONITORING.md)** · **[Evaluation results](#what-it-showed-on-qnx-80)** · **[Live dashboard](https://deadlinelab.151-115-99-165.sslip.io)** · **[Documentation](#documentation)**

[![Historical DeadlineLab overview with recorded e-stop replay, reduction and fix results.](docs/img/overview.png)](https://deadlinelab.151-115-99-165.sslip.io)

*Historical overview capture of QNX 8.0 QEMU evidence. The stop animation illustrates recorded timing; it does not execute a target replay. See the evaluation below for the source files and scope.*

> **Status: runs on QNX 8.0 in QEMU.** The e-stop example has completed recording, replay, reduction, fix evaluation and regression locking. Recording and measurement support the QNX calls described below. Private stand-in replay has also been evaluated with the ADAS example; its gate remains **Unconfirmed**. General application replay is still under development. Physical hardware timing has not yet been measured.

## Why it matters

Robots, vehicles, medical devices and industrial controllers must respond on time as well as produce the right answer. Rare timing failures can disappear before engineers can investigate them. DeadlineLab helps teams inspect recorded QNX message flows and response times, and evaluate fixes for supported replay scenarios.

The e-stop example gives that workflow a known answer: a controller waits on a low-priority logging server while a CPU burst delays it. On QNX 8.0 in QEMU, DeadlineLab recorded a late stop, replayed it, reduced its contributing events, evaluated a fix and checked a regression lock. The results and their limitations are [below](#what-it-showed-on-qnx-80).

## How you use it

DeadlineLab runs alongside your QNX system. Its three parts use recordings, result files and exit codes:

| Part | Runs on | What it does |
| --- | --- | --- |
| **Recorder** (`dlab-recorder`, `libdlab_preload.so`) | QNX 8.0 target | Captures supported message and driver calls. Preload supports dynamically linked programs; other programs can use recording wrappers. |
| **`dlab`** | Your computer or CI | Measures configured responses against deadlines, inspects recordings and supports replay and locks for selected scenarios. |
| **Dashboard and report** | Browser | Explores recorded results and optional live monitoring; exports a self-contained HTML report for offline review. |

[![Historical DeadlineLab lab view showing a QNX e-stop run and its response times.](docs/img/lab.png)](https://deadlinelab.151-115-99-165.sslip.io/#lab)

*Historical lab capture of the recorded e-stop run. The stop animation illustrates recorded timing; current controls and labels may differ.*

| Use case | How | Scope |
| --- | --- | --- |
| Find a late response in a soak test | Record supported calls, then measure configured responses with `dlab deadlines`. | Supported QNX 8.0 applications |
| Fail CI on a timing regression | `dlab deadlines` exits with code 3 for a late or unanswered response. | Supported QNX 8.0 applications; see the [CI recipe](docs/YOUR-SYSTEM.md#6-fail-ci-on-a-late-response) |
| Time driver calls | Measure supported `read`, `write` and `devctl` calls, identifying devices where observed. | Supported QNX 8.0 applications |
| Evaluate and lock a fix | Run controlled replays before and after the change; lock a fix accepted by the evidence gate. | E-stop scenario; private stand-in replay is restricted to configured scenarios |
| Share evidence for review | Inspect the evidence files and export a self-contained HTML report. | Recorded and configured responses |

The [codelab](docs/CODELAB.md) walks through QNX's own `dd` and a four-program pipeline. The following steps show how to run DeadlineLab on your own system.

## Get started

### Prerequisites

- A QNX 8.0 target and QNX SDP 8.0 with `qcc`. The published target measurements use x86_64 QEMU with KVM; the build also supports Raspberry Pi 5 (`aarch64le`), which has not been tested on a physical board.
- A Bash-compatible development host with Python 3.11+, SSH access to the target and the QNX SDK environment configured. The quick start below builds for the evaluated x86_64 target using `qcc -Vgcc_ntox86_64`.
- A QNX target suitable for the workload. The recording wrapper creates a separate `DLAB_SESSION` namespace by default; explicitly named sessions must be unique among active recorders. The e-stop sample itself uses shared workload paths and must be run one instance at a time. Session lock files persist in `/tmp`; clean them only during quiescent maintenance when all recorders and producers are stopped and no recorder can start.

### Install and record

From the repository on the development host, source your SDK, build and install the tools. Replace the SDK path, SSH key and target address with your own:

```sh
source ~/qnx800/qnxsdp-env.sh
make target
python3 -m venv .venv
. .venv/bin/activate
make host
dlab doctor
scripts/target-install.sh -i ~/.ssh/my-key qnxuser@my-target
```

For an aarch64 build, use `make target QCC_VARIANT=gcc_ntoaarch64le ARCH=aarch64le` and pass `-a aarch64le` to the installer. The installer places the recorder, preload library and recording wrapper in `/tmp/dlab-bin` on the target and runs a self-test. On that target, record your dynamically linked program:

```sh
sh /tmp/dlab-bin/dlab-record.sh -o /tmp/my-run.dlr -- ./your-program
```

When component names are known, add `--components name1,name2` before `--` to require each listed component to join and record events. Then copy the recording back to the host, inspect it for completeness and explore the observed message flows:

```sh
scp -i ~/.ssh/my-key qnxuser@my-target:/tmp/my-run.dlr ./my-run.dlr
dlab inspect-recording my-run.dlr
dlab deadlines --suggest my-run.dlr
```

Define response pairs and budgets for your application in `deadlines.toml`, following [Use it on your system](docs/YOUR-SYSTEM.md#3-say-what-on-time-means). Then evaluate and view the results on the host:

```sh
dlab deadlines deadlines.toml my-run.dlr -o runs
dlab report runs/results-*.jsonl -o report.html
# Or open the interactive dashboard:
dlab serve --dir runs
```

For provisional run status and recent deadline observations while recording, see [live monitoring](docs/LIVE-MONITORING.md). It requires an explicit target recording and SSH relay; a live sample is not a final result.

`dlab deadlines` exits with code 3 for a late or unanswered response. It rejects incomplete recordings and missing captured bytes required for deadline matching before writing results. A complete discovery-mode recording does not prove that every intended producer joined. Use `inspect-recording` to diagnose loss and gaps; `deadlines --suggest` can display diagnostic flows but exits nonzero for incomplete input. For a guided QNX example with expected output, see the [codelab](docs/CODELAB.md).

## Capabilities and scope

| Capability | Current scope |
| --- | --- |
| Record and measure | Intercept supported QNX message-passing calls and driver I/O for dynamically linked programs; use recording wrappers for statically linked programs. Configure response pairs and budgets, and inspect loss and completeness before interpreting a run. |
| Analyze and report | Inspect recordings, compare measurements, produce a self-contained HTML report, or use the local dashboard. During recording, an optional SSH relay supplies provisional status, recent deadline statistics, response-time plots and latency distributions. |
| Reproduce and reduce | The e-stop workflow replays a recorded failure and reduces the scenario to contributing events. An isolated native executor supports multiple senders and application-specific private stand-ins, with fidelity checks for timing, requests, replies and observed state. |
| Evaluate and lock | The e-stop evidence gate has accepted fixes and produced a regression lock. Private stand-in experiments have interleaved gates and scenario locks; the ADAS gate is still Unconfirmed and has no accepted application-equivalence lock. |

The recorder captures up to 48 payload bytes by default. `DLAB_CAPTURE` can opt sends and explicitly sized `MsgReply`/`MsgReplyv` events into capture up to 1,024 bytes. Sender-side returned reply buffers remain limited to 48 bytes because their actual returned length is not available. Captured payloads may contain sensitive application data. Incomplete payloads, dropped events, unsupported calls and external state can limit replay or analysis. See [recording your system](docs/YOUR-SYSTEM.md), [private stand-ins](docs/continuity/STAND_IN_REPLAY.md) and [general replay status](docs/NEXT-REPLAY-ANY-SYSTEM.md) for requirements and limits. The isolated executor is built separately with `make -C target isolated-replay` and requires its own deployment and explicit private-stand-in authorization.

## What it showed on QNX 8.0

These results were measured on a QNX 8.0 QEMU target with KVM ([target setup](evidence/target.txt)). The e-stop and ADAS examples contain deliberately planted timing faults. The observations below describe those workloads and conditions; they do not establish timing on physical hardware or equivalence for other applications.

### E-stop: record, replay, reduce, evaluate and lock

The example requires a robot arm to stop within 5 ms. Its controller waits for a low-priority log server while a higher-priority CPU burst can delay that server.

| Step | Observed result | Evidence |
| --- | --- | --- |
| Measure | 19 of 10,000 stops were late; the worst was 6,992.8 µs. | [Measurement](evidence/results-fixed-norecord.jsonl) |
| Replay | The selected recorded late stop reproduced in 100 of 100 replays. | [Replays](evidence/results-replay-fixed.jsonl) |
| Reduce | The two planted causes were identified among 14 recorded events in 26 experiments of 10 replays each. Some boundary results were mixed. | [Reduction](evidence/minimal-fixed.json) |
| Evaluate a fix | Sending the stop before logging was **Fix accepted**: 1,000 of 1,000 baseline replays were late and 0 of 1,000 fixed replays were late. | [Gate](evidence/gate-fix-log-after-stop.json) |
| Evaluate another variant | Raising the controller priority remained late in 1,000 of 1,000 replays; the verdict was **Unconfirmed**. | [Gate](evidence/gate-fix-controller-up.json) |
| Lock the accepted fix | The fixed build had 0 of 200 late replays; a deliberately broken build had 200 of 200. | [Lock evidence](evidence/lock-trial1839-log-after-stop) |

Additional checks include agreement with the actuator's independent count of 27 late stops in a preload-recorded run, and a timer comparison in which 4 of 56 ordinary 1 ms-timer replay runs did not reproduce, compared with 56 of 56 using high-resolution timers. In one unrecorded and one recorded run, median response time was 563.6 and 575.4 µs, and p99 was 769.9 and 1,410.2 µs, respectively. These are observations from two runs, not a general overhead estimate. [Detailed results and evidence](docs/RESULTS.md#the-e-stop-scenario)

### ADAS recording and driver I/O

The historical [ADAS pipeline](examples/adas-pipeline/README.md) recording found 43 of 900 brake frames late with one map-server worker and 0 of 900 with two workers, matching the brake ECU's own counts. This live comparison is **Unconfirmed**. [ADAS evidence](evidence/adas)

For unmodified QNX `dd` on the QEMU target, 3 of 2,000 disk-driver reads exceeded 1 ms; the worst was 4,497.0 µs. The device was emulated. The program's reported copy times were consistent with the recorded I/O spans. [Driver evidence](evidence/io) · [Full results](docs/RESULTS.md)

### ADAS private replay evaluation

A separate QNX QEMU recording again observed 43 late brake frames in 900 with one map-server worker and 0 in 900 with two. [One-worker recording](evidence/adas-replay/bug/adas.dlr) · [Two-worker recording](evidence/adas-replay/fix/adas.dlr)

For a captured HMI tile request and planner query, the real map server and a private stand-in matched request and response bytes, status and observed handler counts in both worker configurations. Measured durations and relative input timing differed by no more than 500 µs. Application handler counts came from recorder events; stand-in counts came from instrumentation. [One-worker comparison](evidence/adas-replay/actual-same-input-1/same-input-equivalence.json) · [Two-worker comparison](evidence/adas-replay/actual-same-input-2/same-input-equivalence.json)

In ten interleaved QEMU blocks, the stand-in query missed its 1 ms deadline in **997 of 1,000** one-worker trials and **0 of 1,000** two-worker trials. None of 200 two-worker solo trials missed. The numerical stages passed, but the gate remains **Unconfirmed**: those selected comparisons do not establish broader application equivalence. [Gate result](evidence/adas-replay/gate/gate.json) · [Trial evidence](evidence/adas-replay/gate/evidence/)

## How we know it works

The examples were checked against planted faults, counts kept by the applications and a deliberately broken fix:

| Check | Observed result |
| --- | --- |
| **Known answer** | Reduction identified the two planted e-stop causes among 14 events in 26 experiments; some boundary results were mixed. [Reduction evidence](evidence/minimal-fixed.json) |
| **Independent application counts** | The ADAS brake ECU and DeadlineLab both counted 43 late frames out of 900; in a separate preload-recorded e-stop run, the actuator and DeadlineLab both counted 27 late stops. [ADAS evidence](evidence/adas) · [E-stop evidence](evidence/results-preload-estop.jsonl) |
| **Program's own clock** | QNX `dd` reported 0.093 s and 0.194 s for two copies; the recorded I/O spans were 92.2 ms and 193.7 ms. [Driver evidence](evidence/io) |
| **Replay and fix checks** | A selected late stop recurred in 100 of 100 replays. The accepted log-after-stop fix was late in 0 of 1,000 interleaved replays, versus 1,000 of 1,000 before it. [Replay evidence](evidence/results-replay-fixed.jsonl) · [Fix gate](evidence/gate-fix-log-after-stop.json) |
| **Regression caught** | The lock recorded 0 of 200 late replays with the fix and 200 of 200 with a deliberately broken build. [Lock evidence](evidence/lock-trial1839-log-after-stop) |
| **Recording cost** | In one unrecorded and one recorded run, median response time was 563.6 and 575.4 µs and p99 was 769.9 and 1,410.2 µs. This pair is not a general overhead estimate. [Results](docs/RESULTS.md#the-e-stop-scenario) |

The measurements above come from QNX 8.0 in QEMU, not physical hardware. The complete accepted-fix workflow was evaluated for the e-stop example; the ADAS private stand-in gate remains Unconfirmed.

## Verify results and run checks

On a Linux host with the required build and Python tools, run:

```sh
make check
```

The checks include tests and verification of the committed QNX evidence; the QNX SDK is not required for this host check. `make check` can report pending manual checks. `make check-release` treats pending checks as failures. See the [verification guide](docs/VERIFICATION.md) for the checks and manual review.

To exercise the e-stop lock on a QNX target, build with `make target`, copy `target/bin/x86_64/*`, `scripts/run-estop.sh`, `scripts/replay-estop.sh`, `scripts/lock-check.sh` and `locks/*.plan.txt` to `/tmp/dlab-bin/`, then run as root:

```sh
cd /tmp/dlab-bin && sh lock-check.sh trial1839-log-after-stop.plan.txt log-after-stop
```

The [QNX timing workflow](.github/workflows/qnx-timing.yml) is configured for pushes to `main` and manual runs on a self-hosted QNX runner. It runs `make check`, the e-stop lock and scenario-lock checks; scenario locks require supplied scenario evidence when present. Workflow configuration alone does not establish that a particular run passed.

## Honesty rules

- Identify the evidence and conditions behind a result, including measured recording overhead where available.
- Treat live before-and-after measurements and AI-generated diagnoses as hypotheses until supported by the appropriate evidence gate.
- Distinguish QNX target measurements from host or stub tests. A QEMU result is not a physical hardware timing result.
- A private stand-in's fidelity to its configured model does not by itself establish equivalence to the original application. Missing or mismatched evidence must not be accepted as proof of equivalence.

## How it uses QNX

| QNX mechanism | Use in DeadlineLab |
| --- | --- |
| `ChannelCreate`, `ConnectAttach`, `name_attach`, `name_open` | Connections and services in the workloads and ADAS example. |
| `MsgSend`, `MsgReceive`, `MsgReply`, `MsgError`, pulses and multi-part message calls | Recorded message flows, using wrappers in `target/libdlab_ipc/dlab_ipc.c` or interposition in `target/libdlab_preload/dlab_preload.c`. |
| `_IO_READ`, `_IO_WRITE`, `_IO_DEVCTL`, `open`, `openat` | Supported driver I/O observation and device identification. |
| `_NTO_CHF_FIXED_PRIORITY`, `pthread_setschedparam`, `ThreadCtl` | Priority-inversion workloads, scheduling and CPU pinning. |
| `ClockCycles`, `clock_nanosleep`, high-resolution timers and pulses | Timing, periodic releases and replay wake-ups. |
| `LD_PRELOAD`, `dlsym`, POSIX shared memory | Recording dynamically linked programs and collecting per-program ring buffers. |

## Repository layout

| Path | Contents |
| --- | --- |
| `host/` | Python CLI, analysis and host tests |
| `target/` | QNX recorder, replay tools, workloads and native tests |
| `dashboard/` | Browser dashboard source |
| `examples/` | Example applications and deadline definitions |
| `scripts/` | Build, target and verification scripts |
| `evidence/` | Recorded results, target context and verification evidence |
| `locks/` | Regression-lock definitions |
| `docs/` | User guides and results; `docs/continuity/` includes historical records and the private stand-in guide |

## Documentation

- [Codelab](docs/CODELAB.md) and [use on your system](docs/YOUR-SYSTEM.md): setup, recording and deadline definitions.
- [Verification guide](docs/VERIFICATION.md): host checks, QNX evidence and release review.
- [Evaluation results](docs/RESULTS.md) and [evidence index](evidence/README.md): measurements, conditions and raw files.
- [Private stand-in replay](docs/continuity/STAND_IN_REPLAY.md) and [general replay status](docs/NEXT-REPLAY-ANY-SYSTEM.md): executor, fidelity checks and remaining scope.
- [E-stop phases 1](docs/PHASE1.md), [2](docs/PHASE2.md) and [3](docs/PHASE3.md): the scenario workflow.
- [Live monitoring](docs/LIVE-MONITORING.md) and [dashboard](docs/DASHBOARD.md): operate the live view and inspect runs.
- [Recording-overhead measurement](docs/RECORDING-OVERHEAD.md), [ADAS example](examples/adas-pipeline/README.md) and [driver I/O example](examples/posix-io/README.md).

## Contributing

Run the relevant [verification checks](docs/VERIFICATION.md) for your change. Place target measurements and their context in [evidence/](evidence/README.md).

## Licence

Apache-2.0. See [LICENSE](LICENSE).
