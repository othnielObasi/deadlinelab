"""Read recordings written by dlab-recorder (recording-<mode>.dlr).

JSON lines: a meta line, one line per recorded event, and a closing
summary with events and drops per component. A recording with drops,
gaps in a component's sequence numbers, or no summary (the recorder did
not finish cleanly) is incomplete and must not be used for replay
evidence; inspect() says so.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .results import ResultFormatError

KINDS = {"send", "send_done", "receive", "reply", "pulse", "mark", "open"}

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


def load_recording(path: str | Path) -> Recording:
    path = Path(path)
    meta = None
    events: list[Event] = []
    summary = None
    truncated = False
    with path.open() as handle:
        lines = handle.read().split("\n")
    last = max((i for i, text in enumerate(lines) if text.strip()), default=-1)
    for number, line in enumerate(lines, start=1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            if number - 1 == last and summary is None:
                # A recorder killed mid-write leaves half a line. Keep what
                # came before; inspect() reports the recording as incomplete.
                truncated = True
                continue
            raise ResultFormatError(f"{path}:{number}: not valid JSON ({exc.msg})") from exc
        if "meta" in obj:
            meta = obj["meta"]
        elif "summary" in obj:
            summary = obj["summary"]
        else:
            try:
                if obj["k"] not in KINDS:
                    raise ResultFormatError(f"{path}:{number}: unknown event kind {obj['k']!r}")
                events.append(Event(
                    component=obj["c"], seq=int(obj["seq"]), t=int(obj["t"]), pid=int(obj["pid"]),
                    tid=int(obj["tid"]), kind=obj["k"], id=int(obj["id"]), status=int(obj["st"]),
                    length=int(obj["len"]), full_length=int(obj["full"]), payload=bytes.fromhex(obj["p"]),
                ))
            except (KeyError, ValueError) as exc:
                raise ResultFormatError(f"{path}:{number}: malformed event ({exc})") from exc
    if meta is None or meta.get("kind") != "recording":
        raise ResultFormatError(f"{path}: not a DeadlineLab recording (no recording meta line)")
    label_paths(events)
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
    reports: dict[str, ComponentReport] = {}
    # --all recordings list no components up front: use what the summary and events show.
    names = rec.meta.get("components") or sorted(set(by_comp) | set(rec.summary or {}))
    for name in names:
        evs = sorted(by_comp.get(name, []), key=lambda e: e.seq)
        gaps = sum(1 for a, b in zip(evs, evs[1:]) if b.seq != a.seq + 1)
        if evs and evs[0].seq != 0:
            gaps += 1
        info = (rec.summary or {}).get(name, {})
        dropped = int(info.get("dropped", 0))
        unread = int(info.get("unread", 0))
        if unread:
            problems.append(f"{name}: {unread} events were claimed but never finished (was it killed mid-write?)")
        if rec.summary is not None and not info.get("opened", bool(evs)):
            problems.append(f"{name}: never recorded (did it start with DLAB_RECORD=1?)")
        if dropped:
            problems.append(f"{name}: {dropped} events dropped because its ring was full")
        if gaps:
            problems.append(f"{name}: {gaps} gaps in its sequence numbers")
        span = (evs[-1].t - evs[0].t) / cps * 1000 if len(evs) > 1 else 0.0
        reports[name] = ComponentReport(len(evs), dropped, gaps, dict(Counter(e.kind for e in evs)), span)
    marked = sum(1 for e in rec.events if e.kind == "mark" and e.id == 1 and e.status > 0)
    return RecordingReport(reports, not problems, problems, marked)
