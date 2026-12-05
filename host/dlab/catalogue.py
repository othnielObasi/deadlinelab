"""The fix catalogue: the only changes DeadlineLab will put through its evidence gate.

A proposal, from the AI diagnostician or a person, must name one of these.
Each entry is a change the replay harness can actually apply on the target
(scripts/replay-estop.sh and scripts/gate-estop.sh name the same variants;
tests/test_catalogue.py checks the three stay in step). Nothing outside the
catalogue is ever run, so a proposal cannot reach the target as free-form code.

The catalogue is for the e-stop scenario. Its entries are the standard
remedies for a high-priority client blocked behind a low-priority server, plus
one plausible change that does not address that cause, so the gate has to tell
them apart on evidence.
"""

from __future__ import annotations

from dataclasses import dataclass

BASELINE_VARIANT = "fixed"     # the failing configuration every fix is measured against


@dataclass(frozen=True)
class Fix:
    id: str              # what a proposal names
    variant: str         # what scripts/replay-estop.sh and gate-estop.sh call it
    title: str           # the change, in one line (the gate file's "change")
    textbook: str        # the technique's usual name
    changes: str         # exactly what is different from the baseline
    bounds: str          # why it stays within the scenario's rules


CATALOGUE: dict[str, Fix] = {f.id: f for f in (
    Fix(
        id="client-driven-priority",
        variant="inherit",
        title="Let the log server inherit its caller's priority (the QNX default)",
        textbook="Priority inheritance",
        changes="log-server channel created without _NTO_CHF_FIXED_PRIORITY; its threads run at the "
                "priority of the client they are serving",
        bounds="No priority above the controller's; sensor, actuator, deadline and interference unchanged",
    ),
    Fix(
        id="priority-ceiling",
        variant="ceiling",
        title="Run the log server at fixed priority 40, its highest client's",
        textbook="Priority ceiling",
        changes="log-server keeps _NTO_CHF_FIXED_PRIORITY but runs at priority 40 instead of 10",
        bounds="40 is the controller's own priority, below the sensor's 45; nothing else changes",
    ),
    Fix(
        id="log-after-stop",
        variant="log-after-stop",
        title="Send the stop command before logging the event",
        textbook="Move non-critical work off the critical path",
        changes="estop-controller --log-after-stop: compute and send the stop command, then make the log call",
        bounds="The log entry is still written for every stop; priorities and interference unchanged",
    ),
    Fix(
        id="raise-controller-priority",
        variant="controller-up",
        title="Run the controller at priority 44 instead of 40",
        textbook="Raise the client's priority",
        changes="estop-controller runs at priority 44; the log server is unchanged",
        bounds="44 stays below the sensor's 45; nothing else changes",
    ),
)}

VARIANTS = {f.variant for f in CATALOGUE.values()} | {BASELINE_VARIANT}


class CatalogueError(ValueError):
    """A proposal named something outside the catalogue."""


def get_fix(fix_id: str) -> Fix:
    try:
        return CATALOGUE[fix_id]
    except KeyError:
        known = ", ".join(sorted(CATALOGUE))
        raise CatalogueError(f"'{fix_id}' is not in the fix catalogue (known: {known})") from None


def fix_for_variant(variant: str) -> Fix:
    for fix in CATALOGUE.values():
        if fix.variant == variant:
            return fix
    raise CatalogueError(f"no catalogue entry uses the target variant '{variant}'")


def as_prompt_rows() -> list[dict]:
    """The catalogue as the AI diagnostician sees it."""
    return [{"id": f.id, "change": f.title, "what_changes": f.changes, "bounds": f.bounds}
            for f in CATALOGUE.values()]
