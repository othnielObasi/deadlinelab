"""`dlab lock` and `dlab lock-check`: turn a proven fix into a timing regression test.

A lock is made only from a gate that said Fix accepted. It keeps the recorded
failure (the gate's plan), the accepted fix and a bar the fix must keep
meeting: no late stop in LOCK_REPLAYS replays of that failure. On every new
build, scripts/lock-check.sh replays it on the target and `dlab lock-check`
judges the files:

  pass          the fix still holds: no late stop with it
  fail          the late stop is back: the regression the lock exists to catch
  inconclusive  the test says nothing: the failure no longer reproduces even
                without the fix (a sanity run), the files were not measured on
                QNX, or the replays were not timed faithfully

Exit status: 0 pass, 1 fail, 2 inconclusive or unusable input.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .catalogue import BASELINE_VARIANT, CatalogueError, fix_for_variant
from .gate import _load, _replay_timing
from .replay import FIDELITY_TARGET, load_plan, parse_plan
from .verdicts import Verdict

LOCK_REPLAYS = 200        # replays of the fix on every check
SANITY_REPLAYS = 20       # replays without the fix, to show the test still bites
LOCK_MAX_LATE = 0         # the fix must keep the stop on time in every replay


class LockError(ValueError):
    """The lock or its check files are missing, inconsistent or not allowed."""


def make_lock(gate_file: str | Path, gate_folder: str | Path, replays: int = LOCK_REPLAYS,
              sanity_replays: int = SANITY_REPLAYS) -> dict:
    gate_file, gate_folder = Path(gate_file), Path(gate_folder)
    gate = json.loads(gate_file.read_text())
    if gate.get("kind") != "gate":
        raise LockError(f"{gate_file} is not a gate file from `dlab gate`")
    if gate.get("verdict") != Verdict.FIX_ACCEPTED.value:
        raise LockError(f"{gate_file} says {gate.get('verdict')!r}: only a fix the gate accepted can be locked")
    if gate.get("source") != "qnx-target":
        raise LockError(f"{gate_file} was not measured on a QNX target")
    if replays < 1 or sanity_replays < 1:
        raise LockError("replays and sanity replays must be at least 1")
    plan_path = gate_folder / "plan.txt"
    if not plan_path.exists():
        raise LockError(f"{gate_folder} has no plan.txt; give the gate's own folder")
    plan = load_plan(plan_path)
    if plan.trial != gate.get("trial"):
        raise LockError(f"{gate_folder}/plan.txt replays trial {plan.trial}, the gate trial {gate.get('trial')}")
    variant = gate["variant"].removeprefix("fix-")
    try:
        fix = fix_for_variant(variant)
    except CatalogueError as exc:
        raise LockError(str(exc)) from None
    return {
        "kind": "lock",
        "name": f"trial{plan.trial}-{fix.id}",
        "trial": plan.trial,
        "deadline_us": plan.deadline_us,
        "fix": fix.id,
        "variant": fix.variant,
        "change": fix.title,
        "replays": replays,
        "max_late": LOCK_MAX_LATE,
        "sanity": {"variant": BASELINE_VARIANT, "replays": sanity_replays, "min_late_fraction": FIDELITY_TARGET},
        "plan": plan.to_text(),
        "from_gate": {"file": gate_file.name, "sha256": hashlib.sha256(gate_file.read_bytes()).hexdigest()[:16],
                      "verdict": gate["verdict"], "proposed_by": gate.get("proposed_by")},
    }


def write_lock(lock: dict, out_dir: str | Path) -> tuple[Path, Path]:
    """locks/<name>.json, and the plan beside it as <name>.plan.txt for copying to the target."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / f"{lock['name']}.json"
    plan_path = out / f"{lock['name']}.plan.txt"
    json_path.write_text(json.dumps(lock, indent=2) + "\n")
    plan_path.write_text(lock["plan"])
    return json_path, plan_path


def load_lock(path: str | Path) -> dict:
    lock = json.loads(Path(path).read_text())
    if lock.get("kind") != "lock":
        raise LockError(f"{path} is not a lock from `dlab lock`")
    return lock


def _read_meta(folder: Path) -> dict:
    path = folder / "order.txt"
    if not path.exists():
        raise LockError(f"{folder}: no order.txt; is this a folder written by lock-check.sh?")
    meta = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if parts == ["complete"]:
            meta["complete"] = True
        elif len(parts) == 2:
            meta[parts[0]] = parts[1]
    if not meta.get("complete"):
        raise LockError(f"{folder}: the check did not finish (no 'complete' in order.txt); run lock-check.sh again")
    for key in ("variant", "replays", "sanity"):
        if key not in meta:
            raise LockError(f"{folder}/order.txt: missing '{key}'")
    for key in ("replays", "sanity"):
        if not re.fullmatch(r"[0-9]+", meta[key]):
            raise LockError(f"{folder}/order.txt: '{key}' must be a whole number")
        meta[key] = int(meta[key])
    return meta


def check_lock(lock: dict, folder: str | Path) -> dict:
    """Judge one lock-check folder against its lock. Raises LockError or GateError on bad input."""
    folder = Path(folder)
    meta = _read_meta(folder)
    if meta["variant"] != lock["variant"]:
        raise LockError(f"{folder} tested '{meta['variant']}', the lock is for '{lock['variant']}'")
    if meta["replays"] != lock["replays"] or meta["sanity"] != lock["sanity"]["replays"]:
        raise LockError(f"{folder} ran {meta['replays']}+{meta['sanity']} replays, the lock asks for "
                        f"{lock['replays']}+{lock['sanity']['replays']}")
    plan = load_plan(folder / "plan.txt")
    if plan.trial != lock["trial"]:
        raise LockError(f"{folder}/plan.txt replays trial {plan.trial}, the lock trial {lock['trial']}")
    if plan != parse_plan(lock["plan"]):
        raise LockError(f"{folder}/plan.txt does not match the locked replay plan")
    d = lock["deadline_us"]
    sanity = _load(folder, f"sanity-{lock['sanity']['variant']}.jsonl", lock["sanity"]["replays"], d)
    locked = _load(folder, f"locked-{lock['variant']}.jsonl", lock["replays"], d)
    timing, timing_problem = _replay_timing(folder, [sanity, locked])
    sanity_late = sum(1 for t in sanity.trials if t.miss)
    locked_late = sum(1 for t in locked.trials if t.miss)
    sources = sorted({sanity.source, locked.source})
    worst = max(t.response_us for t in locked.trials)

    if sources != ["qnx-target"]:
        outcome, reason = "inconclusive", f"Not measured on a QNX target (source: {', '.join(sources)})."
    elif timing_problem:
        outcome, reason = "inconclusive", f"The replays are not a valid test: {timing_problem}"
    elif sanity_late < lock["sanity"]["min_late_fraction"] * len(sanity.trials):
        outcome, reason = "inconclusive", (
            f"Without the fix the failure came back in only {sanity_late} of {len(sanity.trials)} replays, so this "
            "build no longer re-creates it and the lock cannot tell whether the fix holds. Record the failure again.")
    elif locked_late > lock["max_late"]:
        outcome, reason = "fail", (
            f"Regression: the locked late stop is back. With '{lock['fix']}' it was late in {locked_late} of "
            f"{len(locked.trials)} replays (allowed: {lock['max_late']}); without it, {sanity_late} of {len(sanity.trials)}.")
    else:
        outcome, reason = "pass", (
            f"The fix holds: late in {locked_late} of {len(locked.trials)} replays with '{lock['fix']}' "
            f"(worst {worst:.1f} us), and in {sanity_late} of {len(sanity.trials)} without it.")
    return {
        "kind": "lock-check", "lock": lock["name"], "fix": lock["fix"], "trial": lock["trial"],
        "outcome": outcome, "reason": reason,
        "locked": {"replays": len(locked.trials), "late": locked_late, "worst_us": round(worst, 1)},
        "sanity": {"replays": len(sanity.trials), "late": sanity_late},
        "replay_timing": timing, "source": "qnx-target" if sources == ["qnx-target"] else sources[0],
    }


EXIT = {"pass": 0, "fail": 1, "inconclusive": 2}



def _scenario_digest(scenario: dict) -> str:
    try:
        payload = json.dumps(scenario, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise LockError(f"invalid scenario configuration: {exc}") from exc
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def _scenario_run_ids(value, label):
    if (not isinstance(value, list) or not value
            or any(not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", item)
                   for item in value)
            or len(value) != len(set(value))):
        raise LockError(f"{label} must contain unique verified run IDs")
    return set(value)


def make_scenario_lock(folder: str | Path, scenario: dict) -> dict:
    """Recompute a scenario gate and bind its plan and configuration to a lock."""
    from .gate import evaluate_scenario

    digest = _scenario_digest(scenario)
    evaluation = evaluate_scenario(folder, scenario)
    gate = evaluation["gate"]
    if gate["verdict"] != Verdict.FIX_ACCEPTED.value or gate["source"] != "qnx-target":
        raise LockError("only a QNX scenario accepted by the recomputed evidence gate can be locked")
    return {
        "kind": "scenario-lock",
        "version": 1,
        "name": f"{scenario['scenario_id']}-{scenario['variant']}",
        "scenario": json.loads(json.dumps(scenario, allow_nan=False)),
        "scenario_sha256": digest,
        "plan_sha256": gate["plan_sha256"],
        "original_run_ids": sorted(_scenario_run_ids(evaluation.get("run_ids"), "gate evidence")),
    }


def check_scenario_lock(lock: dict, folder: str | Path) -> dict:
    """Re-evaluate the locked scenario from its complete fresh trial evidence."""
    from .gate import evaluate_scenario

    if not isinstance(lock, dict) or lock.get("kind") != "scenario-lock" or type(lock.get("version")) is not int or lock["version"] != 1:
        raise LockError("unsupported scenario lock")
    scenario = lock.get("scenario")
    if not isinstance(scenario, dict) or lock.get("scenario_sha256") != _scenario_digest(scenario):
        raise LockError("scenario configuration digest does not match the lock")
    if lock.get("plan_sha256") != scenario.get("plan_sha256"):
        raise LockError("scenario plan digest does not match the lock")
    original_runs = _scenario_run_ids(lock.get("original_run_ids"), "lock evidence")
    evaluation = evaluate_scenario(folder, scenario)
    gate = evaluation["gate"]
    current_runs = _scenario_run_ids(evaluation.get("run_ids"), "check evidence")
    if original_runs & current_runs:
        raise LockError("scenario lock check reuses the original gate run IDs")
    stages = {stage["name"]: stage for stage in gate["stages"]}
    if not stages["Validity"]["pass"]:
        outcome = "inconclusive"
    elif (evaluation["full_baseline"].trials < 1000 or evaluation["full_variant"].trials < 1000
          or stages["Full"]["baseline_rate"] < FIDELITY_TARGET):
        outcome = "inconclusive"
    elif gate["verdict"] == Verdict.FIX_ACCEPTED.value:
        outcome = "pass"
    else:
        outcome = "fail"
    return {"kind": "scenario-lock-check", "lock": lock["name"], "outcome": outcome,
            "reason": gate["reason"], "gate": gate}
