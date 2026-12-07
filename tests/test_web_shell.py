import json
import os
import queue
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from web.app import create_app  # noqa: E402
from web.auth import HistoryLog, SessionManager, UserStore  # noqa: E402
from web.shell import parse_message  # noqa: E402

PASSWORD = "correct horse"
H = {"X-VaultOS": "1"}
ORIGIN = {"origin": "http://testserver"}


class FakeSession:
    def __init__(self):
        self.out = queue.Queue()
        self.sent, self.resized = [], []
        self.closed = False

    def send(self, data):
        self.sent.append(data)
        if data == b"exit\r":
            self.out.put(b"bye\r\n")
            self.out.put(b"")

    def recv(self, size=65536):
        return self.out.get(timeout=5)

    def resize(self, rows, cols):
        self.resized.append((rows, cols))

    def exit_code(self):
        return 0

    def close(self):
        self.closed = True
        self.out.put(b"")


def container(cid, status="running", user="dev"):
    return SimpleNamespace(id=cid, status=status, labels={"vaultos.user": user})


class FakeManager:
    start_container = stop_container = delete_container = None  # Bound as routes; not called here

    def __init__(self):
        self.containers = [container("aaa111"), container("bbb222", status="exited")]
        self.opened = []
        self.sessions = []
        self.fail = None

    def list_containers(self):
        return list(self.containers)

    def open_shell(self, cid, user=None):
        if self.fail:
            raise RuntimeError(self.fail)
        self.opened.append((cid, user))
        s = FakeSession()
        s.out.put(b"$ ")
        self.sessions.append(s)
        return s


class TestParseMessage(unittest.TestCase):
    def test_messages(self):
        self.assertEqual(parse_message('{"type": "input", "data": "ls\\r"}'), ("input", b"ls\r"))
        self.assertEqual(parse_message('{"type": "input", "data": "\\u00e9"}'), ("input", "é".encode()))
        self.assertEqual(parse_message('{"type": "resize", "rows": 40, "cols": 120}'), ("resize", (40, 120)))
        for bad in ("", "nope", "[]", "1", '{"type": "input", "data": 5}', '{"type": "resize", "rows": 0, "cols": 5}',
                    '{"type": "resize", "rows": 5, "cols": 5000}', '{"type": "resize", "rows": true, "cols": 5}',
                    '{"type": "resize", "rows": "5", "cols": 5}', '{"type": "other"}',
                    json.dumps({"type": "input", "data": "x" * (64 * 1024 + 1)})):
            self.assertIsNone(parse_message(bad), bad)


class TestShellSocket(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.users = UserStore(os.path.join(self.tmp.name, "web.json"), iterations=1000)
        self.users.set_password("admin", PASSWORD)
        self.users.add("olive", PASSWORD, "operator")
        self.users.add("vic", PASSWORD, "viewer")
        self.sessions = SessionManager()
        self.history = HistoryLog(os.path.join(self.tmp.name, "h.jsonl"))
        self.manager = FakeManager()
        self.app = create_app(self.manager, self.users, self.sessions, self.history)

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, user):
        c = TestClient(self.app)
        r = c.post("/api/login", json={"username": user, "password": PASSWORD}, headers=H)
        self.assertEqual(r.status_code, 200)
        return c

    def refused(self, client, path, headers=ORIGIN):
        """Close code and reason of a refused shell."""
        with self.assertRaises(WebSocketDisconnect) as ctx:
            with client.websocket_connect(path, headers=headers) as ws:
                ws.receive_bytes()
        return ctx.exception.code, ctx.exception.reason

    def actions(self):
        return [(h["user"], h["action"], h["target"], h["ok"]) for h in reversed(self.history.recent())]

    def test_shell_page_headers(self):
        r = TestClient(self.app).get("/shell")
        self.assertEqual(r.status_code, 200)
        csp = r.headers["content-security-policy"]
        self.assertIn("style-src 'self' 'unsafe-inline'", csp)
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertEqual(r.headers["x-frame-options"], "SAMEORIGIN")
        main = TestClient(self.app).get("/")
        self.assertNotIn("unsafe-inline", main.headers["content-security-policy"])
        self.assertEqual(main.headers["x-frame-options"], "DENY")

    def test_operator_shell_round_trip(self):
        client = self.client("olive")
        with client.websocket_connect("/api/containers/aaa111/shell", headers=ORIGIN) as ws:
            self.assertEqual(ws.receive_bytes(), b"$ ")
            ws.send_text(json.dumps({"type": "resize", "rows": 30, "cols": 100}))
            ws.send_text("garbage")
            ws.send_text(json.dumps({"type": "input", "data": "exit\r"}))
            self.assertEqual(ws.receive_bytes(), b"bye\r\n")
            self.assertEqual(json.loads(ws.receive_text()), {"type": "exit", "code": 0})
        s = self.manager.sessions[0]
        self.assertEqual(self.manager.opened, [("aaa111", "dev")])   # Desktop user from the label
        self.assertEqual(s.resized, [(30, 100)])
        self.assertEqual(s.sent, [b"exit\r"])
        self.assertTrue(s.closed)
        self.assertIn(("olive", "open shell", "aaa111 as dev", True), self.actions())

    def test_browser_closes(self):
        client = self.client("olive")
        with client.websocket_connect("/api/containers/aaa111/shell", headers=ORIGIN) as ws:
            ws.receive_bytes()
        for _ in range(50):
            if self.manager.sessions[0].closed:
                break
            time.sleep(0.05)
        self.assertTrue(self.manager.sessions[0].closed)   # Closing the dialog ends the shell

    def test_admin_root_shell(self):
        client = self.client("admin")
        with client.websocket_connect("/api/containers/aaa111/shell?root=true", headers=ORIGIN) as ws:
            ws.receive_bytes()
        self.assertEqual(self.manager.opened, [("aaa111", None)])
        self.assertIn(("admin", "open root shell", "aaa111 as root", True), self.actions())

    def test_operator_no_root(self):
        code, reason = self.refused(self.client("olive"), "/api/containers/aaa111/shell?root=true")
        self.assertEqual(code, 4403)
        self.assertIn("Only admins", reason)
        self.assertEqual(self.manager.opened, [])

    def test_viewer_refused(self):
        self.assertEqual(self.refused(self.client("vic"), "/api/containers/aaa111/shell")[0], 4403)
        self.assertEqual(self.manager.opened, [])

    def test_login_required(self):
        self.assertEqual(self.refused(TestClient(self.app), "/api/containers/aaa111/shell")[0], 4401)

    def test_cross_site_refused(self):
        client = self.client("admin")
        for headers in ({"origin": "http://evil.example"}, {}):
            self.assertEqual(self.refused(client, "/api/containers/aaa111/shell", headers)[0], 1008)
        self.assertEqual(self.manager.opened, [])

    def test_not_running_and_unknown(self):
        client = self.client("olive")
        code, reason = self.refused(client, "/api/containers/bbb222/shell")
        self.assertEqual((code, reason), (4400, "The container is not running."))
        self.assertEqual(self.refused(client, "/api/containers/zzz999/shell")[0], 4404)
        self.assertIn(("olive", "open shell", "bbb222 as dev", False), self.actions())

    def test_open_error(self):
        self.manager.fail = "exec failed"
        code, reason = self.refused(self.client("olive"), "/api/containers/aaa111/shell")
        self.assertEqual(code, 4500)
        self.assertIn("exec failed", reason)
        self.assertIn(("olive", "open shell", "aaa111 as dev", False), self.actions())

    def test_logout_ends_shell(self):
        client = self.client("olive")
        with client.websocket_connect("/api/containers/aaa111/shell", headers=ORIGIN) as ws:
            ws.receive_bytes()
            client.post("/api/logout", headers=H)
            ws.send_text(json.dumps({"type": "input", "data": "id\r"}))
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_bytes()
        self.assertEqual(self.manager.sessions[0].sent, [])   # Input after logout is not sent
        self.assertTrue(self.manager.sessions[0].closed)


if __name__ == "__main__":
    unittest.main()
