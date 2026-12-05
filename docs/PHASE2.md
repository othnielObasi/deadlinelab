# Phase 2 runbook: record a late stop, then make it happen on demand

**Goal (Gate 2):** a late stop recorded on QNX comes back in at least 95% of replays.

Do [PHASE1.md](PHASE1.md) first: you need a `fixed` run with at least one late stop.

## 1. Rebuild and copy

Recording is now built into every program, so rebuild and copy everything, including the two new programs:

```sh
make target
scp target/bin/x86_64/* scripts/*.sh root@<target-ip>:/tmp/dlab-bin/
```

## 2. Record a failing run (on the target)

```sh
cd /tmp/dlab-bin
RECORD=1 sh run-estop.sh fixed
```

This runs the same scenario as Phase 1, with `dlab-recorder` capturing every message between the components. It adds `/tmp/dlab/recording-fixed.dlr`. If it warns that events were lost, run again with `DLAB_RING_SLOTS=65536`.

The recorder starts first: it removes any ring left behind by an earlier run, then the script starts the components. Without that step a recorder could attach to a dead ring from a crashed run and miss the new one entirely.

Recording adds a little time to every message, including the actuator's arrival stamp, so recorded runs read slightly slower. Step 3 measures how much.

## 3. Check the recording and measure its cost (host)

```sh
scp root@<target-ip>:/tmp/dlab/'*-fixed.*' runs/
dlab inspect-recording runs/recording-fixed.dlr
```

It must say **Complete: no drops, no gaps.**

To measure what recording costs, compare a recorded run with an unrecorded one of the same scenario:

```sh
dlab compare runs/results-fixed-norecord.jsonl runs/results-fixed.jsonl
```

Report the change in p99 as the recording overhead.

## 4. Make a replay plan (host)

```sh
dlab replay-plan runs/results-fixed.jsonl --faults runs/faults-fixed.jsonl -o plan.txt
```

By default this picks the worst late stop and every interference burst that overlapped it, and repeats it 100 times. `--trial N` picks a specific stop.

## 5. Replay it (target)

```sh
scp plan.txt root@<target-ip>:/tmp/dlab-bin/
sh replay-estop.sh plan.txt fixed
```

`dlab-replay` stands in for the sensor and the fault injector: it sends the stop signal and re-creates the recorded CPU bursts at their exact offsets. The real controller, log server and actuator run as usual.

## 6. Did it come back? (host)

```sh
scp root@<target-ip>:/tmp/dlab/results-replay-fixed.jsonl runs/
dlab fidelity runs/results-replay-fixed.jsonl --plan plan.txt
```

**Reproduced** means the late stop came back in at least 95% of at least 100 replays. That is Gate 2. With fewer replays a high rate shows as **Partial**, because 19 of 20 (95%) is also consistent with a true rate near 76%.

## 7. Try the fix against the same failure (target, then host)

```sh
sh replay-estop.sh plan.txt inherit          # on the target
dlab compare runs/results-replay-fixed.jsonl runs/results-replay-inherit.jsonl
```

This compares both versions of the log server against the same recorded failure. It is the first controlled before-and-after. The formal verdict, with interleaved runs and a solo confirmation, comes from the evidence gate ([PHASE3.md](PHASE3.md)); this comparison alone still says Unconfirmed.

## If replay does not reproduce the miss

| Symptom | Likely cause | What to try |
| --- | --- | --- |
| Fidelity well under 95% | Something besides the recorded bursts mattered | Widen the plan: `--context-us 2000` includes bursts that ended just before the signal |
| Large wake-up lateness in `replay-log-fixed.jsonl` | The replay itself is being delayed | Make sure nothing else runs on the pinned CPU; raise `--signal-priority` |
| The plan has no bursts | The stop was late for another reason | Pick another late stop with `--trial`, or investigate that stop in the dashboard |
| Fidelity under 95% on QEMU only | Virtualisation timing noise | Run more repetitions; note the result honestly |

If whole replay runs come out on time while others reproduce, look at the wake-up lateness in `replay-log-<variant>.jsonl`: lateness near a full tick (about 1,000 µs) means ordinary tick-based timers. `dlab-replay` uses QNX high-resolution timers for this reason and needs root for them (see [PHASE3.md](PHASE3.md)).

## What to send back

1. The output of `dlab inspect-recording`
2. The output of `dlab fidelity` for the `fixed` replay
3. The output of `dlab compare` for `fixed` against `inherit` replays
4. The last line `dlab-replay` printed (worst wake-up lateness)
