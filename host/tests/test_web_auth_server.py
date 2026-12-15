import base64
import shutil
import ssl
import subprocess
import threading
import urllib.error
import urllib.request

import pytest

from dlab.serve import make_server
from dlab.web_auth import create_credentials


def start_server(tmp_path, **options):
    runs = tmp_path / "runs"
    runs.mkdir()
    page = tmp_path / "index.html"
    page.write_text('<meta name="dlab-mode" content="auto"><script></script>', encoding="utf8")
    server = make_server(runs, "127.0.0.1", 0, page, **options)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_authentication_protects_page_and_all_api_routes(tmp_path):
    path = tmp_path / "auth.json"
    create_credentials(path, "engineer", "a suitably long password")
    server, thread = start_server(tmp_path, auth_file=path)
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        for route in ("/", "/api/runs", "/api/health", "/api/file?name=results-x.jsonl", "/api/evidence"):
            with pytest.raises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(base + route, timeout=5)
            assert caught.value.code == 401
            assert caught.value.headers.get("WWW-Authenticate", "").startswith("Basic ")
        token = base64.b64encode(b"engineer:a suitably long password").decode()
        request = urllib.request.Request(base + "/api/health", headers={"Authorization": f"Basic {token}"})
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == 200
        wrong = base64.b64encode(b"engineer:wrong password").decode()
        request = urllib.request.Request(base + "/api/health", headers={"Authorization": f"Basic {wrong}"})
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=5)
        assert caught.value.code == 401
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_external_binding_requires_authentication_and_tls(tmp_path):
    with pytest.raises(ValueError, match="authentication.*TLS"):
        make_server(tmp_path, "0.0.0.0", 0, tmp_path / "unused.html")


def test_tls_and_auth_work_together(tmp_path):
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("openssl is needed to create an ephemeral test certificate")
    key, cert, auth = (tmp_path / name for name in ("key.pem", "cert.pem", "auth.json"))
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    create_credentials(auth, "user", "a suitably long password")
    server, thread = start_server(tmp_path, auth_file=auth, tls_cert=cert, tls_key=key)
    try:
        token = base64.b64encode(b"user:a suitably long password").decode()
        request = urllib.request.Request(f"https://127.0.0.1:{server.server_port}/api/health", headers={"Authorization": f"Basic {token}"})
        with urllib.request.urlopen(request, timeout=5, context=ssl._create_unverified_context()) as response:
            assert response.status == 200
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
