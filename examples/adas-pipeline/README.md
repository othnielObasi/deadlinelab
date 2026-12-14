# ADAS pipeline: a second system, measured from outside

A small driver-assistance pipeline for QNX 8.0, written as plain QNX programs with no DeadlineLab code in them. It exists to show DeadlineLab measuring a system it was not built into, in a different domain and with a different timing bug from the e-stop scenario.

```
cpu 0:  camera -> perception -> planner -> brake-ecu
                                   |
cpu 1:                         map-server <- hmi
```

| Program | Priority, CPU | What it does | QNX calls |
| --- | --- | --- | --- |
| `camera` | 50, cpu 0 | Sends a frame every 33.3 ms (30 fps), header and metadata as two parts; 900 frames, then STOP | `MsgSendv`, `clock_nanosleep(TIMER_ABSTIME)` |
| `perception` | 45, cpu 0 | Receives the frame into two buffers, replies at once, finds objects for 3 ms, sends them on | `MsgReceivev`, `MsgReply`, `MsgSend` |
| `planner` | 45, cpu 0 | Asks map-server for the road ahead (reply in two parts), plans for 1 ms, sends the brake command | `MsgReceive`, `MsgSendsv`, `MsgSend` |
| `map-server` | 20, cpu 1 | Answers map queries (200 µs) and map-tile updates (15 ms) | `MsgReceive`, `MsgReplyv`, `MsgReply`, `MsgError` |
| `hmi` | 10, cpu 1 | The display: asks for a new map tile, waits 200 ms, asks again | `MsgSend`, `usleep` |
| `brake-ecu` | 50, cpu 0 | Times each brake command from its frame's capture against a 10 ms budget, and writes its own count | `MsgReceive`, `ClockCycles` |

They find each other with `name_attach`/`name_open`, run under `SCHED_FIFO` with and a CPU runmask, and handle the usual server housekeeping (connect messages, disconnect pulses, `MsgError(ENOSYS)` for I/O messages they don't serve). The work inside each program is a busy loop of fixed length, standing in for real computation.

## The timing bug

`map-server` has one thread, and serves both the planner and the display. When the planner's map query arrives during a 15 ms tile update, it waits for the update to finish: priorities cannot help, because the one thread that could take the query is busy with the tile. The brake command goes out late.

This is head-of-line blocking: a short, urgent request queued behind a long, unimportant one at a shared server. The e-stop scenario's bug is a different one (priority inversion at a fixed-priority server).

The fix, `map-server 2`, is the usual QNX one: a second thread receiving on the same channel. A query that arrives during a tile update goes to the idle thread, which QNX runs at the planner's priority, ahead of the tile.

## What DeadlineLab did

Nothing in these programs was changed or rebuilt for DeadlineLab. On the QNX target, `run-adas.sh` starts `dlab-recorder --all` and runs each program with `LD_PRELOAD=libdlab_preload.so`. On the host:

```sh
dlab inspect-recording adas.dlr                       # every program found, nothing dropped
dlab deadlines --suggest adas.dlr                     # the message flows, to write the deadlines
dlab deadlines adas-deadlines.toml adas.dlr -o runs   # every frame timed against its budget
```

[adas-deadlines.toml](adas-deadlines.toml) has two deadlines: `frame-to-brake`, from the camera sending a frame to the brake ECU receiving its command (10 ms, end to end across four programs, paired by frame number), and `map-query-wait`, from the planner sending its query to map-server taking it (1 ms, one hop).

## Results on QNX 8.0

The same QEMU target as the e-stop scenario ([evidence/target.txt](../../evidence/target.txt)): 2 vCPUs, KVM. 900 frames per run. QEMU timing is not hardware timing.

| What | Result | Evidence |
| --- | --- | --- |
| Build | Six programs built with `qcc`, no errors or warnings | [qnx-build.log](../../evidence/adas/qnx-build.log) |
| Recording from outside | All six programs found by `--all`; 15,044 events (sends, receives, replies) in each run, none dropped | [bug/adas.dlr](../../evidence/adas/bug/adas.dlr), [fix/adas.dlr](../../evidence/adas/fix/adas.dlr) |
| Late frames, measured by DeadlineLab | 43 of 900 over 10 ms (95% CI 3.6% to 6.4%); typical 4,665.9 µs, worst 19,468.6 µs | [bug/results-frame-to-brake.jsonl](../../evidence/adas/bug/results-frame-to-brake.jsonl) |
| The brake ECU's own count | 43 of 900 over 10 ms, worst 19,471.9 µs: the same count DeadlineLab measured from outside | [bug/brake-summary.txt](../../evidence/adas/bug/brake-summary.txt) |
| Where the time went | 61 of 900 map queries waited more than 1 ms, up to 14,986.9 µs. Take each late frame's map-query wait away and all 43 are back within budget (at most 4,519.6 µs): the waits explain every late frame | [bug/results-map-query-wait.jsonl](../../evidence/adas/bug/results-map-query-wait.jsonl) |
| With the fix, `map-server 2` | 0 of 900 late (95% CI 0% to 0.425%), worst 4,713.5 µs; the brake ECU agrees (0, worst 4,716.6 µs). Longest map-query wait 210.3 µs. A live comparison, so *Unconfirmed* by the [honesty rules](../../README.md#honesty-rules). Subsequent private stand-in replay remains Unconfirmed pending broader application equivalence; see the [evaluation](../../README.md#adas-private-replay-evaluation) | [fix/](../../evidence/adas/fix) |

`make check` recomputes every results file here from its recording, checks DeadlineLab's count against the brake ECU's, and checks that every late frame is explained by a late map query.

The worst-case times differ from the brake ECU's by about 3 µs because the two measure between slightly different points: DeadlineLab from the camera's send to the brake ECU's receive, the brake ECU from the capture time, stamped just before the send, to just after its receive returns.

## Run it yourself

On a machine with QNX SDP 8.0, and a QNX 8.0 target with at least two CPUs:

```sh
source ~/qnx800/qnxsdp-env.sh
make target                                   # dlab-recorder and libdlab_preload.so
make -C examples/adas-pipeline                # the six programs -> bin/x86_64/
```

Copy `bin/x86_64/*` and `run-adas.sh` to one folder on the target, and `dlab-recorder` and `libdlab_preload.so` to `/tmp/dlab-bin/`. Then, as root (the programs set real-time priorities):

```sh
sh run-adas.sh                       # the bug: about 30 s, results in /tmp/dlab/adas/
MAP_THREADS=2 OUT=/tmp/dlab/adas-fix sh run-adas.sh    # the fix
```

Copy the output folder back and run the `dlab` commands above. `brake-summary.txt` holds the brake ECU's own count to check against.
