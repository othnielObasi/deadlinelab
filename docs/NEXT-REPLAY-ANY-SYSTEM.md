# Next: replay for any system

> **Status: partially implemented.** The e-stop scenario has an accepted fix and regression lock. DeadlineLab also builds restricted offline plans and replays selected messages against explicitly authorized, process-private stand-ins. On QNX QEMU, the ADAS application and stand-in matched on selected inputs, and an interleaved stand-in gate completed with an Unconfirmed verdict. Broader application equivalence, general replay against an application under test, and an accepted ADAS scenario lock remain open. See [stand-in replay](continuity/STAND_IN_REPLAY.md) and [the QNX results](../README.md#adas-private-replay-evaluation).

## What replay needs to re-create

A late response comes back on demand only if what made it late is put back at the same moments. On the e-stop scenario that was one CPU burst, and the fault injector logged it. On a real system it is usually one of these:

1. **Messages arriving at the wrong moment.** The ADAS pipeline's late frames happened because a map-tile request reached the map server just before the planner's query. The recording already holds every such message and its time.
2. **CPU taken by something else.** A program that was not recorded, or work inside a recorded one, holding the CPU. The recording does not hold this today.

Private stand-in replay addresses part of the first case. Capturing and replaying unrecorded interference remains open.

## Proposed extension: stand-ins that re-send recorded messages

The following remains a design for replay against an application under test. The implemented private replay path is described in [stand-in replay](continuity/STAND_IN_REPLAY.md).

1. **Plan.** `dlab replay-plan` takes any recording and a deadline, and picks the components whose messages enter the part under test around the late response: for ADAS, the camera and the display. For each, the plan lists its messages in the window before the response: time, destination and contents.
2. **Stand-ins.** On the target, the real programs under test run as normal. A stand-in replaces each chosen input component: it opens the same destination the original did, then sends each recorded message at its recorded time, at the recorded thread priority, on the QNX high-resolution timers `dlab-replay` already uses.
3. **Judge.** The real programs are recorded during the replay, and `dlab fidelity` says whether the late response came back: *Reproduced* at 95% or more, otherwise *Unconfirmed*, meaning something the recording does not hold also mattered. The evidence gate and locks then work unchanged.

## What the recording must add

| Needed | Why | Where |
| --- | --- | --- |
| Complete message contents | A replay must send the recorded bytes | Send capture is configurable up to 1,024 bytes with `DLAB_CAPTURE`. Incomplete payloads are rejected for replay. Reply capture and larger messages remain limited. |
| Where each connection leads | Replay needs an authorized destination | Named-service lifecycle events are recorded and private replay requires explicit mapping. Direct connections, descriptor inheritance and concurrent lifecycle cases remain restricted. |
| The sending thread's scheduling | Client-driven priority affects the receiver | The wrappers can capture configured policy and priority. Effective inherited priority still requires native verification. |

## Limits to state plainly

- **Hardware side effects.** A stand-in must never stand in for a program that drives real hardware: re-sending a recorded `write` to a motor driver moves a motor. Stand-ins replace software inputs only, and the plan says which components it replaces.
- **Shared memory** between programs is not message passing, so it is not recorded or replayed.
- **CPU interference** from unrecorded programs stays out of scope until the recording holds it. QNX's kernel event tracing could provide it later.

## Order of work, and how we will know it works

1. Finish capture and lifecycle handling for the supported connection and payload cases.
2. Extend dependency-aware planning and replay beyond the current private stand-in scope.
3. Establish application equivalence for the replayed inputs and observable state.
4. Verify an ADAS corrective variant against the application and evidence gate, then create a regression lock if the gate accepts it.

Each step lands only with its tests and QNX evidence, like everything else here.
