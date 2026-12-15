"""`dlab serve`: serve the DeadlineLab app and live run files from a folder.

Standard library only. The page polls two endpoints:

  GET /api/runs              list of runs and their files, with mtimes, and any
                             evidence ledger (ledger-<name>.json, from `dlab ledger`)
  GET /api/file?name=NAME    raw contents of one run file

Production behaviour:
  * The page is served in production mode: live data only, never demo
    data, and errors are shown plainly.
  * A strict Content-Security-Policy allows only the page's own inline
    script (pinned by its SHA-256 hash) and requests back to this server.
    The page makes no external requests; its font is embedded.
  * Only files directly inside the runs folder whose names match the run
    file pattern are ever served.

  * Requests must name this server in their Host header: by IP address,
    by localhost, or by a name given with --allow-host. This blocks DNS
    rebinding, where a web page on another site points its own hostname at
    127.0.0.1 to read run files through the visitor's browser. (A rebinding
    page always sends its own hostname, never a bare IP address.)

Local access is available without sign-in. Non-loopback bindings require
a credential file and TLS; optional authentication is also available locally.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import re
import ssl
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

RUN_FILE = re.compile(r"^(results|faults|trace|minimal|margin|gate|ledger)-([A-Za-z0-9_.-]+)\.(jsonl|json)$")
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
MODE_META = '<meta name="dlab-mode" content="auto">'
PRODUCTION_META = '<meta name="dlab-mode" content="production">'


def default_dashboard() -> Path:
    """The packaged copy of the app, falling back to the repository copy."""
    packaged = Path(__file__).resolve().parent / "web" / "index.html"
    if packaged.is_file():
        return packaged
    return Path(__file__).resolve().parents[2] / "dashboard" / "index.html"


def prepare_page(html: str) -> tuple[bytes, str]:
    """Switch the page to production mode and build its Content-Security-Policy."""
    if MODE_META not in html:
        raise ValueError("dashboard has no dlab-mode meta tag; is this the DeadlineLab page?")
    html = html.replace(MODE_META, PRODUCTION_META, 1)
    scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
    if len(scripts) != 1:
        raise ValueError(f"expected exactly one inline script, found {len(scripts)}")
    digest = base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()
    csp = "; ".join([
        "default-src 'none'",
        f"script-src 'sha256-{digest}'",
        "style-src 'unsafe-inline'",
        "font-src data:",
        "img-src data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ])
    return html.encode(), csp


def list_runs(runs_dir: Path) -> dict:
    runs: dict[str, dict] = {}
    extras: list[dict] = []
    if runs_dir.is_dir():
        for path in sorted(runs_dir.iterdir()):
            match = RUN_FILE.match(path.name)
            if not match or not path.is_file():
                continue
            stat = path.stat()
            item = {"name": path.name, "kind": match.group(1), "mtime": stat.st_mtime_ns, "size": stat.st_size}
            if match.group(1) == "ledger":           # about the whole folder, not one run
                extras.append(item)
                continue
            run_id = match.group(2)
            runs.setdefault(run_id, {"id": run_id, "files": []})["files"].append(item)
    # A run is only listed once its results file exists.
    listed = [r for r in runs.values() if any(f["kind"] == "results" for f in r["files"])]
    return {"runs": listed, "extras": extras}


def resolve_run_file(runs_dir: Path, name: str) -> Path | None:
    if not RUN_FILE.match(name):
        return None
    path = (runs_dir / name).resolve()
    if path.parent != runs_dir.resolve() or not path.is_file():
        return None
    return path


def _safe_tree(root: Path, directory: Path) -> None:
    """Bound inspection to a small, nonsymlinked directory under the runs root."""
    if directory.is_symlink() or not directory.is_dir() or directory.resolve().parent != root.resolve():
        raise ValueError("evidence folder is unavailable or outside the runs directory")
    count = 0
    for parent, dirs, files in os.walk(directory, followlinks=False):
        for name in dirs + files:
            path = Path(parent) / name
            if path.is_symlink():
                raise ValueError("symbolic links are not allowed in evidence folders")
        count += len(files)
        if count > 500 or any((Path(parent) / name).stat().st_size > 32 * 1024 * 1024 for name in files):
            raise ValueError("evidence folder exceeds inspection limits")


def inspect_evidence(runs_dir: Path) -> dict:
    """Recompute read-only summaries from explicitly supplied evidence.

    Source claims are not independently authenticated. In particular, comparing
    two supplied application captures establishes only the selected cases.
    """
    from .application_equivalence import compare_application_equivalence
    from .gate import _combined, check, check_scenario, evaluate, evaluate_scenario
    from .recording import inspect, load_recording

    root = Path(runs_dir)
    output = {"gates": [], "scenarios": [], "comparisons": [], "recordings": [], "fidelity": [], "locks": [], "problems": []}
    if not root.is_dir():
        return output
    children = [p for p in sorted(root.iterdir()) if SAFE_NAME.fullmatch(p.name) and not p.is_symlink()]
    def add_recording(path: Path, name: str) -> None:
        item = {"name": name, "complete": False, "problems": []}
        output["recordings"].append(item)
        try:
            if path.stat().st_size > 32 * 1024 * 1024:
                raise ValueError("recording exceeds the web inspection limit; use dlab inspect-recording")
            rec = load_recording(path)
            report = inspect(rec)
            item.update(report.to_dict())
            item["source"] = rec.meta.get("source", "unknown")
            item["incomplete_payload_events"] = sum(1 for event in rec.events if not event.payload_complete)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            item["problems"] = [str(exc)]
    for path in children:
        if path.is_file() and path.suffix == ".dlr":
            add_recording(path, path.name)
    for claim in children:
        if not (claim.is_file() and claim.name.startswith("gate-fix-") and claim.suffix == ".json"):
            continue
        item = {"name": claim.name, "verified": False, "verdict": "Unconfirmed", "problems": []}
        output["gates"].append(item)
        try:
            if claim.stat().st_size > 1024 * 1024:
                raise ValueError("gate file exceeds inspection limit")
            variant = claim.name[len("gate-fix-"):-len(".json")]
            folder = root / ("gate-" + variant)
            _safe_tree(root, folder)
            order = (folder / "order.txt").read_text(encoding="utf-8")
            if len(order) > 16384 or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in order.split()):
                raise ValueError("invalid gate order")
            stored = json.loads(claim.read_text(encoding="utf-8"))
            result = evaluate(folder)
            gate = result["gate"]
            problems = check(result, claim)
            if any(stored.get(k) != gate.get(k) for k in ("kind", "source", "baseline", "variant", "trial")):
                problems.append("gate identity differs from the replay evidence")
            if problems:
                item["problems"] = problems
            else:
                # Bind a gate verdict to the exact combined arm data consumed by
                # the dashboard. A separate displayed run must never inherit a
                # verdict from an unrelated, otherwise valid evidence folder.
                v, plan = result["variant"], result["plan"]
                meta = {"gate": f"fix-{v}", "trial_replayed": plan.trial}
                expected = {
                    f"results-fix-{v}-before.jsonl": _combined(result["full_baseline"],
                        f"Before the fix: {result['full_baseline'].trials:,} replays of trial {plan.trial}", meta),
                    f"results-fix-{v}.jsonl": _combined(result["full_variant"],
                        f"With the fix ({v}): {result['full_variant'].trials:,} replays of trial {plan.trial}", meta),
                }
                bound = all((path := resolve_run_file(root, name)) is not None and
                            path.stat().st_size <= 32 * 1024 * 1024 and
                            path.read_text(encoding="utf-8") == data for name, data in expected.items())
                item.update(verified=True, verdict=gate["verdict"], gate=gate, combined_match=bound)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            item["problems"] = [str(exc)]
    for directory in children:
        if not directory.is_dir():
            continue
        scenario, comparison = directory / "scenario.json", directory / "same-input-equivalence.json"
        replay = directory / "replay.json"
        lock = directory / "lock.json"
        recordings = list(directory.glob("*.dlr"))
        if not scenario.is_file() and not comparison.is_file() and not replay.is_file() and not lock.is_file() and not recordings:
            continue
        try:
            _safe_tree(root, directory)
        except (OSError, ValueError) as exc:
            output["problems"].append(f"{directory.name}: {exc}")
            continue
        if lock.is_file():
            from .scenario_evidence import inspect_scenario_lock
            output["locks"].append(inspect_scenario_lock(directory))
        if scenario.is_file():
            item = {"name": directory.name, "verified": False, "verdict": "Unconfirmed", "problems": []}
            output["scenarios"].append(item)
            try:
                config = json.loads(scenario.read_text(encoding="utf-8"))
                result = evaluate_scenario(directory / "evidence", config)
                gate = result["gate"]
                problems = check_scenario(result, directory / "gate.json")
                if problems:
                    item["problems"] = problems
                else:
                    item.update(verified=True, verdict=gate["verdict"], reason=gate["reason"],
                                stages=gate["stages"], scenario_id=gate["scenario_id"])
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                item["problems"] = [str(exc)]
        if comparison.is_file():
            item = {"name": directory.name, "verified": False, "verdict": "Unconfirmed", "problems": []}
            output["comparisons"].append(item)
            try:
                data = json.loads(comparison.read_text(encoding="utf-8"))
                result = compare_application_equivalence(data["spec"], data["application"], data["stand_in"])
                # The saved report may contain additional provenance fields. Verify
                # its comparison fields only, without promoting it to general equivalence.
                stored = data.get("comparison", data.get("result", {}))
                if stored and any(stored.get(k) != result.get(k) for k in result):
                    raise ValueError("stored comparison differs from supplied observations")
                item.update(verified=True, **{k: result[k] for k in ("verdict", "reason", "cases", "matched", "problems", "observations", "input_intervals")})
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                item["problems"] = [str(exc)]
        if replay.is_file():
            item = {"name": directory.name, "verified": False, "verdict": "Unconfirmed", "problems": []}
            output["fidelity"].append(item)
            try:
                from .fidelity import compare_observations
                plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
                data = json.loads(replay.read_text(encoding="utf-8"))
                config = json.loads((directory / "fidelity-config.json").read_text(encoding="utf-8"))
                if data.get("kind") not in ("private-stand-in-fidelity", "private-echo-fidelity"):
                    raise ValueError("unsupported private replay result")
                tolerance = config.get("tolerance_ns")
                if type(tolerance) is not int or not 0 <= tolerance <= 500_000:
                    raise ValueError("fidelity tolerance must be 0 to 500000 ns")
                result = compare_observations(plan, data.get("observations"), tolerance_ns=tolerance)
                if (data.get("expected") != result.expected or data.get("matched") != result.matched
                        or list(data.get("problems", [])) != list(result.problems)):
                    raise ValueError("stored fidelity differs from supplied observations")
                ops = plan["operations"]
                item.update(verified=True, expected=result.expected, matched=result.matched,
                            problems=list(result.problems),
                            senders=sorted({op["component"] for op in ops}),
                            destinations=sorted({op["destination"] for op in ops}),
                            response_expectations=all("expected_response_hex" in op for op in ops),
                            state_expectations=all("expected_state" in op for op in ops))
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                item["problems"] = [str(exc)]
        for path in recordings:
            add_recording(path, f"{directory.name}/{path.name}")
    return output


LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}


def allowed_hosts(host: str, port: int, extra: tuple[str, ...] = ()) -> set[str]:
    """Host header values this server answers to."""
    names = {host, *extra}
    if host in LOOPBACK_NAMES or host in ("0.0.0.0", "::"):
        names |= LOOPBACK_NAMES
    out = set()
    for name in names:
        if not name or name in ("0.0.0.0", "::"):
            continue
        shown = f"[{name}]" if ":" in name else name
        out |= {shown.lower(), f"{shown}:{port}".lower()}
    return out


def host_allowed(header: str, names: set[str]) -> bool:
    """True if the Host header is one of our names or any IP address literal."""
    header = header.strip().lower()
    if header in names:
        return True
    if header.startswith("["):                       # [v6] or [v6]:port
        literal = header[1:].split("]", 1)[0]
    else:
        literal = header.rsplit(":", 1)[0] if header.count(":") == 1 else header
    try:
        ipaddress.ip_address(literal)
        return True
    except ValueError:
        return False


def make_handler(runs_dir: Path, page: bytes, csp: str, hosts: set[str] | None = None,
                 credentials=None):
    from .live_monitor import LiveMonitor
    live_monitor = LiveMonitor(runs_dir)

    class Handler(BaseHTTPRequestHandler):
        server_version = "dlab-serve"
        sys_version = ""

        def log_message(self, fmt, *args):  # keep the terminal quiet
            return

        def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, payload: dict) -> None:
            self._send(status, json.dumps(payload).encode(), "application/json")

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            try:
                self._route()
            except (FileNotFoundError, IsADirectoryError):
                # A file removed between listing and reading.
                self._json(HTTPStatus.NOT_FOUND, {"error": "no such run file"})
            except OSError as exc:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"could not read the file: {exc.strerror}"})

        def _route(self) -> None:
            host = self.headers.get("Host") or ""
            if hosts is not None and not host_allowed(host, hosts):
                self._json(HTTPStatus.MISDIRECTED_REQUEST,
                           {"error": "unexpected Host header; open the address dlab serve printed, "
                                     "or start it with --allow-host NAME"})
                return
            if credentials is not None and not credentials.permits(self.headers.get("Authorization")):
                self._send(HTTPStatus.UNAUTHORIZED, b"Authentication required", "text/plain; charset=utf-8",
                           {"WWW-Authenticate": 'Basic realm="DeadlineLab", charset="UTF-8"'})
                return
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                self._send(HTTPStatus.OK, page, "text/html; charset=utf-8", {"Content-Security-Policy": csp})
            elif url.path == "/api/runs":
                self._json(HTTPStatus.OK, list_runs(runs_dir))
            elif url.path == "/api/evidence":
                self._json(HTTPStatus.OK, inspect_evidence(runs_dir))
            elif url.path == "/api/live":
                self._json(HTTPStatus.OK, live_monitor.read())
            elif url.path == "/api/file":
                name = parse_qs(url.query).get("name", [""])[0]
                path = resolve_run_file(runs_dir, name)
                if path is None:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "no such run file"})
                    return
                self._send(HTTPStatus.OK, path.read_bytes(), "text/plain; charset=utf-8")
            elif url.path == "/api/health":
                self._json(HTTPStatus.OK, {"ok": True})
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    return Handler


def make_server(runs_dir: Path, host: str = "127.0.0.1", port: int = 8765,
                dashboard: Path | None = None, allow_hosts: tuple[str, ...] = (), *,
                auth_file: Path | None = None, tls_cert: Path | None = None,
                tls_key: Path | None = None) -> ThreadingHTTPServer:
    # Remote listeners must never send Basic credentials or results over plain HTTP.
    try:
        loopback = host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if bool(tls_cert) != bool(tls_key):
        raise ValueError("TLS requires both a certificate and a private key")
    if not loopback and (not auth_file or not tls_cert):
        raise ValueError("non-loopback binding requires authentication and TLS")
    credentials = None
    if auth_file:
        from .web_auth import Credentials
        credentials = Credentials(auth_file)
    context = None
    if tls_cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(str(tls_cert), str(tls_key))
    runs_dir = Path(runs_dir)
    page, csp = prepare_page(Path(dashboard or default_dashboard()).read_text(encoding="utf-8"))
    handler_hosts: set[str] = set()
    server = ThreadingHTTPServer((host, port), make_handler(runs_dir, page, csp, handler_hosts, credentials))
    try:
        if context is not None:
            server.socket = context.wrap_socket(server.socket, server_side=True)
        handler_hosts |= allowed_hosts(host, server.server_address[1], tuple(allow_hosts))
    except Exception:
        server.server_close()
        raise
    return server
