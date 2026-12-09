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

There is no sign-in yet. Bind to 127.0.0.1 (the default) unless the
network is trusted.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

RUN_FILE = re.compile(r"^(results|faults|trace|minimal|margin|gate|ledger)-([A-Za-z0-9_.-]+)\.(jsonl|json)$")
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


def make_handler(runs_dir: Path, page: bytes, csp: str, hosts: set[str] | None = None):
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
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                self._send(HTTPStatus.OK, page, "text/html; charset=utf-8", {"Content-Security-Policy": csp})
            elif url.path == "/api/runs":
                self._json(HTTPStatus.OK, list_runs(runs_dir))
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
                dashboard: Path | None = None, allow_hosts: tuple[str, ...] = ()) -> ThreadingHTTPServer:
    runs_dir = Path(runs_dir)
    page, csp = prepare_page(Path(dashboard or default_dashboard()).read_text(encoding="utf-8"))
    handler_hosts: set[str] = set()
    server = ThreadingHTTPServer((host, port), make_handler(runs_dir, page, csp, handler_hosts))
    # Port 0 picks a free port; the allowed names must use the real one.
    handler_hosts |= allowed_hosts(host, server.server_address[1], tuple(allow_hosts))
    return server
