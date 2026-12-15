# Measure recording overhead for a workload

Recording changes the workload it observes. Compare repeated runs of the same application and configuration with recording disabled and enabled, using an independent response-time measurement when possible. A change observed in one environment does not establish a general overhead bound.

1. On an isolated QNX target, document the application, target and software revision, workload, deadline, scheduling, CPU placement and capture settings. Verify the system is safe to run with and without the recorder.
2. Collect at least two pairs of fresh results. Alternate the order—baseline first in one pair, recorded first in the next—to expose drift. Keep seeds, configurations and trial counts comparable. Preserve each raw results file separately and retain the recording for every recorded run.
3. Inspect each recording for loss and gaps. `dlab inspect-recording` checks recording integrity; confirm separately that the payloads and calls needed for your measurement were captured.
4. Write a JSON manifest alongside the evidence. Paths are relative to the manifest and must refer to distinct files:

```json
{
  "version": 1,
  "application": "describe application and workload",
  "target": "describe QNX version and QEMU or physical target",
  "revision": "source revision or working-tree identifier",
  "pairs": [
    {"order": "baseline-first", "baseline": "base-1.jsonl", "recorded": "recorded-1.jsonl", "recording": "capture-1.dlr"},
    {"order": "recorded-first", "baseline": "base-2.jsonl", "recorded": "recorded-2.jsonl", "recording": "capture-2.dlr"}
  ]
}
```

5. On the host, run:

```sh
python -m dlab.overhead manifest.json -o overhead.json
```

The tool checks that every recording is complete, result sources and deadlines agree, and files are not reused. It reports each run's sample count, misses, median, p99, maximum and p99-minus-median spread, plus paired differences and the median paired difference. These are observations, not proof of causality or a universal bound. Source labels, stated ordering and workload comparability must be established independently. A QNX QEMU measurement describes that virtual target; physical-target performance needs its own measurement.

Keep the manifest, raw results, recordings, target description and report together. Recordings can contain sensitive payload data and need suitable access controls.
