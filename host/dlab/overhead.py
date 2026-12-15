"""Compare paired recording runs without claiming a general overhead estimate.

Run ``python -m dlab.overhead manifest.json -o report.json``. The manifest
identifies independently collected baseline results, recorded results and the
corresponding recording for each block. See docs/RECORDING-OVERHEAD.md.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import median

from .recording import inspect, load_recording
from .results import load_results
from .stats import summarize


def _summary(result):
    values = [trial.response_us for trial in result.trials]
    if len(values) < 2 or any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError(f"{result.path}: requires at least two finite nonnegative response times")
    summary = summarize(values, result.deadline_us)
    return {"samples": len(values), "late": sum(trial.miss for trial in result.trials),
            "p50_us": summary.p50_us, "p99_us": summary.p99_us,
            "p99_minus_p50_us": summary.p99_us - summary.p50_us, "max_us": summary.max_us}


def evaluate(manifest_file: str | Path) -> dict:
    path = Path(manifest_file)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise ValueError("manifest version must be 1")
    for key in ("application", "target", "revision"):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            raise ValueError(f"manifest needs a nonempty {key}")
    pairs = manifest.get("pairs")
    if not isinstance(pairs, list) or len(pairs) < 2:
        raise ValueError("manifest needs at least two paired runs")
    seen: set[Path] = set()
    results = []
    expected_source = None
    expected_deadline = None
    for i, pair in enumerate(pairs, 1):
        if not isinstance(pair, dict) or pair.get("order") not in ("baseline-first", "recorded-first"):
            raise ValueError(f"pair {i}: supply baseline-first or recorded-first order")
        paths = {}
        for key in ("baseline", "recorded", "recording"):
            value = pair.get(key)
            if not isinstance(value, str) or not value:
                raise ValueError(f"pair {i}: missing {key} path")
            item = (path.parent / value).resolve()
            if item in seen:
                raise ValueError(f"pair {i}: evidence file is reused: {item}")
            seen.add(item)
            paths[key] = item
        base, recorded = load_results(paths["baseline"]), load_results(paths["recorded"])
        capture = load_recording(paths["recording"])
        integrity = inspect(capture)
        if not integrity.complete:
            raise ValueError(f"pair {i}: recording incomplete: {paths['recording']}")
        source = base.source
        if source == "unknown" or source != recorded.source or source != capture.meta.get("source"):
            raise ValueError(f"pair {i}: source mismatch or missing provenance")
        if expected_source is not None and source != expected_source:
            raise ValueError(f"pair {i}: source differs across pairs")
        expected_source = source
        if (not math.isfinite(base.deadline_us) or base.deadline_us <= 0 or
                base.deadline_us != recorded.deadline_us or
                (expected_deadline is not None and base.deadline_us != expected_deadline)):
            raise ValueError(f"pair {i}: deadlines differ or are invalid")
        expected_deadline = base.deadline_us
        a, b = _summary(base), _summary(recorded)
        results.append({"order": pair["order"], "baseline": a, "recorded": b,
                        "delta_p50_us": b["p50_us"] - a["p50_us"],
                        "delta_p99_us": b["p99_us"] - a["p99_us"],
                        "evidence": {key: pair[key] for key in paths}})
    return {"kind": "recording-overhead-observation", "version": 1,
            "source": expected_source, "application": manifest["application"],
            "target": manifest["target"], "revision": manifest["revision"],
            "deadline_us": expected_deadline, "pairs": results,
            "median_delta_p50_us": median(pair["delta_p50_us"] for pair in results),
            "median_delta_p99_us": median(pair["delta_p99_us"] for pair in results),
            "interpretation": "Observed differences for the supplied runs, not a general or causal overhead estimate."}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("-o", "--out", required=True)
    args = parser.parse_args()
    try:
        report = evaluate(args.manifest)
        output = Path(args.out)
        with output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
            stream.write("\n")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"error: {exc}\n")
    print(f"Wrote {args.out} from {len(report['pairs'])} pairs ({report['source']}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
