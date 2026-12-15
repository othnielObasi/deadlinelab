"""The preserved QNX chart observations must agree with their raw recording."""
import importlib.util
import json
from pathlib import Path
import shutil

import pytest


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "evidence" / "live-chart-qemu"


def verifier():
    spec = importlib.util.spec_from_file_location("live_chart_evidence_verify", EVIDENCE / "verify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.verify


def test_live_chart_snapshots_recompute_from_full_qnx_recording():
    verifier()(EVIDENCE)


def test_verifier_rejects_a_changed_chart_point(tmp_path):
    target = tmp_path / "evidence"
    shutil.copytree(EVIDENCE, target)
    path = target / "observations.json"
    snapshots = json.loads(path.read_text(encoding="utf-8"))
    snapshots[1]["deadlines"][0]["points"][0]["response_us"] += 10
    path.write_text(json.dumps(snapshots), encoding="utf-8")
    with pytest.raises(ValueError, match="point .* response differs"):
        verifier()(target)


def test_verifier_rejects_changed_derived_histogram(tmp_path):
    target = tmp_path / "evidence"
    shutil.copytree(EVIDENCE, target)
    path = target / "derived-histogram.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    value["histogram"]["buckets"][0]["count"] += 1
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="derived histogram"):
        verifier()(target)
