"""Read recordings written by dlab-recorder (recording-<mode>.dlr).

JSON lines: a meta line, one line per recorded event, and a closing
summary with events and drops per component. A recording with drops,
gaps in a component's sequence numbers, or no summary (the recorder did
not finish cleanly) is incomplete and must not be used for replay
evidence; inspect() says so.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .results import ResultFormatError

KINDS = {"send", "send_done", "receive", "reply", "pulse", "mark", "open", "name_open", "attach", "detach"}

# QNX I/O messages (sys/iomsg.h, QNX 8.0): the C library sends read(), write(), devctl() and
# the rest as these, with MsgSend, on the file descriptor (a connection ID). Applications use
# types above _IO_MAX (0x1FF) for their own messages.
IO_NAMES = {0x100: "connect", 0x101: "read", 0x102: "write", 0x104: "stat", 0x105: "notify", 0x106: "devctl",
            0x108: "pathconf", 0x109: "lseek", 0x10D: "openfd", 0x10E: "fdinfo", 0x10F: "lock", 0x110: "space",
            0x111: "shutdown", 0x112: "mmap", 0x113: "msg", 0x115: "dup", 0x116: "close", 0x119: "sync",
            0x11E: "read", 0x11F: "write"}
IO_CLOSE = 0x116


@dataclass
class Event:
    component: str
    seq: int
    t: int
    pid: int
    tid: int
    kind: str
    id: int
    status: int
    length: int
    full_length: int
    payload: bytes
    path: str | None = None          # the device or file a send went to, from its open() (see label_paths)

    sender_priority: int | None = None
    sender_policy: int | None = None
    destination: tuple | None = None
    connection_generation: int | None = None

    @property
    def payload_complete(self) -> bool:
        return self.length == self.full_length == len(self.payload)

    @property
    def type(self) -> int | None:
        """The message's first 2 bytes, little-endian: its type, by QNX convention."""
        return int.from_bytes(self.payload[:2], "little") if len(self.payload) >= 2 else None

    @property
    def io(self) -> str | None:
        """For a QNX I/O message (read, write, devctl...), its name; otherwise None."""
        return IO_NAMES.get(self.type) if self.kind == "send" else None


@dataclass
class Recording:
    path: Path
    meta: dict
    events: list[Event] = field(default_factory=list)
    summary: dict | None = None
    truncated: bool = False          # the last line was cut off mid-write


MAX_RECORDING_BYTES = 512 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_EVENTS = 2_000_000


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"non-finite JSON constant: {value}")


def load_recording(path: str | Path) -> Recording:
    path = Path(path)
    meta = None
    events: list[Event] = []
    summary = None
    truncated = False
    with path.open("rb") as handle:
        total = 0
        number = 0
        while True:
            raw = handle.readline(MAX_LINE_BYTES + 1)
            if not raw:
                break
            number += 1
            total += len(raw)
            if len(raw) > MAX_LINE_BYTES or total > MAX_RECORDING_BYTES:
                raise ResultFormatError(f"{path}:{number}: recording resource limit exceeded")
            try:
                line = raw.decode("utf-8")
            except UnicodeError as exc:
                raise ResultFormatError(f"{path}:{number}: invalid UTF-8") from exc
            last_line = not raw.endswith(b"\n")

            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
            except json.JSONDecodeError as exc:
                if last_line and summary is None:
                    # A recorder killed mid-write leaves half a line. Keep what
                    # came before; inspect() reports the recording as incomplete.
                    truncated = True
                    continue
                raise ResultFormatError(f"{path}:{number}: not valid JSON ({exc.msg})") from exc
            except (ValueError, RecursionError) as exc:
                raise ResultFormatError(f"{path}:{number}: invalid JSON ({exc})") from exc
            if not isinstance(obj, dict):
                raise ResultFormatError(f"{path}:{number}: expected JSON object")
            if "meta" in obj:
                if meta is not None or events or summary is not None or len(obj) != 1:
                    raise ResultFormatError(f"{path}:{number}: misplaced metadata")
                meta = obj["meta"]
                if not isinstance(meta, dict) or type(meta.get("version", 1)) is not int or meta.get("version", 1) not in (1, 2):
                    raise ResultFormatError(f"{path}:{number}: unsupported recording version")
                cps = meta.get("cycles_per_sec", 1e9)
                if type(cps) not in (int, float) or not math.isfinite(cps) or cps <= 0:
                    raise ResultFormatError(f"{path}:{number}: invalid clock frequency")
                names = meta.get("components", [])
                if not isinstance(names, list) or any(not isinstance(n, str) or not n for n in names) or len(set(names)) != len(names):
                    raise ResultFormatError(f"{path}:{number}: invalid components")
            elif "summary" in obj:
                if meta is None or summary is not None or len(obj) != 1:
                    raise ResultFormatError(f"{path}:{number}: misplaced summary")
                summary = obj["summary"]
                if not isinstance(summary, dict):
                    raise ResultFormatError(f"{path}:{number}: invalid summary")
                for name, info in summary.items():
                    if not isinstance(info, dict) or any(type(info.get(k, 0)) is not int or info.get(k, 0) < 0 for k in ("events", "dropped", "unread")) or type(info.get("opened", True)) is not bool:
                        raise ResultFormatError(f"{path}:{number}: invalid component summary")
            else:
                try:
                    if meta is None or summary is not None:
                        raise ValueError("event outside recording body")
                    if any(type(obj[k]) is not int for k in ("seq", "t", "pid", "tid", "id", "st", "len", "full")):
                        raise ValueError("event integer fields required")
                    if any(obj[k] < 0 for k in ("seq", "t", "pid", "tid")) or not isinstance(obj["c"], str) or not obj["c"]:
                        raise ValueError("invalid event identity")
                    if type(obj.get("priority", -1)) is not int or not -1 <= obj.get("priority", -1) <= 255:
                        raise ValueError("invalid sender priority")
                    if type(obj.get("policy", -1)) is not int or not -1 <= obj.get("policy", -1) <= 2147483647:
                        raise ValueError("invalid sender policy")
                    if obj["k"] not in KINDS:
                        raise ResultFormatError(f"{path}:{number}: unknown event kind {obj['k']!r}")
                    if len(events) >= MAX_EVENTS:
                        raise ValueError("event count limit exceeded")
                    if not isinstance(obj["p"], str) or len(obj["p"]) > 2048 or not 0 <= obj["len"] <= (48 if meta.get("version", 1) == 1 else 1024):
                        raise ValueError("payload limit exceeded")
                    events.append(Event(
                        component=obj["c"], seq=int(obj["seq"]), t=int(obj["t"]), pid=int(obj["pid"]),
                        tid=int(obj["tid"]), kind=obj["k"], id=int(obj["id"]), status=int(obj["st"]),
                        length=int(obj["len"]), full_length=int(obj["full"]), payload=bytes.fromhex(obj["p"]),
                        sender_priority=obj.get("priority") if obj.get("priority", -1) >= 0 else None,
                        sender_policy=obj.get("policy") if obj.get("policy", -1) >= 0 else None,
                    ))
                    ev = events[-1]
                    if not 0 <= ev.length <= ev.full_length or ev.length != len(ev.payload):
                        raise ValueError("inconsistent payload lengths")
                except (KeyError, ValueError, TypeError) as exc:
                    raise ResultFormatError(f"{path}:{number}: malformed event ({exc})") from exc
    if meta is None or meta.get("kind") != "recording":
        raise ResultFormatError(f"{path}: not a DeadlineLab recording (no recording meta line)")
    label_paths(events)
    label_connections(events)
    return Recording(path=path, meta=meta, events=events, summary=summary, truncated=truncated)


def open_path(ev: Event) -> str:
    """The path an open event recorded; one longer than the 48 bytes kept starts with '...'."""
    kept = ev.payload.decode("utf-8", "replace")
    return ("..." + kept) if ev.full_length > len(ev.payload) else kept


def _num(n: int) -> str:
    """Small numbers as they are; flag-like ones (QNX side-channel connections, error codes) in hex."""
    if n < 0:
        return f"0x{n & 0xFFFFFFFF:x}"
    return f"0x{n:x}" if n >= 0x40000000 else str(n)


def describe(ev: Event) -> str:
    """One event in words: an I/O call by its device, a message by its connection, a reply."""
    if ev.kind == "open":
        return f"open {ev.path or open_path(ev)} (fd {ev.id})"
    if ev.kind == "send":
        if ev.io:
            return f"{ev.io} {ev.path}" if ev.path else f"{ev.io} fd {_num(ev.id)}"
        return f"message on connection {_num(ev.id)}"
    if ev.kind == "send_done":
        return f"reply{' from ' + ev.path if ev.path else ''} on connection {_num(ev.id)}, status {_num(ev.status)}"
    if ev.kind == "receive":
        return f"message received, rcvid {_num(ev.id)}"
    if ev.kind == "reply":
        return f"replied, rcvid {_num(ev.id)}"
    if ev.kind == "pulse":
        return f"pulse on connection {_num(ev.id)}"
    return f"mark {ev.id}"


def event_lines(rec: "Recording", n: int) -> list[str]:
    """The first n events in time order, as plain lines (times in ms from the first event)."""
    cps = float(rec.meta.get("cycles_per_sec") or 1e9)
    events = sorted(rec.events, key=lambda e: (e.t, e.component, e.seq))
    shown = events[:max(0, n)]
    t0 = events[0].t if events else 0
    lines = [f"First {len(shown):,} of {len(events):,} events, in time order (ms from the first event):",
             f"  {'time ms':>10}  {'component':18} {'tid':>4}  {'event':9} {'type':>6} {'bytes':>6}  what"]
    for e in shown:
        kind = f"0x{e.type:04x}" if e.type is not None and e.kind in ("send", "receive", "mark") else "-"
        lines.append(f"  {(e.t - t0) / cps * 1000:>10.3f}  {e.component[:18]:18} {e.tid:>4}  {e.kind:9} {kind:>6} "
                     f"{e.full_length:>6}  {describe(e)}")
    return lines


def label_paths(events: list[Event]) -> None:
    """Name each message sent on a file descriptor by what that descriptor was opened on.

    On QNX a file descriptor is a connection ID, and the preload library records each open()
    with its descriptor and path: so a read sent on descriptor 3 after open("/dev/can0") gave 3
    went to /dev/can0. A close (_IO_CLOSE) ends the name; a reused descriptor gets the new one.
    """
    opened: dict[tuple, str] = {}        # (component, pid, fd) -> path
    closing: dict[tuple, str] = {}       # a close in flight: its return is still that device's
    for e in sorted(events, key=lambda e: (e.t, e.component, e.seq)):
        key = (e.component, e.pid, e.id)
        if e.kind == "open":
            e.path = opened[key] = open_path(e)
        elif e.kind == "send" and key in opened:
            e.path = opened[key]
            if e.type == IO_CLOSE:
                closing[(e.component, e.pid, e.tid, e.id)] = opened.pop(key)
        elif e.kind == "send_done":
            e.path = closing.pop((e.component, e.pid, e.tid, e.id), None) or opened.get(key)


@dataclass
class ComponentReport:
    events: int
    dropped: int
    gaps: int
    kinds: dict
    span_ms: float


@dataclass
class RecordingReport:
    components: dict[str, ComponentReport]
    complete: bool
    problems: list[str]
    trials_marked: int

    def to_dict(self) -> dict:
        return {"complete": self.complete, "problems": self.problems, "trials_marked": self.trials_marked,
                "components": {k: vars(v) for k, v in self.components.items()}}


def inspect(rec: Recording) -> RecordingReport:
    cps = float(rec.meta.get("cycles_per_sec") or 1e9)
    by_comp: dict[str, list[Event]] = defaultdict(list)
    for ev in rec.events:
        by_comp[ev.component].append(ev)
    problems: list[str] = []
    if rec.truncated:
        problems.append("The last line was cut off: the recorder stopped while writing.")
    if rec.summary is None:
        problems.append("No summary line: the recorder did not finish cleanly, so events may be missing.")
    if not rec.events:
        problems.append("The recording contains no events, so completeness cannot be established.")
    reports: dict[str, ComponentReport] = {}
    # --all recordings list no components up front: use what the summary and events show.
    declared = set(rec.meta.get("components") or [])
    names = sorted(declared | set(by_comp) | set(rec.summary or {}))
    if declared and not rec.meta.get("discover") and set(by_comp) - declared:
        problems.append("Events from undeclared components.")
    for name in names:
        evs = sorted(by_comp.get(name, []), key=lambda e: e.seq)
        gaps = sum(1 for a, b in zip(evs, evs[1:]) if b.seq != a.seq + 1)
        if evs and evs[0].seq != 0:
            gaps += 1
        info = (rec.summary or {}).get(name, {})
        if rec.summary is not None and (name not in rec.summary or info.get("events") != len(evs)):
            problems.append(f"{name}: summary event count missing or inconsistent")
        dropped = int(info.get("dropped", 0))
        unread = int(info.get("unread", 0))
        if unread:
            problems.append(f"{name}: {unread} events were claimed but never finished (was it killed mid-write?)")
        if rec.summary is not None and not info.get("opened", bool(evs)):
            problems.append(f"{name}: never recorded (did it start with DLAB_RECORD=1?)")
        elif rec.summary is not None and not evs:
            problems.append(f"{name}: opened but no events were captured; completeness cannot be established")
        if dropped:
            problems.append(f"{name}: {dropped} events dropped because its ring was full")
        if gaps:
            problems.append(f"{name}: {gaps} gaps in its sequence numbers")
        span = (evs[-1].t - evs[0].t) / cps * 1000 if len(evs) > 1 else 0.0
        reports[name] = ComponentReport(len(evs), dropped, gaps, dict(Counter(e.kind for e in evs)), span)
    marked = sum(1 for e in rec.events if e.kind == "mark" and e.id == 1 and e.status > 0)
    return RecordingReport(reports, not problems, problems, marked)


def label_connections(events: list[Event]) -> None:
    """Correlate observed lifecycles in ring sequence order, not wall-clock order.

    Direct attach IDs and file paths are diagnostic only. A name is a candidate
    for a future allowlisted replay, never authorization to send a message.
    """
    active = {}
    generations = {}
    pending = {}
    for e in sorted(events, key=lambda e: (e.component, e.pid, e.seq)):
        key = (e.component, e.pid, e.id)
        call = (*key, e.tid)
        e.destination = None
        e.connection_generation = None
        if e.kind in {"open", "name_open", "attach"}:
            generations[key] = generations.get(key, 0) + 1
            dest = None
            if e.payload_complete:
                if e.kind == "attach" and len(e.payload) == 20:
                    import struct
                    dest = ("attach", *struct.unpack("<IIIII", e.payload))
                elif e.kind != "attach":
                    try:
                        name = e.payload.decode("utf-8", "strict")
                        if name and "\x00" not in name:
                            dest = (e.kind, name)
                    except UnicodeError:
                        pass
            active[key] = (dest, generations[key])
        elif e.kind == "detach":
            active.pop(key, None)
        elif e.kind in {"send", "pulse"}:
            e.destination, e.connection_generation = active.get(key, (None, None))
            if e.kind == "send":
                pending[call] = (e.destination, e.connection_generation)
                if e.type == IO_CLOSE and e.destination and e.destination[0] == "open":
                    active.pop(key, None)
        elif e.kind == "send_done":
            e.destination, e.connection_generation = pending.pop(call, (None, None))
