"""Load result and fault files written by the QNX target programs.

Both are JSON lines. The first line holds a ``meta`` object; every other
line is one trial (results) or one interference action (faults).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Trial:
    trial: int
    t_signal: int
    t_arrive: int
    response_us: float
    miss: bool


@dataclass
class RunResult:
    path: Path
    meta: dict
    trials: list[Trial] = field(default_factory=list)

    @property
    def deadline_us(self) -> float:
        return float(self.meta.get("deadline_us", 0))

    @property
    def label(self) -> str:
        return str(self.meta.get("label", self.path.stem))

    @property
    def source(self) -> str:
        return str(self.meta.get("source", "unknown"))


@dataclass
class FaultAction:
    action: str
    t_start: int
    t_end: int


@dataclass
class FaultLog:
    path: Path
    meta: dict
    actions: list[FaultAction] = field(default_factory=list)


class ResultFormatError(ValueError):
    """Raised when a file is not in the expected format."""


def _read_jsonl(path: Path) -> tuple[dict, list[dict]]:
    meta: dict | None = None
    rows: list[dict] = []
    with Path(path).open() as handle:
        for number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ResultFormatError(f"{path}:{number}: not valid JSON ({exc.msg})") from exc
            if "meta" in obj:
                meta = obj["meta"]
            else:
                rows.append(obj)
    if meta is None:
        raise ResultFormatError(f"{path}: no meta line found")
    return meta, rows


def load_results(path: str | Path) -> RunResult:
    """Load a results file.

    Response times are recomputed from the raw ClockCycles() stamps when the
    file gives cycles_per_sec. The file's response_us is rounded to 0.1 us,
    so a stop 0.04 us late would otherwise be counted as on time here while
    the target counted it as a miss.
    """
    path = Path(path)
    meta, rows = _read_jsonl(path)
    if "deadline_us" not in meta:
        raise ResultFormatError(f"{path}: meta has no deadline_us; is this a results file?")
    try:
        cps = float(meta.get("cycles_per_sec") or 0)
    except (TypeError, ValueError) as exc:
        raise ResultFormatError(f"{path}: cycles_per_sec is not a number") from exc
    trials = []
    for number, row in enumerate(rows, start=2):
        try:
            t_signal, t_arrive = int(row["t_signal"]), int(row["t_arrive"])
            response = (t_arrive - t_signal) * 1e6 / cps if cps > 0 else float(row["response_us"])
            trials.append(
                Trial(
                    trial=int(row["trial"]),
                    t_signal=t_signal,
                    t_arrive=t_arrive,
                    response_us=response,
                    miss=bool(row["miss"]),
                )
            )
        except KeyError as exc:
            raise ResultFormatError(f"{path}: trial row {number} is missing {exc}") from exc
        except (TypeError, ValueError) as exc:
            raise ResultFormatError(f"{path}: trial row {number} has a value that is not a number ({exc})") from exc
    return RunResult(path=path, meta=meta, trials=trials)


def load_faults(path: str | Path) -> FaultLog:
    path = Path(path)
    meta, rows = _read_jsonl(path)
    try:
        actions = [
            FaultAction(action=str(r["action"]), t_start=int(r["t_start"]), t_end=int(r["t_end"]))
            for r in rows
        ]
    except KeyError as exc:
        raise ResultFormatError(f"{path}: fault row missing {exc}; is this a faults file?") from exc
    except (TypeError, ValueError) as exc:
        raise ResultFormatError(f"{path}: fault row has a value that is not a number ({exc})") from exc
    return FaultLog(path=path, meta=meta, actions=actions)
