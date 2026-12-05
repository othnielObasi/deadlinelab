"""dlab report: one HTML file that carries its runs."""

import json
import re

import pytest

from conftest import write_results
from dlab.cli import main
from dlab.report import ReportError, build_report


def embedded(html):
    m = re.search(r'<script type="application/json" id="dlab-report">(.*?)</script>', html, re.S)
    assert m, "no embedded data"
    return json.loads(m.group(1))


def test_report_carries_its_files_and_needs_nothing_else(tmp_path):
    a = write_results(tmp_path / "results-fixed.jsonl", [800.0, 6000.0], source="qnx-target")
    html, names = build_report([a])
    data = embedded(html)
    assert names == ["results-fixed.jsonl"]
    assert data["files"][0]["text"] == a.read_text()
    assert not re.search(r'(src|href)=["\']https?://', html)      # nothing loads from elsewhere


def test_file_content_cannot_break_out_of_the_page(tmp_path):
    # A label is free text from the command line; "</script>" in it must not end the data block.
    path = tmp_path / "results-x.jsonl"
    path.write_text(json.dumps({"meta": {"label": "</script><script>alert(1)</script>", "deadline_us": 5000,
                                         "cycles_per_sec": 1e9, "source": "qnx-target"}}) + "\n"
                    + json.dumps({"trial": 1, "t_signal": 0, "t_arrive": 1000, "response_us": 1.0, "miss": False}) + "\n")
    html, _ = build_report([path])
    assert html.count("</script>") == 2                         # the data block and the app's own script
    assert "alert(1)" in embedded(html)["files"][0]["text"]


@pytest.mark.parametrize("name, message", [
    ("notes.txt", "not a run file"),
    ("faults-fixed.jsonl", "at least one results"),
])
def test_report_refuses_what_it_cannot_show(tmp_path, name, message):
    path = tmp_path / name
    path.write_text('{"meta": {}}\n')
    with pytest.raises(ReportError, match=message):
        build_report([path])


def test_cli_writes_the_report_and_flags_unmeasured_runs(tmp_path, capsys):
    a = write_results(tmp_path / "results-fixed.jsonl", [800.0] * 5, source="synthetic-test")
    out = tmp_path / "r.html"
    assert main(["report", str(a), "-o", str(out)]) == 0
    assert out.exists()
    assert "not measured on QNX" in capsys.readouterr().out
