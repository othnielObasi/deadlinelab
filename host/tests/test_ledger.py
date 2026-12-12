"""The evidence ledger: recomputed from evidence/, never typed in, and refuses what does not add up."""
import json
import shutil
from pathlib import Path

import pytest

from dlab.cli import main
from dlab.ledger import build

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE, LOCKS = ROOT / "evidence", ROOT / "locks"
needs_evidence = pytest.mark.skipif(not (EVIDENCE / "gate-fix-log-after-stop.json").exists(),
                                    reason="the repository's QNX evidence is not present")


@needs_evidence
def test_the_repository_evidence_gives_every_step_and_adds_up():
    led = build(EVIDENCE, LOCKS)
    assert led["problems"] == [] and led["source"] == "qnx-target"
    steps = {s["id"]: s for s in led["steps"]}
    assert list(steps) == ["measure", "replay", "shrink", "prove", "reject", "lock", "second-system", "real-drivers"]
    assert steps["real-drivers"]["numbers"]["reads"] == 2000
    # dd's own clock against the recording, as numbers the overview can show (disk copy, serial copy)
    clock = steps["real-drivers"]["numbers"]["clock"]
    assert [c["own_s"] for c in clock] == [0.093, 0.194]
    assert all(-0.5 <= c["own_s"] * 1000 - c["recorded_ms"] <= 2.0 for c in clock)
    assert steps["replay"]["verdict"] == "Reproduced"
    assert steps["shrink"]["verdict"] == "Minimal cause confirmed"
    assert steps["prove"]["verdict"] == "Fix accepted"
    assert steps["reject"]["verdict"] == "Unconfirmed"
    assert steps["lock"]["outcome"] == "holds"
    bug = led["second_system"]["bug"]
    assert bug["late"] == bug["ecu_late"] and bug["explained"] == bug["late"]
    assert led["second_system"]["fix"]["verdict"] == "Unconfirmed"     # a live comparison
    for s in led["steps"]:                       # every step names files that exist
        assert s["evidence"] and all((EVIDENCE / e).exists() for e in s["evidence"])


@needs_evidence
def test_every_served_run_gets_a_distinct_name():
    names = build(EVIDENCE, LOCKS)["names"]
    assert len(set(names.values())) == len(names)
    assert "fix-log-after-stop-before" in names and "adas-bug-frame-to-brake" in names


@needs_evidence
def test_a_second_system_count_that_disagrees_with_the_brake_ecu_is_a_problem(tmp_path):
    ev = tmp_path / "evidence"
    shutil.copytree(EVIDENCE / "adas", ev / "adas")
    summary = ev / "adas" / "bug" / "brake-summary.txt"
    summary.write_text(summary.read_text().replace(" 43 over", " 42 over"))
    led = build(ev, tmp_path / "no-locks")
    assert any("brake ECU 42 of 900" in p for p in led["problems"])


@needs_evidence
def test_a_program_whose_own_clock_disagrees_with_the_recording_is_a_problem(tmp_path):
    # dd reports how long each copy took; the recorded span of its reads and writes must agree.
    ev = tmp_path / "evidence"
    shutil.copytree(EVIDENCE / "io", ev / "io")
    report = ev / "io" / "dd-disk.txt"
    report.write_text(report.read_text().replace("copied, 0.093 s", "copied, 0.150 s"))
    led = build(ev, tmp_path / "no-locks")
    assert any("dd-disk says 150 ms" in p for p in led["problems"])


@needs_evidence
def test_real_driver_results_that_differ_from_the_recording_are_a_problem(tmp_path):
    ev = tmp_path / "evidence"
    shutil.copytree(EVIDENCE / "io", ev / "io")
    results = ev / "io" / "results-disk-read.jsonl"
    lines = results.read_text().splitlines()
    row = json.loads(lines[1])
    row["miss"] = not row["miss"]
    lines[1] = json.dumps(row)
    results.write_text("\n".join(lines) + "\n")
    led = build(ev, tmp_path / "no-locks")
    assert any("results-disk-read.jsonl differs" in p for p in led["problems"])


@needs_evidence
def test_a_gate_file_that_claims_more_than_its_replays_is_unconfirmed(tmp_path):
    ev = tmp_path / "evidence"
    ev.mkdir()
    shutil.copytree(EVIDENCE / "gate-controller-up", ev / "gate-controller-up")
    gate = json.loads((EVIDENCE / "gate-fix-controller-up.json").read_text())
    gate["verdict"] = "Fix accepted"
    (ev / "gate-fix-controller-up.json").write_text(json.dumps(gate))
    led = build(ev, tmp_path / "no-locks")
    assert led["problems"]
    assert [s["id"] for s in led["steps"]] == ["reject"]          # judged on its replays, not its claim


def test_missing_evidence_leaves_steps_out_rather_than_guessing(tmp_path):
    led = build(tmp_path, tmp_path / "no-locks")
    assert led["steps"] == [] and led["second_system"] is None and led["source"] == "none"


@needs_evidence
def test_cli_writes_the_file_and_fails_on_problems(tmp_path, capsys):
    assert main(["ledger", str(EVIDENCE), "--locks", str(LOCKS), "-o", str(tmp_path)]) == 0
    assert json.loads((tmp_path / "ledger-qnx.json").read_text(encoding="utf-8"))["kind"] == "ledger"
    assert main(["ledger", str(tmp_path / "nothing-here-yet"), "--locks", str(LOCKS)]) == 2
