"""Run event logs: every command appends structured events to runs/<id>.jsonl.

Reports, the dashboard and the hosted explorer read only these logs, so
nothing is ever shown that cannot be regenerated.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path


def runs_dir() -> Path:
    return Path(os.environ.get("DLAB_RUNS_DIR", "runs"))


class EventLog:
    def __init__(self, command: str, run_id: str | None = None, directory: Path | None = None):
        self.run_id = run_id or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.directory = directory or runs_dir()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / f"{self.run_id}.jsonl"
        self.emit("run_started", command=command)

    def emit(self, kind: str, **data) -> None:
        record = {"ts": time.time(), "run_id": self.run_id, "kind": kind, **data}
        with self.path.open("a") as handle:
            handle.write(json.dumps(record, default=str) + "\n")
