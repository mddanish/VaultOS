import asyncio
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from docker.errors import NotFound  # noqa: E402
from textual.app import App  # noqa: E402
from textual.widgets import (  # noqa: E402
    Button, DataTable, Input, Label, ProgressBar, RadioButton, Select, Tab, TabbedContent, Tabs,
)

import docker_manager  # noqa: E402
from config import catalog_entries, validate_image_ref  # noqa: E402
from docker_manager import DockerManager, get_os_desktop  # noqa: E402
from templates import TemplateStore  # noqa: E402
from ui.images import ImagesModal  # noqa: E402
from ui.modals import CreateContainerModal  # noqa: E402

LATEST = "lscr.io/linuxserver/webtop:latest"


class TestImageRef(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(validate_image_ref(" lscr.io/linuxserver/webtop:ubuntu-kde "),
                         "lscr.io/linuxserver/webtop:ubuntu-kde")
        self.assertEqual(validate_image_ref("ubuntu"), "ubuntu:latest")
        self.assertEqual(validate_image_ref("localhost:5000/team/desk"), "localhost:5000/team/desk:latest")
        self.assertEqual(validate_image_ref("ghcr.io/a-b/c_d:1.0"), "ghcr.io/a-b/c_d:1.0")

    def test_invalid(self):
        for bad in ["", None, "Ubuntu", "a b", "x;rm -rf /", "x@sha256:abc", ":tag", "a/:b", "-x", "a" * 256]:
            with self.assertRaises(ValueError, msg=bad):
                validate_image_ref(bad)

    def test_catalog_entries(self):
        entries = catalog_entries("amd64")
        self.assertEqual(len(entries), 38)  # 21 desktops + 17 apps
        self.assertIn(("alpine", "xfce", LATEST), entries)
        self.assertEqual(entries[20], ("kali", "xfce", "lscr.io/linuxserver/kali-linux:latest"))
        self.assertEqual(entries[-1], ("office", "obsidian", "lscr.io/linuxserver/obsidian:latest"))
        self.assertIn(("kali", "xfce", "lscr.io/linuxserver/kali-linux:latest"), catalog_entries("arm64v8"))
        self.assertIn(("ubuntu", "kde", "lscr.io/linuxserver/webtop:amd64-ubuntu-kde"), entries)


class FakeImages:
    """images.list/get/pull against an in-memory {tag: id} map."""

    def __init__(self, tags):
        self.tags = dict(tags)

    def list(self):
        by_id = {}
        for tag, id_ in self.tags.items():
            by_id.setdefault(id_, []).append(tag)
        return [SimpleNamespace(id=i, tags=t, attrs={"Size": 5}) for i, t in by_id.items()]

    def get(self, ref):
        if ref not in self.tags:
            raise NotFound("missing")
        return SimpleNamespace(id=self.tags[ref])


class TestManagerStore(unittest.TestCase):
    def make(self, tags, used=()):
        dm = DockerManager.__new__(DockerManager)
        images = FakeImages(tags)
        dm.client = SimpleNamespace(
            images=images,
            containers=SimpleNamespace(list=lambda all, sparse: [SimpleNamespace(attrs={"ImageID": u}) for u in used]),
        )
        dm._get_architecture = lambda: "amd64"
        return dm, images

    def test_catalog(self):
        dm, _ = self.make({LATEST: "sha:a", "lscr.io/linuxserver/webtop:amd64-arch-kde": "sha:b"}, used=["sha:a"])
        by_image = {e["image"]: e for e in dm.catalog()}
        self.assertEqual(len(by_image), 38)
        self.assertTrue(by_image[LATEST]["downloaded"] and by_image[LATEST]["in_use"])
        kde = by_image["lscr.io/linuxserver/webtop:amd64-arch-kde"]
        self.assertEqual((kde["downloaded"], kde["in_use"], kde["size"]), (True, False, 5))
        self.assertFalse(by_image["lscr.io/linuxserver/webtop:amd64-ubuntu-i3"]["downloaded"])

    def pull(self, dm, images, ref, new_id):
        def fake_pull(name, callback, percent=None):
            callback("Pulling")
            images.tags[name] = new_id
        dm._pull_with_progress = fake_pull
        messages = []
        return dm.pull_image(ref, messages.append), messages

    def test_pull_outcomes(self):
        dm, images = self.make({LATEST: "sha:a"})
        self.assertEqual(self.pull(dm, images, LATEST, "sha:a"), ("up to date", ["Pulling"]))
        self.assertEqual(self.pull(dm, images, LATEST, "sha:new")[0], "updated")
        self.assertEqual(self.pull(dm, images, "lscr.io/linuxserver/webtop:amd64-arch-kde", "sha:k")[0], "downloaded")

    def test_pull_failure(self):
        dm, _ = self.make({})

        def broken(name, callback, percent=None):
            raise RuntimeError("manifest unknown")
        dm._pull_with_progress = broken
        with self.assertRaisesRegex(RuntimeError, "manifest unknown"):
            dm.pull_image("example/none:1")


class TestCustomImageCreate(unittest.TestCase):
    def create(self, **config):
        dm = DockerManager.__new__(DockerManager)
        dm.client = mock.MagicMock()
        dm.client.containers.run.return_value = SimpleNamespace(id="cid")
        dm.expiry_store = mock.MagicMock()
        dm._ensure_image = mock.MagicMock()
        dm.build_custom_image = mock.MagicMock(return_value="vaultos-custom-dev:x")
        dm._get_architecture = lambda: "amd64"
        with mock.patch.object(docker_manager, "is_port_free", return_value=True):
            dm.create_container({"name": "box", "port": 4400, **config})
        return dm, dm.client.containers.run.call_args

    def test_custom_image_used(self):
        dm, call = self.create(type="ephemeral", timer="1h", image="ghcr.io/me/desk")
        self.assertEqual(call.args[0], "ghcr.io/me/desk:latest")
        dm._ensure_image.assert_called_once_with("ghcr.io/me/desk:latest", None, None)
        self.assertEqual((call.kwargs["labels"]["vaultos.os"], call.kwargs["labels"]["vaultos.desktop"]),
                         ("custom", "custom"))

    def test_kali_image(self):
        dm, call = self.create(type="ephemeral", timer="1h", os="kali", desktop="xfce")
        self.assertEqual(call.args[0], "lscr.io/linuxserver/kali-linux:latest")
        dm._ensure_image.assert_called_once_with("lscr.io/linuxserver/kali-linux:latest", None, None)
        self.assertEqual((call.kwargs["labels"]["vaultos.os"], call.kwargs["labels"]["vaultos.desktop"]),
                         ("kali", "xfce"))

    def test_kali_with_user_build(self):
        dm, call = self.create(type="persistent", os="kali", desktop="xfce", advanced=True, username="dev")
        base, tag, user = dm.build_custom_image.call_args.args[:3]
        self.assertEqual((base, tag, user), ("lscr.io/linuxserver/kali-linux:latest", "amd64-kali-xfce", "dev"))

    def test_custom_image_with_user_build(self):
        dm, call = self.create(type="persistent", image="ghcr.io/me/desk:2", advanced=True, username="dev")
        base, tag, user = dm.build_custom_image.call_args.args[:3]
        self.assertEqual((base, user), ("ghcr.io/me/desk:2", "dev"))
        self.assertRegex(tag, r"^custom-[0-9a-f]{12}$")
        self.assertEqual(call.args[0], "vaultos-custom-dev:x")

    def test_default_mode_ignores_image(self):
        _, call = self.create(type="default", image="ghcr.io/me/desk")
        self.assertEqual(call.args[0], LATEST)

    def test_invalid_image_refused(self):
        with self.assertRaisesRegex(RuntimeError, "Image"):
            self.create(type="persistent", image="Bad Image")

    def test_display_labels(self):
        c = SimpleNamespace(labels={"vaultos.os": "custom", "vaultos.desktop": "custom"}, attrs={})
        self.assertEqual(get_os_desktop(c), ("custom", "custom"))


class TestWizardCustomImage(unittest.TestCase):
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
                m.query_one("#mode-persistent", RadioButton).value = True
                await pilot.pause()
                self.assertTrue(m.validate_current_step())
                m.current_step = 2
                m.refresh_ui()
                await pilot.pause()
                m.query_one("#volume_path", Input).value = tempfile.gettempdir()
                result["valid"] = await steps(m, pilot)
                if result["valid"]:
                    m.finish_creation()
                    await pilot.pause()

        asyncio.run(go())
        return result

    def test_custom_image_replaces_os(self):
        async def steps(m, pilot):
            m.query_one("#custom_image", Input).value = "ghcr.io/me/desk"
            return m.validate_current_step()
        r = self.run_wizard(steps)
        self.assertTrue(r["valid"])
        self.assertEqual(r["image"], "ghcr.io/me/desk:latest")
        self.assertNotIn("os", r)

    def test_invalid_custom_image_blocks(self):
        async def steps(m, pilot):
            m.query_one("#custom_image", Input).value = "Bad Image"
            return m.validate_current_step()
        self.assertFalse(self.run_wizard(steps)["valid"])

    def test_os_still_required_without_image(self):
        async def steps(m, pilot):
            return m.validate_current_step()
        self.assertFalse(self.run_wizard(steps)["valid"])

    def test_template_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            store = TemplateStore(os.path.join(d, "t.json"))
            store.save("mine", {"type": "persistent", "image": "ghcr.io/me/desk:2"})

            async def steps(m, pilot):
                m.query_one("#template_select", Select).value = "mine"
                await pilot.pause()
                self.assertEqual(m.query_one("#custom_image", Input).value, "ghcr.io/me/desk:2")
                return m.validate_current_step()

            self.assertEqual(self.run_wizard(steps, store)["image"], "ghcr.io/me/desk:2")


KDE = "lscr.io/linuxserver/webtop:amd64-alpine-kde"


class FakeStoreManager:
    def __init__(self, fail=(), updates=None, in_use=()):
        self.entries = [
            {"os": o, "desktop": d, "image": r, "downloaded": r == LATEST, "size": 5, "in_use": r in in_use}
            for o, d, r in catalog_entries("amd64")
        ]
        self.pulled = []
        self.removed = []
        self.checked = []
        self.percents = []
        self.fail = set(fail)
        self.update_result = updates if updates is not None else {LATEST: True}

    def list_images(self):
        return [{"id": "sha256:" + e["image"], "tags": [e["image"]], "size": 5, "created": "",
                 "in_use": e["in_use"]} for e in self.entries if e["downloaded"]]

    def catalog(self):
        return [dict(e) for e in self.entries]

    def check_updates(self, refs):
        self.checked.append(list(refs))
        return {r: self.update_result.get(r, False) for r in refs}

    def pull_image(self, ref, progress_callback=None, percent_callback=None):
        if ref in self.fail:
            raise RuntimeError(f"Failed to download {ref}: denied")
        progress_callback("Downloading")
        for p in (10, 55, 100):
            percent_callback(p)
            self.percents.append(p)
        self.pulled.append(ref)
        entry = next(e for e in self.entries if e["image"] == ref)
        was = entry["downloaded"]
        entry["downloaded"] = True
        return "updated" if was else "downloaded"

    def remove_image(self, image):
        self.removed.append(image["tags"][0])
        for e in self.entries:
            if e["image"] in image["tags"]:
                e["downloaded"] = False


class TestStoreTab(unittest.TestCase):
    def run_store(self, manager, steps):
        async def go():
            app = App()
            async with app.run_test(size=(140, 40)) as pilot:
                modal = ImagesModal(manager)
                await app.push_screen(modal)
                await pilot.pause(0.3)
                modal.query_one("#images_tabs", TabbedContent).active = "tab_store"
                await self.wait_idle(modal, pilot)
                await steps(modal, pilot)

        asyncio.run(go())

    def status(self, modal):
        return str(modal.query_one("#store_status", Label).render())

    def rows(self, modal):
        table = modal.query_one("#store_table", DataTable)
        return [table.get_row_at(i) for i in range(table.row_count)]

    def tab_label(self, modal, tab):
        return str(modal.query_one("#store_filter", Tabs).query_one(f"#{tab}", Tab).label)

    async def show(self, modal, pilot, tab):
        modal.query_one("#store_filter", Tabs).active = tab
        await pilot.pause(0.2)

    async def wait_idle(self, modal, pilot):
        await pilot.pause(0.1)
        for _ in range(50):
            if not modal.busy:
                return
            await pilot.pause(0.1)

    def test_downloaded_tab_and_update_check(self):
        manager = FakeStoreManager()

        async def steps(modal, pilot):
            self.assertEqual(manager.checked, [[LATEST]])
            self.assertEqual(self.rows(modal), [["Alpine", "Xfce", LATEST, "5B · update available"]])
            self.assertEqual(self.tab_label(modal, "downloaded"), "Downloaded (1)")
            self.assertEqual(self.tab_label(modal, "available"), "Available (37)")
            self.assertEqual(self.tab_label(modal, "updates"), "Updates (1)")
            self.assertIn("38 desktops, 1 downloaded, 1 with updates.", self.status(modal))
            self.assertNotIn("never", str(modal.query_one("#store_checked", Label).render()))
        self.run_store(manager, steps)

    def test_available_tab(self):
        async def steps(modal, pilot):
            await self.show(modal, pilot, "available")
            rows = self.rows(modal)
            self.assertEqual(len(rows), 37)
            self.assertIn(["Kali Linux", "Xfce", "lscr.io/linuxserver/kali-linux:latest"], [r[:3] for r in rows])
            self.assertEqual(rows[-1][:3], ["Office", "Obsidian", "lscr.io/linuxserver/obsidian:latest"])
            self.assertEqual(rows[0][:2], ["Alpine", "I3"])
            self.assertEqual(rows[0][3], "not downloaded")
            self.assertEqual(str(modal.query_one("#btn_store_pull", Button).label), "Download")
        self.run_store(FakeStoreManager(), steps)

    def test_download_with_percent(self):
        manager = FakeStoreManager()

        async def steps(modal, pilot):
            await self.show(modal, pilot, "available")
            modal.query_one("#store_table", DataTable).move_cursor(row=1)
            await pilot.click("#btn_store_pull")
            await self.wait_idle(modal, pilot)
            self.assertEqual(manager.pulled, [KDE])
            self.assertEqual(manager.percents, [10, 55, 100])
            self.assertIn("amd64-alpine-kde downloaded", self.status(modal))
            self.assertIn("2 downloaded", self.status(modal))
            self.assertEqual(self.tab_label(modal, "available"), "Available (36)")
            self.assertTrue(modal.query_one("#store_progress_row").has_class("hidden"))
        self.run_store(manager, steps)

    def test_progress_bar_shows_percent(self):
        async def steps(modal, pilot):
            modal._show_progress("kde: Downloading", 42)
            await pilot.pause(0.1)
            self.assertFalse(modal.query_one("#store_progress_row").has_class("hidden"))
            self.assertEqual(modal.query_one("#store_progress", ProgressBar).percentage, 0.42)
        self.run_store(FakeStoreManager(), steps)

    def test_update_all_only_updates(self):
        manager = FakeStoreManager(updates={})
        manager.entries[1]["downloaded"] = True  # alpine-i3: downloaded, up to date
        manager.update_result = {LATEST: True}

        async def steps(modal, pilot):
            await pilot.click("#btn_store_update_all")
            await self.wait_idle(modal, pilot)
            self.assertEqual(manager.pulled, [LATEST])
            self.assertIn("Re-create containers", self.status(modal))
            self.assertEqual(self.tab_label(modal, "updates"), "Updates (0)")
        self.run_store(manager, steps)

    def test_update_all_without_updates(self):
        manager = FakeStoreManager(updates={})

        async def steps(modal, pilot):
            await pilot.click("#btn_store_update_all")
            await self.wait_idle(modal, pilot)
            self.assertEqual(manager.pulled, [])
            self.assertIn("up to date", self.rows(modal)[0][3])
        self.run_store(manager, steps)

    def test_check_updates_button(self):
        manager = FakeStoreManager(updates={})

        async def steps(modal, pilot):
            manager.update_result = {LATEST: True}
            await pilot.click("#btn_store_check")
            await self.wait_idle(modal, pilot)
            self.assertEqual(len(manager.checked), 2)
            self.assertIn("Update check done.", self.status(modal))
            self.assertEqual(self.tab_label(modal, "updates"), "Updates (1)")
        self.run_store(manager, steps)

    def test_failure_reported(self):
        manager = FakeStoreManager(fail=[LATEST])

        async def steps(modal, pilot):
            await pilot.click("#btn_store_update_all")
            await self.wait_idle(modal, pilot)
            self.assertIn("1 failed: Failed to download", self.status(modal))
        self.run_store(manager, steps)

    def test_remove(self):
        manager = FakeStoreManager()

        async def steps(modal, pilot):
            await pilot.click("#btn_store_remove")
            await pilot.pause(0.3)
            await pilot.click("#btn_confirm_yes")
            await self.wait_idle(modal, pilot)
            self.assertEqual(manager.removed, [LATEST])
            self.assertIn("Removed", self.status(modal))
            self.assertEqual(self.tab_label(modal, "downloaded"), "Downloaded (0)")
        self.run_store(manager, steps)

    def test_remove_in_use_refused(self):
        manager = FakeStoreManager(in_use=[LATEST])

        async def steps(modal, pilot):
            await pilot.click("#btn_store_remove")
            await self.wait_idle(modal, pilot)
            self.assertEqual(manager.removed, [])
            self.assertIn("in use", self.rows(modal)[0][3])
        self.run_store(manager, steps)


if __name__ == "__main__":
    unittest.main()
