import json
from pathlib import Path

import pytest

from dlab.cli import main


SPEC = '''[[deadline]]
name = "transaction"
budget_us = 1000
pair = "id"
[deadline.id]
offset = 2
size = 1
[deadline.start]
component = "sender"
event = "send"
type = 4097
[deadline.end]
component = "receiver"
event = "receive"
type = 4099
'''


def event(component, kind, time, payload):
    return {"c": component, "seq": 0, "t": time, "pid": 1, "tid": 1, "k": kind,
            "id": 1, "st": 0, "len": len(payload), "full": len(payload), "p": payload.hex()}


def record(path, issue):
    evs = [event("sender", "send", 1000, bytes.fromhex("011001")),
           event("receiver", "receive", 2000, bytes.fromhex("031001"))]
    if issue == "unreadable_id":
        evs[0]["len"] = 2
        evs[0]["p"] = "0110"
    if issue == "unreadable_type":
        evs[0]["len"] = 1
        evs[0]["p"] = "01"
    if issue == "gap":
        evs[0]["seq"] = 1
    summaries = {name: {"events": 1, "dropped": 0, "unread": 0, "opened": True}
                 for name in ("sender", "receiver")}
    if issue == "dropped": summaries["sender"]["dropped"] = 1
    if issue == "unread": summaries["sender"]["unread"] = 1
    if issue == "bad_count": summaries["sender"]["events"] = 2
    lines = [{"meta": {"kind": "recording", "version": 1, "source": "qnx-target",
                        "cycles_per_sec": 1000000000, "components": ["sender", "receiver"]}}, *evs]
    if issue != "no_summary": lines.append({"summary": summaries})
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("issue", ["no_summary", "dropped", "unread", "gap", "bad_count", "unreadable_id", "unreadable_type"])
def test_incomplete_measurement_cannot_emit_normal_results(tmp_path, capsys, issue):
    spec = tmp_path / "spec.toml"
    spec.write_text(SPEC)
    rec = record(tmp_path / "input.dlr", issue)
    out = tmp_path / "out"
    code = main(["deadlines", str(spec), str(rec), "-o", str(out)])
    assert code != 0
    assert not (out / "results-transaction.jsonl").exists()
    captured = capsys.readouterr()
    assert "incomplete" in (captured.out + captured.err).lower()


def test_suggest_allows_incomplete_diagnostics_but_fails_closed(tmp_path, capsys):
    rec = record(tmp_path / "input.dlr", "no_summary")
    assert main(["deadlines", "--suggest", str(rec)]) != 0
    captured = capsys.readouterr()
    assert "incomplete" in (captured.out + captured.err).lower()
    assert "sender" in captured.out


def test_complete_recording_still_produces_normal_results(tmp_path):
    spec = tmp_path / "spec.toml"
    spec.write_text(SPEC)
    rec = record(tmp_path / "input.dlr", None)
    out = tmp_path / "out"
    assert main(["deadlines", str(spec), str(rec), "-o", str(out)]) == 0
    assert (out / "results-transaction.jsonl").exists()


def test_later_invalid_measurement_cannot_leave_earlier_results(tmp_path):
    spec = tmp_path / "spec.toml"
    good = SPEC.replace('name = "transaction"', 'name = "complete-first"').replace('offset = 2', 'offset = 1')
    spec.write_text(good + "\n" + SPEC)
    rec = record(tmp_path / "input.dlr", "unreadable_id")
    out = tmp_path / "out"
    assert main(["deadlines", str(spec), str(rec), "-o", str(out)]) != 0
    assert not out.exists()
