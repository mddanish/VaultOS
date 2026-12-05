import asyncio
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.app import App  # noqa: E402
from textual.widgets import Checkbox, Input, Select  # noqa: E402

import docker_manager  # noqa: E402
from docker_manager import DockerManager, display_name, gpu_available, has_gpu  # noqa: E402
from templates import TemplateStore  # noqa: E402
from ui.modals import CreateContainerModal  # noqa: E402


class TestGpuWizard(unittest.TestCase):
    def run_wizard(self, steps, store=None):
        result = {}

        async def go():
            app = App()
            async with app.run_test(size=(140, 50)) as pilot:
                m = CreateContainerModal(store)
                await app.push_screen(m, lambda r: result.update(r or {}))
                await pilot.pause()
                m.query_one("#name", Input).value = "box"
                m.query_one("#port", Input).value = "4400"
                await steps(m, pilot)
                m.finish_creation()
                await pilot.pause()

        asyncio.run(go())
        return result

    def test_default_off(self):
        async def steps(m, pilot):
            pass
        self.assertIs(self.run_wizard(steps)["gpu"], False)

    def test_checked(self):
        async def steps(m, pilot):
            await pilot.click("#chk_gpu")
            await pilot.pause()
        self.assertIs(self.run_wizard(steps)["gpu"], True)

    def test_template_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            store = TemplateStore(os.path.join(d, "t.json"))
            store.save("fast", {"type": "default", "gpu": True})
            self.assertTrue(TemplateStore(os.path.join(d, "t.json")).get("fast")["gpu"])

            async def steps(m, pilot):
                m.query_one("#template_select", Select).value = "fast"
                await pilot.pause()
                self.assertTrue(m.query_one("#chk_gpu", Checkbox).value)

            self.assertIs(self.run_wizard(steps, store)["gpu"], True)


class TestGpuDisplay(unittest.TestCase):
    def c(self, labels):
        return SimpleNamespace(name="vaultos-a", labels=labels)

    def test_has_gpu(self):
        self.assertTrue(has_gpu(self.c({"vaultos.gpu": "true"})))
        self.assertFalse(has_gpu(self.c({})))
        self.assertFalse(has_gpu(self.c(None)))

    def test_display_name(self):
        self.assertEqual(display_name(self.c({})), "vaultos-a")
        self.assertEqual(display_name(self.c({"vaultos.gpu": "true"})), "vaultos-a (gpu)")
        self.assertEqual(display_name(self.c({"vaultos.hardened": "true"})), "vaultos-a (hardened)")
        self.assertEqual(display_name(self.c({"vaultos.hardened": "true", "vaultos.gpu": "true"})),
                         "vaultos-a (hardened, gpu)")

    def test_gpu_available(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(gpu_available(d))
            self.assertFalse(gpu_available(os.path.join(d, "missing")))


class TestGpuCreate(unittest.TestCase):
    def manager(self):
        dm = DockerManager.__new__(DockerManager)
        dm.client = mock.MagicMock()
        dm.client.containers.run.return_value = SimpleNamespace(id="cid")
        dm.expiry_store = mock.MagicMock()
        dm._ensure_image = mock.MagicMock()
        dm._get_architecture = lambda: "amd64"
        return dm

    def create(self, available, **config):
        dm = self.manager()
        with mock.patch.object(docker_manager, "is_port_free", return_value=True), \
                mock.patch.object(docker_manager, "gpu_available", return_value=available):
            dm.create_container({"name": "box", "port": 4400, "type": "default", **config})
        return dm.client.containers.run.call_args.kwargs

    def test_passes_dri(self):
        kwargs = self.create(True, gpu=True)
        self.assertEqual(kwargs["devices"], ["/dev/dri:/dev/dri"])
        self.assertEqual(kwargs["labels"]["vaultos.gpu"], "true")

    def test_off_by_default(self):
        kwargs = self.create(True)
        self.assertNotIn("devices", kwargs)
        self.assertNotIn("vaultos.gpu", kwargs["labels"])

    def test_missing_device_refused_before_pull(self):
        dm = self.manager()
        with mock.patch.object(docker_manager, "is_port_free", return_value=True), \
                mock.patch.object(docker_manager, "gpu_available", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "/dev/dri"):
                dm.create_container({"name": "box", "port": 4400, "type": "default", "gpu": True})
        dm._ensure_image.assert_not_called()
        dm.client.containers.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
