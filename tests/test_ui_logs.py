import asyncio
import os
import sys
import threading
import unittest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.app import App  # noqa: E402
from textual.widgets import Log  # noqa: E402

from ui.logs import LogViewerModal  # noqa: E402


class FakeStream:
    """Yields some chunks, then blocks like a followed log until closed."""
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = threading.Event()

    def __iter__(self):
        yield from self.chunks
        self.closed.wait(10)

    def close(self):
        self.closed.set()


class FakeManager:
    def __init__(self, stream=None, error=None):
        self.stream = stream
        self.error = error
        self.opened = []

    def open_log_stream(self, cid, tail=500):
        self.opened.append((cid, tail))
        if self.error:
            raise RuntimeError(self.error)
        return self.stream


def run(coro):
    return asyncio.run(coro)


class TestLogViewer(unittest.TestCase):

    def test_shows_lines_and_closes_stream(self):
        stream = FakeStream([b"line one\n", b"line t", b"wo\n", "\xff bad\n".encode("latin-1")])
        manager = FakeManager(stream)

        async def go():
            app = App()
            async with app.run_test() as pilot:
                modal = LogViewerModal(manager, "cid123", "vaultos-x")
                await app.push_screen(modal)
                await pilot.pause(0.3)
                lines = list(modal.query_one("#log_view", Log).lines)
                self.assertEqual(lines[:2], ["line one", "line two"])
                self.assertIn("� bad", lines[2])  # undecodable bytes replaced, no crash
                await pilot.press("escape")
                await pilot.pause(0.2)
                self.assertIsNot(app.screen, modal)
            self.assertTrue(stream.closed.is_set())
            self.assertEqual(manager.opened, [("cid123", 500)])

        run(go())

    def test_follow_toggle(self):
        manager = FakeManager(FakeStream([b"x\n"]))

        async def go():
            app = App()
            async with app.run_test() as pilot:
                modal = LogViewerModal(manager, "c", "n")
                await app.push_screen(modal)
                await pilot.pause(0.2)
                await pilot.press("f")
                self.assertFalse(modal.follow)
                self.assertFalse(modal.query_one("#log_view", Log).auto_scroll)
                await pilot.press("f")
                self.assertTrue(modal.follow)
                await pilot.press("escape")

        run(go())

    def test_error_is_shown(self):
        manager = FakeManager(error="No such container")

        async def go():
            app = App()
            async with app.run_test() as pilot:
                modal = LogViewerModal(manager, "c", "n")
                await app.push_screen(modal)
                await pilot.pause(0.3)
                text = "\n".join(modal.query_one("#log_view", Log).lines)
                self.assertIn("No such container", text)
                await pilot.press("escape")

        run(go())


if __name__ == "__main__":
    unittest.main()
