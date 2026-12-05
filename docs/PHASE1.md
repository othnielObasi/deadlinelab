# Phase 1 runbook: first real deadline miss on QNX

**Goal (Gate 1):** measure a real deadline miss on a QNX 8.0 target, and show it disappears when QNX's default priority inheritance is on.

Time needed: about 2 hours the first time, most of it SDK setup.

## 1. Get QNX SDP 8.0

1. Register at QNX Everywhere and request the free non-commercial licence.
2. Install the QNX Software Center, then install **QNX SDP 8.0** with your licence.
3. Source the environment in every new shell:

   ```sh
   source ~/qnx800/qnxsdp-env.sh     # path depends on where you installed it
   ```

4. Check it from the repo root:

   ```sh
   make host && dlab doctor
   ```

   Fix anything marked `FAIL`; each line prints its fix.

## 2. Boot a QEMU target

Follow the **QNX SDP 8.0 Quick Start Guide** to build and boot an x86_64 QEMU image (it uses the `mkqnximage` utility). Give the VM **at least 1 vCPU**; the scenario pins everything to CPU 0 so the interference is real.

On the target, note its IP address (`ifconfig`), then from the host:

```sh
dlab doctor --target <target-ip>
```

## 3. Build and copy to the target

```sh
make target                         # builds target/bin/x86_64/*
```

Copy everything in `target/bin/x86_64/` (seven programs and `libdlab_preload.so`) and the run script to the target, for example with scp (use whatever transfer method your Quick Start image supports):

```sh
ssh root@<target-ip> mkdir -p /tmp/dlab-bin
scp target/bin/x86_64/* scripts/run-estop.sh root@<target-ip>:/tmp/dlab-bin/
```

## 4. Run both modes on the target

```sh
cd /tmp/dlab-bin
sh run-estop.sh fixed      # log server keeps low priority: inversion possible
sh run-estop.sh inherit    # QNX default: log server inherits the controller's priority
```

Each run takes about 2 minutes (10,000 trials at 10 ms). Run as root so priorities and CPU pinning are allowed.

**Expected (a hypothesis, to be confirmed by measurement):**

- `fixed`: some trials miss the 5 ms deadline, whenever a CPU-hog burst lands while the controller waits on the log server.
- `inherit`: few or no misses, because the log server runs at the controller's priority and pre-empts the hog.

## 5. Bring results back and analyse

```sh
scp root@<target-ip>:/tmp/dlab/'*.jsonl' runs/

dlab analyze runs/results-fixed.jsonl   --faults runs/faults-fixed.jsonl
dlab analyze runs/results-inherit.jsonl --faults runs/faults-inherit.jsonl
dlab compare runs/results-fixed.jsonl runs/results-inherit.jsonl
```

To see the same runs in the dashboard, with the stop replay and charts:

```sh
dlab serve --dir runs      # then open http://127.0.0.1:8765/
```

`compare` will say **Unconfirmed**. That is correct: two live runs are not a controlled experiment. Replay (Phase 2) is what turns this into evidence.

## Gate 1 is passed when

- [ ] All seven programs and `libdlab_preload.so` build with `qcc` without errors
- [ ] `fixed` mode shows at least one measured deadline miss on the target
- [ ] `dlab analyze --faults` shows those misses overlapping CPU-hog bursts
- [ ] `inherit` mode shows a clearly lower miss rate

## If something goes wrong

| Symptom | Likely cause | What to try |
| --- | --- | --- |
| `cannot set priority`, then `stopping` | Not running as root | Run as root on the target. Every program stops rather than run with the wrong priority or CPU, because that would be a different experiment |
| `cannot pin to cpu 0` | Runmask not permitted | Run as root; or set `CPU=-1` to skip pinning (interference becomes less reliable) |
| `cannot connect to controller` | A process failed to start | Check the lines printed above it; rerun after `rm /tmp/dlab/*` |
| No misses in `fixed` mode | Bursts too rare or too short | `HOG_PPM=50000 sh run-estop.sh fixed` (5%), or `HOG_BURST_US=8000` |
| Misses in `inherit` mode too | QEMU timing noise or a real effect | Note the miss rate and p99; this is a finding, not a failure |
| Build error in a QNX API call | My API signatures differ from SDP 8.0 | Send me the exact compiler error |

## What to send back

Paste these and we'll move to recording:

1. The output of `make target`
2. The last line each program printed on the target (`estop-actuator: … deadline misses …`)
3. The output of the three `dlab` commands above
