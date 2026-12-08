import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.app import App  # noqa: E402
from textual.widgets import Checkbox, Input, Label, RadioButton, Select  # noqa: E402

import docker_manager  # noqa: E402
from config import (  # noqa: E402
    APP_GROUPS, catalog_entries, format_desktop_label, format_os_label, image_ref_for, is_app_group,
    parse_os_desktop_from_tag,
)
from docker_manager import DockerManager, is_vaultos_tag  # noqa: E402
from ui.modals import CreateContainerModal  # noqa: E402

RECOMMENDED = {
    "firefox", "chromium", "brave", "librewolf", "ungoogled-chromium", "zen",
    "vscodium", "vscode", "github-desktop", "gitqlient", "sqlitebrowser",
    "wireshark", "remmina", "keepassxc", "libreoffice", "thunderbird", "obsidian",
}


class TestAppConfig(unittest.TestCase):
    def test_recommended_set(self):
        self.assertEqual({a for apps in APP_GROUPS.values() for a in apps}, RECOMMENDED)

    def test_image_refs_round_trip(self):
        for group, apps in APP_GROUPS.items():
            for app in apps:
                ref = image_ref_for(group, app, "arm64v8")
                self.assertEqual(ref, f"lscr.io/linuxserver/{app}:latest")
                self.assertEqual(parse_os_desktop_from_tag(ref), (group, app))
                self.assertTrue(is_vaultos_tag(ref))
                self.assertIn((group, app, ref), catalog_entries("amd64"))

    def test_other_linuxserver_images_not_ours(self):
        self.assertFalse(is_vaultos_tag("lscr.io/linuxserver/plex:latest"))
        self.assertEqual(parse_os_desktop_from_tag("lscr.io/linuxserver/plex:latest"), ("N/A", "N/A"))
        self.assertTrue(is_vaultos_tag("lscr.io/linuxserver/webtop:latest"))

    def test_labels(self):
        self.assertTrue(is_app_group("browser"))
        self.assertFalse(is_app_group("kali"))
        self.assertEqual(format_os_label("developer"), "Developer")
        self.assertEqual(format_desktop_label("vscodium"), "VSCodium")
        self.assertEqual(format_desktop_label("sqlitebrowser"), "SQLite Browser")
        self.assertEqual(format_desktop_label("kde"), "KDE")

    def test_labels_fit_tui_columns(self):
        import main
        width = next(w for _, key, w in main.COLUMNS if key == "desktop")
        for apps in APP_GROUPS.values():
            for app in apps:
                self.assertLessEqual(len(format_desktop_label(app)), width, app)


class TestAppCreate(unittest.TestCase):
    def manager(self):
        dm = DockerManager.__new__(DockerManager)
        dm.client = mock.MagicMock()
        dm.client.containers.run.return_value = SimpleNamespace(id="cid")
        dm.expiry_store = mock.MagicMock()
        dm._ensure_image = mock.MagicMock()
        dm.build_custom_image = mock.MagicMock()
        dm._get_architecture = lambda: "amd64"
        return dm

    def create(self, dm, **config):
        with mock.patch.object(docker_manager, "is_port_free", return_value=True):
            dm.create_container({"name": "box", "port": 4400, **config})
        call = dm.client.containers.run.call_args
        return {**call.kwargs, "image": call.args[0]}

    def test_app_container(self):
        dm = self.manager()
        kwargs = self.create(dm, type="persistent", os="browser", desktop="firefox", volume="/data/ff", harden=True)
        self.assertEqual(kwargs["image"], "lscr.io/linuxserver/firefox:latest")
        self.assertEqual((kwargs["labels"]["vaultos.os"], kwargs["labels"]["vaultos.desktop"]), ("browser", "firefox"))
        self.assertEqual(kwargs["ports"], {"3001/tcp": 4400})
        self.assertEqual(kwargs["volumes"], {"/data/ff": {"bind": "/config", "mode": "rw"}})
        self.assertEqual(kwargs["environment"]["HARDEN_DESKTOP"], "true")

    def test_custom_user_refused_for_apps(self):
        dm = self.manager()
        with mock.patch.object(docker_manager, "is_port_free", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "desktops, not apps"):
                dm.create_container({"name": "box", "port": 4400, "type": "persistent", "os": "office",
                                     "desktop": "libreoffice", "volume": "/v", "advanced": True,
                                     "username": "mario", "homedir": "/h"})
        dm._ensure_image.assert_not_called()
        dm.build_custom_image.assert_not_called()


class TestAppWizard(unittest.TestCase):
    def test_app_selection(self):
        result, seen = {}, {}

        async def go():
            app = App()
            async with app.run_test(size=(140, 50)) as pilot:
                m = CreateContainerModal(None)
                await app.push_screen(m, lambda r: result.update(r or {}))
                await pilot.pause()
                m.query_one("#name", Input).value = "box"
                m.query_one("#port", Input).value = "4400"
                m.query_one("#mode-persistent", RadioButton).value = True
                await pilot.pause()
                m.query_one("#chk_advanced", Checkbox).value = True
                m.query_one("#os_select", Select).value = "developer"
                await pilot.pause()
                seen["label"] = str(m.query_one("#desktop_label", Label).render())
                seen["advanced"] = (m.query_one("#chk_advanced", Checkbox).value,
                                    m.query_one("#chk_advanced", Checkbox).disabled)
                m.query_one("#desktop_select", Select).value = "vscodium"
                m.query_one("#volume_path", Input).value = "/data/code"
                await pilot.pause()
                m.finish_creation()
                await pilot.pause()

        asyncio.run(go())
        self.assertEqual(seen["label"], "App:")
        self.assertEqual(seen["advanced"], (False, True))
        self.assertEqual((result["os"], result["desktop"]), ("developer", "vscodium"))
        self.assertFalse(result.get("advanced"))


if __name__ == "__main__":
    unittest.main()
