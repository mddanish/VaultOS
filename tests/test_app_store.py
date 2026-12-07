import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from docker_manager import DockerManager, PullProgress  # noqa: E402
from web.app import create_app  # noqa: E402
from web.auth import HistoryLog, SessionManager, UserStore  # noqa: E402
from web.store import PullJobs  # noqa: E402

LATEST = "lscr.io/linuxserver/webtop:latest"
KDE = "lscr.io/linuxserver/webtop:ubuntu-kde"
XFCE = "lscr.io/linuxserver/webtop:fedora-xfce"
H = {"X-VaultOS": "1"}


def dl(layer, current, total):
    return {"status": "Downloading", "id": layer, "progressDetail": {"current": current, "total": total}}


def ex(layer, current, total):
    return {"status": "Extracting", "id": layer, "progressDetail": {"current": current, "total": total}}


class TestPullProgress(unittest.TestCase):
    def test_download_and_extract_shares(self):
        p = PullProgress()
        self.assertEqual(p.feed({"status": "Pulling from linuxserver/webtop", "id": "latest"}), 0)
        p.feed({"status": "Pulling fs layer", "id": "a"})
        p.feed({"status": "Pulling fs layer", "id": "b"})
        self.assertEqual(p.feed(dl("a", 50, 100)), 20.0)      # 0.5 * 0.8 / 2 layers
        self.assertEqual(p.feed({"status": "Download complete", "id": "a"}), 40.0)
        self.assertEqual(p.feed(ex("a", 50, 100)), 45.0)       # + 0.5 * 0.2 / 2
        self.assertEqual(p.feed({"status": "Pull complete", "id": "a"}), 50.0)
        self.assertEqual(p.feed({"status": "Already exists", "id": "b"}), 99.0)  # Capped until Status:
        self.assertEqual(p.feed({"status": "Digest: sha256:abc"}), 99.0)
        self.assertEqual(p.feed({"status": "Status: Downloaded newer image for webtop:latest"}), 100.0)
        self.assertTrue(p.done)

    def test_never_goes_down(self):
        p = PullProgress()
        self.assertEqual(p.feed(dl("a", 100, 100)), 80.0)
        # A new layer appears: the average drops but the percentage stays
        self.assertEqual(p.feed({"status": "Pulling fs layer", "id": "b"}), 80.0)
        self.assertEqual(p.feed(dl("a", 10, 100)), 80.0)

    def test_missing_totals(self):
        p = PullProgress()
        self.assertEqual(p.feed({"status": "Downloading", "id": "a", "progressDetail": {}}), 0)
        self.assertEqual(p.feed({"status": "Waiting", "id": "a"}), 0)

    def test_up_to_date_pull(self):
        p = PullProgress()
        p.feed({"status": "Pulling from linuxserver/webtop", "id": "latest"})
        self.assertEqual(p.feed({"status": "Status: Image is up to date for webtop:latest"}), 100.0)


class TestPullPercentCallback(unittest.TestCase):
    def test_whole_numbers_once(self):
        dm = DockerManager.__new__(DockerManager)
        chunks = [{"status": "Pulling fs layer", "id": "a"}, dl("a", 1, 1000), dl("a", 2, 1000),
                  dl("a", 500, 1000), {"status": "Pull complete", "id": "a"},
                  {"status": "Status: Downloaded newer image"}]
        dm.client = SimpleNamespace(api=SimpleNamespace(pull=mock.MagicMock(return_value=iter(chunks))))
        percents, messages = [], []
        dm._pull_with_progress("host:5000/team/desk:2", messages.append, percents.append)
        self.assertEqual(percents, [0, 40, 99, 100])
        dm.client.api.pull.assert_called_once_with("host:5000/team/desk", tag="2", stream=True, decode=True)
        self.assertEqual(len(messages), len(chunks))

    def test_error_chunk(self):
        dm = DockerManager.__new__(DockerManager)
        chunks = [{"error": "denied"}]
        dm.client = SimpleNamespace(api=SimpleNamespace(pull=lambda *a, **k: iter(chunks)))
        messages = []
        with self.assertRaisesRegex(RuntimeError, "denied"):
            dm._pull_with_progress("x/y:1", messages.append, lambda p: None)
        self.assertEqual(messages, ["Download failed: denied"])


class FakeImages:
    def __init__(self, local, remote):
        self.local, self.remote = local, remote

    def get(self, ref):
        if ref not in self.local:
            raise LookupError(ref)
        return SimpleNamespace(attrs={"RepoDigests": self.local[ref]})

    def get_registry_data(self, ref):
        if ref not in self.remote:
            raise ConnectionError("registry down")
        return SimpleNamespace(id=self.remote[ref])


class TestCheckUpdates(unittest.TestCase):
    def test_compare_digests(self):
        dm = DockerManager.__new__(DockerManager)
        dm.client = SimpleNamespace(images=FakeImages(
            local={LATEST: ["lscr.io/linuxserver/webtop@sha256:old"],
                   KDE: ["lscr.io/linuxserver/webtop@sha256:same"], XFCE: []},
            remote={LATEST: "sha256:new", KDE: "sha256:same"},
        ))
        result = dm.check_updates([LATEST, KDE, XFCE, "not/here:1"])
        self.assertEqual(result, {LATEST: True, KDE: False, XFCE: None, "not/here:1": None})

    def test_no_refs(self):
        dm = DockerManager.__new__(DockerManager)
        self.assertEqual(dm.check_updates([]), {})


class FakeStoreManager:
    start_container = stop_container = delete_container = None  # Bound as routes; not called here

    def __init__(self, fail=(), in_use=()):
        self.down = {LATEST}
        self.in_use = set(in_use)
        self.fail = set(fail)
        self.pulled, self.removed, self.checked = [], [], []
        self.update_result = {LATEST: True}
        self.catalog_error = None

    def catalog(self):
        if self.catalog_error:
            raise self.catalog_error
        return [{"os": "alpine", "desktop": "xfce", "image": r, "downloaded": r in self.down, "size": 5,
                 "in_use": r in self.in_use} for r in (LATEST, KDE, XFCE)]

    def list_images(self):
        return [{"id": "sha256:" + r, "tags": [r], "size": 5, "created": "", "in_use": r in self.in_use}
                for r in self.down]

    def remove_image(self, image):
        self.removed.append(image["tags"][0])
        self.down.discard(image["tags"][0])

    def check_updates(self, refs):
        self.checked.append(list(refs))
        return {r: self.update_result.get(r, False) for r in refs}

    def pull_image(self, ref, progress_callback=None, percent_callback=None):
        if ref in self.fail:
            raise RuntimeError(f"Failed to download {ref}: denied")
        progress_callback("Downloading")
        percent_callback(50)
        self.pulled.append(ref)
        was = ref in self.down
        self.down.add(ref)
        return "updated" if was else "downloaded"


class TestPullJobs(unittest.TestCase):
    def setUp(self):
        self.now = [1000.0]
        self.finished = []
        self.manager = FakeStoreManager(fail=[XFCE])
        self.jobs = PullJobs(self.manager, on_finish=self.finished.append, clock=lambda: self.now[0],
                             autostart=False)

    def test_queue_runs_in_order(self):
        a = self.jobs.add(KDE, "ann", "1.2.3.4")
        self.assertEqual((a["state"], a["percent"], a["message"]), ("queued", 0, "Waiting"))
        self.jobs.add(XFCE, "ann")
        self.assertEqual(self.jobs.active(), {KDE, XFCE})
        self.assertTrue(self.jobs.run_pending())
        done, failed = self.jobs.list()
        self.assertEqual((done["state"], done["percent"], done["result"]), ("done", 100, "downloaded"))
        self.assertEqual(failed["state"], "failed")
        self.assertIn("denied", failed["error"])
        self.assertEqual([j["image"] for j in self.finished], [KDE, XFCE])
        self.assertEqual(self.finished[0]["ip"], "1.2.3.4")
        self.assertEqual(self.jobs.active(), set())
        self.assertFalse(self.jobs.run_pending())

    def test_duplicate_returns_existing(self):
        a = self.jobs.add(KDE, "ann")
        b = self.jobs.add(KDE, "bob")
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(len(self.jobs.list()), 1)

    def test_percent_and_message_while_running(self):
        seen = []

        def pull(ref, message, percent):
            message("Downloading [a] 1MB/2MB")
            percent(42)
            seen.append(dict(self.jobs.jobs[0]))
            return "downloaded"

        self.manager.pull_image = pull
        self.jobs.add(KDE, "ann")
        self.jobs.run_pending()
        self.assertEqual((seen[0]["state"], seen[0]["percent"], seen[0]["message"]),
                         ("running", 42, "Downloading [a] 1MB/2MB"))

    def test_successful_pull_clears_update(self):
        self.jobs.check_updates([LATEST])
        self.assertTrue(self.jobs.updates[LATEST])
        self.jobs.add(LATEST, "ann")
        self.jobs.run_pending()
        self.assertFalse(self.jobs.updates[LATEST])
        self.assertEqual(self.jobs.list()[0]["result"], "updated")

    def test_old_jobs_trimmed(self):
        with mock.patch("web.store.MAX_JOBS", 3):
            for ref in ("a:1", "b:1", "c:1", "d:1", "e:1"):
                self.jobs.add(ref, "ann")
                self.jobs.run_pending()
        self.assertEqual([j["image"] for j in self.jobs.list()], ["c:1", "d:1", "e:1"])

    def test_update_check_cache(self):
        updates, checked = self.jobs.check_updates([LATEST])
        self.assertEqual((updates, checked), ({LATEST: True}, 1000.0))
        self.now[0] += 60
        self.jobs.check_updates([LATEST])
        self.assertEqual(len(self.manager.checked), 1)       # Cached
        self.jobs.check_updates([LATEST, KDE])
        self.assertEqual(len(self.manager.checked), 2)       # New ref
        self.jobs.check_updates([LATEST, KDE], force=True)
        self.assertEqual(len(self.manager.checked), 3)       # Forced
        self.now[0] += 601
        self.jobs.check_updates([LATEST, KDE])
        self.assertEqual(len(self.manager.checked), 4)       # Expired

    def test_on_finish_error_ignored(self):
        self.jobs.on_finish = mock.MagicMock(side_effect=RuntimeError("disk full"))
        self.jobs.add(KDE, "ann")
        self.jobs.run_pending()
        self.assertEqual(self.jobs.list()[0]["state"], "done")

    def test_background_thread(self):
        jobs = PullJobs(self.manager)
        jobs.add(KDE, "ann")
        jobs.thread.join(0)
        for _ in range(100):
            if jobs.list()[0]["state"] == "done":
                break
            jobs.wake.wait(0.05)
        self.assertEqual(jobs.list()[0]["state"], "done")


class TestStoreApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.users = UserStore(os.path.join(self.tmp.name, "web.json"), iterations=1000)
        self.users.set_password("admin", "correct horse")
        self.users.add("vic", "correct horse", "viewer")
        self.users.add("otto", "correct horse", "operator")
        self.manager = FakeStoreManager(in_use=[LATEST])
        self.jobs = PullJobs(self.manager, autostart=False)
        self.history = HistoryLog(os.path.join(self.tmp.name, "h.jsonl"))
        self.app = create_app(self.manager, self.users, SessionManager(), self.history, jobs=self.jobs)

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, user):
        client = TestClient(self.app)
        r = client.post("/api/login", json={"username": user, "password": "correct horse"}, headers=H)
        self.assertEqual(r.status_code, 200)
        return client

    def test_requires_login(self):
        client = TestClient(self.app)
        self.assertEqual(client.get("/api/store").status_code, 401)
        self.assertEqual(client.post("/api/store/pull", json={"images": [KDE]}, headers=H).status_code, 401)

    def test_viewer_lists_and_checks(self):
        client = self.client("vic")
        data = client.get("/api/store").json()
        self.assertEqual(data["checked"], None)
        self.assertEqual(self.manager.checked, [])            # Listing never asks the registry
        latest = next(e for e in data["entries"] if e["image"] == LATEST)
        self.assertEqual((latest["downloaded"], latest["update"], latest["busy"]), (True, None, False))
        r = client.post("/api/store/check", json={}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["updates"], {LATEST: True})
        self.assertEqual(self.manager.checked, [[LATEST]])
        data = client.get("/api/store").json()
        self.assertTrue(next(e for e in data["entries"] if e["image"] == LATEST)["update"])
        self.assertIsNone(next(e for e in data["entries"] if e["image"] == KDE)["update"])

    def test_check_requires_header(self):
        self.assertEqual(self.client("vic").post("/api/store/check", json={}).status_code, 403)

    def test_viewer_cannot_pull_or_remove(self):
        client = self.client("vic")
        self.assertEqual(client.post("/api/store/pull", json={"images": [KDE]}, headers=H).status_code, 403)
        self.assertEqual(client.post("/api/store/remove", json={"image": LATEST}, headers=H).status_code, 403)
        self.assertEqual(self.jobs.list(), [])

    def test_operator_pulls_with_progress_and_history(self):
        client = self.client("otto")
        r = client.post("/api/store/pull", json={"images": [KDE, KDE, XFCE]}, headers=H)
        self.assertEqual(r.status_code, 202)
        self.assertEqual([j["image"] for j in r.json()["jobs"]], [KDE, XFCE])
        busy = {e["image"]: e["busy"] for e in client.get("/api/store").json()["entries"]}
        self.assertEqual(busy, {LATEST: False, KDE: True, XFCE: True})
        self.jobs.run_pending()
        jobs = client.get("/api/store/jobs").json()
        self.assertEqual([(j["state"], j["percent"], j["user"]) for j in jobs],
                         [("done", 100, "otto"), ("done", 100, "otto")])
        self.assertNotIn("ip", jobs[0])
        actions = [(h["action"], h["target"], h["ok"]) for h in self.history.recent()]
        self.assertIn(("download image", KDE, True), actions)
        self.assertIn(("download image", XFCE, True), actions)

    def test_failed_pull_logged(self):
        self.manager.fail.add(KDE)
        self.client("otto").post("/api/store/pull", json={"images": [KDE]}, headers=H)
        self.jobs.run_pending()
        entry = next(h for h in self.history.recent() if h["action"] == "download image")
        self.assertFalse(entry["ok"])
        self.assertIn("denied", entry["detail"])

    def test_pull_validation(self):
        client = self.client("otto")
        r = client.post("/api/store/pull", json={"images": ["evil/image:1"]}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Not in the App Store", r.json()["error"])
        self.assertEqual(client.post("/api/store/pull", json={"images": []}, headers=H).status_code, 400)
        self.assertEqual(client.post("/api/store/pull", json={"images": [KDE] * 51}, headers=H).status_code, 400)
        self.assertEqual(self.jobs.list(), [])

    def test_remove(self):
        self.manager.in_use.clear()
        client = self.client("otto")
        r = client.post("/api/store/remove", json={"image": LATEST}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.manager.removed, [LATEST])
        self.assertIn(("remove image", LATEST, True),
                      [(h["action"], h["target"], h["ok"]) for h in self.history.recent()])

    def test_remove_refused(self):
        client = self.client("otto")
        cases = [(LATEST, 400, "used by a container"), (KDE, 404, "not downloaded"),
                 ("evil/image:1", 400, "Not in the App Store")]
        for image, code, text in cases:
            r = client.post("/api/store/remove", json={"image": image}, headers=H)
            self.assertEqual(r.status_code, code, image)
            self.assertIn(text, r.json()["error"])
        self.manager.down.add(KDE)
        client.post("/api/store/pull", json={"images": [KDE]}, headers=H)
        r = client.post("/api/store/remove", json={"image": KDE}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("downloading", r.json()["error"])
        self.assertEqual(self.manager.removed, [])

    def test_docker_down(self):
        self.manager.catalog_error = ConnectionError("socket missing")
        r = self.client("vic").get("/api/store")
        self.assertEqual(r.status_code, 503)
        self.assertIn("socket missing", r.json()["error"])


CUSTOM = "vaultos-custom-dev:amd64-ubuntu-kde"


class ImageManager(FakeStoreManager):
    """Images with real-looking IDs, as list_images returns them."""

    def __init__(self, fail=()):
        super().__init__(in_use=[LATEST])
        self.down = {LATEST, KDE, CUSTOM}
        self.remove_fail = set(fail)

    def list_images(self):
        return [{"id": "sha256:" + format(n, "x") * 64, "tags": [r], "size": 5, "created": "",
                 "in_use": r in self.in_use} for n, r in enumerate(sorted(self.down), 10)]

    def remove_image(self, image):
        if image["tags"][0] in self.remove_fail:
            raise RuntimeError(f"Failed to remove {image['tags'][0]}: conflict")
        super().remove_image(image)


class TestImagesApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.users = UserStore(os.path.join(self.tmp.name, "web.json"), iterations=1000)
        self.users.set_password("admin", "correct horse")
        self.users.add("vic", "correct horse", "viewer")
        self.users.add("otto", "correct horse", "operator")
        self.manager = ImageManager()
        self.jobs = PullJobs(self.manager, autostart=False)
        self.history = HistoryLog(os.path.join(self.tmp.name, "h.jsonl"))
        self.app = create_app(self.manager, self.users, SessionManager(), self.history, jobs=self.jobs)

    def tearDown(self):
        self.tmp.cleanup()

    client = TestStoreApi.client

    def short(self, ref):
        return next(i["id"].split(":")[-1][:12] for i in self.manager.list_images() if ref in i["tags"])

    def test_remove_one(self):
        r = self.client("otto").post("/api/images/remove", json={"id": self.short(CUSTOM)}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"removed": [CUSTOM]})
        self.assertEqual(self.manager.removed, [CUSTOM])
        self.assertIn(("remove image", CUSTOM, True), [(h["action"], h["target"], h["ok"]) for h in self.history.recent()])

    def test_remove_refused(self):
        client = self.client("otto")
        r = client.post("/api/images/remove", json={"id": self.short(LATEST)}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("used by a container", r.json()["error"])
        self.assertEqual(client.post("/api/images/remove", json={"id": "f" * 12}, headers=H).status_code, 404)
        for bad in ("abc", "G" * 12, "a" * 64):
            self.assertEqual(client.post("/api/images/remove", json={"id": bad}, headers=H).status_code, 400, bad)
        self.jobs.add(KDE, "otto")
        r = client.post("/api/images/remove", json={"id": self.short(KDE)}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("downloading", r.json()["error"])
        self.assertEqual(self.manager.removed, [])

    def test_prune(self):
        self.jobs.add(KDE, "otto")      # Downloading: kept
        r = self.client("otto").post("/api/images/prune", headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"removed": [CUSTOM], "errors": []})
        self.assertEqual(self.manager.removed, [CUSTOM])   # In use and downloading kept
        entry = next(h for h in self.history.recent() if h["action"] == "remove unused images")
        self.assertEqual((entry["user"], entry["target"], entry["ok"]), ("otto", "1 tag(s)", True))

    def test_prune_partial_failure(self):
        self.manager.remove_fail = {KDE}
        r = self.client("admin").post("/api/images/prune", headers=H)
        self.assertEqual(r.json()["removed"], [CUSTOM])
        self.assertEqual(len(r.json()["errors"]), 1)
        entry = next(h for h in self.history.recent() if h["action"] == "remove unused images")
        self.assertFalse(entry["ok"])
        self.assertIn("conflict", entry["detail"])

    def test_permissions(self):
        client = self.client("vic")
        self.assertEqual(client.post("/api/images/prune", headers=H).status_code, 403)
        self.assertEqual(client.post("/api/images/remove", json={"id": self.short(CUSTOM)}, headers=H).status_code, 403)
        self.assertEqual(self.client("otto").post("/api/images/prune").status_code, 403)  # No CSRF header
        self.assertEqual(TestClient(self.app).post("/api/images/prune", headers=H).status_code, 401)
        self.assertEqual(self.manager.removed, [])


if __name__ == "__main__":
    unittest.main()
