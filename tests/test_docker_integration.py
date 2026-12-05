"""
Integration tests against a real Docker daemon.

They pull webtop images and create real containers, so they are slow.
They run wherever a Docker daemon is reachable (GitHub's ubuntu-latest
runners have one). They are skipped only when no daemon can be reached.
"""
import os
import sys
import subprocess
import tempfile
import threading
import time
import unittest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from docker_manager import DockerManager, build_shell_command  # noqa: E402


def _connect():
    try:
        return DockerManager()
    except RuntimeError:
        return None


DM = _connect()


@unittest.skipIf(DM is None, "Docker daemon not reachable")
class TestDockerIntegration(unittest.TestCase):
    def _active_ids(self):
        return {c.id for c in DM.get_and_prune_containers()}

    def test_ephemeral_expires(self):
        start = time.time()
        cid = DM.create_container({
            'name': 'test-ephemeral', 'port': 4000, 'type': 'ephemeral',
            'os': 'alpine', 'desktop': 'xfce', 'timer': '5s',
        })
        created = time.time()
        try:
            time.sleep(2)
            container = DM.client.containers.get(cid)
            left = DM.effective_expiry(container) - time.time()
            self.assertIn(
                cid, self._active_ids(),
                f"Removed too early (create took {created - start:.1f}s, {left:.1f}s left before prune)",
            )
            time.sleep(5)
            self.assertNotIn(cid, self._active_ids(), "Should have expired and been removed")
        finally:
            try:
                DM.delete_container(cid)
            except RuntimeError:
                pass  # Already pruned

    def test_persistent_custom_user(self):
        with tempfile.TemporaryDirectory() as cfg, tempfile.TemporaryDirectory() as home:
            cid = DM.create_container({
                'name': 'test-persistent', 'port': 4002, 'type': 'persistent',
                'os': 'alpine', 'desktop': 'xfce', 'volume': cfg,
                'advanced': True, 'username': 'testuser', 'homedir': home,
            })
            try:
                container = DM.client.containers.get(cid)
                self.assertIn(container.status, ("created", "running"))
                self.assertEqual(container.labels.get("vaultos.user"), "testuser")
                self.assertEqual(self._shell_whoami(cid, "testuser")[0], "testuser")
            finally:
                DM.delete_container(cid)

    def test_log_stream(self):
        cid = DM.create_container({'name': 'test-logs', 'port': 4004, 'type': 'default'})
        stream = DM.open_log_stream(cid, tail=50)
        received = []

        def read():
            for chunk in stream:
                received.append(chunk)
                break

        reader = threading.Thread(target=read, daemon=True)
        try:
            reader.start()
            reader.join(60)
            self.assertTrue(received, "No log output within 60s")
        finally:
            stream.close()
            DM.delete_container(cid)

    def _shell_whoami(self, cid, user):
        # Same command the dashboard runs, without a TTY, fed from stdin
        cmd = [part for part in build_shell_command(cid, user) if part != "-it"]
        cmd.insert(2, "-i")
        out = subprocess.run(cmd, input="whoami; pwd; exit\n", capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.split()

    def test_shell_default_user(self):
        cid = DM.create_container({'name': 'test-shell', 'port': 4006, 'type': 'default'})
        try:
            container = DM.client.containers.get(cid)
            self.assertEqual(container.labels.get("vaultos.user"), "abc")
            self.assertEqual(self._shell_whoami(cid, "abc"), ["abc", "/config"])
            self.assertEqual(self._shell_whoami(cid, None)[0], "root")
        finally:
            DM.delete_container(cid)


if __name__ == "__main__":
    unittest.main()
