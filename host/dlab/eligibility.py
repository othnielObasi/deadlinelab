"""Conservative preflight for future named-service replay; never executes IPC."""
from dataclasses import dataclass
from .recording import Recording, inspect

@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    problems: tuple[str, ...]
    sends: int

    def to_dict(self):
        return {"eligible": self.eligible, "problems": list(self.problems), "sends": self.sends}


def assess(rec: Recording, allowed_names: set[str]) -> Eligibility:
    """Check observed input prerequisites, not authorization or native fidelity.

    Reject pulses, direct attaches, file I/O, unknown priorities and overlapping
    connection lifetimes. Named-service allowlist must be supplied explicitly.
    """
    problems = list(inspect(rec).problems)
    if rec.meta.get("version") != 2:
        problems.append("Replay preflight requires recording version 2")
    for name, info in (rec.summary or {}).items():
        if not {"events", "dropped", "opened"} <= info.keys():
            problems.append(f"{name}: missing explicit loss accounting")
    active = {}
    pending = {}
    sends = 0
    for e in sorted(rec.events, key=lambda e: (e.component, e.pid, e.seq)):
        key = (e.component, e.pid, e.id)
        call = (*key, e.tid)
        def reject(reason):
            problems.append(f"{e.component}:{e.seq}: {reason}")
        if e.kind in {"name_open", "open", "attach"}:
            if key in active or any(k[:3] == key for k in pending):
                reject("ambiguous connection reuse")
            active[key] = e.tid
        elif e.kind == "detach":
            if key not in active or active.get(key) != e.tid or any(k[:3] == key for k in pending):
                reject("unobserved or in-flight detach")
            active.pop(key, None)
        elif e.kind == "pulse":
            reject("pulse replay unsupported")
        elif e.kind == "send":
            sends += 1
            if call in pending:
                reject("overlapping send")
            pending[call] = e.connection_generation
            if active.get(key) != e.tid:
                reject("cross-thread connection ownership unsupported")
            if not e.payload_complete:
                reject("incomplete payload")
            if e.sender_priority is None or not 1 <= e.sender_priority <= 255:
                reject("missing or invalid sender priority")
            if key not in active or not e.destination or e.destination[0] != "name_open" or e.destination[1] not in allowed_names:
                reject("unresolved or non-allowlisted named destination")
            if e.io:
                reject("I/O message replay unsupported")
        elif e.kind == "send_done":
            if call not in pending or pending.pop(call) != e.connection_generation:
                reject("unmatched send completion")
    if pending:
        problems.append("Unfinished sends")
    if not sends:
        problems.append("No sends to replay")
    return Eligibility(not problems, tuple(problems), sends)
