"""The fix catalogue and the target scripts must name the same variants."""

import re
from pathlib import Path

from dlab.catalogue import BASELINE_VARIANT, CATALOGUE, VARIANTS, CatalogueError, fix_for_variant, get_fix
from dlab.gate import FIX_MISS_RATE_UPPER95_MAX

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _case_labels(script: str, after: str) -> set[str]:
    text = (ROOT / "scripts" / script).read_text()
    block = text.split(after, 1)[1].split("esac", 1)[0]
    labels = set()
    for line in block.splitlines():
        m = re.match(r"\s*([a-z|-]+)\)", line)
        if m:
            labels |= set(m.group(1).split("|"))
    return labels


def test_replay_script_knows_every_catalogue_variant():
    assert _case_labels("replay-estop.sh", 'case "$VARIANT" in') == VARIANTS


def test_gate_script_accepts_exactly_the_fixes():
    labels = _case_labels("gate-estop.sh", 'case "$VARIANT" in')
    assert labels - {BASELINE_VARIANT} == VARIANTS - {BASELINE_VARIANT}


def test_lock_check_script_accepts_exactly_the_fixes():
    labels = _case_labels("lock-check.sh", 'case "$VARIANT" in')
    assert labels == VARIANTS - {BASELINE_VARIANT}


def test_variants_are_unique_and_never_the_baseline():
    variants = [f.variant for f in CATALOGUE.values()]
    assert len(variants) == len(set(variants))
    assert BASELINE_VARIANT not in variants


def test_lookups_fail_loudly():
    assert get_fix("client-driven-priority").variant == "inherit"
    assert fix_for_variant("ceiling").id == "priority-ceiling"
    with pytest.raises(CatalogueError, match="not in the fix catalogue"):
        get_fix("rewrite-the-scheduler")
    with pytest.raises(CatalogueError):
        fix_for_variant("fixed")


def test_gate_threshold_is_the_scenarios_own():
    # The gate's bar comes from the scenario's assert block; neither may drift alone.
    text = (ROOT / "scenarios" / "estop-inversion.yaml").read_text()
    value = float(re.search(r"miss_rate_upper95_max:\s*([0-9.]+)", text).group(1))
    assert FIX_MISS_RATE_UPPER95_MAX == value
