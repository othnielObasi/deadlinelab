import math

import pytest

from dlab.stats import compare, newcombe_diff_interval, summarize, wilson_interval


def test_wilson_zero_misses_has_nonzero_upper_bound():
    low, high = wilson_interval(0, 1000)
    assert low == 0.0
    assert high == pytest.approx(0.00383, abs=0.0001)  # "rule of three" region


def test_wilson_known_value():
    low, high = wilson_interval(5, 1000)
    assert low == pytest.approx(0.00214, abs=0.0001)
    assert high == pytest.approx(0.01164, abs=0.0001)


def test_wilson_rejects_impossible_counts():
    with pytest.raises(ValueError):
        wilson_interval(11, 10)


def test_summarize_counts_misses_strictly_above_deadline():
    s = summarize([100.0, 5000.0, 5000.1, 200.0], deadline_us=5000)
    assert s.misses == 1
    assert s.max_us == pytest.approx(5000.1)
    assert not s.enough_trials


def test_compare_detects_clear_improvement():
    baseline = [600.0] * 950 + [6500.0] * 50
    variant = [600.0] * 1000
    c = compare(baseline, variant, deadline_us=5000)
    assert c.miss_rate_diff == pytest.approx(-0.05)
    assert c.improvement_significant
    assert c.mann_whitney_p < 0.001


def test_compare_identical_runs_is_not_an_improvement():
    data = [600.0] * 990 + [6500.0] * 10
    c = compare(data, list(data), deadline_us=5000)
    assert c.miss_rate_diff == 0
    assert not c.improvement_significant
    assert c.mann_whitney_p == 1.0


def test_tiny_difference_on_small_sample_is_not_significant():
    # Decoy: one fewer miss on 100 trials looks better but proves nothing.
    c = compare([600.0] * 98 + [6500.0] * 2, [600.0] * 99 + [6500.0], deadline_us=5000)
    assert not c.improvement_significant


def test_newcombe_interval_contains_point_estimate():
    diff, low, high = newcombe_diff_interval(20, 1000, 5, 1000)
    assert low <= diff <= high
    assert math.isclose(diff, -0.015)


def test_identical_latencies_give_p_of_one_not_nan():
    # Regression: Mann-Whitney returns NaN when every value is equal, and
    # `dlab compare` printed "p = nan".
    comp = compare([4000.0] * 10, [4000.0] * 25, 5000)
    assert comp.mann_whitney_p == 1.0
