"""Shared fixtures.

All data here is SYNTHETIC, for testing the host tools only. It is
labelled source="synthetic-test" so the CLI flags it and it can never
be mistaken for a measurement from a QNX target.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

CPS = 1_000_000_000  # pretend 1 GHz cycle counter


def write_results(path: Path, responses_us: list[float], deadline_us: float = 5000,
                  label: str = "test", source: str = "synthetic-test", gap_us: int = 10_000) -> Path:
    with path.open("w") as f:
        f.write(json.dumps({"meta": {"label": label, "deadline_us": deadline_us,
                                     "cycles_per_sec": CPS, "source": source}}) + "\n")
        for i, r in enumerate(responses_us, start=1):
            t_signal = i * gap_us * 1000
            t_arrive = t_signal + int(r * 1000)
            f.write(json.dumps({"trial": i, "t_signal": t_signal, "t_arrive": t_arrive,
                                "response_us": r, "miss": r > deadline_us}) + "\n")
    return path


def write_faults(path: Path, windows_us: list[tuple[int, int]]) -> Path:
    with path.open("w") as f:
        f.write(json.dumps({"meta": {"fault": "cpu_hog", "cycles_per_sec": CPS}}) + "\n")
        for start, end in windows_us:
            f.write(json.dumps({"action": "cpu_hog_burst", "t_start": start * 1000,
                                "t_end": end * 1000}) + "\n")
    return path


def synthetic_responses(n: int, miss_every: int, seed: int = 1) -> list[float]:
    rng = random.Random(seed)
    out = []
    for i in range(1, n + 1):
        if miss_every and i % miss_every == 0:
            out.append(rng.uniform(6000, 7000))
        else:
            out.append(rng.uniform(500, 900))
    return out


@pytest.fixture(autouse=True)
def isolated_runs_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DLAB_RUNS_DIR", str(tmp_path / "runs"))
    return tmp_path / "runs"


@pytest.fixture(scope="session")
def host_tools():
    """Linux builds of the target programs and test helpers (target/build/host)."""
    import shutil
    import subprocess
    target = Path(__file__).resolve().parents[2] / "target"
    if not shutil.which("cc") or not shutil.which("make"):
        pytest.skip("needs a C compiler and make")
    done = subprocess.run(["make", "-s", "-C", str(target), "host-build"], capture_output=True, text=True)
    if done.returncode != 0:
        pytest.fail("target host build failed:\n" + done.stdout + done.stderr)
    return target / "build" / "host"
