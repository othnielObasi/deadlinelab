"""Turn run files into one HTML report that opens anywhere.

`dlab report results-*.jsonl -o report.html` copies the app and puts the
files inside it. The report needs no server and makes no network
requests, so it can go by email, chat or a USB stick into an isolated lab,
and the person who opens it sees exactly the dashboard you saw.

What a report says is exactly what its files say: runs not measured on a
QNX target are labelled as such in the report itself.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .results import ResultFormatError, load_results
from .serve import RUN_FILE, default_dashboard

MAX_BYTES = 50 * 1024 * 1024     # a page this big is slow to open; split the report


class ReportError(ValueError):
    pass


def build_report(paths: list[Path], dashboard: Path | None = None) -> tuple[str, list[str]]:
    """Return the report's HTML and the names of the files it holds."""
    files, seen = [], set()
    for path in paths:
        path = Path(path)
        if not RUN_FILE.match(path.name):
            raise ReportError(f"{path.name}: not a run file (expected results-, faults- or gate-<name>.jsonl/.json)")
        if path.name in seen:
            raise ReportError(f"{path.name}: given twice (two files with one name would overwrite each other)")
        seen.add(path.name)
        if path.name.startswith("results-"):
            load_results(path)                 # refuse a broken file now, not in the reader's browser
        files.append({"name": path.name, "text": path.read_text(encoding="utf-8")})
    if not any(f["name"].startswith("results-") for f in files):
        raise ReportError("a report needs at least one results-<name>.jsonl file")
    total = sum(len(f["text"]) for f in files)
    if total > MAX_BYTES:
        raise ReportError(f"the files add up to {total / 1e6:.0f} MB; make smaller reports (at most {MAX_BYTES // 1_000_000} MB)")

    page = Path(dashboard or default_dashboard()).read_text(encoding="utf-8")
    data = {"made": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tool": f"dlab {__version__}", "files": files}
    # "<" escaped so no file content can close the script element early.
    payload = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    block = f'<script type="application/json" id="dlab-report">{payload}</script>\n'
    marker = "<script>"
    if page.count(marker) != 1:
        raise ReportError("the app page has an unexpected layout; rebuild it with make web")
    return page.replace(marker, block + marker, 1), [f["name"] for f in files]


def write_report(paths: list[Path], out: Path, dashboard: Path | None = None) -> list[str]:
    html, names = build_report(paths, dashboard)
    Path(out).write_text(html, encoding="utf-8")
    return names


__all__ = ["ReportError", "ResultFormatError", "build_report", "write_report"]
