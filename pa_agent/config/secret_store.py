"""Encrypt connection credentials on disk; keep normal settings usable in memory."""
from __future__ import annotations

import base64
import copy
import os
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

_PREFIX = "pa-secret:v1:"
_NAMES = {"apikey", "password", "secret", "token", "authorization", "accesstoken", "refreshtoken"}


def _sensitive_name(name):
    value = str(name).replace("_", "").replace("-", "").casefold()
    return value in _NAMES or value.endswith("apikey") or value.endswith("appsecret")


def _credential_path(path, value):
    if not path or not isinstance(value, str) or not value:
        return False
    if _sensitive_name(path[-1]) or (len(path) > 1 and path[-2] in {"headers", "env"}):
        return True
    if path[-1] in {"url", "base_url"}:
        parsed = urlsplit(value)
        return bool(parsed.password or any(_sensitive_name(key) for key, _ in parse_qsl(parsed.query)))
    return False


def _fernet(directory, create):
    from cryptography.fernet import Fernet

    path = Path(directory) / "credentials.key"
    if create and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(Fernet.generate_key())
        path.chmod(0o600)
    return Fernet(path.read_bytes())


def _protect(text, directory):
    if os.name == "nt":
        import win32crypt

        data = win32crypt.CryptProtectData(text.encode("utf-8"), "PA Agent credentials", None, None, None, 1)
        return _PREFIX + "dpapi:" + base64.b64encode(data).decode("ascii")
    return _PREFIX + "fernet:" + _fernet(directory, True).encrypt(text.encode("utf-8")).decode("ascii")


def _unprotect(text, directory):
    method, payload = text[len(_PREFIX):].split(":", 1)
    if method == "dpapi":
        import win32crypt

        return win32crypt.CryptUnprotectData(base64.b64decode(payload), None, None, None, 1)[1].decode("utf-8")
    if method == "fernet":
        return _fernet(directory, False).decrypt(payload.encode("ascii")).decode("utf-8")
    raise ValueError("Unknown credential storage version")


def decode_credentials(data, directory):
    """Accept legacy plaintext; keep undecodable ciphertext for lossless re-save."""
    locked = {}

    def visit(value, path=()):
        if isinstance(value, dict):
            return {key: visit(item, (*path, key)) for key, item in value.items()}
        if isinstance(value, list):
            return [visit(item, (*path, index)) for index, item in enumerate(value)]
        if isinstance(value, str) and value.startswith(_PREFIX):
            try:
                return _unprotect(value, directory)
            except Exception:
                locked[path] = value
                return ""
        return value

    return visit(data), locked


def encode_credentials(data, directory, locked=None):
    locked = locked or {}

    def visit(value, path=()):
        if isinstance(value, dict):
            return {key: visit(item, (*path, key)) for key, item in value.items()}
        if isinstance(value, list):
            return [visit(item, (*path, index)) for index, item in enumerate(value)]
        if not value and path in locked:
            return locked[path]
        if _credential_path(path, value) and not value.startswith(_PREFIX):
            return _protect(value, directory)
        return value

    return visit(copy.deepcopy(data))
