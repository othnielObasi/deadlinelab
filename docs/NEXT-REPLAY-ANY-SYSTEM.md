# Next: replay for any system

> **Status: a design, not built.** Today, replay works for the e-stop scenario: `dlab-replay` re-creates the recorded interference bursts on the target, and the evidence gate and locks build on it. On any other system, DeadlineLab records and measures (as with the ADAS pipeline and QNX's own `dd`) but does not yet bring a late response back on demand. This page says how it will, so nobody mistakes the plan for the product.

## What replay needs to re-create

A late response comes back on demand only if what made it late is put back at the same moments. On the e-stop scenario that was one CPU burst, and the fault injector logged it. On a real system it is usually one of these:

1. **Messages arriving at the wrong moment.** The ADAS pipeline's late frames happened because a map-tile request reached the map server just before the planner's query. The recording already holds every such message and its time.
2. **CPU taken by something else.** A program that was not recorded, or work inside a recorded one, holding the CPU. The recording does not hold this today.

The first is the common case for message-passing systems, and the one to build first.

## The design: stand-ins that re-send recorded messages

For a late response chosen from a recording (`dlab deadlines` already finds them):

1. **Plan.** `dlab replay-plan` takes any recording and a deadline, and picks the components whose messages enter the part under test around the late response: for ADAS, the camera and the display. For each, the plan lists its messages in the window before the response: time, destination and contents.
2. **Stand-ins.** On the target, the real programs under test run as normal. A stand-in replaces each chosen input component: it opens the same destination the original did, then sends each recorded message at its recorded time, at the recorded thread priority, on the QNX high-resolution timers `dlab-replay` already uses.
3. **Judge.** The real programs are recorded during the replay, and `dlab fidelity` says whether the late response came back: *Reproduced* at 95% or more, otherwise *Unconfirmed*, meaning something the recording does not hold also mattered. The evidence gate and locks then work unchanged.

## What the recording must add

| Needed | Why | Where |
| --- | --- | --- |
| The full contents of the messages a stand-in will re-send, not only their first 48 bytes | A stand-in must send exactly what the original sent | Opt-in per component (`DLAB_CAPTURE=<bytes>`), with larger ring slots, so normal recordings stay light |
| Where each connection leads | A stand-in must reach the same server | Partly there: `open()` and `openat()` are now recorded with their path. Whether `name_open` goes through them on QNX 8.0 is still to be checked; connections made with `ConnectAttach` directly need their node, process and channel recorded |
| The sending thread's priority | Client-driven priority means the server runs at the sender's priority | Read once per send in the wrappers (`pthread_getschedparam`) |

## Limits to state plainly

- **Hardware side effects.** A stand-in must never stand in for a program that drives real hardware: re-sending a recorded `write` to a motor driver moves a motor. Stand-ins replace software inputs only, and the plan says which components it replaces.
- **Shared memory** between programs is not message passing, so it is not recorded or replayed.
- **CPU interference** from unrecorded programs stays out of scope until the recording holds it. QNX's kernel event tracing could provide it later.

## Order of work, and how we will know it works

1. Full-content capture for chosen components, and sender priority in every send.
2. Stand-ins on the `dlab-replay` timer engine.
3. `dlab replay-plan` for any recording and deadline.
4. Prove it on the ADAS pipeline: one recorded late frame brought back on demand (*Reproduced*), then `map-server 2` put through the evidence gate on those replays. That turns today's *Unconfirmed* live comparison into a verdict.

Each step lands only with its tests and QNX evidence, like everything else here.
