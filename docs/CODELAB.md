# Codelab: find late responses in a QNX 8.0 system, without changing its code

**About 35 minutes · QNX SDP 8.0 · a QNX 8.0 target in QEMU · Ubuntu 24.04 host**

Your tests check *what* your software does. This codelab checks *when*. You will record a program you did not write, QNX's own `dd`, and time every read it makes from the disk driver. Then you will record a four-program pipeline that has no DeadlineLab code in it, find the frames that missed their deadline, check the count against the pipeline's own, and measure a fix. Every command and output below was run on a QNX 8.0 target in QEMU on 12 December 2026.

## What you will learn

- How QNX programs pass messages through the kernel, and why that one place sees every program's timing
- How to record any program on a QNX target with one command and no code changes
- How to time a response, from a driver call to a message between programs, against a budget
- How to fail a CI job when a response is late

## What you need

- **A computer with QNX SDP 8.0**, free for non-commercial use through [QNX Everywhere](https://www.qnx.com/developers/docs/qnxeverywhere/com.qnx.doc.qnxeverywhere/topic/introduction.html). The steps were tested on Ubuntu 24.04.
- **A QNX 8.0 target you can reach over SSH**, such as the QNX SDP 8.0 Quick Start Target Image for QEMU. You log in as `qnxuser`; on the quick start image its password and its `sudo` password are both `qnxuser`.
- **Python 3.11 or newer** and `git`.

In the commands below, `qnxuser@my-target` is your target's address, and `~/.ssh/my-key` is a key it accepts. Without a key, leave out `-i ~/.ssh/my-key` and type the password when asked.

---

## 1. Get DeadlineLab and build it (5 min)

On your computer:

```sh
git clone https://github.com/othnielObasi/deadlinelab.git && cd deadlinelab
source ~/qnx800/qnxsdp-env.sh        # wherever your QNX SDP 8.0 is installed
make target                          # the programs that run on the target, built with qcc
python3 -m venv .venv && . .venv/bin/activate
make host                            # the dlab command
dlab doctor
```

`make target` puts eight files in `target/bin/x86_64/`. `dlab doctor` checks your setup:

```
[ok  ] Python 3.11 or newer: 3.12.3
[ok  ] QNX_HOST is set: /home/ubuntu/qnx800/host/linux/x86_64
[ok  ] QNX_TARGET is set: /home/ubuntu/qnx800/target/qnx
[ok  ] `qcc` on PATH: /home/ubuntu/qnx800/host/linux/x86_64/usr/bin/qcc
[ok  ] `make` on PATH: /home/ubuntu/qnx800/host/linux/x86_64/usr/bin/make
[ok  ] `qemu-system-x86_64` on PATH: /usr/bin/qemu-system-x86_64

All required checks passed.
```

## 2. Put it on the target (3 min)

```sh
scripts/target-install.sh -i ~/.ssh/my-key qnxuser@my-target
```

This copies the recorder, its preload library and `dlab-record.sh` to `/tmp/dlab-bin` on the target as an ordinary user, then runs a self-test there:

```
Installing to qnxuser@192.168.122.146:/tmp/dlab-bin
Self-test on the target:
dlab-record: recording to /tmp/dlab-qnxuser/self-test.dlr; running: ls /dev
dlab-recorder: recording dlab-self-test
dlab-recorder: 31 events, 0 dropped, 0 unread -> /tmp/dlab-qnxuser/self-test.dlr
dlab-record: self-test passed: ls /dev was recorded, with its open() and I/O, and nothing was lost.
```

## 3. Record a program you did not write (3 min)

QNX programs do almost everything by passing messages through the kernel. A `read()` from a disk is a message to the disk driver. DeadlineLab records at that one point, from outside the program, by preloading a small library into it.

On the target (`ssh -i ~/.ssh/my-key qnxuser@my-target`), record QNX's own `dd` reading 2,000 blocks from the disk. Reading the disk device needs root:

```sh
sudo sh /tmp/dlab-bin/dlab-record.sh -o /tmp/dd.dlr -- dd if=/dev/hd0 of=/dev/null bs=4096 count=2000
```

```
dlab-record: recording to /tmp/dd.dlr; running: dd if=/dev/hd0 of=/dev/null bs=4096 count=2000
2000+0 records in
2000+0 records out
8192000 bytes (7.8 M) copied, 0.084 s, 93 M/s
dlab-recorder: recording dd
dlab-recorder: 8136 events, 0 dropped, 0 unread -> /tmp/dd.dlr
```

`dd` was not rebuilt or changed. To record your own system the same way, put its start-up script after `--`.

## 4. Bring the recording home and check it (2 min)

On your computer:

```sh
scp -i ~/.ssh/my-key qnxuser@my-target:/tmp/dd.dlr .
dlab inspect-recording dd.dlr
```

```
Recording dd: 8136 events, 0 trials marked
  dd                     8136 events  dropped 0  gaps 0  over 84 ms  (open 2, send 4067, send_done 4067)
Complete: no drops, no gaps.
```

*Complete* means nothing was lost. A recording that dropped events says so, and the command exits with 1.

## 5. See what is in it (3 min)

```sh
dlab deadlines --suggest dd.dlr
```

```
  component                event        type    count  bytes  what
  dd                       send       0x0101     2000     16  read /dev/hd0
  dd                       send       0x0102     2000     48  write /dev/null
  dd                       send       0x0102       63     23  write fd 2
  dd                       send       0x0100        2     48  connect
  dd                       open            -        1      8  open /dev/hd0
  dd                       open            -        1      9  open /dev/null
```

Each row is a kind of message. `0x0101` is QNX's `_IO_READ` and `0x0102` is `_IO_WRITE`, from `sys/iomsg.h`. DeadlineLab recorded each `open()` with its path, so every read is named by the device it went to: 2,000 reads from `/dev/hd0`.

## 6. Say what "on time" means (5 min)

A deadline names where a response starts, where it ends and its budget. Create `deadlines.toml`:

```toml
[[deadline]]
name = "disk-read"          # names the results file
budget_us = 1000            # every read from the disk within 1 ms
pair = "call"               # from the request to its own reply, on the same thread

[deadline.start]
component = "dd"            # the program, as --suggest shows it
event = "send"
io = "read"                 # the I/O operation
path = "/dev/hd0"           # the device, from the program's open()
```

With `pair = "call"` the end is the same call's reply, so you leave it out. For messages between your own programs, you name both ends instead (step 9).

## 7. Measure (3 min)

```sh
dlab deadlines deadlines.toml dd.dlr -o runs
echo $?
```

```
disk-read: dd send -> dd send_done, budget 1000 us
  responses    2000
  late         0 (0.000%  (95% CI 0.000% to 0.192%))
  p50 / p99    13.2 / 96.5 us    max 183.3 us
0
```

Every one of the 2,000 reads came back within 1 ms: typically in 13.2 µs, the slowest 1% in 96.5 µs or more, and the worst in 183.3 µs. Your numbers will differ from run to run; that is what timing is like, and why DeadlineLab counts every response instead of trusting one.

To see what late looks like, set `budget_us = 50` and measure again:

```
disk-read: dd send -> dd send_done, budget 50 us
  responses    2000
  late         250 (12.500%  (95% CI 11.122% to 14.022%))
  p50 / p99    13.2 / 96.5 us    max 183.3 us
3
```

When any response is late, `dlab deadlines` exits with **3**. That is what a test pipeline can stop on (step 11).

## 8. Look at it (2 min)

```sh
dlab report runs/results-*.jsonl -o timing-report.html
```

```
Report: timing-report.html  (1 run, 0.5 MB)
It opens in any browser with no server and makes no network requests.
```

Open it in a browser: every response on a chart against its budget, and the slowest ones. For a live view while you work, run `dlab serve --dir runs` and open http://127.0.0.1:8765/.

## 9. Time messages between programs (8 min)

Now a system: a driver-assistance pipeline of four programs (camera, perception, planner, brake ECU) and a map server, written as plain QNX programs with no DeadlineLab code. A frame must get from the camera to the brake ECU within 10 ms. The planner asks the map server a quick question for every frame, but the map server also handles slow map-tile updates for the display, on one thread.

Build it and copy it to the target:

```sh
make -C examples/adas-pipeline
ssh -i ~/.ssh/my-key qnxuser@my-target 'mkdir -p /tmp/adas'
scp -i ~/.ssh/my-key examples/adas-pipeline/bin/x86_64/* examples/adas-pipeline/run-adas.sh qnxuser@my-target:/tmp/adas/
```

On the target, run it for 900 frames (about 30 seconds). It sets real-time priorities, so it needs root. It records every program from outside, the same way as `dd`:

```sh
cd /tmp/adas && sudo sh run-adas.sh
```

```
ADAS pipeline: 900 frames, budget 10000 us, map-server threads 1, recorded with LD_PRELOAD (no code changes)
dlab-recorder: recording camera
dlab-recorder: recording hmi
dlab-recorder: recording perception
dlab-recorder: recording planner
dlab-recorder: recording brake-ecu
dlab-recorder: recording map-server
camera: 900 frames sent
brake-ecu: 900 frames, 40 over 10000 us, worst 19446.3 us
dlab-recorder: 15044 events, 0 dropped, 0 unread -> /tmp/dlab/adas/adas.dlr
brake-ecu: 900 frames, 40 over 10000 us, worst 19446.3 us
Done. Copy /tmp/dlab/adas to the host and run: dlab deadlines examples/adas-pipeline/adas-deadlines.toml adas.dlr
```

The recorder found all six programs by itself. The `brake-ecu` line is the brake ECU's own count of late frames. Keep it: you will check DeadlineLab against it. On your computer:

```sh
scp -i ~/.ssh/my-key qnxuser@my-target:/tmp/dlab/adas/adas.dlr .
dlab deadlines examples/adas-pipeline/adas-deadlines.toml adas.dlr -o runs-adas
```

```
frame-to-brake: camera send -> brake-ecu receive, budget 10000 us
  responses    900
  late         40 (4.444%  (95% CI 3.281% to 5.995%))
  p50 / p99    4680.1 / 17223.2 us    max 19442.9 us

map-query-wait: planner send -> map-server receive, budget 1000 us
  responses    900
  late         61 (6.778%  (95% CI 5.312% to 8.610%))
  p50 / p99    180.5 / 12875.5 us    max 14986.8 us
```

**DeadlineLab, from outside, counted 40 late frames. The brake ECU counted 40 itself.** Your count will differ from run to run; the two should always agree.

The second deadline, in [adas-deadlines.toml](../examples/adas-pipeline/adas-deadlines.toml), shows where the time went. It times one hop: from the planner sending its map query to the map server receiving it. 61 queries waited more than 1 ms, up to 15 ms: stuck behind a map-tile update. Open the file to see how a deadline across four programs, and one across a single hop, are written.

## 10. Measure the fix (3 min)

Give the map server a second thread, so a quick query never waits behind a slow update. On the target:

```sh
cd /tmp/adas && sudo sh -c 'MAP_THREADS=2 OUT=/tmp/dlab/adas-fix sh run-adas.sh'
```

The output is the same as before, with `map-server threads 2`, and ends:

```
brake-ecu: 900 frames, 0 over 10000 us, worst 4755.1 us
dlab-recorder: 15044 events, 0 dropped, 0 unread -> /tmp/dlab/adas-fix/adas.dlr
```

On your computer:

```sh
scp -i ~/.ssh/my-key qnxuser@my-target:/tmp/dlab/adas-fix/adas.dlr adas-fix.dlr
dlab deadlines examples/adas-pipeline/adas-deadlines.toml adas-fix.dlr -o runs-adas-fix
```

```
frame-to-brake: camera send -> brake-ecu receive, budget 10000 us
  responses    900
  late         0 (0.000%  (95% CI 0.000% to 0.425%))
  p50 / p99    4468.8 / 4709.1 us    max 4751.7 us

map-query-wait: planner send -> map-server receive, budget 1000 us
  responses    900
  late         0 (0.000%  (95% CI 0.000% to 0.425%))
  p50 / p99    94.5 / 206.2 us    max 253.2 us
```

No late frames, and no query waited more than 1 ms. This compares two live runs, so it is evidence, not proof. In the e-stop scenario, DeadlineLab goes further: it replays one recorded late response 1,000 times with and without a fix, and accepts the fix only when the replays agree ([README](../README.md#what-it-showed-on-qnx-80)). Replay for any system is the next piece of work ([the design](NEXT-REPLAY-ANY-SYSTEM.md)).

## 11. Fail CI on a late response (2 min)

Every step is a command with an exit code, so any CI system can run it. `dlab inspect-recording` exits with 1 if a recording is incomplete, and `dlab deadlines` exits with 3 if any response was late. A job on a machine that can reach a QNX target:

```sh
scripts/target-install.sh -i ~/.ssh/ci-key qnxuser@qnx-target
ssh -i ~/.ssh/ci-key qnxuser@qnx-target \
    'sh /tmp/dlab-bin/dlab-record.sh -t 60 -o /tmp/ci.dlr -- ./start-my-system.sh'
scp -i ~/.ssh/ci-key qnxuser@qnx-target:/tmp/ci.dlr .
dlab inspect-recording ci.dlr
dlab deadlines deadlines.toml ci.dlr -o runs
dlab report runs/results-*.jsonl -o timing-report.html   # keep it as a build artifact
```

`-t 60` records for 60 seconds, for a script that starts your system and returns. This repository's own CI replays a locked fix on a QNX target on every push: [.github/workflows/qnx-timing.yml](../.github/workflows/qnx-timing.yml).

---

## You did it

You recorded two systems on a QNX 8.0 target without changing a line of their code, timed a driver call and a response across four programs against their budgets, checked DeadlineLab's count against the system's own, and measured a fix.

**Next:**
- Your own system, step by step: [docs/YOUR-SYSTEM.md](YOUR-SYSTEM.md)
- Replay a late response on demand, shrink it to its cause and prove a fix: the e-stop scenario in [docs/PHASE2.md](PHASE2.md) and [docs/PHASE3.md](PHASE3.md)
- Everything DeadlineLab measured, and how to check it: the [README](../README.md)

## If something goes wrong

| You see | Do this |
| --- | --- |
| `dd: /dev/hd0: Permission denied` | Run the recording with `sudo`: the disk device needs root |
| `no start and end pairs found` | Check the component name and the `io`/`path` against `dlab deadlines --suggest` |
| `error: cannot write to ... (it may belong to another user)` | Give `-o` a folder your user can write, such as `/tmp` |
| `error: /tmp/dlab-bin/... not found` or `dlab-recorder did not start` | Run `scripts/target-install.sh` again; it puts the recorder in `/tmp/dlab-bin` and tests it |
| `make host` fails with "externally managed environment" | Create and activate the virtual environment first (step 1) |
