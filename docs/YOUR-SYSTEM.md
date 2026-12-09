# Use DeadlineLab on your own QNX system

You have a QNX 8.0 system whose programs talk by message passing, and you want to know whether a response ever arrives too late. DeadlineLab can tell you, and you don't need to change or rebuild your programs.

> **Status:** run on a QNX 8.0 target (QEMU) with two systems, recorded with no code changes: this repository's e-stop programs with their own recording off, and [an ADAS pipeline](../examples/adas-pipeline/README.md) written without any DeadlineLab code. Both times `libdlab_preload.so` and `dlab-recorder --all` recorded every message, and `dlab deadlines` found exactly the late responses that the programs counted themselves ([evidence/](../evidence/README.md)). Not yet tried on a third-party system; please report anything that differs on yours.

What you need:
- **On the target:** `dlab-recorder` and `libdlab_preload.so` from `make target`.
- **On your computer:** the `dlab` tool (`make host`, Python 3.11 or newer).

## 1. Record your system as it is

On the target, start the recorder first, then your programs with the preload library in front of them:

```sh
dlab-recorder --all --out /tmp/my-run.dlr --label my-run &
export LD_PRELOAD=/tmp/dlab-bin/libdlab_preload.so
./sensor-node &  ./planner &  ./motor-driver &
# ... run your normal test, soak or demo for as long as you like ...
kill %1          # stop the recorder: it writes a summary and exits
```

Each program records every `MsgSend`, `MsgReceive`, `MsgReply`, `MsgError`, `MsgSendPulse` and `MsgReceivePulse`, and the multi-part forms `MsgSendv`, `MsgSendvs`, `MsgSendsv`, `MsgReceivev` and `MsgReplyv`, into its own buffer in shared memory, named after the program. A multi-part message is recorded as one message: its first 48 bytes across the parts, and its full length. `dlab-recorder --all` picks up every program that starts recording, and writes the messages to one file at low priority.

- **Two copies of one program:** give each a name with `DLAB_COMPONENT=left-arm`.
- **Turn recording off for one program:** `DLAB_RECORD=0`.
- **Programs that can't be preloaded:** those linked statically. Rebuild those with `#include "dlab_ipc.h"` and call `dlab_rec_init("name")`; nothing else changes.
- **Not recorded:** message passing done inside the C library, such as `read()` and `write()` to resource managers.

Copy the file to your computer and check it is complete:

```sh
dlab inspect-recording my-run.dlr        # must say: Complete
```

## 2. See what is in it

```sh
dlab deadlines --suggest my-run.dlr
```

This lists every message flow: which program sent or received it, the message type (its first 2 bytes, as QNX messages usually start with a type), and how often it appeared. The start and end of the response you care about are usually two of the most frequent rows.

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

Only the first 48 bytes of each message are recorded, so the ID must lie within them.

Can't point at a message, because the response is internal to one program? Add a mark at each end and match on those instead: `dlab_rec_mark(code, id)`, with `event = "mark"` and `code = ...`. That is one line of code each.

[examples/estop-deadlines.toml](../examples/estop-deadlines.toml) is a complete example for this repository's e-stop scenario, and [examples/adas-pipeline/adas-deadlines.toml](../examples/adas-pipeline/adas-deadlines.toml) one for the ADAS pipeline: an end-to-end deadline across four programs, and a one-hop deadline that shows where the time went.

## 4. Measure

```sh
dlab deadlines deadlines.toml my-run.dlr -o runs
```

For each deadline you get the number of responses, how many were late (with a 95% interval), the typical, slowest-1% and worst times, and a results file. The command exits with 3 if anything was late or unanswered, so a test pipeline can fail on it.

Responses that never came at all are counted as **unanswered**. They are the worst kind of late, and they are reported separately because they have no time to plot.

## 5. Look, and share

```sh
dlab serve --dir runs                    # the dashboard, live, at http://127.0.0.1:8765/
dlab report runs/results-*.jsonl -o timing-report.html
```

The report is one HTML file. It opens in any browser with no server and makes no network requests, so you can email it, post it in a ticket, or carry it into an isolated lab. It shows where its numbers were measured, and says plainly when that was not on QNX.

## What next

- **Compare two builds:** record both, measure both, then `dlab compare runs/results-brake-old.jsonl runs/results-brake-new.jsonl`. A live comparison stays *Unconfirmed*; see the README's honesty rules.
- **Make a late response happen on demand:** replay works today for the e-stop scenario ([PHASE2.md](PHASE2.md)). Replay for any system is the next piece of work.
