"""Optional single-user HTTP Basic authentication for the local dashboard.

Create a credential file interactively with ``python -m dlab.web_auth``.
HTTP Basic credentials require TLS when accessed over a network.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path

ITERATIONS = 480_000
MAX_FILE_BYTES = 8192
MAX_HEADER_BYTES = 8192


def _derive(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def create_credentials(path: str | Path, username: str, password: str) -> None:
    """Create, never overwrite, a password verifier with restrictive POSIX permissions."""
    if not username or len(username) > 128 or ":" in username or any(ord(c) < 33 or ord(c) == 127 for c in username):
        raise ValueError("username must be 1–128 visible characters without a colon")
    if len(password) < 16 or len(password) > 1024:
        raise ValueError("password must contain 16–1024 characters")
    salt = os.urandom(32)
    data = {"version": 1, "algorithm": "pbkdf2-sha256", "iterations": ITERATIONS,
            "username": username, "salt": base64.b64encode(salt).decode("ascii"),
            "password_hash": base64.b64encode(_derive(password, salt, ITERATIONS)).decode("ascii")}
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(data, file, separators=(",", ":"))
        file.write("\n")


class Credentials:
    def __init__(self, path: str | Path):
        with open(path, "rb") as file:
            raw = file.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError("credential file is too large")
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("version") != 1 or data.get("algorithm") != "pbkdf2-sha256":
                raise ValueError("unsupported credential format")
            username = data["username"]
            iterations = data["iterations"]
            if not isinstance(username, str) or not username or len(username) > 128 or ":" in username:
                raise ValueError("invalid username")
            if not isinstance(iterations, int) or isinstance(iterations, bool) or not 100_000 <= iterations <= 2_000_000:
                raise ValueError("invalid password cost")
            salt = base64.b64decode(data["salt"], validate=True)
            password_hash = base64.b64decode(data["password_hash"], validate=True)
            if len(salt) != 32 or len(password_hash) != 32:
                raise ValueError("invalid credential digest")
        except (KeyError, TypeError, ValueError, UnicodeError, json.JSONDecodeError, binascii.Error) as exc:
            raise ValueError(f"invalid dashboard credential file: {exc}") from exc
        self.username = username.encode("utf-8")
        self.salt = salt
        self.password_hash = password_hash
        self.iterations = iterations

    def permits(self, authorization: str | None) -> bool:
        if not authorization or len(authorization) > MAX_HEADER_BYTES:
            return False
        scheme, sep, encoded = authorization.partition(" ")
        if not sep or scheme.lower() != "basic":
            return False
        try:
            decoded = base64.b64decode(encoded, validate=True)
            user, delimiter, password = decoded.partition(b":")
            if not delimiter or len(password) > 4096:
                return False
            secret = password.decode("utf-8")
            derived = _derive(secret, self.salt, self.iterations)
        except (ValueError, UnicodeError, binascii.Error):
            return False
        return hmac.compare_digest(user, self.username) & hmac.compare_digest(derived, self.password_hash)


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an optional dashboard credential file")
    parser.add_argument("file", help="new credential file; will not overwrite an existing file")
    parser.add_argument("--username", required=True)
    args = parser.parse_args()
    try:
        first = getpass.getpass("Dashboard password (at least 16 characters): ")
        second = getpass.getpass("Repeat password: ")
        if first != second:
            raise ValueError("passwords do not match")
        create_credentials(args.file, args.username, first)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"error: {exc}\n")
    print(f"Created credential file {args.file}; keep it private.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
