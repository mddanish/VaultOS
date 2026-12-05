import os
import sys
import tempfile
import unittest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import format_bytes, validate_cpus, validate_memory_gb, validate_web_login  # noqa: E402
from docker_manager import compute_stats, has_persistent_data  # noqa: E402
from expiry_store import ExpiryStore  # noqa: E402
from main import format_cpu, format_mem  # noqa: E402


class TestResourceValidation(unittest.TestCase):
    def test_cpus(self):
        self.assertEqual(validate_cpus("2", 8), 2.0)
        self.assertEqual(validate_cpus("0.5", 8), 0.5)
        for bad in ["0", "-1", "abc", None, "9"]:
            with self.assertRaises(ValueError, msg=bad):
                validate_cpus(bad, 8)

    def test_memory(self):
        self.assertEqual(validate_memory_gb("1"), 1.0)
        self.assertEqual(validate_memory_gb("0.5"), 0.5)
        for bad in ["0.4", "0", "x", None]:
            with self.assertRaises(ValueError, msg=bad):
                validate_memory_gb(bad)


class TestWebLogin(unittest.TestCase):
    def test_none(self):
        self.assertEqual(validate_web_login("", ""), ("", ""))

    def test_password_only(self):
        self.assertEqual(validate_web_login("", "longenough"), ("", "longenough"))

    def test_user_and_password(self):
        self.assertEqual(validate_web_login(" me ", "longenough"), ("me", "longenough"))

    def test_rejected(self):
        for user, pw in [("me", ""), ("me", "short"), ("bad user", "longenough"), ("a:b", "longenough")]:
            with self.assertRaises(ValueError, msg=(user, pw)):
                validate_web_login(user, pw)


class TestStats(unittest.TestCase):
    def sample(self, **mem_stats):
        return {
            "cpu_stats": {"cpu_usage": {"total_usage": 300}, "system_cpu_usage": 2000, "online_cpus": 4},
            "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
            "memory_stats": {"usage": 1000, "limit": 4000, "stats": mem_stats},
        }

    def test_compute_v2(self):
        cpu, used, limit = compute_stats(self.sample(inactive_file=200))
        self.assertAlmostEqual(cpu, 80.0)
        self.assertEqual((used, limit), (800, 4000))

    def test_compute_v1(self):
        _, used, _ = compute_stats(self.sample(total_inactive_file=300))
        self.assertEqual(used, 700)

    def test_compute_missing(self):
        self.assertIsNone(compute_stats({}))
        self.assertIsNone(compute_stats({"cpu_stats": {}, "memory_stats": {}}))

    def test_format(self):
        self.assertEqual(format_cpu(None), "-")
        self.assertEqual(format_cpu((12.345, 0, 0)), "12.3%")
        self.assertEqual(format_mem((0, 512 * 1024 ** 2, 1024 ** 3)), "512.0M/1.0G")
        self.assertEqual(format_mem(None), "-")
        self.assertEqual(format_bytes(100), "100B")
        self.assertEqual(format_bytes(1536), "1.5K")


class TestPersistentDetection(unittest.TestCase):
    def test_bind(self):
        from types import SimpleNamespace
        self.assertTrue(has_persistent_data(SimpleNamespace(attrs={"Mounts": [{"Type": "bind"}]})))
        self.assertFalse(has_persistent_data(SimpleNamespace(attrs={"Mounts": [{"Type": "volume"}]})))
        self.assertFalse(has_persistent_data(SimpleNamespace(attrs={})))


class TestExpiryStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "sub", "expiry.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_label_used_without_override(self):
        store = ExpiryStore(self.path)
        self.assertEqual(store.effective("a", "100.5"), 100.5)
        self.assertIsNone(store.effective("a", None))
        self.assertIsNone(store.effective("a", "bad"))

    def test_override_and_persist(self):
        store = ExpiryStore(self.path)
        store.set("a", 500.0)
        store.set("b", None)
        reloaded = ExpiryStore(self.path)
        self.assertEqual(reloaded.effective("a", "100"), 500.0)
        self.assertIsNone(reloaded.effective("b", "100"))  # never expires

    def test_forget(self):
        store = ExpiryStore(self.path)
        store.set("a", 1.0)
        store.forget({"a"})
        self.assertEqual(ExpiryStore(self.path).effective("a", "7"), 7.0)

    def test_corrupt_file(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as f:
            f.write("not json")
        self.assertEqual(ExpiryStore(self.path).known_ids(), set())


if __name__ == "__main__":
    unittest.main()
