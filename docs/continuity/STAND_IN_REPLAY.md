# Private application stand-ins

Build with the QNX SDK and run the CLI and executor on the same isolated QNX instance.

```sh
make -C target isolated-replay
dlab offline-plan trace.dlr --allow-name map --allow-policy 2 > plan.json
dlab isolated-replay plan.json --stand-ins models.json --authorize-private-stand-ins \
  --executor ./dlab-isolated-replay --tolerance-ns 1000000
```

Use scheduling policy values verified on the target. This example configures a two-request model for the logical service `map`. Copy the operation identities from the generated plan, and establish the expected responses and post-request states independently of the transition rules.

```json
{
  "version": 1,
  "services": {
    "map": {
      "initial_state": 0,
      "transitions": [
        {"state": 0, "request_hex": "aa", "status": 0, "response_hex": "11", "next_state": 1},
        {"state": 1, "request_hex": "bb", "status": 0, "response_hex": "22", "next_state": 2}
      ]
    }
  },
  "expectations": [
    {"component": "planner", "pid": 1, "tid": 2, "sequence": 3, "response_hex": "11", "state": 1},
    {"component": "controller", "pid": 4, "tid": 2, "sequence": 5, "response_hex": "22", "state": 2}
  ]
}
```

Each service runs on its own process-private channel. A transition matches exact request bytes and current state, updates the state, and returns the configured status and response bytes. Use an empty string for a zero-byte request or response. Duplicate transitions, unmapped services, missing expectations, unavailable sender scheduling, or an unmatched request stop the run. The executor can launch up to eight senders and eight services, with at most 64 operations, 64 transitions, and 1024 bytes per payload.

Senders share a monotonic start time. Calls within an individual sender follow the plan order. Senders can overlap, so requests reaching the same service may interleave and change the resulting model state. The fidelity report checks timing, request bytes, destination, reply status, response bytes, and post-request state. Its observations describe the configured model. Native timing, effective scheduling behavior, and application equivalence require separate evidence.

## Repeatable delay reduction

Create a JSON object mapping each zero-based plan operation index to its prerequisite indexes. For example, `{"0": [], "1": ["0"]}` makes operation 1 depend on operation 0. Specify the operation to measure and a duration deadline:

```sh
dlab reduce-private plan.json --stand-ins models.json --dependencies dependencies.json \
  --target 1 --deadline-ns 1000000 --tolerance-ns 2000000 \
  --executor ./dlab-isolated-replay --authorize-private-stand-ins --repeats 3 --budget 100
```

The JSON report includes input digests, a run ID, unique trial IDs, selected operations and their observations. A candidate without the measured operation cannot exhibit its delay. Every executed candidate must pass the configured fidelity checks. Missing observations, failed execution, inconsistent repeats, or an exhausted budget leave the reduction incomplete. The result describes the stand-in model and remains Unconfirmed.

## Interleaved scenario evidence

`scenario-collect` runs fresh private stand-ins in alternating baseline and variant blocks. A scenario file identifies the deadline operation and binds the exact plan and both model files using SHA-256 digests:

```json
{
  "version": 1,
  "scenario_id": "example",
  "baseline": "before",
  "variant": "after",
  "deadline_us": 1000,
  "tolerance_ns": 500000,
  "deadline_operation": {"component": "planner", "pid": 1, "tid": 2, "sequence": 3},
  "plan_sha256": "<sha256 of exact plan.json bytes>",
  "arm_config_sha256": {
    "before": "<sha256 of exact before.json bytes>",
    "after": "<sha256 of exact after.json bytes>"
  }
}
```

Add `expected_response_hex` and `expected_state` to each plan operation. These expectations must agree with the independent expectation entries in both model files. Compute digests with `sha256sum plan.json before.json after.json`. The baseline and variant are separate model configurations.

```sh
dlab scenario-collect plan.json --scenario scenario.json \
  --baseline-config before.json --variant-config after.json \
  --executor ./dlab-isolated-replay --authorize-private-stand-ins --out-dir runs/scenario
dlab scenario-gate runs/scenario --scenario scenario.json --out runs/scenario-gate.json
dlab scenario-gate runs/scenario --scenario scenario.json --check runs/scenario-gate.json
```

The output directory must be new. The collector marks `order.txt` complete only after all trial files are written. High-resolution QNX timers require the target ability. The executor returns an error without evidence when timer setup fails. The model-only verdict remains Unconfirmed. These trials exercise model behavior; application equivalence and a genuine fix require additional evidence.

For a scenario accepted by a future application-equivalence gate, `dlab scenario-lock` creates a plan- and configuration-bound lock and `dlab scenario-lock-check` recomputes it from fresh evidence. Its exit codes are 0 for pass, 1 for a detected regression and 2 for inconclusive or invalid evidence.

The self-hosted QNX CI workflow checks JSON locks under `locks/scenarios/`. When locks are present, set `DLAB_SCENARIO_EVIDENCE` to a directory containing a subdirectory named after each lock. The check rejects run IDs from the original gate. The evidence producer must provide fresh runs for subsequent checks. Model-only evidence remains inconclusive.

## Application observations and worker models

A service model may specify `workers`, per-transition `service_ns`, and `state_mode: "active_workers"`. The state returned at request admission is the measured number of active stand-in handlers. Optional `worker_policy`, `worker_priority` and `worker_cpu` must be supplied together. A plan operation may specify `cpu` for sender affinity. Unsupported affinity or scheduling fails the run. Request duration and CPU placement need to be justified by application evidence.

The `application-equivalence` command compares separate QNX application and stand-in observation files against an explicit case specification:

```sh
dlab application-equivalence --spec cases.json --application app.json --stand-in standin.json --out comparison.json
```

Each case requires exact request and response bytes, status, timestamps and specified state observations. Optional timing pairs compare the relative arrival of separate inputs. Missing, duplicate or mismatched observations prevent a match. A match describes the supplied cases and remains Unconfirmed until broader application equivalence is independently established.

For an application capture, the active-handler observation can be derived from matched server receive and reply events. This count covers the interval from receive completion to the recorded reply invocation. It does not establish queue occupancy or the later in-kernel reply completion. Compare it with stand-in instrumentation only at the same observation point.
