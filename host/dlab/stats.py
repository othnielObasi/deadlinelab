"""Statistics for timing results: distributions, not anecdotes.

Miss rates use the Wilson score interval, which stays sensible when
misses are rare (including zero). Differences in miss rate use
Newcombe's hybrid score interval built from the two Wilson intervals.
Latency distributions are compared with a Mann-Whitney U test.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np
from scipy import stats as sps

Z95 = 1.959963984540054
MIN_TRIALS_FOR_CLAIMS = 1000


def wilson_interval(misses: int, trials: int, z: float = Z95) -> tuple[float, float]:
    """95% Wilson score interval for a proportion."""
    if trials <= 0:
        return (0.0, 1.0)
    if not 0 <= misses <= trials:
        raise ValueError("misses must be between 0 and trials")
    p = misses / trials
    denom = 1 + z * z / trials
    centre = (p + z * z / (2 * trials)) / denom
    half = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / denom
    low = 0.0 if misses == 0 else max(0.0, centre - half)
    high = 1.0 if misses == trials else min(1.0, centre + half)
    return (low, high)


@dataclass
class Summary:
    trials: int
    misses: int
    miss_rate: float
    miss_rate_low95: float
    miss_rate_high95: float
    p50_us: float
    p99_us: float
    max_us: float
    mean_us: float
    enough_trials: bool

    def to_dict(self) -> dict:
        return asdict(self)


def summarize(responses_us: list[float], deadline_us: float) -> Summary:
    if not responses_us:
        raise ValueError("no trials to summarize: the results file has no trial rows (did the run finish?)")
    data = np.asarray(responses_us, dtype=float)
    trials = int(data.size)
    misses = int(np.count_nonzero(data > deadline_us))
    low, high = wilson_interval(misses, trials)
    return Summary(
        trials=trials,
        misses=misses,
        miss_rate=misses / trials,
        miss_rate_low95=low,
        miss_rate_high95=high,
        p50_us=float(np.percentile(data, 50)),
        p99_us=float(np.percentile(data, 99)),
        max_us=float(data.max()),
        mean_us=float(data.mean()),
        enough_trials=trials >= MIN_TRIALS_FOR_CLAIMS,
    )


@dataclass
class Comparison:
    baseline: Summary
    variant: Summary
    miss_rate_diff: float          # variant minus baseline
    miss_rate_diff_low95: float
    miss_rate_diff_high95: float
    mann_whitney_p: float          # two-sided, latency distributions differ
    improvement_significant: bool  # miss-rate interval excludes zero, below zero

    def to_dict(self) -> dict:
        out = asdict(self)
        out["baseline"] = self.baseline.to_dict()
        out["variant"] = self.variant.to_dict()
        return out


def newcombe_diff_interval(
    misses_a: int, trials_a: int, misses_b: int, trials_b: int
) -> tuple[float, float, float]:
    """Difference p_b - p_a with Newcombe's hybrid score 95% interval."""
    p_a, p_b = misses_a / trials_a, misses_b / trials_b
    l_a, u_a = wilson_interval(misses_a, trials_a)
    l_b, u_b = wilson_interval(misses_b, trials_b)
    diff = p_b - p_a
    low = diff - math.sqrt((p_b - l_b) ** 2 + (u_a - p_a) ** 2)
    high = diff + math.sqrt((u_b - p_b) ** 2 + (p_a - l_a) ** 2)
    return diff, max(-1.0, low), min(1.0, high)


def compare(
    baseline_us: list[float], variant_us: list[float], deadline_us: float
) -> Comparison:
    base = summarize(baseline_us, deadline_us)
    var = summarize(variant_us, deadline_us)
    diff, low, high = newcombe_diff_interval(base.misses, base.trials, var.misses, var.trials)
    # Mann-Whitney is undefined when every value is the same (it returns NaN);
    # identical samples cannot differ, so report p = 1.
    if np.array_equal(np.asarray(baseline_us), np.asarray(variant_us)) or np.ptp(
            np.concatenate([np.asarray(baseline_us, float), np.asarray(variant_us, float)])) == 0:
        p_value = 1.0
    else:
        p_value = float(
            sps.mannwhitneyu(baseline_us, variant_us, alternative="two-sided").pvalue
        )
    return Comparison(
        baseline=base,
        variant=var,
        miss_rate_diff=diff,
        miss_rate_diff_low95=low,
        miss_rate_diff_high95=high,
        mann_whitney_p=p_value,
        improvement_significant=high < 0,
    )
