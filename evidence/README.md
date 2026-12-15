# Evidence

This folder proves that DeadlineLab builds for and runs on QNX 8.0. It is committed with the code, because the hackathon requires the repository to show that the project genuinely builds for or runs on QNX 8.0.

**Reading a recording.** A `.dlr` recording is one JSON line per message, with its first bytes in hex: tens of thousands of lines, more than GitHub will show. Beside each is a readable view, `<recording>.dlr.txt`, made by `scripts/readable-recordings.py` with `dlab inspect-recording --events 80` and `dlab deadlines --suggest`; `make check` fails if a view no longer matches its recording.

Raw target recordings and results retain their QNX origin. Derived reports, readable views, source snapshots and verification logs identify their inputs and conditions; preserve raw target evidence unchanged.

| File | How to make it | Gate |
| --- | --- | --- |
| `qnx-build.log` | `make target 2>&1 \| tee evidence/qnx-build.log`, with the QNX SDP environment sourced | 5 |
| `target.txt` | On the target, `uname -a`; then add a line saying QEMU or hardware, and which CPU | 6 |
| `results-fixed-norecord.jsonl`, `faults-fixed-norecord.jsonl` | `sh run-estop.sh fixed` on the target, unrecorded ([PHASE1.md](../docs/PHASE1.md)) | 6, 7 |
| `results-inherit.jsonl`, `faults-inherit.jsonl` | `sh run-estop.sh inherit` on the target, unrecorded | 6 |
| `results-fixed.jsonl`, `faults-fixed.jsonl`, `recording-fixed.dlr` | `RECORD=1 sh run-estop.sh fixed` ([PHASE2.md](../docs/PHASE2.md)) | 6, 7 |
| `plan.txt`, `results-replay-fixed.jsonl`, `replay-log-fixed.jsonl` | `dlab replay-plan results-fixed.jsonl --faults faults-fixed.jsonl --trial 1839`, then `sh replay-estop.sh plan.txt fixed` | 7 |
| `results-replay-inherit.jsonl`, `replay-log-inherit.jsonl` | `sh replay-estop.sh plan.txt inherit`: the same recorded failure, with client-driven priority | 7 |
| `plan-trial81.txt`, `results-replay-fixed-trial81.jsonl` | The default plan (the worst late stop, trial 81), which no recorded burst overlapped, replayed with `fixed` | 7 |
| `preload-run.dlr`, `results-preload-fixed.jsonl`, `faults-preload-fixed.jsonl` | `RECORD=preload sh run-estop.sh fixed`: the programs' own recording off, `libdlab_preload.so` and `dlab-recorder --all` record them ([YOUR-SYSTEM.md](../docs/YOUR-SYSTEM.md)) | 6b |
| `preload-deadlines.toml`, `results-preload-estop.jsonl` | A copy of `examples/estop-deadlines.toml`, and what `dlab deadlines` made from `preload-run.dlr` with it | 6b |
| `adas/qnx-build.log`, `adas/adas-deadlines.toml` | `make -C examples/adas-pipeline` with `qcc`; a copy of `examples/adas-pipeline/adas-deadlines.toml` | 6b |
| `adas/bug/`, `adas/fix/`: `adas.dlr`, `brake-summary.txt`, `results-*.jsonl` | `sh run-adas.sh` on the target (`MAP_THREADS=2` for `fix/`), recorded with `LD_PRELOAD` and `dlab-recorder --all`: the recording, the brake ECU's own count, and what `dlab deadlines` made from the recording ([examples/adas-pipeline/README.md](../examples/adas-pipeline/README.md)). `make check` recomputes the results from the recording and compares them with the brake ECU's count | 6b |
| `io/`: `io.dlr`, `dd-disk.txt`, `dd-serial.txt`, `io-deadlines.toml`, `results-*.jsonl` | `sh run-io.sh` on the target ([examples/posix-io/README.md](../examples/posix-io/README.md)): QNX's own `dd`, unmodified, recorded with `LD_PRELOAD` reading `/dev/hd0` and writing `/dev/ser1`; `dd`'s own reports; a copy of the deadline file; and what `dlab deadlines` made from the recording. `make check` recomputes the results from the recording and checks `dd`'s own times against the recorded span of its I/O | 6b |
| `gate-<variant>/` (one per fix) | `sh gate-estop.sh plan.txt <variant>` on the target ([PHASE3.md](../docs/PHASE3.md)): every replay's results, its wake-up log (`wakeups-*.jsonl`), the plans used and the run order | 7b |
| `gate-fix-<variant>.json`, `results-fix-<variant>-before.jsonl`, `results-fix-<variant>.jsonl` | `dlab gate gate-<variant> -o evidence`; `make check` recomputes each verdict from its folder | 7b |
| `minimal-fixed.json`, `margin-fixed.json`, `shrink-trial1839/` | `dlab shrink --plan plan.txt --recording recording-fixed.dlr --run 'bash scripts/shrink-run.sh ...'`: the causes, the margins and every experiment's plan, results and wake-up log; `make check` recomputes them | 7c |
| `lock-<name>/pass`, `lock-<name>/injected-regression` | `sh lock-check.sh <name>.plan.txt <variant>` on the target for each lock in `../locks/`: on the committed build, and on a build broken as `injected-regression.diff` shows | 7b |
| `proposal.json`, `proposal-request.json` | `dlab propose` with `--provider openai`: the AI diagnostician's answer, and exactly what was sent (`--dry-run`) | 7b |
| `live-chart-qemu/` | QNX 8.0 QEMU recorder, SFTP relay and provisional live-chart observations; see its [README](live-chart-qemu/README.md) | Functional end-to-end test |
| `live-recorder-qemu/` | QNX 8.0 QEMU live-recorder smoke test, raw recording, provisional snapshots, source snapshot and logs; see its [README](live-recorder-qemu/README.md) | Functional smoke test |
| `recording-overhead-qemu/` | Two paired e-stop baseline/preload runs, raw recordings, reproducible source snapshot, and native recorder checks on QNX 8.0 QEMU; see [results](../docs/RESULTS.md#qnx-qemu-recorder-checks) | 7 |

The QNX SDP 8.0 Quick Start QEMU image refuses root over SSH: copy files as `qnxuser` and run the scripts with `sudo`.

`make check` shows which gates still need evidence.
