"""
Single-admin login for VaultOS Web.

The password is stored as a salted PBKDF2-SHA256 hash in ~/.vaultos/web.json
(file mode 0600). Sessions live in memory, so restarting the server logs everyone out.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

from storage import read_json, vaultos_home

MIN_PASSWORD_LENGTH = 8
DEFAULT_ITERATIONS = 390_000
SESSION_SECONDS = 8 * 3600
MAX_FAILURES = 5
FAILURE_WINDOW = 300
LOCKOUT_SECONDS = 60


def default_path():
    return vaultos_home() / "web.json"


def _hash(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()


class PasswordStore:
    def __init__(self, path=None, iterations=DEFAULT_ITERATIONS):
        self.path = Path(path) if path else default_path()
        self.iterations = iterations

    def _load(self):
        data = read_json(self.path, {})
        return data if isinstance(data, dict) and data.get("hash") and data.get("salt") else None

    def is_set(self):
        return self._load() is not None

    def set_password(self, password):
        if not password or len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
        salt = secrets.token_bytes(16)
        data = {"salt": salt.hex(), "iterations": self.iterations, "hash": _hash(password, salt, self.iterations)}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self.path)

    def verify(self, password):
        data = self._load()
        if not data or not isinstance(password, str):
            return False
        try:
            expected = _hash(password, bytes.fromhex(data["salt"]), int(data.get("iterations", DEFAULT_ITERATIONS)))
        except (ValueError, TypeError):
            return False
        return hmac.compare_digest(expected, data["hash"])


class SessionManager:
    """Random session tokens with an expiry, plus a lockout after repeated failed logins."""

    def __init__(self, lifetime=SESSION_SECONDS, clock=time.time):
        self.lifetime = lifetime
        self.clock = clock
        self._sessions = {}
        self._failures = []
        self._locked_until = 0.0
        self._lock = threading.Lock()

    def create(self):
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions[token] = self.clock() + self.lifetime
        return token

    def valid(self, token):
        if not token:
            return False
        with self._lock:
            expiry = self._sessions.get(token)
            if expiry is None:
                return False
            if self.clock() > expiry:
                del self._sessions[token]
                return False
            return True

    def revoke(self, token):
        with self._lock:
            self._sessions.pop(token, None)

    def locked_for(self):
        """Seconds left before logins are allowed again (0 when not locked)."""
        with self._lock:
            return max(0, int(self._locked_until - self.clock() + 0.999))

    def record_failure(self):
        now = self.clock()
        with self._lock:
            self._failures = [t for t in self._failures if now - t < FAILURE_WINDOW] + [now]
            if len(self._failures) >= MAX_FAILURES:
                self._locked_until = now + LOCKOUT_SECONDS
                self._failures = []

    def record_success(self):
        with self._lock:
            self._failures = []
