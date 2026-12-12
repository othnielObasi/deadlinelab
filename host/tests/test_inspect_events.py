"""dlab inspect-recording --events N: a recording, read by a person.

A recording is one JSON line per message with its first bytes in hex, and the evidence
recordings run to 120,000 lines: too big for GitHub to show, and unreadable raw. --events
prints the first N events in time order as plain lines: when, which program, what kind,
and what it was (an I/O call named by its device, a message on a connection, a reply).
"""
import json

from dlab.cli import main
from dlab.recording import event_lines, load_recording

CPS = 1_000_000_000          # cycles per second: 1 cycle = 1 ns


def write(path, events):
    lines = [json.dumps({"meta": {"kind": "recording", "version": 1, "label": "unit", "cycles_per_sec": CPS,
                                  "payload_max": 48, "source": "qnx-target"}})]
    seqs: dict[str, int] = {}
    for t, c, kind, ident, payload, full in events:
        seq = seqs.get(c, 0)
        seqs[c] = seq + 1
        lines.append(json.dumps({"c": c, "seq": seq, "t": t, "pid": 7, "tid": 1, "k": kind, "id": ident, "st": 0,
                                 "len": len(payload), "full": full, "p": payload.hex()}))
    lines.append(json.dumps({"summary": {c: {"events": n, "dropped": 0, "unread": 0, "opened": True} for c, n in seqs.items()}}))
    path.write_text("\n".join(lines) + "\n")
    return path


def dd_recording(tmp_path):
    return write(tmp_path / "dd.dlr", [
        (1_000_000, "dd", "open", 3, b"/dev/hd0", 8),
        (1_010_000, "dd", "send", 3, (0x0101).to_bytes(2, "little") + bytes(14), 16),
        (1_023_000, "dd", "send_done", 3, bytes(16), 4096),
        (2_000_000, "sensor", "send", 5, (0x0201).to_bytes(2, "little") + bytes(6), 8),
    ])


def test_events_read_as_plain_lines_in_time_order(tmp_path):
    lines = event_lines(load_recording(dd_recording(tmp_path)), 10)
    assert lines[0].startswith("First 4 of 4 events")
    body = lines[2:]
    assert "open /dev/hd0" in body[0]
    assert "0x0101" in body[1] and "read /dev/hd0" in body[1]
    assert "0.010" in body[1]                       # ms from the first event
    assert "reply" in body[2] and "/dev/hd0" in body[2]
    assert "message on connection 5" in body[3] and "0x0201" in body[3]


def test_cli_prints_the_first_n_events_after_the_summary(tmp_path, capsys):
    assert main(["inspect-recording", str(dd_recording(tmp_path)), "--events", "2"]) == 0
    out = capsys.readouterr().out
    assert "Complete: no drops, no gaps." in out
    assert "First 2 of 4 events" in out
    assert "read /dev/hd0" in out and "message on connection" not in out
