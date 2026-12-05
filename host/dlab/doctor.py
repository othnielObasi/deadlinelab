"""`dlab doctor`: check the environment and print the fix for anything missing."""

from __future__ import annotations

import os
import shutil
import socket
import sys
from dataclasses import dataclass
from typing import Callable


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""
    required: bool = True


def check_python() -> Check:
    ok = sys.version_info >= (3, 11)
    return Check(
        "Python 3.11 or newer",
        ok,
        sys.version.split()[0],
        "Install Python 3.11+ and reinstall the host package.",
    )


def check_env(var: str) -> Check:
    value = os.environ.get(var)
    return Check(
        f"{var} is set",
        bool(value),
        value or "not set",
        "Source the QNX SDP environment: `source ~/qnx800/qnxsdp-env.sh` "
        "(adjust the path to your SDP install).",
    )


def check_tool(tool: str, fix: str, required: bool = True) -> Check:
    path = shutil.which(tool)
    return Check(f"`{tool}` on PATH", path is not None, path or "not found", fix, required)


def check_target(host: str, port: int = 22, timeout: float = 2.0) -> Check:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return Check(f"QNX target reachable at {host}:{port}", True, "connected")
    except OSError as exc:
        return Check(
            f"QNX target reachable at {host}:{port}",
            False,
            str(exc),
            "Start the QEMU target and check its IP with `ifconfig` on the target; "
            "pass it with `dlab doctor --target <ip>`.",
        )


def run_checks(target: str | None = None) -> list[Check]:
    checks: list[Callable[[], Check]] = [
        check_python,
        lambda: check_env("QNX_HOST"),
        lambda: check_env("QNX_TARGET"),
        lambda: check_tool(
            "qcc",
            "qcc ships with QNX SDP 8.0; sourcing qnxsdp-env.sh adds it to PATH.",
        ),
        lambda: check_tool(
            "make", "Install GNU make (for example `sudo apt install make`)."
        ),
        lambda: check_tool(
            "qemu-system-x86_64",
            "Install QEMU (for example `sudo apt install qemu-system-x86`), "
            "or skip this if you use a Raspberry Pi 5.",
            required=False,
        ),
    ]
    results = [c() for c in checks]
    if target:
        results.append(check_target(target))
    return results


def format_checks(results: list[Check]) -> str:
    lines = []
    for c in results:
        mark = "ok  " if c.ok else ("FAIL" if c.required else "warn")
        lines.append(f"[{mark}] {c.name}: {c.detail}")
        if not c.ok and c.fix:
            lines.append(f"       fix: {c.fix}")
    failed = [c for c in results if not c.ok and c.required]
    lines.append("")
    lines.append(
        "All required checks passed." if not failed else f"{len(failed)} required check(s) failed."
    )
    return "\n".join(lines)
