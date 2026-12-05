import asyncio
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.app import App  # noqa: E402
from textual.widgets import Checkbox, DataTable, Input, Select  # noqa: E402

import main  # noqa: E402
from docker_manager import is_hardened  # noqa: E402
from templates import TemplateStore  # noqa: E402
from ui.modals import CreateContainerModal  # noqa: E402


class TestHardenWizard(unittest.TestCase):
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
        self.assertIs(self.run_wizard(steps)["harden"], False)

    def test_checked(self):
        async def steps(m, pilot):
            await pilot.click("#chk_harden")
            await pilot.pause()
        self.assertIs(self.run_wizard(steps)["harden"], True)

    def test_template_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            store = TemplateStore(os.path.join(d, "t.json"))
            store.save("locked", {"type": "default", "harden": True})

            async def steps(m, pilot):
                m.query_one("#template_select", Select).value = "locked"
                await pilot.pause()
                self.assertTrue(m.query_one("#chk_harden", Checkbox).value)

            self.assertIs(self.run_wizard(steps, store)["harden"], True)


class TestHardenedDisplay(unittest.TestCase):
    def test_is_hardened(self):
        self.assertTrue(is_hardened(SimpleNamespace(labels={"vaultos.hardened": "true"})))
        self.assertFalse(is_hardened(SimpleNamespace(labels={})))
        self.assertFalse(is_hardened(SimpleNamespace(labels=None)))

    def test_name_column_marks_hardened(self):
        c = SimpleNamespace(
            id="cid1", short_id="cid1", name="vaultos-a", status="running",
            labels={"vaultos.hardened": "true"},
            attrs={"NetworkSettings": {"Ports": None}, "Config": {"Image": ""}},
        )

        class FakeManager:
            engine_version = api_version = "1"

            def get_and_prune_containers(self):
                return [c]

            def effective_expiry(self, _):
                return None

            def get_stats(self, _):
                return {}

            def get_system_info(self, _=None):
                return {"engine_version": "1", "api_version": "1", "total": 1, "running": 1,
                        "stopped": 0, "connected": True}

        cells = {}

        async def go():
            with mock.patch.object(main, "DockerManager", FakeManager):
                app = main.VaultOSApp()
                async with app.run_test(size=(140, 30)) as pilot:
                    await pilot.pause(0.5)
                    cells["name"] = app.query_one(DataTable).get_row_at(0)[2]

        asyncio.run(go())
        self.assertEqual(cells["name"], "vaultos-a (hardened)")


if __name__ == "__main__":
    unittest.main()
