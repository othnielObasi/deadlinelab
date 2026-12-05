import json

from conftest import synthetic_responses, write_faults, write_results
from dlab import doctor
from dlab.cli import main


def test_analyze_prints_summary_and_flags_synthetic_source(tmp_path, capsys, isolated_runs_dir):
    path = write_results(tmp_path / "r.jsonl", synthetic_responses(2000, miss_every=100))
    assert main(["analyze", str(path)]) == 0
    out = capsys.readouterr().out
    assert "WARNING: source is 'synthetic-test'" in out
    assert "misses       20" in out
    assert list(isolated_runs_dir.glob("*.jsonl")), "an event log must be written"


def test_analyze_json_includes_correlation(tmp_path, capsys):
    results = write_results(tmp_path / "r.jsonl", [800.0, 6500.0])
    faults = write_faults(tmp_path / "f.jsonl", [(19_000, 25_000)])
    assert main(["analyze", str(results), "--faults", str(faults), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["misses"] == 1
    assert report["correlation"]["misses_with_overlap"] == 1


def test_compare_is_never_more_than_unconfirmed_without_replay(tmp_path, capsys):
    base = write_results(tmp_path / "a.jsonl", synthetic_responses(2000, miss_every=50), label="fixed")
    var = write_results(tmp_path / "b.jsonl", synthetic_responses(2000, miss_every=0), label="inherit")
    assert main(["compare", str(base), str(var), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == "Unconfirmed"
    assert report["comparison"]["improvement_significant"] is True


def test_compare_refuses_different_deadlines(tmp_path):
    a = write_results(tmp_path / "a.jsonl", [800.0], deadline_us=5000)
    b = write_results(tmp_path / "b.jsonl", [800.0], deadline_us=3000)
    assert main(["compare", str(a), str(b)]) == 2


def test_missing_file_is_a_clean_error(tmp_path, capsys):
    assert main(["analyze", str(tmp_path / "nope.jsonl")]) == 2
    assert "error:" in capsys.readouterr().err


def test_doctor_names_each_missing_dependency_with_its_fix(monkeypatch, capsys):
    monkeypatch.delenv("QNX_HOST", raising=False)
    monkeypatch.delenv("QNX_TARGET", raising=False)
    monkeypatch.setattr(doctor.shutil, "which", lambda tool: None)
    assert main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "[FAIL] QNX_HOST is set" in out
    assert "[FAIL] `qcc` on PATH" in out
    assert "qnxsdp-env.sh" in out
    assert "[warn] `qemu-system-x86_64` on PATH" in out  # optional, so a warning


def test_doctor_passes_when_environment_is_ready(monkeypatch, capsys):
    monkeypatch.setenv("QNX_HOST", "/opt/qnx800/host/linux/x86_64")
    monkeypatch.setenv("QNX_TARGET", "/opt/qnx800/target/qnx")
    monkeypatch.setattr(doctor.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    assert main(["doctor"]) == 0
    assert "All required checks passed." in capsys.readouterr().out


def test_compare_explains_replays_truthfully():
    # Regression: comparing two replays (Phase 2, step 7) said "Live runs, not replayed".
    from dlab.cli import comparison_reason
    assert "replay the same recorded failure" in comparison_reason("replay-fixed", "replay-inherit")
    assert "not like for like" in comparison_reason("replay-fixed", "estop-inherit")
    assert comparison_reason("estop-fixed", "estop-inherit").startswith("Live runs")
