# Use DeadlineLab on your own QNX system

You have a QNX 8.0 system whose programs talk by message passing and to drivers through `read`, `write` and `devctl`, and you want to know whether a response ever arrives too late. DeadlineLab can measure configured responses from supported calls. Dynamically linked programs can be recorded with preload; statically linked programs need recording wrappers.

> **Status:** run on a QNX 8.0 target (QEMU) with two systems, recorded with no code changes: this repository's e-stop programs with their own recording off, and [an ADAS pipeline](../examples/adas-pipeline/README.md) written without any DeadlineLab code. In both examples, `libdlab_preload.so` and `dlab-recorder --all` recorded supported calls, and `dlab deadlines` found the late responses counted by the programs themselves. QNX's own `dd`, also unmodified, was recorded reading the disk driver and writing a serial port: supported calls timed and identified by device where observed, and `dd`'s own clock agreeing with the recording ([examples/posix-io](../examples/posix-io/README.md), [evidence/](../evidence/README.md)). Please report anything that differs on yours.

First time? [The codelab](CODELAB.md) walks through recording and measuring two systems on a QNX target in about 35 minutes.

What you need:
- **On your computer:** QNX SDP 8.0 (to build the target side once with `make target`) and the `dlab` tool (`make host`, Python 3.11 or newer).
- **A QNX 8.0 target you can reach over SSH.** An ordinary user is enough.

## 0. Put DeadlineLab on the target

```sh
make target                                         # once, with the SDP environment sourced
scripts/target-install.sh -i ~/.ssh/my-key qnxuser@my-target
```

This copies `dlab-recorder`, `libdlab_preload.so` and `dlab-record.sh` to `/tmp/dlab-bin` on the target (no root needed: QNX images refuse root over SSH), then runs a self-test there: it records `ls /dev` and checks that its messages and its `open()` arrived. Use `-a aarch64le` for a Raspberry Pi build, `-p` for another SSH port, `-d` for another folder.

## 1. Record your system as it is

On the target, the following command records supported calls from a dynamically linked program, or a script that starts compatible programs:

```sh
sh /tmp/dlab-bin/dlab-record.sh -o /tmp/my-run.dlr -- ./start-my-system.sh
```

It starts the recorder and runs your command with the preload library. Compatible dynamically linked child programs that inherit the environment can also be recorded. It stops when the command exits or on Ctrl-C. When the expected component names are known, add `--components sensor-node,planner`: the recorder exits 3 if a listed component never joins or records no events. The names must match the recording component names; a deliberately idle component should be evaluated separately. If the command starts your programs and returns at once, give a duration instead: `-t 60` records for 60 seconds, then stops it. Run it as root if your programs set real-time priorities.

Each session leaves an empty lock file under `/tmp` to preserve locking across process starts. These files can accumulate. Remove confirmed DeadlineLab session lock files only during quiescent maintenance, after all recorders and producers are stopped and no recorder can start; unlinking one while a recorder is active or starting can break isolation.

The same recording can be run by hand. Use a fresh session name for each concurrent recording and share it with its producers:

```sh
export DLAB_SESSION=my_session_1
/tmp/dlab-bin/dlab-recorder --all --out /tmp/my-run.dlr --label my-run &
export LD_PRELOAD=/tmp/dlab-bin/libdlab_preload.so
./sensor-node &  ./planner &  ./motor-driver &
# ... run your normal test, soak or demo for as long as you like ...
kill %1          # stop the recorder: it writes a summary and exits
```

The wrappers record supported `MsgSend`, `MsgReceive`, `MsgReply`, `MsgError`, `MsgSendPulse` and `MsgReceivePulse`, and the multi-part forms `MsgSendv`, `MsgSendvs`, `MsgSendsv`, `MsgReceivev` and `MsgReplyv`, into its own buffer in shared memory, named after the program. A multi-part message is recorded as one message: its first 48 bytes across the parts, and its full length. `dlab-recorder --all` discovers recording programs in its own session and writes their events to one file at low priority. It fails rather than replacing existing session rings.

**I/O to drivers is recorded too.** On QNX 8.0 the C library sends `read()`, `write()`, `devctl()` and the other calls to a resource manager as I/O messages (`_IO_READ`, `_IO_WRITE`, `_IO_DEVCTL` in `sys/iomsg.h`) through `MsgSend` on the file descriptor, so the preload library sees them. It also records each `open()` and `openat()` with its path, so those messages can be identified by device when the path was observed: `read /dev/can0`, `write /dev/ser1`.

- **Two copies of one program:** give each a name with `DLAB_COMPONENT=left-arm`.
- **Turn recording off for one program:** `DLAB_RECORD=0`.
- **Programs that can't be preloaded:** those linked statically. Rebuild those with `#include "dlab_ipc.h"` and call `dlab_rec_init("name")`; nothing else changes.
- **Programs with the wrappers built in** (`dlab_ipc.h`) record their own message passing; to record their `read`, `write` and `devctl` too, run them with the preload library as well.
- **Descriptors opened before recording began** (stdin, stdout, stderr, or files opened before the recorder started) are recorded by number, without a path.
- **Payload privacy and coverage:** the default capture limit is 48 bytes and the full message length is recorded where available. Larger send and explicitly sized server reply capture is opt-in using `DLAB_CAPTURE` up to 1,024 bytes; sender-side returned reply buffers and other event types can have different limits. Captured payloads can contain sensitive information and must be protected.

Copy the file to your computer and check it is complete. For discovery-mode recording, no loss or gaps among discovered components does not prove every intended program joined; compare the reported components against your expected set:

```sh
scp -i ~/.ssh/my-key qnxuser@my-target:/tmp/my-run.dlr ./my-run.dlr
dlab inspect-recording my-run.dlr        # must say: Complete
```

To read what it holds, add `--events 40`: the first 40 events in plain words, such as `read /dev/can0` or `message on connection 3`, with their times.

## 2. See what is in it

```sh
dlab deadlines --suggest my-run.dlr
```

This lists observed supported message flows: which program sent or received it, the message type (its first 2 bytes, as QNX messages usually start with a type), how often it appeared, and for I/O to a driver, the operation and the device. Two lines from QNX's own `dd`, recorded on a QNX 8.0 target ([examples/posix-io](../examples/posix-io/README.md)):

```
  component      event      type    count  bytes  what
  dd-disk        send     0x0101     2000     16  read /dev/hd0
  dd-serial      send     0x0102      100     48  write /dev/ser1
```

The start and end of the response you care about are usually two of the most frequent rows.

## 3. Say what "on time" means

Write `deadlines.toml`. Each `[[deadline]]` names a start event, an end event and a budget:

```toml
[[deadline]]
name = "brake"                 # names the results file: results-brake.jsonl
budget_us = 2000               # 2 ms
pair = "id"                    # both messages carry the same ID; or "order"

[deadline.start]
component = "sensor-node"      # program name, as --suggest shows it
event = "send"                 # send, receive, reply, pulse or mark
type = 0x0201                  # optional: the message's first 2 bytes

[deadline.end]
component = "motor-driver"
event = "receive"
type = 0x0305

[deadline.id]                  # where the shared ID sits in both messages
offset = 4                     # bytes from the start of the message
size = 4                       # 1, 2, 4 or 8 bytes, little-endian
```

Pairing:
- **`pair = "id"`** matches a start with the end carrying the same ID, such as a sequence number or frame counter. Use it whenever your messages carry one: it stays right when responses overtake each other.
- **`pair = "order"`** matches first in, first out. Use it for strict pipelines whose messages carry no ID.
- **`pair = "call"`** times one call from its request to its own return, on the same thread. Use it for I/O to a driver, or any `MsgSend` you want timed end to end. It stays right when several threads call at once.

For I/O to a driver, name the operation with `io` and the device with `path` (`*` matches anything), and leave the end out: with `pair = "call"` it is the same call's return.

```toml
[[deadline]]
name = "can-read"
budget_us = 2000               # every read from the CAN driver within 2 ms
pair = "call"

[deadline.start]
component = "can-logger"
event = "send"
io = "read"                    # read, write, devctl, lseek, close, ...
path = "/dev/can*"             # the device, from its open()
```

The ID must be present within the captured bytes for both events. Default capture is 48 bytes; verify the actual recording before relying on a wider capture setting.

Can't point at a message, because the response is internal to one program? Add a mark at each end and match on those instead: `dlab_rec_mark(code, id)`, with `event = "mark"` and `code = ...`. That is one line of code each.

[examples/estop-deadlines.toml](../examples/estop-deadlines.toml) is a complete example for this repository's e-stop scenario, [examples/adas-pipeline/adas-deadlines.toml](../examples/adas-pipeline/adas-deadlines.toml) one for the ADAS pipeline (an end-to-end deadline across four programs, and a one-hop deadline that shows where the time went), and [examples/posix-io/io-deadlines.toml](../examples/posix-io/io-deadlines.toml) one for I/O to drivers.

## 4. Measure

```sh
dlab deadlines deadlines.toml my-run.dlr -o runs
```

For each deadline you get the number of responses, how many were late (with a 95% interval), the typical, slowest-1% and worst times, and a results file. The command rejects incomplete recordings or missing bytes required to match the configured deadline before writing results. It exits with 3 if anything was late or unanswered, so a test pipeline can fail on it.

Responses that never came at all are counted as **unanswered**. They are the worst kind of late, and they are reported separately because they have no time to plot.

## 5. Look, and share

```sh
dlab serve --dir runs                    # the dashboard, live, at http://127.0.0.1:8765/
dlab report runs/results-*.jsonl -o timing-report.html
```

The report is one HTML file. It opens in any browser with no server and makes no network requests, so you can email it, post it in a ticket, or carry it into an isolated lab. It shows where its numbers were measured, and says plainly when that was not on QNX.

## 6. Fail CI on a late response

Every step is a command with an exit code, so any CI system can run it. A job on a machine that can reach a QNX 8.0 target over SSH:

```sh
scripts/target-install.sh -i ~/.ssh/ci-key qnxuser@qnx-target
ssh -i ~/.ssh/ci-key qnxuser@qnx-target \
    'sh /tmp/dlab-bin/dlab-record.sh -t 60 -o /tmp/ci.dlr -- ./start-my-system.sh'
scp -i ~/.ssh/ci-key qnxuser@qnx-target:/tmp/ci.dlr .
dlab inspect-recording ci.dlr                           # exits with 1 if the recording is incomplete
dlab deadlines deadlines.toml ci.dlr -o runs            # exits with 3 if any response was late
dlab report runs/results-*.jsonl -o timing-report.html  # keep it as a build artifact
```

This repository configures its e-stop lock on a self-hosted QNX runner for pushes to `main` and manual runs: [.github/workflows/qnx-timing.yml](../.github/workflows/qnx-timing.yml), [scripts/ci-qnx-lock.sh](../scripts/ci-qnx-lock.sh).

## What next

- **Compare two builds:** record both, measure both, then `dlab compare runs/results-brake-old.jsonl runs/results-brake-new.jsonl`. A live comparison stays *Unconfirmed*; see the README's honesty rules.
- **Investigate replay:** the e-stop scenario has an evidence-backed replay workflow ([PHASE2.md](PHASE2.md)). A restricted native executor can replay selected messages against authorized private stand-ins ([guide](continuity/STAND_IN_REPLAY.md)); general application replay remains under development ([status](NEXT-REPLAY-ANY-SYSTEM.md)).
