"""
Users, roles, sessions and history for VaultOS Web.

Users are stored in ~/.vaultos/web.json (file mode 0600) with salted
PBKDF2-SHA256 password hashes. Roles:
  admin    - everything, plus users, active sessions and history
  operator - list, open, create, start, stop and delete containers
  viewer   - list and open containers
Sessions live in memory, so restarting the server logs everyone out.
History is appended to ~/.vaultos/web_history.jsonl.
"""
import hashlib
import hmac
import json
import os
import re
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
DEFAULT_ADMIN = "admin"

ROLES = ("admin", "operator", "viewer")
PERMISSIONS = {
    "admin": {"view", "open", "manage", "admin"},
    "operator": {"view", "open", "manage"},
    "viewer": {"view", "open"},
}
USERNAME_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,31}$")


def default_path():
    return vaultos_home() / "web.json"


def default_history_path():
    return vaultos_home() / "web_history.jsonl"


def can(role, permission):
    return permission in PERMISSIONS.get(role, ())


def validate_web_username(name):
    name = (name or "").strip()
    if not USERNAME_PATTERN.match(name):
        raise ValueError("Username: 1-32 lowercase letters, digits, '.', '_' or '-', starting with a letter.")
    return name


def validate_role(role):
    if role not in ROLES:
        raise ValueError(f"Role must be one of: {', '.join(ROLES)}.")
    return role


def _check_password(password):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")


def _hash(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()


def _write_private(path, text):
    """Writes text through a temp file with mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


class UserStore:
    """
    Web users. A file from VaultOS 1.9.0 (one admin password: {salt, iterations, hash})
    is read as the user 'admin' and rewritten in the new format on the next change.
    """

    def __init__(self, path=None, iterations=DEFAULT_ITERATIONS):
        self.path = Path(path) if path else default_path()
        self.iterations = iterations
        self._lock = threading.Lock()

    def _load(self):
        data = read_json(self.path, {})
        if not isinstance(data, dict):
            return {}
        if "users" not in data and data.get("hash") and data.get("salt"):
            return {DEFAULT_ADMIN: {**data, "role": "admin"}}
        users = data.get("users")
        if not isinstance(users, dict):
            return {}
        return {
            name: u for name, u in users.items()
            if isinstance(u, dict) and u.get("hash") and u.get("salt") and u.get("role") in ROLES
        }

    def _save(self, users):
        _write_private(self.path, json.dumps({"users": users}, indent=2, sort_keys=True))

    def _record(self, password):
        salt = secrets.token_bytes(16)
        return {"salt": salt.hex(), "iterations": self.iterations, "hash": _hash(password, salt, self.iterations)}

    def has_users(self):
        return bool(self._load())

    def list(self):
        """[{name, role}] sorted by name."""
        return [{"name": n, "role": u["role"]} for n, u in sorted(self._load().items())]

    def role(self, name):
        user = self._load().get(name)
        return user["role"] if user else None

    def add(self, name, password, role):
        name, role = validate_web_username(name), validate_role(role)
        _check_password(password)
        with self._lock:
            users = self._load()
            if name in users:
                raise ValueError(f"User '{name}' already exists.")
            users[name] = {**self._record(password), "role": role}
            self._save(users)
        return name

    def set_password(self, name, password):
        """Sets a user's password; creates the user as admin if there are no users yet."""
        _check_password(password)
        with self._lock:
            users = self._load()
            if name not in users:
                if users:
                    raise ValueError(f"No user '{name}'.")
                validate_web_username(name)
                users[name] = {"role": "admin"}
            users[name].update(self._record(password))
            self._save(users)

    def _admins(self, users):
        return [n for n, u in users.items() if u["role"] == "admin"]

    def set_role(self, name, role):
        validate_role(role)
        with self._lock:
            users = self._load()
            if name not in users:
                raise ValueError(f"No user '{name}'.")
            if users[name]["role"] == "admin" and role != "admin" and len(self._admins(users)) == 1:
                raise ValueError("Cannot change the role of the last admin.")
            users[name]["role"] = role
            self._save(users)

    def remove(self, name):
        with self._lock:
            users = self._load()
            if name not in users:
                raise ValueError(f"No user '{name}'.")
            if users[name]["role"] == "admin" and len(self._admins(users)) == 1:
                raise ValueError("Cannot remove the last admin.")
            del users[name]
            self._save(users)

    def verify(self, name, password):
        """The user's role if name and password match, else None."""
        user = self._load().get(name) if isinstance(name, str) else None
        if not isinstance(password, str):
            return None
        if not user:
            # Same work as a real check, so timing does not reveal which names exist
            _hash(password, b"\0" * 16, self.iterations)
            return None
        try:
            expected = _hash(password, bytes.fromhex(user["salt"]), int(user.get("iterations", DEFAULT_ITERATIONS)))
        except (ValueError, TypeError):
            return None
        return user["role"] if hmac.compare_digest(expected, user["hash"]) else None


class SessionManager:
    """Random session tokens with an expiry, plus a lockout after repeated failed logins."""

    def __init__(self, lifetime=SESSION_SECONDS, clock=time.time):
        self.lifetime = lifetime
        self.clock = clock
        self._sessions = {}
        self._failures = []
        self._locked_until = 0.0
        self._lock = threading.Lock()

    def create(self, user, ip=""):
        token = secrets.token_urlsafe(32)
        now = self.clock()
        with self._lock:
            self._sessions[token] = {
                "id": secrets.token_hex(8), "user": user, "ip": ip,
                "created": now, "last_seen": now, "expires": now + self.lifetime,
            }
        return token

    def get(self, token):
        """The session's user name, or None. Updates last_seen."""
        if not token:
            return None
        with self._lock:
            s = self._sessions.get(token)
            if s is None:
                return None
            now = self.clock()
            if now > s["expires"]:
                del self._sessions[token]
                return None
            s["last_seen"] = now
            return s["user"]

    def session_id(self, token):
        with self._lock:
            s = self._sessions.get(token)
            return s["id"] if s else None

    def revoke(self, token):
        with self._lock:
            return self._sessions.pop(token, None)

    def revoke_id(self, session_id):
        """Ends the session with this public id. Returns its user, or None."""
        with self._lock:
            for token, s in list(self._sessions.items()):
                if s["id"] == session_id:
                    del self._sessions[token]
                    return s["user"]
        return None

    def revoke_user(self, user):
        with self._lock:
            for token in [t for t, s in self._sessions.items() if s["user"] == user]:
                del self._sessions[token]

    def active(self):
        """Live sessions without their tokens, newest first."""
        now = self.clock()
        with self._lock:
            live = [dict(s) for s in self._sessions.values() if s["expires"] >= now]
        return sorted(live, key=lambda s: s["created"], reverse=True)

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


class HistoryLog:
    """Append-only JSON-lines log of logins, logouts and actions (mode 0600)."""

    MAX_READ = 1000

    def __init__(self, path=None, clock=time.time):
        self.path = Path(path) if path else default_history_path()
        self.clock = clock
        self._lock = threading.Lock()

    def add(self, user, action, target="", ip="", ok=True, detail=""):
        entry = {"time": self.clock(), "user": user or "", "action": action, "target": target or "",
                 "ip": ip or "", "ok": bool(ok), "detail": str(detail)[:300]}
        line = json.dumps(entry, sort_keys=True) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(line)
        return entry

    def recent(self, limit=200, user=None):
        """Newest entries first, optionally only one user's."""
        limit = max(1, min(int(limit), self.MAX_READ))
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return []
        result = []
        for line in reversed(lines):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if user and entry.get("user") != user:
                continue
            result.append(entry)
            if len(result) >= limit:
                break
        return result
