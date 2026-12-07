"""
Integration tests against a real Docker daemon.

They pull webtop images and create real containers, so they are slow.
They run wherever a Docker daemon is reachable (GitHub's ubuntu-latest
runners have one). They are skipped only when no daemon can be reached.
"""
import os
import re
import ssl
import urllib.error
import urllib.request
import sys
import subprocess
import tempfile
import threading
import time
import unittest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from docker_manager import DockerManager, gpu_available  # noqa: E402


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
            # Real setups map a folder the desktop user can enter; mkdtemp makes it 0700
            os.chmod(home, 0o777)
            cid = DM.create_container({
                'name': 'test-persistent', 'port': 4002, 'type': 'persistent',
                'os': 'alpine', 'desktop': 'xfce', 'volume': cfg,
                'advanced': True, 'username': 'testuser', 'homedir': home,
            })
            try:
                container = DM.client.containers.get(cid)
                self.assertIn(container.status, ("created", "running"))
                self.assertEqual(container.labels.get("vaultos.user"), "testuser")
                shell_uid, user_uid, cwd = self._shell_identity(cid, "testuser")
                self.assertEqual(shell_uid, user_uid)
                self.assertNotEqual(shell_uid, "0")
                self.assertEqual(cwd, "/home/testuser")
            finally:
                DM.delete_container(cid)
                self._wipe(cfg, home)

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

    def _wait_ready(self, cid, timeout=180):
        """Waits for LSIO init to finish (it changes the desktop user's uid to PUID)."""
        container = DM.client.containers.get(cid)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if b"[ls.io-init] done." in container.logs():
                return
            time.sleep(1)
        self.fail(f"Container init did not finish within {timeout}s")

    def _shell_identity(self, cid, user):
        """
        Opens the dashboard's shell (Docker exec with a TTY) and returns
        (uid of the shell, uid of `user` in the container, working directory).
        Names are not compared: LSIO init gives the desktop user uid 1000, which
        the image also has for 'dockremap', so `whoami` may print either name.
        """
        self._wait_ready(cid)
        session = DM.open_shell(cid, user)
        try:
            session.resize(24, 120)
            # The TTY echoes the command; only the real output has digits after "ID:"
            name = user or "root"
            session.send(f'printf "ID:%s:%s:%s\\n" "$(id -u)" "$(id -u {name})" "$PWD"; exit\r'.encode())
            out, deadline = b"", time.time() + 60
            while time.time() < deadline:
                data = session.recv()
                if not data:
                    break
                out += data
        finally:
            session.close()
        match = re.search(rb"ID:(\d+):(\d+):(/\S*)", out)
        self.assertIsNotNone(match, out)
        self.assertEqual(session.exit_code(), 0)
        return tuple(part.decode() for part in match.groups())

    def _wipe(self, *paths):
        """Deletes files the container created in host folders (they may belong to another uid)."""
        volumes = {p: {'bind': f'/wipe{i}', 'mode': 'rw'} for i, p in enumerate(paths)}
        targets = " ".join(f"/wipe{i}/* /wipe{i}/.[!.]*" for i in range(len(paths)))
        dirs = " ".join(f"/wipe{i}" for i in range(len(paths)))
        # Give the (now empty) folders back to the test runner so it can remove them
        script = f"rm -rf {targets}; chown {os.getuid()}:{os.getgid()} {dirs}"
        DM.client.containers.run(
            "lscr.io/linuxserver/webtop:latest", entrypoint=["sh", "-c", script],
            user="root", volumes=volumes, remove=True,
        )

    def test_shell_default_user(self):
        cid = DM.create_container({'name': 'test-shell', 'port': 4006, 'type': 'default'})
        try:
            container = DM.client.containers.get(cid)
            self.assertEqual(container.labels.get("vaultos.user"), "abc")
            shell_uid, user_uid, cwd = self._shell_identity(cid, "abc")
            self.assertEqual(shell_uid, user_uid)
            self.assertEqual(cwd, "/config")
            self.assertEqual(self._shell_identity(cid, None)[0], "0")
        finally:
            DM.delete_container(cid)

    def _https_status(self, port, timeout=120):
        """HTTP status of https://127.0.0.1:<port>/ once the desktop answers."""
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # webtop uses a self-signed certificate
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"https://127.0.0.1:{port}/", context=ctx, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
            except Exception as e:
                last = e
                time.sleep(2)
        self.fail(f"No HTTPS answer on port {port} within {timeout}s: {last}")

    def test_bridge_network_serves_https(self):
        cid = DM.create_container({'name': 'test-bridge', 'port': 4008, 'type': 'default'})
        try:
            self._wait_ready(cid)
            self.assertEqual(self._https_status(4008), 200)
        finally:
            DM.delete_container(cid)

    def test_host_network_serves_https(self):
        cid = DM.create_container({'name': 'test-host', 'port': 4012, 'type': 'default', 'network': 'host'})
        try:
            container = DM.client.containers.get(cid)
            self.assertEqual(container.attrs["HostConfig"]["NetworkMode"], "host")
            self.assertEqual(container.labels.get("vaultos.network"), "host")
            self._wait_ready(cid)
            self.assertEqual(self._https_status(4012), 200)
        finally:
            DM.delete_container(cid)

    def test_image_cleanup(self):
        # A webtop container keeps its image "in use"; a VaultOS-tagged extra image is unused.
        cid = DM.create_container({'name': 'test-images', 'port': 4014, 'type': 'default'})
        DM.client.images.pull("alpine", tag="latest")
        DM.client.images.get("alpine:latest").tag("vaultos-custom-cleanuptest", "latest")
        try:
            listed = {t: i for i in DM.list_images() for t in i["tags"]}
            self.assertTrue(listed["lscr.io/linuxserver/webtop:latest"]["in_use"])
            self.assertFalse(listed["vaultos-custom-cleanuptest:latest"]["in_use"])
            self.assertNotIn("alpine:latest", listed)

            # Remove only the test image: remove_unused_images() would also delete a
            # developer's own unused images (it is covered with a fake client instead).
            with self.assertRaises(RuntimeError):
                DM.remove_image(listed["lscr.io/linuxserver/webtop:latest"])
            DM.remove_image(listed["vaultos-custom-cleanuptest:latest"])
            tags = {t for image in DM.client.images.list() for t in image.tags}
            self.assertNotIn("vaultos-custom-cleanuptest:latest", tags)
            self.assertIn("alpine:latest", tags)  # other tags of the same image are kept
            self.assertIn("lscr.io/linuxserver/webtop:latest", tags)
        finally:
            DM.delete_container(cid)

    def _sudo_works(self, cid):
        """True if the desktop user (abc) can use sudo inside the container."""
        self._wait_ready(cid)
        out = subprocess.run(["docker", "exec", "-u", "abc", cid, "sudo", "-n", "true"],
                             capture_output=True, text=True, timeout=60)
        return out.returncode == 0

    def test_hardened_desktop_blocks_sudo(self):
        normal = DM.create_container({'name': 'test-normal', 'port': 4016, 'type': 'default'})
        hardened = DM.create_container({'name': 'test-hardened', 'port': 4018, 'type': 'default', 'harden': True})
        try:
            c = DM.client.containers.get(hardened)
            self.assertIn("HARDEN_DESKTOP=true", c.attrs["Config"]["Env"])
            self.assertEqual(c.labels.get("vaultos.hardened"), "true")
            self.assertTrue(self._sudo_works(normal), "sudo should work on a normal desktop")
            self.assertFalse(self._sudo_works(hardened), "sudo must be blocked on a hardened desktop")
        finally:
            DM.delete_container(normal)
            DM.delete_container(hardened)

    def test_gpu_passthrough(self):
        config = {'name': 'test-gpu', 'port': 4020, 'type': 'default', 'gpu': True}
        if not gpu_available():
            # e.g. GitHub runners: refused with a clear message, nothing is created
            with self.assertRaisesRegex(RuntimeError, "/dev/dri"):
                DM.create_container(config)
            names = {c.name for c in DM.client.containers.list(all=True)}
            self.assertFalse(any(n.endswith("-test-gpu") for n in names))
            return
        cid = DM.create_container(config)
        try:
            self.assertEqual(DM.client.containers.get(cid).labels.get("vaultos.gpu"), "true")
            self._wait_ready(cid)
            out = subprocess.run(["docker", "exec", cid, "ls", "/dev/dri"],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertTrue(out.stdout.split(), "/dev/dri is empty in the container")
        finally:
            DM.delete_container(cid)

    def test_store_catalog_and_update(self):
        cid = DM.create_container({'name': 'test-store', 'port': 4022, 'type': 'default'})
        try:
            by_image = {e["image"]: e for e in DM.catalog()}
            latest = by_image["lscr.io/linuxserver/webtop:latest"]
            self.assertTrue(latest["downloaded"] and latest["in_use"] and latest["size"] > 0)
            # Pulled moments ago by create_container, so it is current (or was just updated)
            self.assertIn(DM.pull_image("lscr.io/linuxserver/webtop:latest"), ("up to date", "updated"))
            with self.assertRaises(RuntimeError):
                DM.pull_image("lscr.io/linuxserver/webtop:no-such-tag-vaultos-test")
        finally:
            DM.delete_container(cid)

    def test_custom_image_container(self):
        cid = DM.create_container({
            'name': 'test-custom', 'port': 4024, 'type': 'ephemeral', 'timer': '1h',
            'image': 'lscr.io/linuxserver/webtop:latest',
        })
        try:
            c = DM.client.containers.get(cid)
            self.assertEqual(c.attrs["Config"]["Image"], "lscr.io/linuxserver/webtop:latest")
            self.assertEqual((c.labels.get("vaultos.os"), c.labels.get("vaultos.desktop")), ("custom", "custom"))
            self._wait_ready(cid)
            self.assertEqual(self._https_status(4024), 200)
        finally:
            DM.delete_container(cid)

    def test_web_api(self):
        from fastapi.testclient import TestClient
        from web.app import create_app
        from web.auth import HistoryLog, SessionManager, UserStore

        with tempfile.TemporaryDirectory() as d:
            users = UserStore(os.path.join(d, "web.json"), iterations=1000)
            users.set_password("admin", "correct horse")
            history = HistoryLog(os.path.join(d, "history.jsonl"))
            client = TestClient(create_app(DM, users, SessionManager(), history))
            h = {"X-VaultOS": "1"}
            login = {"username": "admin", "password": "correct horse"}
            self.assertEqual(client.post("/api/login", json=login, headers=h).status_code, 200)
            r = client.post("/api/containers", json={"name": "test-web", "port": 4026}, headers=h)
            self.assertEqual(r.status_code, 201, r.text)
            cid = r.json()["id"]
            try:
                row = next(c for c in client.get("/api/containers").json() if c["id"] == cid)
                self.assertEqual((row["status"], row["port"], row["os"]), ("running", 4026, "alpine"))
                self.assertEqual(client.post(f"/api/containers/{cid}/stop", headers=h).status_code, 200)
                self.assertEqual(DM.client.containers.get(cid).status, "exited")
                self.assertEqual(client.delete(f"/api/containers/{cid}", headers=h).status_code, 200)
                self.assertNotIn(cid, {c.id for c in DM.list_containers()})
                actions = [(e["action"], e["ok"]) for e in client.get("/api/history").json()]
                self.assertEqual(actions, [("delete", True), ("stop", True), ("create", True), ("login", True)])
            finally:
                try:
                    DM.delete_container(cid)
                except RuntimeError:
                    pass  # Already deleted


if __name__ == "__main__":
    unittest.main()
