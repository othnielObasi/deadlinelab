import base64
import json
import os

import pytest

from dlab.web_auth import Credentials, create_credentials


def header(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def test_credentials_are_hashed_and_verify_only_the_correct_login(tmp_path):
    path = tmp_path / "auth.json"
    create_credentials(path, "engineer", "correct horse battery staple")
    assert "correct horse battery staple" not in path.read_text()
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0
    verifier = Credentials(path)
    assert verifier.permits(header("engineer", "correct horse battery staple"))
    assert not verifier.permits(header("engineer", "wrong password"))
    assert not verifier.permits(header("other", "correct horse battery staple"))
    assert not verifier.permits(None)
    assert not verifier.permits("Basic !!!")
    assert not verifier.permits("Bearer something")


def test_never_overwrites_and_rejects_weak_passwords(tmp_path):
    path = tmp_path / "auth.json"
    with pytest.raises(ValueError):
        create_credentials(path, "user", "weak")
    create_credentials(path, "user", "long enough secret")
    with pytest.raises(FileExistsError):
        create_credentials(path, "user", "another long secret")


def test_refuses_bad_or_downgraded_credential_files(tmp_path):
    path = tmp_path / "auth.json"
    create_credentials(path, "user", "long enough secret")
    contents = json.loads(path.read_text())
    contents["iterations"] = 1
    path.write_text(json.dumps(contents))
    with pytest.raises(ValueError):
        Credentials(path)
    path.write_text("x" * 10000)
    with pytest.raises(ValueError):
        Credentials(path)
