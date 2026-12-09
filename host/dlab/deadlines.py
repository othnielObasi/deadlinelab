"""Measure your own deadlines in any recording.

A deadline names two events and a time budget: "from the moment the
sensor sends its reading to the moment the motor driver receives the
command, at most 5 ms". DeadlineLab finds every pair of those events in a
recording, times each one, and writes a results file that `dlab analyze`,
`compare`, `replay-plan`, `report` and the dashboard read like any other.

Deadlines are written in a small TOML file:

    [[deadline]]
    name = "estop"                 # one word; names the results file
    budget_us = 5000
    pair = "id"                    # "id": both messages carry the same ID
                                   # "order": first in, first out

    [deadline.start]
    component = "estop-sensor"     # the recorded program
    event = "send"                 # send, receive, reply, pulse or mark
    type = 0x1001                  # optional: the message's first 2 bytes

    [deadline.end]
    component = "estop-actuator"
    event = "receive"
    type = 0x1003

    [deadline.id]                  # pair = "id": where the ID sits in both messages
    offset = 4
    size = 4

For `event = "mark"` (a dlab_rec_mark() call in your code), give `code`
instead of `type`; the mark's value is its ID. A side can override the
shared ID position with its own `id_offset` and `id_size`.

POSIX I/O to a device (read, write, devctl...) is a message too: QNX's C
library sends it with MsgSend on the file descriptor, and the preload
library records open() with its path. Time one call from its start to its
own return with `pair = "call"`:

    [[deadline]]
    name = "can-read"
    budget_us = 2000
    pair = "call"                  # each call to its own return, per thread

    [deadline.start]
    component = "can-logger"
    event = "send"
    io = "read"                    # read, write, devctl, lseek, close...
    path = "/dev/can*"             # optional: the device, from its open(); * matches anything

With `pair = "call"` the end is the same call's return, so [deadline.end]
can be left out.

A start that never gets its end within the budget, by the end of the
recording, is counted as *unanswered*: the response never came, which is
the worst kind of late. Starts still within their budget when the
recording ended are *in flight* and not judged.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from .recording import IO_NAMES, Event, Recording

EVENTS = {"send", "send_done", "receive", "reply", "pulse", "mark", "open"}
PAIRS = ("id", "order", "call")
IO_TYPES: dict[str, set[int]] = {}
for _code, _name in IO_NAMES.items():
    IO_TYPES.setdefault(_name, set()).add(_code)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")


class DeadlineError(ValueError):
    pass


@dataclass
class Matcher:
    component: str
    event: str
    type: int | None = None          # first 2 bytes of the payload, little-endian
    code: int | None = None          # for marks: the mark's code
    id_offset: int | None = None
    id_size: int | None = None
    io: str | None = None            # a QNX I/O message: read, write, devctl...
    path: str | None = None          # the device the descriptor was opened on; * matches anything

    def matches(self, ev: Event) -> bool:
        if ev.component != self.component or ev.kind != self.event:
            return False
        if self.event == "mark":
            return self.code is None or ev.id == self.code
        if self.path is not None and not (ev.path and fnmatchcase(ev.path, self.path)):
            return False
        if self.io is not None and ev.type not in IO_TYPES[self.io]:
            return False
        if self.type is not None:
            return ev.type == self.type
        return True

    def key(self, ev: Event) -> int | None:
        """The ID this event carries, or None if the message is too short to hold it."""
        if self.event == "mark":
            return ev.status                      # dlab_rec_mark(code, value): value is the ID
        end = self.id_offset + self.id_size
        if len(ev.payload) < end:
            return None
        return int.from_bytes(ev.payload[self.id_offset:end], "little")


@dataclass
class Deadline:
    name: str
    budget_us: float
    pair: str
    start: Matcher
    end: Matcher


@dataclass
class DeadlineResult:
    deadline: Deadline
    trials: list[dict] = field(default_factory=list)
    unanswered: int = 0              # starts that never got their end within budget
    in_flight: int = 0               # starts too recent to judge when the recording ended
    unmatched_ends: int = 0          # ends with no start to pair with
    unreadable_ids: int = 0          # messages too short to hold the ID

    @property
    def misses(self) -> int:
        return sum(1 for t in self.trials if t["miss"])


def _matcher(raw: object, where: str, shared_id: dict | None, pair: str) -> Matcher:
    if not isinstance(raw, dict):
        raise DeadlineError(f"{where}: missing (add a [{where}] table)")
    unknown = set(raw) - {"component", "event", "type", "code", "id_offset", "id_size", "io", "path"}
    if unknown:
        raise DeadlineError(f"{where}: unknown setting {sorted(unknown)[0]!r}")
    component = raw.get("component")
    if not isinstance(component, str) or not component:
        raise DeadlineError(f"{where}: component is required (the recorded program's name)")
    event = raw.get("event")
    if event not in EVENTS:
        raise DeadlineError(f"{where}: event must be one of {', '.join(sorted(EVENTS))}")
    m = Matcher(component=component, event=event)
    for key in ("type", "code", "id_offset", "id_size"):
        value = raw.get(key)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise DeadlineError(f"{where}: {key} must be a whole number of 0 or more")
    if event == "mark":
        if raw.get("type") is not None:
            raise DeadlineError(f"{where}: a mark has a code, not a type")
        m.code = raw.get("code")
    else:
        if raw.get("code") is not None:
            raise DeadlineError(f"{where}: only marks have a code; use type for messages")
        m.type = raw.get("type")
        if m.type is not None and m.type > 0xFFFF:
            raise DeadlineError(f"{where}: type is the message's first 2 bytes, so at most 0xFFFF")
    io, path = raw.get("io"), raw.get("path")
    if io is not None:
        if io not in IO_TYPES:
            raise DeadlineError(f"{where}: io must be one of {', '.join(sorted(IO_TYPES))}")
        if event != "send":
            raise DeadlineError(f"{where}: io names a request, so it goes with event = \"send\"")
        if raw.get("type") is not None:
            raise DeadlineError(f"{where}: give io or type, not both")
        m.io = io
    if path is not None:
        if not isinstance(path, str) or not path:
            raise DeadlineError(f"{where}: path must be a path such as \"/dev/can0\" (* matches anything)")
        if event not in ("send", "send_done", "open"):
            raise DeadlineError(f"{where}: path names a device, so it goes with send, send_done or open")
        m.path = path
    if pair == "id" and event != "mark":
        m.id_offset = raw.get("id_offset", (shared_id or {}).get("offset"))
        m.id_size = raw.get("id_size", (shared_id or {}).get("size"))
        if m.id_offset is None or m.id_size is None:
            raise DeadlineError(f"{where}: pair = \"id\" needs the ID's position: add [deadline.id] offset and size")
        if m.id_size not in (1, 2, 4, 8):
            raise DeadlineError(f"{where}: the ID's size must be 1, 2, 4 or 8 bytes")
        if m.id_offset + m.id_size > 48:
            raise DeadlineError(f"{where}: the ID must lie within the first 48 bytes, which is all a recording keeps")
    return m


def _call_end(raw: object, start: Matcher, where: str) -> Matcher:
    """pair = "call": the end is the same call's return, on the same thread and descriptor."""
    if start.event != "send":
        raise DeadlineError(f"{where} start: pair = \"call\" times a call, so the start is event = \"send\"")
    if raw is None:
        return Matcher(component=start.component, event="send_done")
    if not isinstance(raw, dict) or set(raw) - {"component", "event"} \
            or raw.get("component", start.component) != start.component or raw.get("event", "send_done") != "send_done":
        raise DeadlineError(f"{where} end: with pair = \"call\" the end is the call's own return: leave [deadline.end] "
                            "out, or give only the same component and event = \"send_done\"")
    return Matcher(component=start.component, event="send_done")


def parse_deadlines(text: str) -> list[Deadline]:
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise DeadlineError(f"not valid TOML: {exc}") from None
    raw_list = doc.get("deadline")
    if not isinstance(raw_list, list) or not raw_list:
        raise DeadlineError("no deadlines: add at least one [[deadline]] table")
    out, names = [], set()
    for i, raw in enumerate(raw_list, start=1):
        where = f"deadline {i}"
        unknown = set(raw) - {"name", "budget_us", "pair", "start", "end", "id"}
        if unknown:
            raise DeadlineError(f"{where}: unknown setting {sorted(unknown)[0]!r}")
        name = raw.get("name")
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise DeadlineError(f"{where}: name must be one word of letters, digits, '.', '_' or '-'")
        where = f"deadline {name!r}"
        if name in names:
            raise DeadlineError(f"{where}: name used twice")
        names.add(name)
        budget = raw.get("budget_us")
        if isinstance(budget, bool) or not isinstance(budget, (int, float)) or not 0 < budget <= 10_000_000:
            raise DeadlineError(f"{where}: budget_us must be a number of microseconds, above 0 and at most 10 s")
        pair = raw.get("pair", "id")
        if pair not in PAIRS:
            raise DeadlineError(f"{where}: pair must be \"id\", \"order\" or \"call\"")
        shared = raw.get("id")
        if shared is not None and not isinstance(shared, dict):
            raise DeadlineError(f"{where}: id must be a table with offset and size")
        start = _matcher(raw.get("start"), f"{where} start", shared, pair)
        if pair == "call":
            end = _call_end(raw.get("end"), start, where)
        else:
            end = _matcher(raw.get("end"), f"{where} end", shared, pair)
        out.append(Deadline(name, float(budget), pair, start, end))
    return out


def load_deadlines(path: str | Path) -> list[Deadline]:
    return parse_deadlines(Path(path).read_text(encoding="utf-8"))


def _measure_calls(rec: Recording, deadline: Deadline, cps: float) -> DeadlineResult:
    """pair = "call": each matching call, from its send to its own return.

    A thread has at most one call in progress (MsgSend blocks until the reply), so the next
    send_done on that thread is that call's return: concurrent threads, and other calls on the
    same device, cannot be paired with the wrong start.
    """
    res = DeadlineResult(deadline)
    in_call: dict[tuple, tuple[int, Event]] = {}       # (component, pid, tid) -> (number, start)
    number = 0
    for ev in sorted(rec.events, key=lambda e: (e.t, e.component, e.seq)):
        thread = (ev.component, ev.pid, ev.tid)
        if ev.kind == "send":
            in_call.pop(thread, None)                   # a new call: any earlier one has returned unseen
            if deadline.start.matches(ev):
                number += 1
                in_call[thread] = (number, ev)
        elif ev.kind == "send_done" and thread in in_call and ev.component == deadline.end.component:
            n, start = in_call.pop(thread)
            if ev.id != start.id:
                continue                                # not this call's return: leave the start unjudged
            response = (ev.t - start.t) * 1e6 / cps
            res.trials.append({"trial": n, "t_signal": start.t, "t_arrive": ev.t,
                               "response_us": round(response, 1), "miss": response > deadline.budget_us})
    last_t = max((e.t for e in rec.events), default=0)
    for _, start in in_call.values():
        if (last_t - start.t) * 1e6 / cps > deadline.budget_us:
            res.unanswered += 1
        else:
            res.in_flight += 1
    res.trials.sort(key=lambda t: t["trial"])
    return res


def measure(rec: Recording, deadline: Deadline) -> DeadlineResult:
    """Pair start and end events and time each pair against the budget."""
    cps = float(rec.meta.get("cycles_per_sec") or 0)
    if cps <= 0:
        raise DeadlineError(f"{rec.path}: the recording has no cycles_per_sec")
    if deadline.pair == "call":
        return _measure_calls(rec, deadline, cps)
    res = DeadlineResult(deadline)
    events = sorted(rec.events, key=lambda e: (e.t, e.component, e.seq))
    pending_by_id: dict[int, deque] = defaultdict(deque)
    pending: deque = deque()
    number = 0
    for ev in events:
        # A start and an end can be the same kind of event (say, two receives);
        # an event that could close a pending start does so before opening a new one.
        is_end = deadline.end.matches(ev)
        is_start = deadline.start.matches(ev)
        if is_end:
            unreadable = False
            if deadline.pair == "id":
                key = deadline.end.key(ev)
                unreadable = key is None
                queue = pending_by_id.get(key) if key is not None else None
                if unreadable:
                    res.unreadable_ids += 1
            else:
                queue = pending
            if unreadable:
                pass
            elif queue:
                n, start = queue.popleft()
                response = (ev.t - start.t) * 1e6 / cps
                res.trials.append({"trial": n, "t_signal": start.t, "t_arrive": ev.t,
                                   "response_us": round(response, 1), "miss": response > deadline.budget_us})
            elif not is_start:
                res.unmatched_ends += 1
            if not is_start:
                continue
        if is_start:
            number += 1
            if deadline.pair == "id":
                key = deadline.start.key(ev)
                if key is None:
                    res.unreadable_ids += 1
                    continue
                pending_by_id[key].append((number, ev))
            else:
                pending.append((number, ev))
    last_t = events[-1].t if events else 0
    leftovers = list(pending) + [item for q in pending_by_id.values() for item in q]
    for _, start in leftovers:
        if (last_t - start.t) * 1e6 / cps > deadline.budget_us:
            res.unanswered += 1
        else:
            res.in_flight += 1
    res.trials.sort(key=lambda t: t["trial"])
    return res


def write_results(res: DeadlineResult, rec: Recording, path: str | Path) -> Path:
    """Write the same results format the e-stop actuator writes, so every tool reads it."""
    path = Path(path)
    meta = {
        "label": res.deadline.name,
        "deadline_us": res.deadline.budget_us,
        "cycles_per_sec": rec.meta.get("cycles_per_sec"),
        "source": rec.meta.get("source", "unknown"),
        "derived_from": Path(rec.path).name,
        "unanswered": res.unanswered,
        "in_flight": res.in_flight,
        "unmatched_ends": res.unmatched_ends,
    }
    with path.open("w", encoding="utf-8") as out:
        out.write(json.dumps({"meta": meta}) + "\n")
        for t in res.trials:
            out.write(json.dumps(t) + "\n")
    return path


def flows(rec: Recording) -> list[tuple[str, str, int | None, int, int, str]]:
    """What is in a recording: (component, event, message type or mark code, count, payload bytes
    kept, what it is). `what` names QNX I/O and the device it went to, such as "read /dev/can0".

    Helps write a deadline file: the start and end you want are usually
    among the most frequent sends and receives.
    """
    counts: Counter = Counter()
    size: dict = {}
    for ev in rec.events:
        if ev.kind in ("send_done", "reply"):
            continue
        tag = ev.id if ev.kind == "mark" else (None if ev.kind == "open" else ev.type)
        what = ""
        if ev.kind == "open":
            what = f"open {ev.path}"
        elif ev.io:
            # No path: a descriptor opened before recording began (stdin, stdout, stderr...).
            # QNX side-channel connections (0x40000000 and up) are not file descriptors.
            what = f"{ev.io} {ev.path}" if ev.path else (f"{ev.io} fd {ev.id}" if 0 <= ev.id < 0x40000000 else ev.io)
        k = (ev.component, ev.kind, tag, what)
        counts[k] += 1
        size[k] = max(size.get(k, 0), ev.length)
    return [(c, k, tag, n, size[(c, k, tag, w)], w) for (c, k, tag, w), n in
            sorted(counts.items(), key=lambda item: (-item[1], item[0][0], item[0][1], item[0][3]))]
