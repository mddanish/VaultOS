import io
import json
import os
import re
import stat
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from web import cli  # noqa: E402
from templates import TemplateStore  # noqa: E402
from web.app import create_app  # noqa: E402
from web.auth import (  # noqa: E402
    LOCKOUT_SECONDS, MAX_FAILURES, HistoryLog, SessionManager, UserStore, can,
)

PASSWORD = "correct horse"
H = {"X-VaultOS": "1"}


def fake_container(cid, status="running", labels=None, port="4001"):
    return SimpleNamespace(
        id=cid, short_id=cid[:12], name=f"vaultos-{cid}", status=status,
        labels={"vaultos.os": "ubuntu", "vaultos.desktop": "kde", **(labels or {})},
        attrs={"NetworkSettings": {"Ports": {"3001/tcp": [{"HostPort": port}]}}, "HostConfig": {}, "Config": {}},
    )


class FakeManager:
    def __init__(self):
        self.containers = [fake_container("aaa111"), fake_container("bbb222", status="exited", port="4002")]
        self.calls = []
        self.fail_create = None
        self.fail_expiry = None
        self.fail_logs = None
        self.fail_stats = None

    def list_containers(self):
        return list(self.containers)

    def get_and_prune_containers(self):
        self.calls.append(("prune",))
        return list(self.containers)

    def effective_expiry(self, c):
        return 2_000_000_100 if c.id == "aaa111" else None

    def create_container(self, config):
        if self.fail_create:
            raise RuntimeError(self.fail_create)
        self.calls.append(("create", config))
        return "new" + "0" * 61

    def start_container(self, cid):
        self.calls.append(("start", cid))

    def stop_container(self, cid):
        self.calls.append(("stop", cid))

    def delete_container(self, cid):
        self.calls.append(("delete", cid))

    def get_stats(self, containers):
        self.calls.append(("stats", [c.id for c in containers]))
        if self.fail_stats:
            raise RuntimeError(self.fail_stats)
        return {"aaa111": (12.345, 300 * 1024 ** 2, 1024 ** 3)}

    def read_logs(self, cid, tail=500, since=None):
        self.calls.append(("logs", cid, tail, since))
        if self.fail_logs:
            raise RuntimeError(self.fail_logs)
        return {"lines": ["hello", "world"], "last": 1234.5}

    def set_expiry(self, cid, seconds):
        self.calls.append(("expiry", cid, seconds))
        if self.fail_expiry:
            raise self.fail_expiry
        return None if seconds is None else time.time() + seconds


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class WebCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.users = UserStore(os.path.join(self.tmp.name, "web.json"), iterations=1000)
        self.users.set_password("admin", PASSWORD)
        self.users.add("olive", PASSWORD, "operator")
        self.users.add("vic", PASSWORD, "viewer")
        self.clock = Clock()
        self.sessions = SessionManager(lifetime=3600, clock=self.clock)
        self.history = HistoryLog(os.path.join(self.tmp.name, "history.jsonl"), clock=self.clock)
        self.manager = FakeManager()
        self.app = create_app(self.manager, self.users, self.sessions, self.history)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.tmp.cleanup()

    def login(self, user="admin", client=None):
        client = client or self.client
        r = client.post("/api/login", json={"username": user, "password": PASSWORD}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return client

    def as_user(self, user):
        return self.login(user, TestClient(self.app))

    def actions(self):
        return [(h["user"], h["action"], h["target"], h["ok"]) for h in reversed(self.history.recent(1000))]


class TestUserStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "sub", "web.json")
        self.users = UserStore(self.path, iterations=1000)

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_admin_and_file_mode(self):
        self.assertFalse(self.users.has_users())
        self.assertIsNone(self.users.verify("admin", PASSWORD))
        self.users.set_password("admin", PASSWORD)
        self.assertEqual(self.users.verify("admin", PASSWORD), "admin")
        self.assertIsNone(self.users.verify("admin", "wrong password"))
        self.assertIsNone(self.users.verify("admin", None))
        self.assertIsNone(self.users.verify(None, PASSWORD))
        with open(self.path) as f:
            self.assertNotIn(PASSWORD, f.read())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_add_roles_and_validation(self):
        self.users.set_password("admin", PASSWORD)
        self.users.add("olive", PASSWORD, "operator")
        self.assertEqual(self.users.list(), [{"name": "admin", "role": "admin"}, {"name": "olive", "role": "operator"}])
        self.assertEqual(self.users.verify("olive", PASSWORD), "operator")
        for name, password, role in [("olive", PASSWORD, "viewer"), ("Bad Name", PASSWORD, "viewer"),
                                     ("x" * 40, PASSWORD, "viewer"), ("ok", "short", "viewer"),
                                     ("ok", PASSWORD, "root")]:
            with self.assertRaises(ValueError, msg=(name, role)):
                self.users.add(name, password, role)
        with self.assertRaises(ValueError):
            self.users.set_password("nobody", PASSWORD)  # only the first user is created this way

    def test_last_admin_protected(self):
        self.users.set_password("admin", PASSWORD)
        self.users.add("olive", PASSWORD, "operator")
        with self.assertRaises(ValueError):
            self.users.set_role("admin", "viewer")
        with self.assertRaises(ValueError):
            self.users.remove("admin")
        self.users.set_role("olive", "admin")
        self.users.set_role("admin", "viewer")
        self.users.remove("admin")
        self.assertEqual(self.users.list(), [{"name": "olive", "role": "admin"}])

    def test_reads_old_single_password_file(self):
        # VaultOS 1.9.0 stored one admin password at the top level
        old = UserStore(self.path, iterations=1000)
        old.set_password("admin", PASSWORD)
        with open(self.path) as f:
            record = json.load(f)["users"]["admin"]
        del record["role"]
        with open(self.path, "w") as f:
            json.dump(record, f)
        self.assertEqual(self.users.list(), [{"name": "admin", "role": "admin"}])
        self.assertEqual(self.users.verify("admin", PASSWORD), "admin")
        self.users.add("vic", PASSWORD, "viewer")  # rewrites in the new format
        with open(self.path) as f:
            self.assertEqual(sorted(json.load(f)["users"]), ["admin", "vic"])

    def test_corrupt_file(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as f:
            f.write('{"users": {"admin": {"hash": "x", "salt": "not-hex", "role": "admin"}}}')
        self.assertIsNone(self.users.verify("admin", PASSWORD))
        with open(self.path, "w") as f:
            f.write("not json")
        self.assertFalse(self.users.has_users())

    def test_permissions(self):
        self.assertTrue(can("admin", "admin"))
        self.assertTrue(can("operator", "manage") and not can("operator", "admin"))
        self.assertTrue(can("viewer", "open") and not can("viewer", "manage"))
        self.assertFalse(can("nobody", "view"))


class TestSessionsAndHistory(unittest.TestCase):
    def test_expiry_and_revoke(self):
        clock = Clock()
        s = SessionManager(lifetime=10, clock=clock)
        token = s.create("admin", "1.2.3.4")
        self.assertEqual(s.get(token), "admin")
        self.assertIsNone(s.get("forged"))
        self.assertIsNone(s.get(None))
        clock.now += 11
        self.assertIsNone(s.get(token))
        token = s.create("admin")
        s.revoke(token)
        self.assertIsNone(s.get(token))

    def test_active_revoke_id_and_user(self):
        clock = Clock()
        s = SessionManager(clock=clock)
        a = s.create("admin", "1.1.1.1")
        clock.now += 5
        b = s.create("vic", "2.2.2.2")
        s.create("vic", "3.3.3.3")
        clock.now += 5
        s.get(a)
        active = s.active()
        self.assertEqual([x["user"] for x in active], ["vic", "vic", "admin"])
        self.assertNotIn(a, json.dumps(active))  # tokens are never listed
        self.assertEqual(active[-1]["last_seen"], clock.now)
        self.assertEqual(s.revoke_id(s.session_id(b)), "vic")
        self.assertIsNone(s.revoke_id("nope"))
        s.revoke_user("vic")
        self.assertEqual([x["user"] for x in s.active()], ["admin"])

    def test_lockout(self):
        clock = Clock()
        s = SessionManager(clock=clock)
        for _ in range(MAX_FAILURES - 1):
            s.record_failure()
        self.assertEqual(s.locked_for(), 0)
        s.record_failure()
        self.assertEqual(s.locked_for(), LOCKOUT_SECONDS)
        clock.now += LOCKOUT_SECONDS
        self.assertEqual(s.locked_for(), 0)

    def test_history_log(self):
        with tempfile.TemporaryDirectory() as d:
            clock = Clock()
            log = HistoryLog(os.path.join(d, "h.jsonl"), clock=clock)
            self.assertEqual(log.recent(), [])
            log.add("admin", "login", ip="1.1.1.1")
            clock.now += 1
            log.add("vic", "open", "abc", ok=False, detail="x" * 500)
            with open(log.path, "a") as f:
                f.write("garbage\n")
            recent = log.recent()
            self.assertEqual([h["action"] for h in recent], ["open", "login"])
            self.assertEqual(len(recent[0]["detail"]), 300)
            self.assertEqual([h["user"] for h in log.recent(user="admin")], ["admin"])
            self.assertEqual(len(log.recent(limit=1)), 1)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(log.path).st_mode), 0o600)


class TestAuthApi(WebCase):
    def test_page_and_headers(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("VaultOS Web", r.text)
        self.assertIn("default-src 'self'", r.headers["content-security-policy"])
        self.assertEqual(r.headers["x-frame-options"], "DENY")
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)

    def test_static_assets(self):
        # The page loads only local files (the CSP allows no other origin)
        page = self.client.get("/").text
        for path in re.findall(r'(?:href|src)="(/static/[^"]+)"', page):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertNotIn("http://", page.replace("http://www.w3.org", ""))
        self.assertNotIn("https://", page)
        css = self.client.get("/static/vendor/bootstrap-icons/bootstrap-icons.css").text
        for font in re.findall(r'url\("\./(fonts/[^"?]+)', css):
            self.assertEqual(self.client.get(f"/static/vendor/bootstrap-icons/{font}").status_code, 200, font)

    def test_requires_login(self):
        self.assertFalse(self.client.get("/api/session").json()["authenticated"])
        for path in ["/api/containers", "/api/options", "/api/users", "/api/sessions", "/api/history"]:
            r = self.client.get(path)
            self.assertEqual(r.status_code, 401, path)
            self.assertEqual(r.json(), {"error": "Login required."})
        self.assertEqual(self.client.post("/api/containers/aaa111/stop", headers=H).status_code, 401)
        self.assertEqual(self.manager.calls, [])

    def test_wrong_password_logged(self):
        r = self.client.post("/api/login", json={"username": "vic", "password": "nope nope"}, headers=H)
        self.assertEqual(r.status_code, 401)
        self.assertNotIn("vaultos_session", r.cookies)
        r = self.client.post("/api/login", json={"username": "ghost", "password": PASSWORD}, headers=H)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.actions(), [("vic", "login", "", False), ("ghost", "login", "", False)])

    def test_login_session_logout(self):
        self.login("vic")
        info = self.client.get("/api/session").json()
        self.assertEqual((info["authenticated"], info["user"], info["role"]), (True, "vic", "viewer"))
        cookie = self.client.cookies.get("vaultos_session")
        self.assertEqual(self.client.post("/api/logout", headers=H).status_code, 200)
        self.assertIsNone(self.sessions.get(cookie))
        self.assertEqual(self.client.get("/api/containers").status_code, 401)
        self.assertEqual(self.actions(), [("vic", "login", "", True), ("vic", "logout", "", True)])

    def test_username_case_and_default(self):
        r = self.client.post("/api/login", json={"username": " VIC ", "password": PASSWORD}, headers=H)
        self.assertEqual(r.json(), {"user": "vic", "role": "viewer"})
        r = TestClient(self.app).post("/api/login", json={"password": PASSWORD}, headers=H)
        self.assertEqual(r.json()["user"], "admin")

    def test_cookie_flags(self):
        r = self.client.post("/api/login", json={"username": "admin", "password": PASSWORD}, headers=H)
        header = r.headers["set-cookie"].lower()
        self.assertIn("httponly", header)
        self.assertIn("samesite=strict", header)

    def test_session_expires(self):
        self.login()
        self.clock.now += 3601
        self.assertEqual(self.client.get("/api/containers").status_code, 401)

    def test_lockout_blocks_even_right_password(self):
        for _ in range(MAX_FAILURES):
            self.client.post("/api/login", json={"username": "admin", "password": "wrong pass"}, headers=H)
        r = self.client.post("/api/login", json={"username": "admin", "password": PASSWORD}, headers=H)
        self.assertEqual(r.status_code, 429)
        self.clock.now += LOCKOUT_SECONDS
        self.login()

    def test_csrf_header_required(self):
        r = self.client.post("/api/login", json={"username": "admin", "password": PASSWORD})
        self.assertEqual(r.status_code, 403)
        self.login()
        for method, path in [("post", "/api/containers/aaa111/stop"), ("delete", "/api/containers/aaa111"),
                             ("post", "/api/containers/aaa111/open"), ("post", "/api/logout"),
                             ("delete", "/api/users/vic"), ("delete", "/api/sessions/x")]:
            self.assertEqual(getattr(self.client, method)(path).status_code, 403, path)
        self.assertEqual(self.client.post("/api/containers", json={"name": "x", "port": 4100}).status_code, 403)
        self.assertEqual(self.client.post("/api/users", json={"name": "x", "role": "admin",
                                                              "password": PASSWORD}).status_code, 403)
        self.assertEqual(self.manager.calls, [])
        self.assertEqual(self.users.role("x"), None)

    def test_change_own_password(self):
        vic = self.as_user("vic")
        r = vic.post("/api/account/password", json={"current": "wrong one", "new": "new password"}, headers=H)
        self.assertEqual(r.status_code, 400)
        r = vic.post("/api/account/password", json={"current": PASSWORD, "new": "short"}, headers=H)
        self.assertEqual(r.status_code, 400)
        r = vic.post("/api/account/password", json={"current": PASSWORD, "new": "new password"}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.users.verify("vic", "new password"), "viewer")
        self.assertEqual([a for a in self.actions() if a[1] == "change password"],
                         [("vic", "change password", "vic", False), ("vic", "change password", "vic", False),
                          ("vic", "change password", "vic", True)])


class TestRoles(WebCase):
    def test_viewer_can_list_and_open_only(self):
        vic = self.as_user("vic")
        self.assertEqual(vic.get("/api/containers").status_code, 200)
        self.assertEqual(vic.get("/api/options").status_code, 200)
        self.assertEqual(vic.post("/api/containers/aaa111/open", headers=H).json(), {"port": 4001})
        for method, path in [("post", "/api/containers/aaa111/stop"), ("post", "/api/containers/bbb222/start"),
                             ("delete", "/api/containers/aaa111")]:
            r = getattr(vic, method)(path, headers=H)
            self.assertEqual(r.status_code, 403, path)
            self.assertEqual(r.json(), {"error": "Your role (viewer) cannot do this."})
        self.assertEqual(vic.post("/api/containers", json={"name": "x", "port": 4100}, headers=H).status_code, 403)
        for path in ["/api/users", "/api/sessions", "/api/history"]:
            self.assertEqual(vic.get(path).status_code, 403, path)
        self.assertEqual([c for c in self.manager.calls if c[0] != "prune"], [])

    def test_operator_manages_containers_not_users(self):
        olive = self.as_user("olive")
        self.assertEqual(olive.post("/api/containers/aaa111/stop", headers=H).status_code, 200)
        self.assertEqual(olive.post("/api/containers", json={"name": "box", "port": 4100}, headers=H).status_code, 201)
        for path in ["/api/users", "/api/sessions", "/api/history"]:
            self.assertEqual(olive.get(path).status_code, 403, path)
        r = olive.post("/api/users", json={"name": "eve", "role": "admin", "password": PASSWORD}, headers=H)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(olive.patch("/api/users/olive", json={"role": "admin"}, headers=H).status_code, 403)
        self.assertEqual(self.users.role("olive"), "operator")

    def test_role_change_applies_immediately(self):
        vic = self.as_user("vic")
        self.users.set_role("vic", "operator")
        self.assertEqual(vic.post("/api/containers/aaa111/stop", headers=H).status_code, 200)
        self.users.remove("vic")
        self.assertEqual(vic.get("/api/containers").status_code, 401)


class TestContainerApi(WebCase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_list(self):
        client = TestClient(create_app(self.manager, self.users, self.sessions, self.history,
                                       clock=lambda: 2_000_000_000))
        client.cookies = self.client.cookies
        rows = client.get("/api/containers").json()
        self.assertEqual(self.manager.calls, [("prune",)])
        self.assertEqual(rows[0], {
            "id": "aaa111", "short_id": "aaa111", "name": "vaultos-aaa111", "status": "running",
            "os": "ubuntu", "desktop": "kde", "port": 4001, "network": "bridge", "expires_in": 100,
            "hardened": False, "gpu": False, "base_name": "vaultos-aaa111",
        })
        self.assertIsNone(rows[1]["expires_in"])

    def test_list_flags(self):
        self.manager.containers = [fake_container("ccc333", labels={"vaultos.hardened": "true", "vaultos.gpu": "true"})]
        row = self.client.get("/api/containers").json()[0]
        self.assertTrue(row["hardened"])
        self.assertTrue(row["gpu"])

    def test_options(self):
        opts = self.client.get("/api/options").json()
        self.assertEqual(opts["os"]["ubuntu"][1], {"value": "kde", "label": "KDE"})
        self.assertEqual(opts["os"]["kali"], [{"value": "xfce", "label": "Xfce"}])
        self.assertEqual(opts["modes"], ["default", "persistent", "ephemeral"])
        self.assertEqual(opts["roles"], ["admin", "operator", "viewer"])

    def test_actions_logged(self):
        self.assertEqual(self.client.post("/api/containers/bbb222/start", headers=H).status_code, 200)
        self.assertEqual(self.client.post("/api/containers/aaa111/stop", headers=H).status_code, 200)
        self.assertEqual(self.client.delete("/api/containers/aaa111", headers=H).status_code, 200)
        self.assertEqual(self.manager.calls, [("start", "bbb222"), ("stop", "aaa111"), ("delete", "aaa111")])
        self.assertEqual(self.actions()[1:], [("admin", "start", "bbb222", True), ("admin", "stop", "aaa111", True),
                                              ("admin", "delete", "aaa111", True)])

    def test_open(self):
        self.assertEqual(self.client.post("/api/containers/aaa111/open", headers=H).json(), {"port": 4001})
        r = self.client.post("/api/containers/bbb222/open", headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.actions()[1:], [("admin", "open", "aaa111", True), ("admin", "open", "bbb222", False)])

    def test_only_vaultos_containers(self):
        r = self.client.delete("/api/containers/someone-elses-db", headers=H)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.manager.calls, [])
        self.assertEqual(self.actions()[-1], ("admin", "delete", "someone-else", False))

    def create(self, **body):
        return self.client.post("/api/containers", json={"name": "box", "port": 4100, **body}, headers=H)

    def test_create_default(self):
        r = self.create(harden=True, gpu=True, web_user="me", web_password="secret123")
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.manager.calls[-1], ("create", {
            "name": "box", "port": 4100, "type": "default", "network": "bridge", "harden": True, "gpu": True,
            "cpus": 2.0, "memory_gb": 1.0, "web_user": "me", "web_password": "secret123",
        }))
        self.assertEqual(self.actions()[-1], ("admin", "create", "box", True))
        self.assertNotIn("secret123", json.dumps(self.history.recent()))

    def test_create_modes(self):
        self.assertEqual(self.create(type="ephemeral", os="arch", desktop="i3", timer="2h").status_code, 201)
        config = self.manager.calls[-1][1]
        self.assertEqual((config["os"], config["desktop"], config["timer"]), ("arch", "i3", "2h"))
        self.assertEqual(self.create(type="persistent", image="ghcr.io/me/desk", volume=" /data/x ").status_code, 201)
        config = self.manager.calls[-1][1]
        self.assertEqual((config["image"], config["volume"]), ("ghcr.io/me/desk", "/data/x"))
        self.assertNotIn("os", config)
        self.assertEqual(self.create(type="ephemeral", os="kali", desktop="xfce", timer="1h").status_code, 201)
        config = self.manager.calls[-1][1]
        self.assertEqual((config["os"], config["desktop"]), ("kali", "xfce"))

    def test_create_advanced(self):
        r = self.create(type="persistent", os="kali", desktop="xfce", volume="/data/k", advanced=True,
                        username=" dev ", homedir=" /home/me/dev ")
        self.assertEqual(r.status_code, 201, r.text)
        config = self.manager.calls[-1][1]
        self.assertEqual((config["advanced"], config["username"], config["homedir"], config["volume"]),
                         (True, "dev", "/home/me/dev", "/data/k"))
        # Advanced fields are ignored unless the switch is on, and outside persistent mode
        self.create(type="persistent", os="arch", desktop="i3", volume="/d", username="dev", homedir="/h")
        self.assertNotIn("username", self.manager.calls[-1][1])
        self.create(type="ephemeral", os="arch", desktop="i3", timer="1h", advanced=True, username="dev", homedir="/h")
        self.assertNotIn("username", self.manager.calls[-1][1])

    def test_create_advanced_rejected(self):
        base = {"type": "persistent", "os": "arch", "desktop": "i3", "volume": "/d", "advanced": True}
        cases = [
            {"username": "dev"},                          # no home folder
            {"homedir": "/h"},                            # no username
            {"username": "Dev", "homedir": "/h"},         # uppercase
            {"username": "abc", "homedir": "/h"},         # reserved
            {"username": "root", "homedir": "/h"},
            {"username": "a;rm", "homedir": "/h"},
            {"username": "x" * 33, "homedir": "/h"},
        ]
        for extra in cases:
            r = self.create(**base, **extra)
            self.assertEqual(r.status_code, 400, extra)
        self.assertEqual([c for c in self.manager.calls if c[0] == "create"], [])

    def test_create_rejected(self):
        cases = [
            {"type": "weird"},
            {"type": "persistent", "os": "arch", "desktop": "i3"},            # no volume
            {"type": "ephemeral", "os": "arch", "desktop": "i3"},             # no timer
            {"type": "ephemeral", "os": "plan9", "desktop": "i3", "timer": "1h"},
            {"type": "ephemeral", "os": "arch", "desktop": "gnome", "timer": "1h"},
            {"type": "ephemeral", "os": "kali", "desktop": "kde", "timer": "1h"},
            {"name": "../evil"},
            {"name": ""},
            {"port": "abc"},
        ]
        for body in cases:
            r = self.create(**body)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn("error", r.json())
        self.assertEqual([c for c in self.manager.calls if c[0] == "create"], [])

    def test_create_error_from_docker(self):
        self.manager.fail_create = "Failed to create container: Port 4100 is already in use on the host."
        r = self.create()
        self.assertEqual(r.status_code, 400)
        self.assertIn("already in use", r.json()["error"])
        self.assertEqual(self.actions()[-1], ("admin", "create", "box", False))

    def test_unknown_route(self):
        self.assertEqual(self.client.get("/api/nothing").json(), {"error": "Not Found"})


class TestAdminApi(WebCase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_users(self):
        self.assertEqual(self.client.get("/api/users").json(), [
            {"name": "admin", "role": "admin"}, {"name": "olive", "role": "operator"}, {"name": "vic", "role": "viewer"}])
        r = self.client.post("/api/users", json={"name": "Dana", "role": "viewer", "password": PASSWORD}, headers=H)
        self.assertEqual((r.status_code, r.json()), (201, {"name": "dana", "role": "viewer"}))
        for body in [{"name": "dana", "role": "viewer", "password": PASSWORD},
                     {"name": "eve", "role": "root", "password": PASSWORD},
                     {"name": "eve", "role": "viewer", "password": "short"}]:
            self.assertEqual(self.client.post("/api/users", json=body, headers=H).status_code, 400, body)
        self.assertEqual(self.users.role("eve"), None)

    def test_change_role_and_password_ends_sessions(self):
        vic = self.as_user("vic")
        r = self.client.patch("/api/users/vic", json={"role": "operator", "password": "new password"}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.users.verify("vic", "new password"), "operator")
        self.assertEqual(vic.get("/api/containers").status_code, 401)
        self.assertEqual(self.client.patch("/api/users/vic", json={}, headers=H).status_code, 400)
        self.assertEqual(self.client.patch("/api/users/ghost", json={"role": "viewer"}, headers=H).status_code, 400)

    def test_last_admin_and_self(self):
        r = self.client.patch("/api/users/admin", json={"role": "viewer"}, headers=H)
        self.assertEqual(r.status_code, 400)
        r = self.client.delete("/api/users/admin", headers=H)
        self.assertEqual((r.status_code, r.json()["error"]), (400, "You cannot remove your own account."))
        self.assertEqual(self.users.role("admin"), "admin")

    def test_remove_user_ends_sessions(self):
        olive = self.as_user("olive")
        self.assertEqual(self.client.delete("/api/users/olive", headers=H).status_code, 200)
        self.assertIsNone(self.users.role("olive"))
        self.assertEqual(olive.get("/api/containers").status_code, 401)
        self.assertEqual(self.client.delete("/api/users/olive", headers=H).status_code, 400)

    def test_sessions(self):
        self.clock.now += 10
        self.as_user("vic")
        listed = self.client.get("/api/sessions").json()
        self.assertEqual([(s["user"], s["current"]) for s in listed], [("vic", False), ("admin", True)])
        self.assertTrue(all(set(s) == {"id", "user", "ip", "created", "last_seen", "current"} for s in listed))
        vic_id = listed[0]["id"]
        self.assertEqual(self.client.delete(f"/api/sessions/{vic_id}", headers=H).status_code, 200)
        self.assertEqual([s["user"] for s in self.client.get("/api/sessions").json()], ["admin"])
        self.assertEqual(self.client.delete(f"/api/sessions/{vic_id}", headers=H).status_code, 404)

    def test_history(self):
        vic = self.as_user("vic")
        vic.post("/api/containers/aaa111/open", headers=H)
        self.client.post("/api/containers/aaa111/stop", headers=H)
        history = self.client.get("/api/history").json()
        self.assertEqual([(h["user"], h["action"]) for h in history],
                         [("admin", "stop"), ("vic", "open"), ("vic", "login"), ("admin", "login")])
        self.assertEqual(set(history[0]), {"time", "user", "action", "target", "ip", "ok", "detail"})
        self.assertEqual([h["action"] for h in self.client.get("/api/history?user=vic").json()], ["open", "login"])
        self.assertEqual(len(self.client.get("/api/history?limit=1").json()), 1)
        self.assertEqual(self.client.get("/api/history?limit=0").status_code, 400)
        self.assertEqual(self.client.get("/api/history?limit=5000").status_code, 400)

    def test_admin_actions_logged(self):
        self.client.post("/api/users", json={"name": "dana", "role": "viewer", "password": PASSWORD}, headers=H)
        self.client.patch("/api/users/dana", json={"role": "operator"}, headers=H)
        self.client.patch("/api/users/dana", json={"password": "new password"}, headers=H)
        self.client.delete("/api/users/dana", headers=H)
        self.assertEqual(self.actions()[1:], [
            ("admin", "add user", "dana (viewer)", True), ("admin", "change role", "dana -> operator", True),
            ("admin", "reset password", "dana", True), ("admin", "remove user", "dana", True)])
        self.assertNotIn(PASSWORD, json.dumps(self.history.recent()))


class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.users = UserStore(os.path.join(self.tmp.name, "web.json"), iterations=1000)
        self.history = HistoryLog(os.path.join(self.tmp.name, "history.jsonl"))
        self.sessions_path = os.path.join(self.tmp.name, "web_sessions.json")
        self.sessions = SessionManager(path=self.sessions_path)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, argv, tty=True, answers=(), docker_ok=True):
        served = {}
        answers = iter(answers)
        out, err = io.StringIO(), io.StringIO()

        def manager():
            if not docker_ok:
                raise RuntimeError("Docker is not running")
            return FakeManager()

        with mock.patch("sys.stdin", SimpleNamespace(isatty=lambda: tty)), \
                mock.patch("web.cli.getpass.getpass", lambda prompt: next(answers)), \
                mock.patch("docker_manager.DockerManager", manager), \
                redirect_stdout(out), redirect_stderr(err):
            code = cli.run(argv, users=self.users, history=self.history, sessions=self.sessions,
                           serve=lambda app, **kw: served.update(kw, app=app))
        return code, served, out.getvalue() + err.getvalue()

    def test_set_password(self):
        code, served, _ = self.run_cli(["--set-password"], answers=[PASSWORD, PASSWORD])
        self.assertEqual((code, served), (0, {}))
        self.assertEqual(self.users.verify("admin", PASSWORD), "admin")

    def test_mismatch_and_short(self):
        self.assertEqual(self.run_cli(["--set-password"], answers=[PASSWORD, "other password"])[0], 1)
        self.assertEqual(self.run_cli(["--set-password"], answers=["short"])[0], 1)
        self.assertFalse(self.users.has_users())

    def test_user_commands(self):
        self.users.set_password("admin", PASSWORD)
        code, _, text = self.run_cli(["--add-user", "olive", "--role", "operator"], answers=[PASSWORD, PASSWORD])
        self.assertEqual((code, self.users.role("olive")), (0, "operator"))
        self.assertEqual(self.run_cli(["--add-user", "olive"], answers=[PASSWORD, PASSWORD])[0], 1)
        code, _, text = self.run_cli(["--list-users"])
        self.assertEqual(text.split(), ["admin", "admin", "olive", "operator"])
        self.assertEqual(self.run_cli(["--set-password", "--user", "olive"], answers=["new password"] * 2)[0], 0)
        self.assertEqual(self.users.verify("olive", "new password"), "operator")
        self.assertEqual(self.run_cli(["--remove-user", "olive"])[0], 0)
        code, _, text = self.run_cli(["--remove-user", "admin"])
        self.assertEqual(code, 1)
        self.assertIn("last admin", text)

    def test_no_users_without_tty(self):
        code, served, text = self.run_cli([], tty=False)
        self.assertEqual((code, served), (1, {}))
        self.assertIn("--set-password", text)

    def test_first_run_prompts_then_serves(self):
        code, served, _ = self.run_cli([], answers=[PASSWORD, PASSWORD])
        self.assertEqual(code, 0)
        self.assertEqual((served["host"], served["port"]), ("127.0.0.1", 8080))
        self.assertFalse(os.path.exists(self.sessions_path))  # removed when the server stops
        self.assertEqual(self.users.role("admin"), "admin")

    def test_serve_and_warning(self):
        self.users.set_password("admin", PASSWORD)
        code, served, text = self.run_cli(["--host", "0.0.0.0", "--port", "9000"])
        self.assertEqual((code, served["host"], served["port"]), (0, "0.0.0.0", 9000))
        self.assertIn("Warning", text)
        _, _, text = self.run_cli([])
        self.assertNotIn("Warning", text)

    def test_docker_unavailable(self):
        self.users.set_password("admin", PASSWORD)
        code, served, text = self.run_cli([], docker_ok=False)
        self.assertEqual((code, served), (1, {}))
        self.assertIn("Docker is not running", text)

    def test_loopback(self):
        for host in ["127.0.0.1", "localhost", "::1"]:
            self.assertTrue(cli.is_loopback(host), host)
        for host in ["0.0.0.0", "192.168.1.5", "example.com"]:
            self.assertFalse(cli.is_loopback(host), host)

    def test_main_dispatch(self):
        with mock.patch.object(sys, "argv", ["vaultos", "web", "--port", "9001"]), \
                mock.patch("web.cli.run", return_value=0) as run, \
                mock.patch.object(main.VaultOSApp, "run") as tui:
            with self.assertRaises(SystemExit) as exit_:
                main.main()
        run.assert_called_once_with(["--port", "9001"])
        self.assertEqual(exit_.exception.code, 0)
        tui.assert_not_called()


class TestExpiry(WebCase):
    def post(self, client, cid, body, headers=H):
        return client.post(f"/api/containers/{cid}/expiry", json=body, headers=headers)

    def test_set_and_never(self):
        client = self.as_user("olive")
        r = self.post(client, "aaa111", {"timer": " 2h "})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(r.json()["expires_in"], (7199, 7200))
        self.assertEqual(self.manager.calls[-1], ("expiry", "aaa111", 7200))
        r = self.post(client, "bbb222", {"never": True, "timer": "junk"})
        self.assertEqual(r.json(), {"expires_in": None})
        self.assertEqual(self.manager.calls[-1], ("expiry", "bbb222", None))
        self.assertEqual(self.actions()[-2:], [("olive", "change expiry", "aaa111: 2h", True),
                                               ("olive", "change expiry", "bbb222: never", True)])

    def test_bad_timer(self):
        client = self.as_user("olive")
        for body in ({"timer": "soon"}, {"timer": "0m"}, {}, {"timer": "1" * 30}):
            r = self.post(client, "aaa111", body)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn("error", r.json())
        self.assertNotIn("expiry", [c[0] for c in self.manager.calls])

    def test_permissions_and_csrf(self):
        self.assertEqual(self.post(TestClient(self.app), "aaa111", {"timer": "1h"}).status_code, 401)
        self.assertEqual(self.post(self.as_user("vic"), "aaa111", {"timer": "1h"}).status_code, 403)
        self.assertEqual(self.post(self.as_user("olive"), "aaa111", {"timer": "1h"}, headers={}).status_code, 403)
        self.assertNotIn("expiry", [c[0] for c in self.manager.calls])

    def test_unknown_container(self):
        r = self.post(self.as_user("admin"), "zzz999", {"timer": "1h"})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.actions()[-1][1:], ("change expiry", "zzz999: 1h", False))

    def test_save_error(self):
        self.manager.fail_expiry = PermissionError("read-only")
        r = self.post(self.as_user("admin"), "aaa111", {"timer": "1h"})
        self.assertEqual(r.status_code, 500)
        self.assertIn("Could not save expiry", r.json()["error"])


class TestLogs(WebCase):
    def test_first_read_logged_polls_not(self):
        client = self.as_user("olive")
        r = client.get("/api/containers/aaa111/logs")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"lines": ["hello", "world"], "last": 1234.5})
        self.assertEqual(self.manager.calls[-1], ("logs", "aaa111", 500, None))
        r = client.get("/api/containers/aaa111/logs?since=1234.5&tail=100")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.manager.calls[-1], ("logs", "aaa111", 100, 1234.5))
        self.assertEqual([a for a in self.actions() if a[1] == "view logs"], [("olive", "view logs", "aaa111", True)])

    def test_permissions(self):
        self.assertEqual(TestClient(self.app).get("/api/containers/aaa111/logs").status_code, 401)
        self.assertEqual(self.as_user("vic").get("/api/containers/aaa111/logs").status_code, 403)
        self.assertNotIn("logs", [c[0] for c in self.manager.calls])

    def test_validation_and_errors(self):
        client = self.as_user("admin")
        for q in ("tail=0", "tail=5001", "since=-1", "since=abc"):
            self.assertEqual(client.get(f"/api/containers/aaa111/logs?{q}").status_code, 400, q)
        self.assertEqual(client.get("/api/containers/zzz999/logs").status_code, 404)
        self.manager.fail_logs = "Failed to read logs: gone"
        r = client.get("/api/containers/aaa111/logs")
        self.assertEqual(r.status_code, 400)
        self.assertIn("gone", r.json()["error"])
        self.assertEqual(self.actions()[-1][1:], ("view logs", "aaa111", False))


class TestStats(WebCase):
    def setUp(self):
        super().setUp()
        self.app = create_app(self.manager, self.users, self.sessions, self.history, clock=self.clock)
        self.client = TestClient(self.app)

    def samples(self):
        return [c for c in self.manager.calls if c[0] == "stats"]

    def test_viewer_gets_stats(self):
        r = self.as_user("vic").get("/api/stats")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"aaa111": {"cpu": 12.3, "mem_used": 300 * 1024 ** 2, "mem_limit": 1024 ** 3}})
        self.assertEqual(self.samples(), [("stats", ["aaa111", "bbb222"])])

    def test_shared_cache(self):
        a, b = self.as_user("vic"), self.as_user("olive")
        a.get("/api/stats")
        self.clock.now += 3
        b.get("/api/stats")
        self.assertEqual(len(self.samples()), 1)   # Several users share one sample
        self.clock.now += 1
        a.get("/api/stats")
        self.assertEqual(len(self.samples()), 2)

    def test_not_logged_in_history(self):
        self.as_user("vic").get("/api/stats")
        self.assertEqual([a for a in self.actions() if a[1] not in ("login",)], [])

    def test_login_required(self):
        self.assertEqual(TestClient(self.app).get("/api/stats").status_code, 401)

    def test_docker_down(self):
        self.manager.fail_stats = "socket missing"
        r = self.as_user("vic").get("/api/stats")
        self.assertEqual(r.status_code, 503)
        self.assertIn("socket missing", r.json()["error"])


class TestTemplates(WebCase):
    def setUp(self):
        super().setUp()
        self.tpl_path = os.path.join(self.tmp.name, "templates.json")
        self.app = create_app(self.manager, self.users, self.sessions, self.history,
                              templates=lambda: TemplateStore(self.tpl_path))
        self.client = TestClient(self.app)

    def test_save_list_delete(self):
        client = self.as_user("olive")
        settings = {"type": "ephemeral", "os": "kali", "desktop": "xfce", "timer": "2h", "cpus": 4,
                    "harden": True, "gpu": False, "name": "box", "port": 4001, "web_password": "secret!!"}
        r = client.post("/api/templates", json={"name": " Pentest ", "settings": settings}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json(), {"name": "Pentest"})
        listed = client.get("/api/templates").json()
        self.assertEqual(listed, [{"name": "Pentest", "settings": {
            "type": "ephemeral", "os": "kali", "desktop": "xfce", "timer": "2h", "cpus": 4,
            "harden": True, "gpu": False}}])  # Name, port and password are never stored
        with open(self.tpl_path) as f:
            self.assertNotIn("secret!!", f.read())
        r = client.delete("/api/templates/Pentest", headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(client.get("/api/templates").json(), [])
        self.assertEqual([a for a in self.actions() if "template" in a[1]],
                         [("olive", "save template", "Pentest", True), ("olive", "delete template", "Pentest", True)])

    def test_shared_with_tui(self):
        TemplateStore(self.tpl_path).save("From TUI", {"type": "persistent", "volume": "/data", "advanced": True,
                                                       "username": "dev", "homedir": "/home/me"})
        listed = self.as_user("admin").get("/api/templates").json()
        self.assertEqual(listed[0]["name"], "From TUI")
        self.assertEqual(listed[0]["settings"]["username"], "dev")

    def test_validation(self):
        client = self.as_user("olive")
        cases = [
            {"name": "bad/name", "settings": {}},
            {"name": "", "settings": {}},
            {"name": "x" * 41, "settings": {}},
            {"name": "ok", "settings": {"volume": "x" * 256}},
            {"name": "ok", "settings": {"os": ["list"]}},
            {"name": "ok", "settings": {"os": {"nested": 1}}},
            {"name": "ok", "settings": {f"k{n}": 1 for n in range(31)}},
            {"name": "ok"},
        ]
        for body in cases:
            r = client.post("/api/templates", json=body, headers=H)
            self.assertEqual(r.status_code, 400, body)
        self.assertEqual(client.get("/api/templates").json(), [])
        self.assertEqual(client.delete("/api/templates/missing", headers=H).status_code, 404)

    def test_permissions(self):
        vic = self.as_user("vic")
        self.assertEqual(vic.get("/api/templates").status_code, 403)
        self.assertEqual(vic.post("/api/templates", json={"name": "a", "settings": {}}, headers=H).status_code, 403)
        self.assertEqual(vic.delete("/api/templates/a", headers=H).status_code, 403)
        olive = self.as_user("olive")
        self.assertEqual(olive.post("/api/templates", json={"name": "a", "settings": {}}).status_code, 403)  # No CSRF
        self.assertEqual(TestClient(self.app).get("/api/templates").status_code, 401)
        self.assertFalse(os.path.exists(self.tpl_path))

    def test_unreadable_store(self):
        def broken():
            raise PermissionError("denied")
        app = create_app(self.manager, self.users, self.sessions, self.history, templates=broken)
        client = self.login("admin", TestClient(app))
        r = client.get("/api/templates")
        self.assertEqual(r.status_code, 500)
        self.assertIn("Could not read templates", r.json()["error"])


if __name__ == "__main__":
    unittest.main()
