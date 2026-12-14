# External verification register

All entries are pending. Physical hardware testing (EXT-08 / DL-018) is deferred. The verification owner is the DeadlineLab maintainer unless an independent assessor or certification authority is required. Record the executed procedure, environment, revision, outcome, and artifact paths here when evidence is available.

| ID | Dependency | Procedure and acceptance evidence |
|---|---|---|
| EXT-01 | QNX SDP 8.0 | Run make target with the licensed SDK. Record compiler and SDK versions, verify signatures and ABI, and retain build logs. |
| EXT-02 | QNX runtime | Exercise linked and preloaded IPC lifecycle, concurrent reuse, inherited or duplicated descriptors, and failure paths. Retain attributed recording and loss-accounting results. |
| EXT-03 | QNX scheduler | Compare captured scheduling policy and effective priority with target observations under inheritance and timer tests. |
| EXT-04 | Isolated QNX target and native executor | Replay against authorized stand-ins. Retain plan, mapping, clock, timing, response and state observations and assess the required fidelity. |
| EXT-05 | QNX ADAS environment and native executor | Run at least 100 replays and verify the 95% reproduction criterion, then evaluate the corrective variant using the evidence gate. |
| EXT-06 | QNX target | Benchmark baseline and capture under the same workload. Retain sample counts, P50 and P99 latency, jitter and recording loss. |
| EXT-07 | QNX trace facilities | Capture scheduler traces, validate clock alignment, and check correlation against known target events. |
| EXT-08 / DL-018 | Physical board and test rig | Run controlled hardware timing and HIL scenarios and retain board configuration and measurements. |
| EXT-09 / DL-019 | Independent industrial assessor | Obtain an independent report against agreed workloads and acceptance criteria. |
| EXT-10 / DL-020 | Applicable certification authority | Determine applicability and retain the authority's formal assessment or certification decision. |

## QNX QEMU private replay verification at 2ed42b5

On QNX 8.0.0 x86_64 QEMU, qcc 12.2.0 built the isolated executor with -Wall -Wextra -Werror. A synthetic two-sender, two-service, three-operation stand-in scenario returned the configured statuses, response bytes and post-operation states. An unmatched transition returned exit 2 without observations. The executor process was absent after the run. The full host-side output is retained at D:/My_project/deadlinelab-ops/qnx-native-verification-2ed42b5.log. This is QEMU verification of the executor at the stated commit. EXT-01 through EXT-07 remain pending for their broader acceptance criteria.
