"""POSIX I/O in recordings: each message named by its device, and calls timed to their own return.

On QNX 8.0 the C library sends read(), write() and devctl() as I/O messages with MsgSend on the
file descriptor; the preload library records open() with its path. These tests build such
recordings by hand, the same shape the recorder writes.
"""

import json
import struct

import pytest

from dlab.cli import main
from dlab.deadlines import DeadlineError, flows, measure, parse_deadlines
from dlab.recording import load_recording

CPS = 1_000_000_000          # 1 cycle = 1 ns
READ, WRITE, DEVCTL, CLOSE = 0x101, 0x102, 0x106, 0x116


def io_msg(type_, nbytes=64):
    return struct.pack("<HHIII", type_, 0, nbytes, 0, 0)      # struct _io_read / _io_write: 16 bytes


def e(comp, t_us, kind, id=0, payload=b"", tid=1, st=0, full=None):
    return {"c": comp, "t": int(t_us * 1000), "pid": 7, "tid": tid, "k": kind, "id": id, "st": st,
            "len": len(payload), "full": len(payload) if full is None else full, "p": payload.hex()}


def call(comp, t_us, fd, type_, took_us, tid=1):
    """One I/O call: the request on fd at t, and its return took_us later."""
    return [e(comp, t_us, "send", fd, io_msg(type_), tid), e(comp, t_us + took_us, "send_done", fd, b"", tid, st=64)]


def opened(comp, t_us, fd, path):
    return e(comp, t_us, "open", fd, path.encode())


def write_recording(path, events):
    comps = sorted({x["c"] for x in events})
    lines = [json.dumps({"meta": {"kind": "recording", "version": 1, "label": "io", "cycles_per_sec": CPS,
                                  "payload_max": 48, "source": "qnx-target", "components": comps}})]
    seqs = {}
    for x in sorted(events, key=lambda x: x["t"]):
        x["seq"] = seqs.get(x["c"], 0)
        seqs[x["c"]] = x["seq"] + 1
        lines.append(json.dumps(x))
    lines.append(json.dumps({"summary": {c: {"events": seqs[c], "dropped": 0, "unread": 0, "opened": True} for c in comps}}))
    path.write_text("\n".join(lines) + "\n")
    return path


def test_each_message_is_named_by_the_device_its_descriptor_was_opened_on(tmp_path):
    events = [opened("logger", 0, 3, "/dev/can0"), opened("logger", 1, 4, "/dev/can1"),
              *call("logger", 10, 3, READ, 100), *call("logger", 20, 4, READ, 100),
              *call("logger", 300, 3, CLOSE, 5),                  # close(3): the name goes with it
              opened("logger", 400, 3, "/dev/ser1"),              # descriptor 3 reused for another device
              *call("logger", 500, 3, WRITE, 50),
              *call("logger", 600, 9, READ, 10)]                  # never opened while recording: no name
    rec = load_recording(write_recording(tmp_path / "io.dlr", events))
    sends = [(x.io, x.path) for x in sorted(rec.events, key=lambda x: x.t) if x.kind == "send"]
    assert sends == [("read", "/dev/can0"), ("read", "/dev/can1"), ("close", "/dev/can0"),
                     ("write", "/dev/ser1"), ("read", None)]
    close_return = [x for x in rec.events if x.kind == "send_done" and x.t == 305_000][0]
    assert close_return.path == "/dev/can0"                  # a close's return still belongs to that device


def test_a_long_path_keeps_its_end_and_says_so(tmp_path):
    tail = "x" * 34 + "/dev/sensor-07"                         # the 48 bytes the recording keeps
    rec = load_recording(write_recording(tmp_path / "long.dlr", [e("logger", 0, "open", 3, tail.encode(), full=70),
                                                                 *call("logger", 10, 3, READ, 5)]))
    assert [x.path for x in rec.events if x.kind == "send"] == ["..." + tail]
    spec = parse_deadlines('''
[[deadline]]
name = "sensor"
budget_us = 100
pair = "call"
[deadline.start]
component = "logger"
event = "send"
io = "read"
path = "*/dev/sensor-07"
''')
    assert len(measure(rec, spec[0]).trials) == 1


CAN0_READS = '''
[[deadline]]
name = "can0-read"
budget_us = 1000
pair = "call"
[deadline.start]
component = "logger"
event = "send"
io = "read"
path = "/dev/can0"
'''


def test_call_times_each_read_to_its_own_return_even_with_threads_overlapping(tmp_path):
    # Two threads read /dev/can0 at once. Thread 2's read starts later but returns first:
    # pairing by order would give each the other's time. pair = "call" must not.
    events = [opened("logger", 0, 3, "/dev/can0"),
              *call("logger", 100, 3, READ, 1500, tid=1),        # 1,500 us: late
              *call("logger", 200, 3, READ, 300, tid=2)]         # 300 us: on time
    res = measure(load_recording(write_recording(tmp_path / "t.dlr", events)), parse_deadlines(CAN0_READS)[0])
    assert [(t["response_us"], t["miss"]) for t in res.trials] == [(1500.0, True), (300.0, False)]


def test_call_counts_only_the_named_operation_on_the_named_device(tmp_path):
    events = [opened("logger", 0, 3, "/dev/can0"), opened("logger", 1, 4, "/dev/can1"),
              *call("logger", 10, 3, READ, 200), *call("logger", 300, 4, READ, 5000),   # can1: not this deadline
              *call("logger", 6000, 3, WRITE, 5000),                                    # a write: not this deadline
              *call("logger", 12000, 3, DEVCTL, 50), *call("logger", 13000, 3, READ, 900)]
    res = measure(load_recording(write_recording(tmp_path / "f.dlr", events)), parse_deadlines(CAN0_READS)[0])
    assert [t["response_us"] for t in res.trials] == [200.0, 900.0]
    assert res.misses == 0 and res.unanswered == 0 and res.unmatched_ends == 0


def test_a_read_that_never_returns_is_unanswered(tmp_path):
    events = [opened("logger", 0, 3, "/dev/can0"), e("logger", 10, "send", 3, io_msg(READ)),
              *call("logger", 5000, 4, WRITE, 10, tid=2)]        # the recording runs on past the budget
    res = measure(load_recording(write_recording(tmp_path / "u.dlr", events)), parse_deadlines(CAN0_READS)[0])
    assert res.trials == [] and res.unanswered == 1


def test_suggest_names_io_and_its_device(tmp_path, capsys):
    events = [opened("logger", 0, 3, "/dev/can0"), *call("logger", 10, 3, READ, 5), *call("logger", 20, 3, READ, 5)]
    path = write_recording(tmp_path / "s.dlr", events)
    rows = flows(load_recording(path))
    assert ("logger", "send", READ, 2, 16, "read /dev/can0") in rows
    assert ("logger", "open", None, 1, 9, "open /dev/can0") in rows
    assert main(["deadlines", "--suggest", str(path)]) == 0
    assert "read /dev/can0" in capsys.readouterr().out


@pytest.mark.parametrize("bad, message", [
    (CAN0_READS.replace('io = "read"', 'io = "fly"'), "io must be one of"),
    (CAN0_READS.replace('event = "send"', 'event = "receive"'), "goes with event"),
    (CAN0_READS.replace('io = "read"', 'io = "read"\ntype = 0x101'), "io or type, not both"),
    (CAN0_READS + '[deadline.end]\ncomponent = "other"\nevent = "send_done"\n', "the call's own return"),
    (CAN0_READS.replace('pair = "call"', 'pair = "sideways"'), "pair must be"),
])
def test_bad_io_deadlines_get_a_clear_message(bad, message):
    with pytest.raises(DeadlineError, match=message):
        parse_deadlines(bad)
