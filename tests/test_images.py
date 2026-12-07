import asyncio
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.app import App  # noqa: E402
from textual.widgets import DataTable, Label  # noqa: E402

from docker_manager import DockerManager, is_vaultos_tag  # noqa: E402
from ui.images import ImagesModal  # noqa: E402
from ui.modals import ConfirmModal  # noqa: E402

GB = 1024 ** 3


def img(id_, tags, in_use, size=GB, created="2026-12-01T00:00:00Z"):
    return {"id": id_, "tags": tags, "size": size, "created": created, "in_use": in_use}


class FakeManager:
    def __init__(self, images, fail=None):
        self.images = images
        self.fail = fail or set()
        self.removed = []

    def list_images(self):
        return [dict(i) for i in self.images]

    def remove_image(self, image):
        if image["in_use"]:
            raise RuntimeError("in use")
        if image["id"] in self.fail:
            raise RuntimeError(f"Failed to remove {image['tags'][0]}: conflict")
        self.removed.append(image["id"])
        self.images = [i for i in self.images if i["id"] != image["id"]]

    def remove_unused_images(self):
        removed, errors = [], []
        for i in list(self.images):
            if not i["in_use"]:
                try:
                    self.remove_image(i)
                    removed += i["tags"]
                except RuntimeError as e:
                    errors.append(str(e))
        return removed, errors


class TestTags(unittest.TestCase):
    def test_is_vaultos_tag(self):
        self.assertTrue(is_vaultos_tag("lscr.io/linuxserver/webtop:latest"))
        self.assertTrue(is_vaultos_tag("lscr.io/linuxserver/kali-linux:latest"))
        self.assertTrue(is_vaultos_tag("vaultos-custom-dev:amd64-ubuntu-kde"))
        self.assertFalse(is_vaultos_tag("alpine:latest"))
        self.assertFalse(is_vaultos_tag("linuxserver/webtop:latest"))


class FakeImage(SimpleNamespace):
    pass


class TestManagerImages(unittest.TestCase):
    """DockerManager image logic against a fake Docker client."""

    def make(self):
        removed = []
        images = [
            FakeImage(id="sha:a", tags=["lscr.io/linuxserver/webtop:latest"], attrs={"Size": 3, "Created": "2026-01-02"}),
            FakeImage(id="sha:b", tags=["vaultos-custom-dev:latest", "mine:keep"], attrs={"Size": 4, "Created": "2026-01-03"}),
            FakeImage(id="sha:c", tags=["alpine:latest"], attrs={"Size": 1, "Created": "2026-01-04"}),
        ]
        containers = [SimpleNamespace(attrs={"ImageID": "sha:a"})]

        def remove(tag):
            removed.append(tag)

        client = SimpleNamespace(
            images=SimpleNamespace(list=lambda: images, remove=remove),
            containers=SimpleNamespace(list=lambda all, sparse: containers),
        )
        dm = DockerManager.__new__(DockerManager)
        dm.client = client
        return dm, removed

    def test_list(self):
        dm, _ = self.make()
        listed = dm.list_images()
        self.assertEqual([i["id"] for i in listed], ["sha:b", "sha:a"])  # newest first, alpine excluded
        self.assertEqual(listed[0]["tags"], ["vaultos-custom-dev:latest"])  # foreign tag not listed
        self.assertEqual([i["in_use"] for i in listed], [False, True])

    def test_remove_unused_only_own_tags(self):
        dm, removed = self.make()
        tags, errors = dm.remove_unused_images()
        self.assertEqual(removed, ["vaultos-custom-dev:latest"])  # 'mine:keep' untouched, in-use webtop kept
        self.assertEqual((tags, errors), (["vaultos-custom-dev:latest"], []))

    def test_remove_in_use_refused(self):
        dm, removed = self.make()
        with self.assertRaises(RuntimeError):
            dm.remove_image(dm.list_images()[1])
        self.assertEqual(removed, [])


class TestImagesModal(unittest.TestCase):
    def run_modal(self, manager, steps):
        async def go():
            app = App()
            async with app.run_test(size=(140, 40)) as pilot:
                modal = ImagesModal(manager)
                await app.push_screen(modal)
                await pilot.pause(0.3)
                await steps(app, modal, pilot)

        asyncio.run(go())

    def status(self, modal):
        return str(modal.query_one("#images_status", Label).render())

    def test_lists_images(self):
        manager = FakeManager([img("a", ["vaultos-custom-x:1"], False), img("b", ["lscr.io/linuxserver/webtop:latest"], True)])

        async def steps(app, modal, pilot):
            table = modal.query_one("#images_table", DataTable)
            self.assertEqual(table.row_count, 2)
            self.assertEqual(table.get_row_at(0)[3], "unused")
            self.assertEqual(table.get_row_at(1)[3], "in use")
            self.assertIn("2 images, 1 unused (1.0G)", self.status(modal))

        self.run_modal(manager, steps)

    def test_remove_selected_with_confirm(self):
        manager = FakeManager([img("a", ["vaultos-custom-x:1"], False), img("b", ["vaultos-custom-y:1"], False)])

        async def steps(app, modal, pilot):
            modal.query_one("#images_table", DataTable).move_cursor(row=1)
            await pilot.click("#btn_img_remove")
            await pilot.pause()
            self.assertIsInstance(app.screen, ConfirmModal)
            await pilot.click("#btn_confirm_no")
            await pilot.pause()
            self.assertEqual(manager.removed, [])
            await pilot.click("#btn_img_remove")
            await pilot.pause()
            await pilot.click("#btn_confirm_yes")
            await pilot.pause(0.5)
            self.assertEqual(manager.removed, ["b"])
            self.assertEqual(modal.query_one("#images_table", DataTable).row_count, 1)
            self.assertIn("Removed 1 tag(s).", self.status(modal))

        self.run_modal(manager, steps)

    def test_in_use_not_removed(self):
        manager = FakeManager([img("a", ["lscr.io/linuxserver/webtop:latest"], True)])

        async def steps(app, modal, pilot):
            await pilot.click("#btn_img_remove")
            await pilot.pause()
            self.assertIs(app.screen, modal)  # no confirm dialog
            self.assertEqual(manager.removed, [])

        self.run_modal(manager, steps)

    def test_remove_all_unused_reports_errors(self):
        manager = FakeManager(
            [img("a", ["vaultos-custom-x:1"], False), img("b", ["vaultos-custom-y:1"], False),
             img("c", ["lscr.io/linuxserver/webtop:latest"], True)],
            fail={"b"},
        )

        async def steps(app, modal, pilot):
            await pilot.click("#btn_img_prune")
            await pilot.pause()
            self.assertIsInstance(app.screen, ConfirmModal)
            await pilot.click("#btn_confirm_yes")
            await pilot.pause(0.5)
            self.assertEqual(manager.removed, ["a"])
            self.assertIn("1 failed", self.status(modal))
            self.assertEqual(modal.query_one("#images_table", DataTable).row_count, 2)

        self.run_modal(manager, steps)


if __name__ == "__main__":
    unittest.main()
