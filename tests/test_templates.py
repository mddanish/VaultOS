import asyncio
import json
import os
import sys
import tempfile
import unittest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.app import App  # noqa: E402
from textual.widgets import Button, Checkbox, Input, RadioButton, Select  # noqa: E402

from templates import TemplateStore, template_from_config, validate_template_name  # noqa: E402
from ui.modals import CreateContainerModal  # noqa: E402

FULL = {
    "name": "box", "port": "4001", "web_password": "secret123",
    "type": "persistent", "network": "host", "cpus": "1.5", "memory_gb": "2", "web_user": "me",
    "os": "ubuntu", "desktop": "kde", "volume": "/data/cfg", "advanced": True,
    "username": "dev", "homedir": "/data/home", "timer": "",
}


class TestTemplateStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "t", "templates.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_filter_fields(self):
        t = template_from_config(FULL)
        for secret in ("name", "port", "web_password", "timer"):
            self.assertNotIn(secret, t)
        self.assertEqual(t["desktop"], "kde")
        self.assertIs(t["advanced"], True)

    def test_save_get_delete_persist(self):
        store = TemplateStore(self.path)
        self.assertEqual(store.save("  Dev Box ", FULL), "Dev Box")
        store.save("alpha", {"type": "default"})
        reloaded = TemplateStore(self.path)
        self.assertEqual(reloaded.names(), ["alpha", "Dev Box"])
        self.assertEqual(reloaded.get("Dev Box")["os"], "ubuntu")
        with open(self.path) as f:
            self.assertNotIn("secret123", f.read())
        reloaded.delete("alpha")
        reloaded.delete("missing")  # no error
        self.assertEqual(TemplateStore(self.path).names(), ["Dev Box"])

    def test_get_returns_copy(self):
        store = TemplateStore(self.path)
        store.save("a", FULL)
        store.get("a")["os"] = "changed"
        self.assertEqual(store.get("a")["os"], "ubuntu")

    def test_invalid_names(self):
        for bad in ["", "   ", "-x", "a/b", "x" * 41, None]:
            with self.assertRaises(ValueError, msg=bad):
                validate_template_name(bad)

    def test_bad_file(self):
        os.makedirs(os.path.dirname(self.path))
        for content in ["not json", "[1, 2]", json.dumps({"ok": {"type": "default"}, "bad": 5})]:
            with open(self.path, "w") as f:
                f.write(content)
            names = TemplateStore(self.path).names()
            self.assertIn(names, ([], ["ok"]))


class TestWizardTemplates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TemplateStore(os.path.join(self.tmp.name, "templates.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def run_wizard(self, steps):
        result = {}

        async def go():
            app = App()
            async with app.run_test(size=(140, 50)) as pilot:
                modal = CreateContainerModal(self.store)
                await app.push_screen(modal, lambda r: result.update(r or {}))
                await pilot.pause()
                await steps(modal, pilot)

        asyncio.run(go())
        return result

    def test_apply_template_and_create(self):
        self.store.save("dev", FULL)

        async def steps(m, pilot):
            m.query_one("#template_select", Select).value = "dev"
            await pilot.pause()
            await pilot.pause()
            self.assertEqual(m.query_one("#cpus", Input).value, "1.5")
            self.assertEqual(m.query_one("#web_user", Input).value, "me")
            self.assertTrue(m.query_one("#mode-persistent", RadioButton).value)
            self.assertTrue(m.query_one("#net-host", RadioButton).value)
            self.assertEqual(m.query_one("#os_select", Select).value, "ubuntu")
            self.assertEqual(m.query_one("#desktop_select", Select).value, "kde")
            self.assertTrue(m.query_one("#chk_advanced", Checkbox).value)
            self.assertFalse(m.query_one("#btn_tpl_delete", Button).disabled)
            m.query_one("#name", Input).value = "box2"
            m.query_one("#port", Input).value = "4100"
            # Passwords are never stored, so a template with a login user needs one again
            self.assertEqual(m.query_one("#web_password", Input).value, "")
            self.assertFalse(m.validate_current_step())
            m.query_one("#web_password", Input).value = "longenough"
            for _ in range(2):
                self.assertTrue(m.validate_current_step())
                m.on_next()
                await pilot.pause()
            self.assertEqual(m.current_step, 3)
            self.assertTrue(m.validate_current_step())
            m.finish_creation()
            await pilot.pause()

        r = self.run_wizard(steps)
        expected = {"name": "box2", "port": "4100", "type": "persistent", "network": "host", "cpus": "1.5",
                    "memory_gb": "2", "web_user": "me", "os": "ubuntu", "desktop": "kde",
                    "volume": "/data/cfg", "advanced": True, "username": "dev", "homedir": "/data/home"}
        for k, v in expected.items():
            self.assertEqual(r.get(k), v, k)

    def test_same_os_template_still_sets_desktop(self):
        self.store.save("a", {"type": "ephemeral", "os": "fedora", "desktop": "i3", "timer": "1h"})
        self.store.save("b", {"type": "ephemeral", "os": "fedora", "desktop": "mate", "timer": "2h"})

        async def steps(m, pilot):
            m.query_one("#template_select", Select).value = "a"
            await pilot.pause()
            await pilot.pause()
            self.assertEqual(m.query_one("#desktop_select", Select).value, "i3")
            m.query_one("#template_select", Select).value = "b"
            await pilot.pause()
            await pilot.pause()
            self.assertEqual(m.query_one("#desktop_select", Select).value, "mate")
            self.assertEqual(m.query_one("#timer", Input).value, "2h")

        self.run_wizard(steps)

    def test_save_as_template(self):
        async def steps(m, pilot):
            m.query_one("#name", Input).value = "quick"
            m.query_one("#port", Input).value = "4200"
            m.query_one("#web_password", Input).value = "longenough"
            m.query_one("#template_save_name", Input).value = "quick one"
            self.assertTrue(m.validate_current_step())
            m.finish_creation()
            await pilot.pause()

        r = self.run_wizard(steps)
        self.assertEqual(r["name"], "quick")
        self.assertEqual(self.store.names(), ["quick one"])
        saved = self.store.get("quick one")
        self.assertEqual(saved["type"], "default")
        self.assertNotIn("web_password", saved)
        self.assertNotIn("port", saved)

    def test_invalid_save_name_blocks(self):
        async def steps(m, pilot):
            m.query_one("#name", Input).value = "x"
            m.query_one("#port", Input).value = "4200"
            m.query_one("#template_save_name", Input).value = "bad/name"
            self.assertFalse(m.validate_current_step())

        self.run_wizard(steps)

    def test_delete_template(self):
        self.store.save("gone", {"type": "default"})

        async def steps(m, pilot):
            m.query_one("#template_select", Select).value = "gone"
            await pilot.pause()
            await pilot.click("#btn_tpl_delete")
            await pilot.pause()
            self.assertEqual(self.store.names(), [])
            self.assertTrue(m.query_one("#template_select", Select).is_blank())
            self.assertTrue(m.query_one("#btn_tpl_delete", Button).disabled)

        self.run_wizard(steps)

    def test_without_store(self):
        async def steps(m, pilot):
            self.assertEqual(len(m.query("#template_select")), 0)
            m.query_one("#name", Input).value = "x"
            m.query_one("#port", Input).value = "4200"
            self.assertTrue(m.validate_current_step())

        result = {}

        async def go():
            app = App()
            async with app.run_test(size=(140, 50)) as pilot:
                modal = CreateContainerModal()
                await app.push_screen(modal, lambda r: result.update(r or {}))
                await pilot.pause()
                await steps(modal, pilot)

        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
