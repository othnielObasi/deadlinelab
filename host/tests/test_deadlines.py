"""dlab deadlines: measuring your own deadlines in any recording."""

import json
import os
import struct
import subprocess
from pathlib import Path

import pytest

from dlab.cli import main
from dlab.deadlines import DeadlineError, flows, load_deadlines, measure, parse_deadlines, write_results
from dlab.recording import load_recording
from dlab.results import load_results
from dlab.stats import summarize

ROOT = Path(__file__).resolve().parents[2]
CPS = 1_000_000_000          # 1 cycle = 1 ns, so microseconds are easy to read


def ev(comp, seq, t_us, kind, payload=b"", id=0, st=0):
    return {"c": comp, "seq": seq, "t": int(t_us * 1000), "pid": 1, "tid": 1, "k": kind, "id": id, "st": st,
            "len": len(payload), "full": len(payload), "p": payload.hex()}


def estop_msg(type_, trial):
    return struct.pack("<HHIQ", type_, 0, trial, 0)


def write_recording(path, events, source="qnx-target", summary=True):
    comps = sorted({e["c"] for e in events})
    lines = [json.dumps({"meta": {"kind": "recording", "version": 1, "label": "unit", "cycles_per_sec": CPS,
                                  "payload_max": 48, "source": source, "components": comps}})]
    seqs = {}
    for e in sorted(events, key=lambda e: e["t"]):
        e["seq"] = seqs.get(e["c"], 0)
        seqs[e["c"]] = e["seq"] + 1
        lines.append(json.dumps(e))
    if summary:
        lines.append(json.dumps({"summary": {c: {"events": seqs.get(c, 0), "dropped": 0, "unread": 0, "opened": True}
                                             for c in comps}}))
    path.write_text("\n".join(lines) + "\n")
    return path


ESTOP_SPEC = (ROOT / "examples" / "estop-deadlines.toml").read_text()


def estop_events(responses_us, period_us=10_000):
    """Sensor sends trial n at n*period; the actuator receives it response_us later."""
    out = []
    for n, r in enumerate(responses_us, start=1):
        t0 = n * period_us
        out.append(ev("estop-sensor", 0, t0, "send", estop_msg(0x1001, n)))
        out.append(ev("estop-controller", 0, t0 + 5, "receive", estop_msg(0x1001, n), id=7))
        if r is not None:
            out.append(ev("estop-actuator", 0, t0 + r, "receive", estop_msg(0x1003, n), id=9))
    return out


def test_estop_spec_measures_each_stop_against_its_budget(tmp_path):
    rec = load_recording(write_recording(tmp_path / "r.dlr", estop_events([800, 6000, 1200, 5000.4])))
    [spec] = parse_deadlines(ESTOP_SPEC)
    res = measure(rec, spec)
    assert [t["trial"] for t in res.trials] == [1, 2, 3, 4]
    assert [t["response_us"] for t in res.trials] == [800.0, 6000.0, 1200.0, 5000.4]
    assert [t["miss"] for t in res.trials] == [False, True, False, True]
    assert res.unanswered == res.unmatched_ends == res.in_flight == 0


def test_pairs_by_id_even_when_responses_overtake_each_other(tmp_path):
    # Trial 1 is slow (9 ms) and finishes after trial 2 (0.5 ms): pairing by
    # ID must still give each stop its own time; pairing by order would not.
    events = estop_events([9000, None], period_us=1000)
    events.append(ev("estop-actuator", 0, 2000 + 500, "receive", estop_msg(0x1003, 2)))
    rec = load_recording(write_recording(tmp_path / "r.dlr", events))
    [spec] = parse_deadlines(ESTOP_SPEC)
    res = measure(rec, spec)
    assert {t["trial"]: t["response_us"] for t in res.trials} == {1: 9000.0, 2: 500.0}


def test_order_pairing_for_flows_without_an_id(tmp_path):
    spec = ESTOP_SPEC.replace('pair = "id"', 'pair = "order"').split("[deadline.id]")[0]
    rec = load_recording(write_recording(tmp_path / "r.dlr", estop_events([700, 800, 900])))
    [d] = parse_deadlines(spec)
    assert [t["response_us"] for t in measure(rec, d).trials] == [700.0, 800.0, 900.0]


def test_a_stop_that_never_arrives_is_unanswered_not_ignored(tmp_path):
    # Trial 2 never reaches the actuator. Trial 4's response is still within
    # budget when the recording ends, so it is in flight, not judged.
    events = estop_events([800, None, 900])
    events.append(ev("estop-sensor", 0, 4 * 10_000, "send", estop_msg(0x1001, 4)))
    rec = load_recording(write_recording(tmp_path / "r.dlr", events))
    [spec] = parse_deadlines(ESTOP_SPEC)
    res = measure(rec, spec)
    assert len(res.trials) == 2
    assert res.unanswered == 1          # trial 2: 20+ ms with no answer
    assert res.in_flight == 1           # trial 4: the recording ended at once


def test_ends_without_a_start_are_counted(tmp_path):
    events = [ev("estop-actuator", 0, 100, "receive", estop_msg(0x1003, 99))] + estop_events([800])
    res = measure(load_recording(write_recording(tmp_path / "r.dlr", events)), parse_deadlines(ESTOP_SPEC)[0])
    assert res.unmatched_ends == 1 and len(res.trials) == 1


def test_marks_work_as_start_and_end(tmp_path):
    spec = """
[[deadline]]
name = "frame"
budget_us = 1000
[deadline.start]
component = "camera"
event = "mark"
code = 10
[deadline.end]
component = "planner"
event = "mark"
code = 11
"""
    events = []
    for n, r in enumerate([400, 1500], start=1):
        events.append(ev("camera", 0, n * 5000, "mark", id=10, st=n))
        events.append(ev("planner", 0, n * 5000 + r, "mark", id=11, st=n))
    events.append(ev("planner", 0, 99, "mark", id=12, st=1))        # another code: ignored
    res = measure(load_recording(write_recording(tmp_path / "r.dlr", events)), parse_deadlines(spec)[0])
    assert [(t["response_us"], t["miss"]) for t in res.trials] == [(400.0, False), (1500.0, True)]


def test_results_file_reads_like_any_other_and_keeps_its_source(tmp_path):
    rec = load_recording(write_recording(tmp_path / "r.dlr", estop_events([800, 6000]), source="linux-test-build"))
    res = measure(rec, parse_deadlines(ESTOP_SPEC)[0])
    path = write_results(res, rec, tmp_path / "results-estop.jsonl")
    run = load_results(path)
    assert run.source == "linux-test-build"     # never upgraded to qnx-target
    assert run.deadline_us == 5000
    assert summarize([t.response_us for t in run.trials], run.deadline_us).misses == 1
    assert run.meta["derived_from"] == "r.dlr"


@pytest.mark.parametrize("bad, message", [
    ("", "no deadlines"),
    ("[[deadline]]\nname = 'a b'\n", "one word"),
    ("[[deadline]]\nname = 'x'\nbudget_us = 0\n", "budget_us"),
    ("[[deadline]]\nname = 'x'\nbudget_us = 5\npair = 'maybe'\n", "pair"),
    ("[[deadline]]\nname = 'x'\nbudget_us = 5\n[deadline.start]\ncomponent='a'\nevent='send'\n", "ID's position"),
    ("[[deadline]]\nname = 'x'\nbudget_us = 5\npair='order'\n[deadline.start]\ncomponent='a'\nevent='sent'\n", "event must"),
    ("[[deadline]]\nname = 'x'\nbudget_us = 5\npair='order'\n[deadline.start]\ncomponent='a'\nevent='send'\n", "end: missing"),
    ("[[deadline]]\nname = 'x'\nbudget_us = 5\npair='order'\nbudjet = 1\n", "unknown setting"),
    ("[[deadline]]\nname = 'x'\nbudget_us = 5\n[deadline.id]\noffset = 46\nsize = 4\n"
     "[deadline.start]\ncomponent='a'\nevent='send'\n[deadline.end]\ncomponent='b'\nevent='receive'\n", "first 48 bytes"),
    ("[[deadline]]\nname = 'x'\nbudget_us = 5\npair='order'\n[deadline.start]\ncomponent='a'\nevent='send'\ntype=70000\n"
     "[deadline.end]\ncomponent='b'\nevent='receive'\n", "0xFFFF"),
    ("not toml [", "TOML"),
])
def test_bad_deadline_files_get_a_clear_message(bad, message):
    with pytest.raises(DeadlineError, match=message):
        parse_deadlines(bad)


def test_suggest_lists_message_flows(tmp_path, capsys):
    path = write_recording(tmp_path / "r.dlr", estop_events([800, 900, 1000]))
    rows = flows(load_recording(path))
    assert ("estop-sensor", "send", 0x1001, 3, 16, "") in rows      # an application message: no I/O name
    assert main(["deadlines", "--suggest", str(path)]) == 0
    out = capsys.readouterr().out
    assert "0x1003" in out and "estop-actuator" in out


def test_cli_writes_results_and_flags_late_stops(tmp_path, capsys):
    rec = write_recording(tmp_path / "r.dlr", estop_events([800, 6000]))
    spec = tmp_path / "d.toml"
    spec.write_text(ESTOP_SPEC)
    code = main(["deadlines", str(spec), str(rec), "-o", str(tmp_path / "out")])
    assert code == 3                                    # something was late: scripts can fail a CI job on it
    assert (tmp_path / "out" / "results-estop.jsonl").exists()
    assert "late         1" in capsys.readouterr().out
    on_time = write_recording(tmp_path / "ok.dlr", estop_events([800, 900]))
    assert main(["deadlines", str(spec), str(on_time), "-o", str(tmp_path / "out2")]) == 0


def test_analyze_reports_unanswered(tmp_path, capsys):
    events = estop_events([800] * 30 + [None])
    events.append(ev("estop-controller", 0, 900_000, "receive", estop_msg(0x1001, 999)))   # recording runs on
    rec = load_recording(write_recording(tmp_path / "r.dlr", events))
    res = measure(rec, parse_deadlines(ESTOP_SPEC)[0])
    path = write_results(res, rec, tmp_path / "results-estop.jsonl")
    main(["analyze", str(path)])
    assert "unanswered   1" in capsys.readouterr().out


def test_end_to_end_with_the_real_recorder(tmp_path, host_tools):
    # Two real processes record through the real ring and recorder; the
    # deadline pairs producer A's message n with producer B's message n.
    tag = f"e2e{os.getpid()}"
    a, b = f"{tag}-a", f"{tag}-b"
    out = tmp_path / "rec.dlr"
    ready = tmp_path / "ready"
    rec = subprocess.Popen([str(host_tools / "dlab-recorder"), "--components", f"{a},{b}", "--out", str(out),
                            "--poll-us", "500", "--ready", str(ready)], stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(500):
            if ready.exists():
                break
            subprocess.run(["sleep", "0.01"])
        env = dict(os.environ, DLAB_RECORD="1")
        subprocess.run([str(host_tools / "ring_producer"), a, "50", "1"], env=env, check=True)
        subprocess.run([str(host_tools / "ring_producer"), b, "50", "1"], env=env, check=True)
    finally:
        rec.terminate()
        rec.wait(timeout=10)
    spec = """
[[deadline]]
name = "a-to-b"
budget_us = 10000000
[deadline.id]
offset = 4
size = 4
[deadline.start]
component = "%s"
event = "send"
[deadline.end]
component = "%s"
event = "send"
""" % (a, b)
    recording = load_recording(out)
    assert recording.meta["source"] == "linux-test-build"     # a Linux build never claims to be QNX
    res = measure(recording, parse_deadlines(spec)[0])
    assert len(res.trials) == 50
    assert all(t["response_us"] > 0 for t in res.trials)
    assert res.unmatched_ends == res.unanswered == 0
