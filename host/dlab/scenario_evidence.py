"""Read-only scenario-lock summaries for the dashboard server.

The caller must constrain ``bundle`` to an authorized nonsymlinked evidence
directory. A validated lock still describes the supplied evidence and does not
independently authenticate the source of the files.
"""
from __future__ import annotations

import json
from pathlib import Path


def inspect_scenario_lock(bundle: Path) -> dict:
    """Recompute a lock from fresh evidence, or return an inconclusive result."""
    from .lock import check_scenario_lock

    bundle = Path(bundle)
    result = {"name": bundle.name, "verified": False, "outcome": "inconclusive", "problems": []}
    try:
        path = bundle / "lock.json"
        if path.stat().st_size > 1024 * 1024:
            raise ValueError("scenario lock exceeds inspection limit")
        lock = json.loads(path.read_text(encoding="utf-8"))
        checked = check_scenario_lock(lock, bundle / "evidence")
        result.update(verified=True, outcome=checked["outcome"], reason=checked["reason"],
                      gate_verdict=checked["gate"]["verdict"], lock=checked["lock"])
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        result["problems"] = [str(exc)]
    return result
