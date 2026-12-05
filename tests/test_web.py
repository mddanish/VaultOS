import io
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from web import cli  # noqa: E402
from web.app import create_app  # noqa: E402
from web.auth import LOCKOUT_SECONDS, MAX_FAILURES, PasswordStore, SessionManager  # noqa: E402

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


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class WebCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.passwords = PasswordStore(os.path.join(self.tmp.name, "web.json"), iterations=1000)
        self.passwords.set_password(PASSWORD)
        self.clock = Clock()
        self.sessions = SessionManager(lifetime=3600, clock=self.clock)
        self.manager = FakeManager()
        self.client = TestClient(create_app(self.manager, self.passwords, self.sessions))

    def tearDown(self):
        self.tmp.cleanup()

    def login(self):
        r = self.client.post("/api/login", json={"password": PASSWORD}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)


class TestPasswordStore(unittest.TestCase):
    def test_hash_and_file_mode(self):
        with tempfile.TemporaryDirectory() as d:
            p = PasswordStore(os.path.join(d, "sub", "web.json"), iterations=1000)
            self.assertFalse(p.is_set())
            self.assertFalse(p.verify("anything"))
            p.set_password(PASSWORD)
            self.assertTrue(p.verify(PASSWORD))
            self.assertFalse(p.verify("wrong password"))
            self.assertFalse(p.verify(None))
            with open(p.path) as f:
                self.assertNotIn(PASSWORD, f.read())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(p.path).st_mode), 0o600)

    def test_short_password_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                PasswordStore(os.path.join(d, "w.json")).set_password("short")

    def test_corrupt_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "w.json")
            with open(path, "w") as f:
                f.write('{"hash": "x", "salt": "not-hex"}')
            self.assertFalse(PasswordStore(path).verify(PASSWORD))


class TestSessions(unittest.TestCase):
    def test_expiry_and_revoke(self):
        clock = Clock()
        s = SessionManager(lifetime=10, clock=clock)
        token = s.create()
        self.assertTrue(s.valid(token))
        self.assertFalse(s.valid("forged"))
        self.assertFalse(s.valid(None))
        clock.now += 11
        self.assertFalse(s.valid(token))
        token = s.create()
        s.revoke(token)
        self.assertFalse(s.valid(token))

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


class TestAuthApi(WebCase):
    def test_page_and_headers(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("VaultOS Web", r.text)
        self.assertIn("default-src 'self'", r.headers["content-security-policy"])
        self.assertEqual(r.headers["x-frame-options"], "DENY")
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)

    def test_requires_login(self):
        self.assertFalse(self.client.get("/api/session").json()["authenticated"])
        for method, path in [("get", "/api/containers"), ("get", "/api/options")]:
            r = getattr(self.client, method)(path)
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.json(), {"error": "Login required."})
        self.assertEqual(self.client.post("/api/containers/aaa111/stop", headers=H).status_code, 401)
        self.assertEqual(self.manager.calls, [])

    def test_wrong_password(self):
        r = self.client.post("/api/login", json={"password": "nope nope"}, headers=H)
        self.assertEqual(r.status_code, 401)
        self.assertNotIn("vaultos_session", r.cookies)

    def test_login_logout(self):
        self.login()
        self.assertTrue(self.client.get("/api/session").json()["authenticated"])
        cookie = self.client.cookies.get("vaultos_session")
        self.assertTrue(cookie)
        self.assertEqual(self.client.post("/api/logout", headers=H).status_code, 200)
        self.assertFalse(self.sessions.valid(cookie))
        self.assertEqual(self.client.get("/api/containers").status_code, 401)

    def test_cookie_flags(self):
        r = self.client.post("/api/login", json={"password": PASSWORD}, headers=H)
        header = r.headers["set-cookie"].lower()
        self.assertIn("httponly", header)
        self.assertIn("samesite=strict", header)

    def test_session_expires(self):
        self.login()
        self.clock.now += 3601
        self.assertEqual(self.client.get("/api/containers").status_code, 401)

    def test_lockout_blocks_even_right_password(self):
        for _ in range(MAX_FAILURES):
            self.client.post("/api/login", json={"password": "wrong pass"}, headers=H)
        r = self.client.post("/api/login", json={"password": PASSWORD}, headers=H)
        self.assertEqual(r.status_code, 429)
        self.clock.now += LOCKOUT_SECONDS
        self.login()

    def test_csrf_header_required(self):
        r = self.client.post("/api/login", json={"password": PASSWORD})
        self.assertEqual(r.status_code, 403)
        self.login()
        for method, path in [("post", "/api/containers/aaa111/stop"), ("delete", "/api/containers/aaa111"),
                             ("post", "/api/logout")]:
            self.assertEqual(getattr(self.client, method)(path).status_code, 403, path)
        self.assertEqual(self.client.post("/api/containers", json={"name": "x", "port": 4100}).status_code, 403)
        self.assertEqual(self.manager.calls, [])


class TestContainerApi(WebCase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_list(self):
        client = TestClient(create_app(self.manager, self.passwords, self.sessions, clock=lambda: 2_000_000_000))
        client.cookies = self.client.cookies
        rows = client.get("/api/containers").json()
        self.assertEqual(self.manager.calls, [("prune",)])
        self.assertEqual(rows[0], {
            "id": "aaa111", "short_id": "aaa111", "name": "vaultos-aaa111", "status": "running",
            "os": "ubuntu", "desktop": "kde", "port": 4001, "network": "bridge", "expires_in": 100,
        })
        self.assertIsNone(rows[1]["expires_in"])

    def test_options(self):
        opts = self.client.get("/api/options").json()
        self.assertEqual(opts["os"]["ubuntu"][1], {"value": "kde", "label": "KDE"})
        self.assertEqual(opts["modes"], ["default", "persistent", "ephemeral"])

    def test_actions(self):
        self.assertEqual(self.client.post("/api/containers/bbb222/start", headers=H).status_code, 200)
        self.assertEqual(self.client.post("/api/containers/aaa111/stop", headers=H).status_code, 200)
        self.assertEqual(self.client.delete("/api/containers/aaa111", headers=H).status_code, 200)
        self.assertEqual(self.manager.calls, [("start", "bbb222"), ("stop", "aaa111"), ("delete", "aaa111")])

    def test_only_vaultos_containers(self):
        r = self.client.delete("/api/containers/someone-elses-db", headers=H)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.manager.calls, [])

    def create(self, **body):
        return self.client.post("/api/containers", json={"name": "box", "port": 4100, **body}, headers=H)

    def test_create_default(self):
        r = self.create(harden=True, gpu=True, web_user="me", web_password="secret123")
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.manager.calls[-1], ("create", {
            "name": "box", "port": 4100, "type": "default", "network": "bridge", "harden": True, "gpu": True,
            "cpus": 2.0, "memory_gb": 1.0, "web_user": "me", "web_password": "secret123",
        }))

    def test_create_modes(self):
        self.assertEqual(self.create(type="ephemeral", os="arch", desktop="i3", timer="2h").status_code, 201)
        config = self.manager.calls[-1][1]
        self.assertEqual((config["os"], config["desktop"], config["timer"]), ("arch", "i3", "2h"))
        self.assertEqual(self.create(type="persistent", image="ghcr.io/me/desk", volume=" /data/x ").status_code, 201)
        config = self.manager.calls[-1][1]
        self.assertEqual((config["image"], config["volume"]), ("ghcr.io/me/desk", "/data/x"))
        self.assertNotIn("os", config)

    def test_create_rejected(self):
        cases = [
            {"type": "weird"},
            {"type": "persistent", "os": "arch", "desktop": "i3"},            # no volume
            {"type": "ephemeral", "os": "arch", "desktop": "i3"},             # no timer
            {"type": "ephemeral", "os": "plan9", "desktop": "i3", "timer": "1h"},
            {"type": "ephemeral", "os": "arch", "desktop": "gnome", "timer": "1h"},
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

    def test_unknown_route(self):
        self.assertEqual(self.client.get("/api/nothing").json(), {"error": "Not Found"})


class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.passwords = PasswordStore(os.path.join(self.tmp.name, "web.json"), iterations=1000)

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
            code = cli.run(argv, passwords=self.passwords, serve=lambda app, **kw: served.update(kw, app=app))
        return code, served, out.getvalue() + err.getvalue()

    def test_set_password(self):
        code, served, _ = self.run_cli(["--set-password"], answers=[PASSWORD, PASSWORD])
        self.assertEqual((code, served), (0, {}))
        self.assertTrue(self.passwords.verify(PASSWORD))

    def test_mismatch_and_short(self):
        self.assertEqual(self.run_cli(["--set-password"], answers=[PASSWORD, "other password"])[0], 1)
        self.assertEqual(self.run_cli(["--set-password"], answers=["short"])[0], 1)
        self.assertFalse(self.passwords.is_set())

    def test_no_password_without_tty(self):
        code, served, text = self.run_cli([], tty=False)
        self.assertEqual((code, served), (1, {}))
        self.assertIn("--set-password", text)

    def test_first_run_prompts_then_serves(self):
        code, served, _ = self.run_cli([], answers=[PASSWORD, PASSWORD])
        self.assertEqual(code, 0)
        self.assertEqual((served["host"], served["port"]), ("127.0.0.1", 8080))

    def test_serve_and_warning(self):
        self.passwords.set_password(PASSWORD)
        code, served, text = self.run_cli(["--host", "0.0.0.0", "--port", "9000"])
        self.assertEqual((code, served["host"], served["port"]), (0, "0.0.0.0", 9000))
        self.assertIn("Warning", text)
        _, _, text = self.run_cli([])
        self.assertNotIn("Warning", text)

    def test_docker_unavailable(self):
        self.passwords.set_password(PASSWORD)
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


if __name__ == "__main__":
    unittest.main()
