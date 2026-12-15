# Every measurement, in full

Measured on a QNX 8.0 target in QEMU with KVM, 2 vCPUs, on an Intel Xeon E3-1230 v3 host ([evidence/target.txt](../evidence/target.txt)). Each result names its evidence file; `make check` recomputes every verdict from those files. A recording (`.dlr`) is one JSON line per message, too long to read raw: each has a readable view beside it (`.dlr.txt`), with its first events in plain words and every message flow. The summary is in the [README](../README.md#what-it-showed-on-qnx-80).

## The e-stop scenario

A robot arm must stop within 5 ms of an emergency signal; the timing bug is planted on purpose. Deadline 5,000 µs; 10,000 trials per run, 100 per replay.

### Measuring

- **Build.** Seven programs and `libdlab_preload.so` built with `qcc`, no errors  
  Evidence: [qnx-build.log](../evidence/qnx-build.log)

- **Log server at fixed low priority, unrecorded.** 19 of 10,000 stops late; p99 769.9 µs, worst 6,992.8 µs  
  Evidence: [results-fixed-norecord.jsonl](../evidence/results-fixed-norecord.jsonl)

- **QNX default client-driven priority, unrecorded.** 0 of 10,000 late; p99 613.2 µs, worst 872.5 µs. A live comparison: *Unconfirmed*  
  Evidence: [results-inherit.jsonl](../evidence/results-inherit.jsonl)

- **Recording, wrappers built in.** 130,012 events, none dropped; 30 of 10,000 stops late in that run  
  Evidence: [recording-fixed.dlr](../evidence/recording-fixed.dlr) ([readable view](../evidence/recording-fixed.dlr.txt)), [results-fixed.jsonl](../evidence/results-fixed.jsonl)

- **Recording overhead.** Median 563.6 → 575.4 µs, p99 769.9 → 1,410.2 µs (unrecorded run against recorded run)  
  Evidence: the two files above

- **Recording unmodified programs (`LD_PRELOAD`).** 120,032 events, none dropped; `dlab deadlines` found the same 27 late stops as the actuator's own results  
  Evidence: [preload-run.dlr](../evidence/preload-run.dlr) ([readable view](../evidence/preload-run.dlr.txt)), [results-preload-estop.jsonl](../evidence/results-preload-estop.jsonl), [results-preload-fixed.jsonl](../evidence/results-preload-fixed.jsonl)

### Replay

- **Replay of a late stop (trial 1839, one CPU burst).** *Reproduced*: late in 100 of 100 replays  
  Evidence: [plan.txt](../evidence/plan.txt), [results-replay-fixed.jsonl](../evidence/results-replay-fixed.jsonl)

- **The same replay, client-driven priority.** 0 of 100 late; worst 604.0 µs. *Unconfirmed* until the evidence gate  
  Evidence: [results-replay-inherit.jsonl](../evidence/results-replay-inherit.jsonl)

- **Replay of the worst late stop (trial 81), which no recorded burst overlapped.** *Unconfirmed*: late in 0 of 100 replays, so something the recording does not capture made it late  
  Evidence: [plan-trial81.txt](../evidence/plan-trial81.txt), [results-replay-fixed-trial81.jsonl](../evidence/results-replay-fixed-trial81.jsonl)

- **Replay timing.** On ordinary 1 ms-tick timers, 4 of the 56 replay runs that should have reproduced came out entirely on time: the burst, recorded 59 µs after the signal, sometimes woke a whole tick late. With QNX high-resolution timers, 56 of 56 reproduced; latest stop-signal wake-up 334 µs  
  Evidence: [tick-1ms/](../evidence/tick-1ms), the `wakeups-*.jsonl` in each gate folder

### Shrink

- **Shrink: the late stop cut down to its causes.** *Minimal cause confirmed*: 2 causes out of 14 recorded events. The 6 ms priority-30 burst (without it, on time in 10 of 10 replays) and the controller's blocking call to the fixed-priority log server (with either accepted fix, on time in 10 of 10). Margins: a 4,600 µs burst is reliably late (10 of 10), a 4,500 µs one leaves the stop on time (0 of 10); a full-length burst is reliably late only when it starts between 1,441 µs before and 209 µs after the signal, with mixed results at the edges  
  Evidence: [minimal-fixed.json](../evidence/minimal-fixed.json), [margin-fixed.json](../evidence/margin-fixed.json), all 26 experiments in [shrink-trial1839/](../evidence/shrink-trial1839)

### Propose

- **AI diagnostician (OpenAI `gpt-6-luna`) on trial 1839.** Found the controller's log call waiting until 6,074.4 µs for the log server (48.7 µs in a typical stop) behind the priority-30 burst; ranked "send the stop command before logging" first and rejected raising the controller's priority. A hypothesis, not a verdict  
  Evidence: [proposal.json](../evidence/proposal.json), and exactly what was sent: [proposal-request.json](../evidence/proposal-request.json)

### Prove

- **Evidence gate: the AI's fix, stop command before logging.** *Fix accepted*: late in 1,000 of 1,000 interleaved replays before, 0 of 1,000 after; 0 of 200 with the fix alone  
  Evidence: [gate-fix-log-after-stop.json](../evidence/gate-fix-log-after-stop.json), [gate-log-after-stop/](../evidence/gate-log-after-stop)

- **Evidence gate: priority inheritance; priority ceiling.** *Fix accepted*, each: 1,000 of 1,000 before, 0 of 1,000 after; 0 of 200 alone  
  Evidence: [gate-fix-inherit.json](../evidence/gate-fix-inherit.json), [gate-fix-ceiling.json](../evidence/gate-fix-ceiling.json)

- **Evidence gate: raising the controller's priority.** *Unconfirmed*: late in 1,000 of 1,000 before and 1,000 of 1,000 after; 200 of 200 alone  
  Evidence: [gate-fix-controller-up.json](../evidence/gate-fix-controller-up.json)

### Lock

- **Lock: the AI's accepted fix as a regression test.** Passes on the committed build: late in 0 of 200 replays with the fix, 20 of 20 without it. Fails on a controller deliberately broken to log first again: late in 200 of 200  
  Evidence: [locks/](../locks), [lock-trial1839-log-after-stop/](../evidence/lock-trial1839-log-after-stop)

## A second system: the ADAS pipeline

Six programs with no DeadlineLab code, recorded from outside. A 10 ms budget from the camera to the brake ECU; 900 frames per run.

- **A second system: the [ADAS pipeline](../examples/adas-pipeline/README.md), six programs with no DeadlineLab code, recorded from outside.** 15,044 events, none dropped. 43 of 900 frames over their 10 ms budget, worst 19,468.6 µs: the same count as the brake ECU's own. 61 of 900 map queries waited over 1 ms (up to 14,986.9 µs) behind map-tile updates, and those waits explain every late frame  
  Evidence: [adas/bug/](../evidence/adas/bug)

- **The same, map-server given a second thread.** 0 of 900 frames late, worst 4,713.5 µs; the brake ECU agrees. Longest map-query wait 210.3 µs. A live comparison: *Unconfirmed*  
  Evidence: [adas/fix/](../evidence/adas/fix)

## Real drivers: QNX's own dd

Unmodified, recorded doing I/O to the disk and a serial port.

- **I/O to real drivers: [QNX's own `dd`](../examples/posix-io/README.md), unmodified, reading the disk (`/dev/hd0`) and writing a serial port (`/dev/ser1`).** 8,670 events, none dropped, each read and write named by its device. Disk reads: 3 of 2,000 over 1 ms; typical 12.8 µs, slowest 1% 489.8 µs, worst 4,497.0 µs. Serial writes of 64 bytes: typical 1,764.3 µs, worst 3,015.9 µs. `dd` reports 0.093 s and 0.194 s for the two copies; the recorded spans of its I/O are 92.2 ms and 193.7 ms  
  Evidence: [io/](../evidence/io)

## QNX QEMU recorder checks

On 15 December 2026, the updated target source was built with QNX SDP 8.0 and run on QNX 8.0 x86_64 in QEMU/KVM. The [evidence folder](../evidence/recording-overhead-qemu/) retains the exact source archive and hashes, build log, target description, raw results, recordings and the recomputed report.

Two pairs of the fixed-priority e-stop workload used 1,000 trials per run, a 10 ms period and the same seed. Pair 1 ran baseline first; pair 2 ran the preload-recorded case first. The recordings had no reported loss or gaps.

| Pair | Baseline p50 / p99 | Recorded p50 / p99 |
| --- | --- | --- |
| 1 | 517.8 / 1,665.5 µs | 515.2 / 757.5 µs |
| 2 | 545.7 / 653.7 µs | 558.4 / 1,575.7 µs |

The substantial variation between these runs does not establish a general or causal overhead bound. Measure a representative workload in its own environment; see [the procedure](RECORDING-OVERHEAD.md).

The same QNX build also ran two simultaneous isolated recorder sessions. Duplicate session and output ownership were rejected; empty discovery and a missing expected component returned incomplete. The recording wrapper separately captured an explicitly expected component and returned exit 3 when that component was missing. Two later wrapper runs used distinct random session names; both entry points rejected an injected entropy failure, and the random-session e-stop path completed 100 trials. In each session, the native probe delivered both contiguous and vectored 100-byte replies, recorded all 100 bytes on the server side and retained the sender-side 48-byte limit. [Raw recordings and logs](../evidence/recording-overhead-qemu/) · [Native test source](../target/tests/qnx_session_probe.c) · [Test runner](../target/tests/qnx_session_test.sh)
