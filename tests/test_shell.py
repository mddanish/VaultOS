import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402
from docker_manager import SHELL_SCRIPT, build_shell_command, get_shell_user  # noqa: E402
from textual.app import SuspendNotSupported  # noqa: E402


class TestShellCommand(unittest.TestCase):
    def test_as_user(self):
        self.assertEqual(
            build_shell_command("abc123", "dev"),
            ["docker", "exec", "-it", "-u", "dev", "abc123", "sh", "-c", SHELL_SCRIPT],
        )

    def test_as_root(self):
        self.assertEqual(build_shell_command("abc123"), ["docker", "exec", "-it", "abc123", "sh", "-c", SHELL_SCRIPT])

    def test_user_from_label(self):
        self.assertEqual(get_shell_user(SimpleNamespace(labels={"vaultos.user": "dev"})), "dev")
        self.assertEqual(get_shell_user(SimpleNamespace(labels={})), "abc")
        self.assertEqual(get_shell_user(SimpleNamespace(labels=None)), "abc")


def make_container(status="running", labels=None):
    return SimpleNamespace(
        id="cid000000001", short_id="cid000", name="vaultos-x", status=status,
        labels=labels or {}, attrs={"NetworkSettings": {"Ports": None}, "Config": {"Image": ""}},
    )


class FakeManager:
    engine_version = "1"
    api_version = "1"

    def __init__(self, container):
        self.container = container

    def get_and_prune_containers(self):
        return [self.container]

    def effective_expiry(self, c):
        return None

    def get_stats(self, cs):
        return {}

    def get_system_info(self, c=None):
        return {"engine_version": "1", "api_version": "1", "total": 1, "running": 1, "stopped": 0, "connected": True}


class TestShellAction(unittest.TestCase):
    def run_app(self, container, key, call_result=0, suspend_error=False, docker_path="/usr/bin/docker"):
        calls, notes = [], []

        async def go():
            with mock.patch.object(main, "DockerManager", lambda: FakeManager(container)), \
                    mock.patch.object(main.shutil, "which", lambda name: docker_path), \
                    mock.patch.object(main.subprocess, "call", lambda cmd: calls.append(cmd) or call_result):
                app = main.VaultOSApp()

                def fake_suspend():
                    if suspend_error:
                        raise SuspendNotSupported()
                    return mock.MagicMock()

                app.suspend = fake_suspend
                app.notify = lambda msg, **kw: notes.append(msg)
                async with app.run_test(size=(140, 40)) as pilot:
                    await pilot.pause(0.5)
                    await pilot.press(key)
                    await pilot.pause(0.2)

        asyncio.run(go())
        return calls, notes

    def test_user_shell(self):
        calls, _ = self.run_app(make_container(labels={"vaultos.user": "dev"}), "s")
        self.assertEqual(calls, [build_shell_command("cid000000001", "dev")])

    def test_root_shell(self):
        calls, _ = self.run_app(make_container(), "S")
        self.assertEqual(calls, [build_shell_command("cid000000001")])

    def test_stopped_container(self):
        calls, notes = self.run_app(make_container(status="exited"), "s")
        self.assertEqual(calls, [])
        self.assertTrue(any("Start the container" in n for n in notes))

    def test_no_docker_cli(self):
        calls, notes = self.run_app(make_container(), "s", docker_path=None)
        self.assertEqual(calls, [])
        self.assertTrue(any("not found on PATH" in n for n in notes))

    def test_suspend_not_supported(self):
        calls, notes = self.run_app(make_container(), "s", suspend_error=True)
        self.assertEqual(calls, [])
        self.assertTrue(any("cannot hand over control" in n for n in notes))

    def test_exec_failure_reported(self):
        _, notes = self.run_app(make_container(), "s", call_result=126)
        self.assertTrue(any("docker exec failed" in n for n in notes))

    def test_shell_exit_status_not_reported(self):
        _, notes = self.run_app(make_container(), "s", call_result=1)
        self.assertFalse(any("failed" in n for n in notes))


if __name__ == "__main__":
    unittest.main()
