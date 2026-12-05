"""Fixed verdict labels. Nothing DeadlineLab reports may claim more than these.

Phase 1 has no replay yet, so live-run comparisons can at most be
``UNCONFIRMED`` with a reason: a live before/after comparison is not a
controlled experiment, however good the numbers look.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Verdict(str, Enum):
    REPRODUCED = "Reproduced"
    MINIMAL_CAUSE_CONFIRMED = "Minimal cause confirmed"
    FIX_ACCEPTED = "Fix accepted"
    BOUNDED_BY_ANALYSIS = "Bounded by analysis"
    PARTIAL = "Partial"
    UNCONFIRMED = "Unconfirmed"


@dataclass
class LabelledResult:
    verdict: Verdict
    reason: str

    def to_dict(self) -> dict:
        return {"verdict": self.verdict.value, "reason": self.reason}
