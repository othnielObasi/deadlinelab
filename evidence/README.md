# Evidence

This folder proves that DeadlineLab builds for and runs on QNX 8.0. It is committed with the code, because the hackathon requires the repository to show that the project genuinely builds for or runs on QNX 8.0.

Only files produced on a real QNX 8.0 target belong here. Copy them as they are, and never edit them.

| File | How to make it | Gate |
| --- | --- | --- |
| `qnx-build.log` | `make target 2>&1 \| tee evidence/qnx-build.log`, with the QNX SDP environment sourced | 5 |
| `target.txt` | On the target, `uname -a`; then add a line saying QEMU or hardware, and which CPU | 6 |
| `results-fixed.jsonl`, `results-inherit.jsonl`, `faults-fixed.jsonl` | `sh run-estop.sh fixed` and `sh run-estop.sh inherit` on the target ([PHASE1.md](../docs/PHASE1.md)) | 6 |
| `preload-run.dlr`, `preload-deadlines.toml` | `dlab-recorder --all` with programs started under `LD_PRELOAD=libdlab_preload.so` ([YOUR-SYSTEM.md](../docs/YOUR-SYSTEM.md)) | 6b |
| `results-fixed-norecord.jsonl` | A copy of a `fixed` run made without recording | 7 |
| `recording-fixed.dlr` | `RECORD=1 sh run-estop.sh fixed` ([PHASE2.md](../docs/PHASE2.md)) | 7 |
| `plan.txt`, `results-replay-fixed.jsonl` | `dlab replay-plan`, then `sh replay-estop.sh plan.txt fixed` | 7 |

`make check` shows which gates still need evidence.
