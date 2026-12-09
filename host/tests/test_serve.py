import base64
import hashlib
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from conftest import write_results
from dlab.serve import default_dashboard, list_runs, make_server, prepare_page, resolve_run_file

PAGE = ('<!doctype html><head><meta name="dlab-mode" content="auto"><title>DeadlineLab</title></head>'
        '<body><script>console.log("app");</script></body>')


@pytest.fixture
def server(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    dashboard = tmp_path / "index.html"
    dashboard.write_text(PAGE)
    (tmp_path / "secret.txt").write_text("do not serve")
    srv = make_server(runs, "127.0.0.1", 0, dashboard)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base, runs
    srv.shutdown()
    srv.server_close()


def get(url):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, resp.read().decode()


def test_serves_page_in_production_mode(server):
    base, _ = server
    status, body = get(base + "/")
    assert status == 200 and "DeadlineLab" in body
    assert 'content="production"' in body and 'content="auto"' not in body


def test_page_has_strict_csp_pinned_to_its_script(server):
    base, _ = server
    with urllib.request.urlopen(base + "/", timeout=5) as resp:
        csp = resp.headers["Content-Security-Policy"]
        assert resp.headers["X-Frame-Options"] == "DENY"
    digest = base64.b64encode(hashlib.sha256(b'console.log("app");').digest()).decode()
    assert f"script-src 'sha256-{digest}'" in csp
    assert "default-src 'none'" in csp and "connect-src 'self'" in csp
    assert "https:" not in csp and "http:" not in csp      # nothing external allowed


def test_health_endpoint(server):
    base, _ = server
    assert json.loads(get(base + "/api/health")[1]) == {"ok": True}


def test_prepare_page_rejects_foreign_html():
    with pytest.raises(ValueError, match="dlab-mode"):
        prepare_page("<html><script>x</script></html>")
    with pytest.raises(ValueError, match="exactly one inline script"):
        prepare_page('<meta name="dlab-mode" content="auto"><script>a</script><script>b</script>')


REPO_PAGE = Path(__file__).resolve().parents[2] / "dashboard" / "index.html"


@pytest.mark.skipif(not REPO_PAGE.is_file(), reason="not running inside the repository")
def test_packaged_page_matches_repository_page():
    packaged = Path(__file__).resolve().parents[1] / "dlab" / "web" / "index.html"
    assert packaged.read_bytes() == REPO_PAGE.read_bytes(), "run `make web` to refresh the packaged copy"
    assert default_dashboard() == packaged


@pytest.mark.skipif(not REPO_PAGE.is_file(), reason="not running inside the repository")
def test_real_page_is_self_contained_and_servable():
    html = REPO_PAGE.read_text(encoding="utf-8")
    import re
    external = [u for u in re.findall(r'(?:src|href)\s*=\s*["\'](https?://[^"\']+)', html)]
    assert external == [], f"page loads external resources: {external}"
    assert "fonts.googleapis" not in html and "@import" not in html
    page, csp = prepare_page(html)
    assert b'content="production"' in page


def test_lists_runs_only_once_results_exist(server):
    base, runs = server
    (runs / "faults-fixed.jsonl").write_text('{"meta": {}}\n')
    assert json.loads(get(base + "/api/runs")[1])["runs"] == []
    write_results(runs / "results-fixed.jsonl", [800.0, 6200.0])
    listing = json.loads(get(base + "/api/runs")[1])["runs"]
    assert [r["id"] for r in listing] == ["fixed"]
    assert {f["kind"] for f in listing[0]["files"]} == {"results", "faults"}


def test_lists_and_serves_a_ledger_beside_the_runs(server):
    base, runs = server
    (runs / "ledger-qnx.json").write_text('{"kind": "ledger"}\n')
    listing = json.loads(get(base + "/api/runs")[1])
    assert listing["runs"] == []                                  # a ledger is not a run
    assert [f["name"] for f in listing["extras"]] == ["ledger-qnx.json"]
    status, body = get(base + "/api/file?name=ledger-qnx.json")
    assert status == 200 and json.loads(body)["kind"] == "ledger"


def test_serves_run_file_contents(server):
    base, runs = server
    write_results(runs / "results-fixed.jsonl", [800.0])
    status, body = get(base + "/api/file?name=results-fixed.jsonl")
    assert status == 200 and '"deadline_us"' in body


@pytest.mark.parametrize("name", ["../secret.txt", "secret.txt", "results-../../secret.jsonl", "", "results-x.jsonl"])
def test_refuses_anything_but_existing_run_files(server, name):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        get(base + "/api/file?name=" + urllib.request.quote(name))
    assert err.value.code == 404


def test_mtime_changes_when_file_is_rewritten(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    path = write_results(runs / "results-a.jsonl", [800.0])
    first = list_runs(runs)["runs"][0]["files"][0]["mtime"]
    import os
    os.utime(path, ns=(first + 10_000_000, first + 10_000_000))
    assert list_runs(runs)["runs"][0]["files"][0]["mtime"] != first


def test_resolve_rejects_names_outside_pattern(tmp_path):
    assert resolve_run_file(tmp_path, "notes.txt") is None


def _get_with_host(base, host_header):
    req = urllib.request.Request(base + "/api/runs", headers={"Host": host_header})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_rejects_foreign_host_header_against_dns_rebinding(server):
    # Regression: a page on evil.example whose DNS points at 127.0.0.1 could
    # read run files through the visitor's browser. Only our own names pass.
    base, _ = server
    port = base.rsplit(":", 1)[1]
    assert _get_with_host(base, "evil.example") == 421
    assert _get_with_host(base, f"evil.example:{port}") == 421
    assert _get_with_host(base, f"127.0.0.1:{port}") == 200
    assert _get_with_host(base, f"localhost:{port}") == 200
    assert _get_with_host(base, f"LOCALHOST:{port}") == 200


def test_allow_host_adds_a_name(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    dashboard = tmp_path / "index.html"
    dashboard.write_text(PAGE)
    srv = make_server(runs, "127.0.0.1", 0, dashboard, allow_hosts=("labpc",))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        assert _get_with_host(base, f"labpc:{srv.server_address[1]}") == 200
        assert _get_with_host(base, "otherpc") == 421
    finally:
        srv.shutdown()
        srv.server_close()



def test_any_ip_address_is_accepted_as_host(server):
    # Regression: with --host 0.0.0.0 the printed URL (and the machine's LAN
    # address) got 421. DNS rebinding always sends a hostname, never a bare IP.
    base, _ = server
    port = base.rsplit(":", 1)[1]
    for host in [f"0.0.0.0:{port}", f"192.168.1.20:{port}", f"[::1]:{port}", "10.0.0.5"]:
        assert _get_with_host(base, host) == 200, host
    for host in [f"192.168.1.20.evil.example:{port}", "localhost.evil.example"]:
        assert _get_with_host(base, host) == 421, host


def test_file_removed_mid_request_gets_an_answer(server, monkeypatch):
    # Regression: an exception while reading dropped the connection with no reply.
    base, runs = server
    from dlab import serve as serve_module

    def vanish(runs_dir, name):
        return runs / "results-gone.jsonl"          # passes the check, then is not there
    monkeypatch.setattr(serve_module, "resolve_run_file", vanish)
    try:
        urllib.request.urlopen(base + "/api/file?name=results-gone.jsonl", timeout=5)
        status = 200
    except urllib.error.HTTPError as exc:
        status = exc.code
    assert status == 404
