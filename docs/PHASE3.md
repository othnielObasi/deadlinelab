# Phase 3 runbook: propose a fix, then prove it

**Goal:** a fix for the recorded late stop is accepted only when replays of that same failure prove it, and the evidence says who proposed it and why.

Do [PHASE2.md](PHASE2.md) first: you need a recording, a plan (`plan.txt`) and a replay that says **Reproduced**.

## 0. Shrink it: the causes and the margins (host, replaying on the target)

```sh
dlab shrink --plan plan.txt --recording runs/recording-fixed.dlr \
    --run 'bash scripts/shrink-run.sh {plan} {variant} {out} {wakeups}' -o runs
```

`dlab shrink` replays changed versions of the recorded failure, 10 replays each, through the `--run` command (`scripts/shrink-run.sh` copies each plan to the target and replays it there):

1. As recorded: it must still be late (at least 9 of 10).
2. Each interference burst removed: a burst is a cause if the stop is then on time (at most 1 of 10).
3. The causes alone must still make it late.
4. Margins of the cause, by bisection in 50 µs steps: the shortest burst that is reliably late, the longest that leaves the stop on time, and the earliest and latest start that are reliably late. Results in between are reported as mixed, with their counts: under QEMU the edge is not sharp.
5. The recording replayed with catalogue fixes (`inherit`, `log-after-stop`): a fix that makes it on time shows which part of the configuration is a cause.

It writes `minimal-fixed.json` and `margin-fixed.json` (the dashboard's Minimal cause and Margin map), and `shrink-trial<N>/` with every experiment's plan, results and wake-up log. *Minimal cause confirmed* needs each cause to be necessary and together sufficient, on QNX with faithful timing. `dlab shrink --check minimal-fixed.json` recomputes it from the experiments. About 30 runs, under 2 minutes on QEMU.

## 1. Ask the AI diagnostician (host)

```sh
dlab propose runs/results-fixed.jsonl --recording runs/recording-fixed.dlr --plan plan.txt \
    --replay runs/results-replay-fixed.jsonl --system examples/estop-system.toml \
    --provider openai            # or anthropic (the default); needs pip install 'dlab[ai]' and the provider's API key
```

It builds an evidence summary from the files measured on the target: the late stop's message timeline beside a typical on-time stop's, the interference that overlapped it, the replay verdict, the system's priorities and channels, and the [fix catalogue](../host/dlab/catalogue.py). The model must answer with JSON naming only catalogue entries; anything else is refused. It writes `proposal.json`: the diagnosis, the fixes best first, the ones it does not recommend, what the evidence does not show, and which variant to gate.

- `--dry-run` prints exactly what would be sent, and sends nothing.
- `--no-ai` uses DeadlineLab's fixed textbook rule instead, for isolated labs.
- This is the only DeadlineLab command that makes a network request, and only without those two flags.
- The diagnosis is a hypothesis. Nothing below takes its word for anything.

The fix catalogue (what the harness can apply):

| Fix | Target variant | Change |
| --- | --- | --- |
| `client-driven-priority` | `inherit` | Log server takes its caller's priority (the QNX default) |
| `priority-ceiling` | `ceiling` | Log server at fixed priority 40, its highest client's |
| `log-after-stop` | `log-after-stop` | Controller sends the stop command before the log call |
| `raise-controller-priority` | `controller-up` | Controller at 44 instead of 40; does not address the cause, so the gate must reject it |

## 2. Run the evidence gate (target)

```sh
scp plan.txt scripts/gate-estop.sh qnxuser@<target-ip>:/tmp/dlab-bin/
sh gate-estop.sh plan.txt log-after-stop          # the variant proposal.json names
```

It replays the same recorded failure through `replay-estop.sh`, with a fresh start of the workload each run:

| Stage | Runs |
| --- | --- |
| Smoke | 10 replays of the baseline (`fixed`), then 10 of the fix |
| Full | 10 blocks of 100 replays per arm, interleaved; odd blocks run the baseline first, even blocks the fix |
| Solo | 200 replays of the fix alone |

`dlab-replay` wakes on QNX high-resolution timers (`timer_create` with a sub-tick `TIMER_TOLERANCE`, delivering a pulse), so the recorded bursts land where they were recorded rather than on the 1 ms tick. It needs root for the `PROCMGR_AID_HIGH_RESOLUTION_TIMER` ability. Each run's wake-up lateness is kept as `wakeups-<run>.jsonl`.

About 2 minutes per fix on QEMU. Everything lands in `/tmp/dlab/gate-<variant>/`.

## 3. Judge it (host)

```sh
scp -r qnxuser@<target-ip>:/tmp/dlab/gate-log-after-stop runs/
dlab gate runs/gate-log-after-stop --proposal proposal.json -o runs
```

| Stage | Passes when |
| --- | --- |
| Validity | The fix is in the catalogue, the proposal names the variant that was replayed, and every replay ran on high-resolution timers with no wake-up more than 500 µs late |
| Smoke | The fix is late less often than the baseline |
| Full | The baseline is *Reproduced* (late in at least 95% of at least 1,000), the fix's miss-rate upper 95% bound is at most 0.5% (the scenario's own limit), and the fall in miss rate has a 95% interval wholly below zero |
| Solo | No late stop at all |

Verdict: **Fix accepted** when every stage passes; **Partial** when Full shows a real improvement but a bar is missed; **Unconfirmed** otherwise, or when any file was not measured on QNX. These thresholds are fixed; do not loosen one to make a fix pass. Exit status: 0 for Fix accepted, 3 otherwise, 2 for unusable input.

It writes `gate-fix-<variant>.json` and the two Full arms as `results-fix-<variant>-before.jsonl` and `results-fix-<variant>.jsonl`; `dlab serve --dir runs` shows them in the dashboard's evidence gate. `dlab gate FOLDER --check gate-fix-<variant>.json` recomputes a stored verdict from its evidence; the release check does this for every gate in `evidence/`.

## 4. Lock it (host, then target on every build)

```sh
dlab lock runs/gate-fix-log-after-stop.json --folder runs/gate-log-after-stop -o locks
sh lock-check.sh trial1839-log-after-stop.plan.txt log-after-stop      # on the target
dlab lock-check lock-log-after-stop --lock locks/trial1839-log-after-stop.json
```

`dlab lock` turns a fix the gate accepted into a regression test in `locks/`: the recorded failure, the fix, and the bar it must keep meeting (no late stop in 200 replays). It refuses any gate that did not say *Fix accepted*. `lock-check.sh` replays the lock on the current build, plus 20 replays without the fix to show the failure still comes back. `dlab lock-check` says:

| Outcome | Exit | Meaning |
| --- | --- | --- |
| pass | 0 | No late stop with the fix |
| fail | 1 | The locked late stop is back: a regression |
| inconclusive | 2 | The test says nothing: the failure no longer reproduces without the fix, the files were not measured on QNX, or the replays were not timed faithfully |

A lock that cannot fail protects nothing, so the evidence includes both a passing check and a check of a deliberately broken controller (`injected-regression.diff`), and `make check` recomputes both.

### In CI

`.github/workflows/qnx-timing.yml` runs on every push to `main`, on a self-hosted runner labelled `qnx` (a host with QNX SDP 8.0, a QNX target, gcc and Python): `make check`, then `scripts/ci-qnx-lock.sh`. It builds the commit with `qcc`, copies it to the target and checks every lock; the commit gets a red cross if a locked late stop is back. The QNX job never runs for pull requests, and the repository requires approval before workflows from outside contributors run.

## If something goes wrong

| Symptom | Likely cause | What to try |
| --- | --- | --- |
| Validity fails: wake-ups up to ~1,000 µs late | Replays on the 1 ms tick (an old `dlab-replay`, or the timer was refused) | Rebuild, copy the new `dlab-replay`, run as root |
| `cannot get a high-resolution timer` | Missing `PROCMGR_AID_HIGH_RESOLUTION_TIMER` | Run the gate as root |
| Baseline not Reproduced in some blocks | The failure depends on something the plan does not capture | Look at those blocks' `wakeups-` and `log-` files; widen the plan (`--context-us`) |
| `dlab propose` refuses the answer | The model named a fix outside the catalogue, refused, or was cut off | Run again, or use `--no-ai` |
