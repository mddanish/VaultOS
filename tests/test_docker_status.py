import asyncio
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402
from textual.widgets import Static  # noqa: E402

import main  # noqa: E402
from docker_manager import DockerManager, parse_log_timestamp  # noqa: E402
from web.app import create_app  # noqa: E402
from web.auth import HistoryLog, SessionManager, UserStore  # noqa: E402

GB = 1024 ** 3
INFO = {
    "ServerVersion": "27.3.1", "OperatingSystem": "Ubuntu 24.04 LTS", "KernelVersion": "6.8.0",
    "Architecture": "x86_64", "NCPU": 8, "MemTotal": 16 * GB, "DockerRootDir": "/var/lib/docker",
}
IMAGES = [
    {"id": "sha256:" + "a" * 64, "tags": ["lscr.io/linuxserver/webtop:latest"], "size": 2 * GB,
     "created": "2026-12-01T00:00:00Z", "in_use": True},
    {"id": "sha256:" + "b" * 64, "tags": ["lscr.io/linuxserver/webtop:ubuntu-kde"], "size": GB,
     "created": "2026-11-01T00:00:00Z", "in_use": False},
]
STATUS = {
    "connected": True, "engine_version": "27.3.1", "api_version": "1.47", "os": "Ubuntu 24.04 LTS",
    "kernel": "6.8.0", "arch": "x86_64", "cpus": 8, "memory": 16 * GB, "root_dir": "/var/lib/docker",
    "images": {"count": 2, "size": 3 * GB, "in_use": 1},
}


class TestGetDockerStatus(unittest.TestCase):
    def test_status(self):
        dm = DockerManager.__new__(DockerManager)
        dm.client = SimpleNamespace(info=lambda: INFO)
        dm.engine_version, dm.api_version = "27.3.1", "1.47"
        dm.list_images = lambda: IMAGES
        self.assertEqual(dm.get_docker_status(), STATUS)

    def test_missing_fields(self):
        dm = DockerManager.__new__(DockerManager)
        dm.client = SimpleNamespace(info=lambda: {})
        dm.engine_version, dm.api_version = "1", "2"
        dm.list_images = lambda: []
        status = dm.get_docker_status()
        self.assertEqual(status["engine_version"], "1")
        self.assertEqual(status["os"], "")
        self.assertEqual(status["images"], {"count": 0, "size": 0, "in_use": 0})


class FakeLogContainer:
    def __init__(self, raw):
        self.raw, self.kwargs = raw, None

    def logs(self, **kwargs):
        self.kwargs = kwargs
        return self.raw


class TestReadLogs(unittest.TestCase):
    def manager(self, raw=b"", error=None):
        dm = DockerManager.__new__(DockerManager)
        self.container = FakeLogContainer(raw)

        def get(cid):
            if error:
                raise error
            return self.container
        dm.client = SimpleNamespace(containers=SimpleNamespace(get=get))
        return dm

    def test_parse_timestamp(self):
        self.assertEqual(parse_log_timestamp("2026-12-07T12:00:01.5Z"), 1796644801.5)
        self.assertEqual(parse_log_timestamp("2026-12-07T12:00:01.123456789Z"), 1796644801.123456)
        self.assertEqual(parse_log_timestamp("2026-12-07T12:00:01Z"), 1796644801.0)
        self.assertEqual(parse_log_timestamp("2026-12-07T12:00:01.xZ"), 1796644801.0)  # Bad fraction ignored
        for bad in ("", "hello", "2026-12-07T12:00:01", "2026-13-07T12:00:01Z"):
            self.assertIsNone(parse_log_timestamp(bad), bad)

    def test_tail(self):
        dm = self.manager(b"2026-12-07T12:00:01.000000001Z first line\n2026-12-07T12:00:02.25Z second \xff\n")
        result = dm.read_logs("abc", tail=50)
        self.assertEqual(result, {"lines": ["first line", "second \ufffd"], "last": 1796644802.25})
        self.assertEqual(self.container.kwargs, {"stdout": True, "stderr": True, "timestamps": True, "tail": 50})

    def test_since_drops_seen_lines(self):
        dm = self.manager(b"2026-12-07T12:00:02.25Z old\n2026-12-07T12:00:02.5Z new\n")
        result = dm.read_logs("abc", tail=500, since=1796644802.25)
        self.assertEqual(result, {"lines": ["new"], "last": 1796644802.5})
        self.assertEqual(self.container.kwargs["since"], 1796644802)

    def test_no_lines(self):
        dm = self.manager(b"")
        self.assertEqual(dm.read_logs("abc", since=5.0), {"lines": [], "last": 5.0})
        with mock.patch("docker_manager.time.time", return_value=99.0):
            self.assertEqual(dm.read_logs("abc"), {"lines": [], "last": 99.0})

    def test_line_without_timestamp(self):
        dm = self.manager(b"2026-12-07T12:00:01Z a\nplain\n")
        self.assertEqual(dm.read_logs("abc")["lines"], ["a", "plain"])

    def test_error(self):
        dm = self.manager(error=RuntimeError("no such container"))
        with self.assertRaisesRegex(RuntimeError, "Failed to read logs: no such container"):
            dm.read_logs("abc")


class FakeWebManager:
    start_container = stop_container = delete_container = None  # Bound as routes; not called here

    def __init__(self, error=None):
        self.error = error

    def get_docker_status(self):
        if self.error:
            raise self.error
        return dict(STATUS)

    def list_images(self):
        return [dict(i) for i in IMAGES]


class TestSystemApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.users = UserStore(os.path.join(self.tmp.name, "web.json"), iterations=1000)
        self.users.add("vic", "correct horse", "viewer")

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, manager):
        app = create_app(manager, self.users, SessionManager(), HistoryLog(os.path.join(self.tmp.name, "h.jsonl")))
        client = TestClient(app)
        r = client.post("/api/login", json={"username": "vic", "password": "correct horse"}, headers={"X-VaultOS": "1"})
        self.assertEqual(r.status_code, 200)
        return client

    def test_requires_login(self):
        app = create_app(FakeWebManager(), self.users, SessionManager(), HistoryLog(os.path.join(self.tmp.name, "h")))
        self.assertEqual(TestClient(app).get("/api/system").status_code, 401)

    def test_viewer_sees_status_and_images(self):
        data = self.client(FakeWebManager()).get("/api/system").json()
        self.assertEqual(data["docker"], STATUS)
        self.assertEqual(data["images"][0], {
            "id": "a" * 12, "tags": ["lscr.io/linuxserver/webtop:latest"], "size": 2 * GB,
            "created": "2026-12-01T00:00:00Z", "in_use": True,
        })
        self.assertEqual(len(data["images"]), 2)

    def test_docker_down(self):
        data = self.client(FakeWebManager(error=ConnectionError("socket missing"))).get("/api/system").json()
        self.assertEqual(data, {"docker": {"connected": False, "error": "socket missing"}, "images": []})


class FakeTuiManager:
    engine_version = "27.3.1"
    api_version = "1.47"

    def __init__(self, status_error=None):
        self.status_error = status_error

    def get_and_prune_containers(self):
        return []

    def effective_expiry(self, c):
        return None

    def get_stats(self, cs):
        return {}

    def get_system_info(self, c=None):
        return {"engine_version": "27.3.1", "api_version": "1.47", "total": 0, "running": 0, "stopped": 0,
                "connected": True}

    def get_docker_status(self):
        if self.status_error:
            raise self.status_error
        return dict(STATUS)


class TestTuiStatusBar(unittest.TestCase):
    def status_text(self, manager):
        result = {}

        async def go():
            with mock.patch.object(main, "DockerManager", lambda: manager):
                app = main.VaultOSApp()
                async with app.run_test(size=(200, 40)) as pilot:
                    await pilot.pause(0.5)
                    result["text"] = str(app.query_one("#statusbar", Static).render())

        asyncio.run(go())
        return result["text"]

    def test_host_and_images(self):
        text = self.status_text(FakeTuiManager())
        self.assertIn("Docker v27.3.1 (API 1.47)", text)
        self.assertIn("Ubuntu 24.04 LTS · x86_64 · 8 CPU · 16.0G", text)
        self.assertIn("Containers: 0 (0 running, 0 stopped)", text)
        self.assertIn("Images: 2 (3.0G)", text)

    def test_status_error_keeps_basic_bar(self):
        text = self.status_text(FakeTuiManager(status_error=RuntimeError("boom")))
        self.assertIn("Docker v27.3.1", text)
        self.assertNotIn("Images:", text)


if __name__ == "__main__":
    unittest.main()
