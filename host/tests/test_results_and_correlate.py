import json

import pytest

from conftest import write_faults, write_results
from dlab.correlate import correlate
from dlab.results import ResultFormatError, load_faults, load_results
from dlab.stats import summarize


def test_load_results_round_trip(tmp_path):
    path = write_results(tmp_path / "r.jsonl", [800.0, 6200.0], label="estop-fixed")
    run = load_results(path)
    assert run.label == "estop-fixed"
    assert run.deadline_us == 5000
    assert [t.miss for t in run.trials] == [False, True]
    assert run.source == "synthetic-test"


def test_missing_meta_is_rejected(tmp_path):
    p = tmp_path / "bad.jsonl"
    p.write_text('{"trial": 1, "t_signal": 0, "t_arrive": 1, "response_us": 1, "miss": false}\n')
    with pytest.raises(ResultFormatError, match="no meta"):
        load_results(p)


def test_invalid_json_reports_line_number(tmp_path):
    p = tmp_path / "bad.jsonl"
    p.write_text('{"meta": {"deadline_us": 5000}}\n{not json\n')
    with pytest.raises(ResultFormatError, match=":2:"):
        load_results(p)


def test_faults_file_is_not_accepted_as_results(tmp_path):
    p = write_faults(tmp_path / "f.jsonl", [(0, 10)])
    with pytest.raises(ResultFormatError, match="deadline_us"):
        load_results(p)


def test_correlate_links_misses_to_overlapping_bursts(tmp_path):
    # Trials start every 10,000 us. Trial 2 (t=20,000 us) misses; a burst covers it.
    run = load_results(write_results(tmp_path / "r.jsonl", [800.0, 6500.0, 800.0]))
    faults = load_faults(write_faults(tmp_path / "f.jsonl", [(19_000, 25_000)]))
    report = correlate(run, faults)
    assert report.misses == 1
    assert report.misses_with_overlap == 1
    assert report.on_time_with_overlap == 0
    assert report.miss_overlap_share == 1.0
    assert report.attributions[0].trial == 2


def test_correlate_ignores_bursts_outside_trial_windows(tmp_path):
    run = load_results(write_results(tmp_path / "r.jsonl", [6500.0]))
    faults = load_faults(write_faults(tmp_path / "f.jsonl", [(1, 5)]))
    report = correlate(run, faults)
    assert report.misses_with_overlap == 0


def test_response_times_come_from_cycles_not_the_rounded_field(tmp_path):
    # Regression: response_us in the file is rounded to 0.1 us. A stop 0.04 us
    # late was written as 5000.0 and counted on time here, while the target
    # (which compares the exact value) counted it as a miss.
    path = tmp_path / "results-edge.jsonl"
    path.write_text(
        json.dumps({"meta": {"label": "edge", "deadline_us": 5000, "cycles_per_sec": 1_000_000_000,
                             "source": "synthetic-test"}}) + "\n"
        + json.dumps({"trial": 1, "t_signal": 1_000_000, "t_arrive": 1_000_000 + 5_000_040,
                      "response_us": 5000.0, "miss": True}) + "\n")
    run = load_results(path)
    assert run.trials[0].response_us == pytest.approx(5000.04)
    assert summarize([t.response_us for t in run.trials], run.deadline_us).misses == 1


def test_bad_values_in_rows_are_reported_not_crashed_on(tmp_path):
    path = tmp_path / "results-bad.jsonl"
    path.write_text(json.dumps({"meta": {"deadline_us": 5000, "cycles_per_sec": 1e9}}) + "\n"
                    + json.dumps({"trial": 1, "t_signal": "soon", "t_arrive": 5, "response_us": 1, "miss": False}) + "\n")
    with pytest.raises(ResultFormatError, match="not a number"):
        load_results(path)
