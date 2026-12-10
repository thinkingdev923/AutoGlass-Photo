"""Shop password, checked at launch against one salted hash file on the shop server.

Windows folder permissions decide who can change it: staff need read access to the
password file, and only the administrator's account may write it. The file's location
comes from access.ini beside the app, so staff can't point the app somewhere else.
"""
from configparser import ConfigParser
from datetime import datetime
from pathlib import Path
import hashlib
import hmac
import json
import os
import secrets
import tempfile

CONFIG = Path(__file__).resolve().parents[1] / "access.ini"
SCRYPT = {"n": 2**14, "r": 8, "p": 1}
MIN_LENGTH = 8


class AccessError(Exception):
    """kind: 'setup' (no access.ini), 'unreachable', 'unset' or 'damaged'."""
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def password_file(config=CONFIG):
    parser = ConfigParser()
    if not parser.read(config, encoding="utf-8") or not parser.get("access", "password_file", fallback=""):
        raise AccessError("setup", f"This copy of the app has no shop password file set. "
                                   f"IT: add access.ini to {Path(config).parent}.")
    return Path(parser.get("access", "password_file"))


def derive(password, salt, n, r, p):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)


def make_record(password):
    salt = secrets.token_bytes(16)
    return {"version": 1, "algorithm": "scrypt", **SCRYPT, "salt": salt.hex(),
            "hash": derive(password, salt, **SCRYPT).hex(),
            "changed": datetime.now().isoformat(timespec="seconds")}


def matches(record, password):
    expected = bytes.fromhex(record["hash"])
    actual = derive(password, bytes.fromhex(record["salt"]), record["n"], record["r"], record["p"])
    return hmac.compare_digest(actual, expected)


def read_record(path):
    path = Path(path)
    try:
        if not path.parent.is_dir():
            raise AccessError("unreachable", f"Can't reach the shop server folder {path.parent}. "
                                             "Check the network connection, then retry.")
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise AccessError("unset", "No shop password has been set yet. "
                                   "The administrator needs to set one.") from None
    except PermissionError:
        raise AccessError("unreachable", f"Windows doesn't allow this account to read {path}. "
                                         "Ask your administrator.") from None
    except OSError as exc:
        raise AccessError("unreachable", f"Can't read the shop password file: {exc}. "
                                         "Check the network connection, then retry.") from None
    try:
        record = json.loads(text)
        # Bounded cost settings keep a damaged file from exhausting memory.
        valid = (record.get("algorithm") == "scrypt" and all(type(record[k]) is int for k in "nrp")
                 and len(bytes.fromhex(record["hash"])) == 32 and len(bytes.fromhex(record["salt"])) >= 16
                 and record["n"] in (2**k for k in range(10, 17))
                 and record["r"] in range(1, 17) and record["p"] in range(1, 5))
        if not valid:
            raise ValueError
        return record
    except (ValueError, KeyError, TypeError, AttributeError):
        raise AccessError("damaged", "The shop password file is damaged. "
                                     "The administrator needs to set the password again.") from None


def check(path, password):
    return matches(read_record(path), password)


def set_password(path, new, current=None):
    """Replace the password. Needs the current one when a valid password is already set,
    and Windows write permission on the server folder."""
    path = Path(path)
    if len(new) < MIN_LENGTH:
        raise ValueError(f"Use at least {MIN_LENGTH} characters.")
    try:
        record = read_record(path)
    except AccessError as exc:
        if exc.kind == "unreachable":
            raise
        record = None
    if record is not None and not (current is not None and matches(record, current)):
        raise ValueError("The current password is not correct.")
    try:
        handle, temp = tempfile.mkstemp(prefix=".password-", dir=path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as f:
                json.dump(make_record(new), f)
            os.replace(temp, path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
    except PermissionError:
        raise ValueError("Windows doesn't allow this account to change the shop password. "
                         "Sign in with the administrator's account.") from None
