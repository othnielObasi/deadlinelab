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
