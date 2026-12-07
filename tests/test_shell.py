import asyncio
import os
import queue
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402
from docker_manager import SHELL_SCRIPT, SHELL_TERM, DockerManager, ShellSession, get_shell_user  # noqa: E402
from ui.shell import ShellModal, ShellScreen, TerminalView, char_style, key_to_bytes  # noqa: E402


class TestShellUser(unittest.TestCase):
    def test_user_from_label(self):
        self.assertEqual(get_shell_user(SimpleNamespace(labels={"vaultos.user": "dev"})), "dev")
        self.assertEqual(get_shell_user(SimpleNamespace(labels={})), "abc")
        self.assertEqual(get_shell_user(SimpleNamespace(labels=None)), "abc")


class TestOpenShell(unittest.TestCase):
    def make(self):
        dm = DockerManager.__new__(DockerManager)
        api = mock.MagicMock()
        api.exec_create.return_value = {"Id": "exec1"}
        raw = mock.MagicMock()
        api.exec_start.return_value = SimpleNamespace(_sock=raw, close=mock.MagicMock())
        dm.client = SimpleNamespace(api=api)
        return dm, api, raw

    def test_as_user(self):
        dm, api, raw = self.make()
        session = dm.open_shell("cid1", "dev")
        api.exec_create.assert_called_once_with(
            "cid1", ["sh", "-c", SHELL_SCRIPT], stdin=True, tty=True, user="dev", environment={"TERM": SHELL_TERM},
        )
        api.exec_start.assert_called_once_with("exec1", tty=True, socket=True)
        self.assertIs(session._raw, raw)

    def test_as_root(self):
        dm, api, _ = self.make()
        dm.open_shell("cid1")
        self.assertEqual(api.exec_create.call_args.kwargs["user"], "")

    def test_session_io(self):
        dm, api, raw = self.make()
        raw.recv.return_value = b"out"
        api.exec_inspect.return_value = {"ExitCode": 3}
        session = dm.open_shell("cid1")
        session.send(b"ls\r")
        raw.sendall.assert_called_once_with(b"ls\r")
        self.assertEqual(session.recv(), b"out")
        session.resize(30, 100)
        api.exec_resize.assert_called_once_with("exec1", height=30, width=100)
        self.assertEqual(session.exit_code(), 3)
        session.close()
        raw.shutdown.assert_called_once()

    def test_close_without_shutdown(self):
        raw = mock.MagicMock(spec=["sendall", "recv", "close"])  # No shutdown, like a named pipe
        ShellSession(mock.MagicMock(), "e", raw).close()
        raw.close.assert_called_once()

    def test_plain_socket(self):
        sock = mock.MagicMock(spec=["send", "sendall", "recv", "close"])
        self.assertIs(ShellSession(mock.MagicMock(), "e", sock)._raw, sock)


class TestKeys(unittest.TestCase):
    def test_keys(self):
        self.assertEqual(key_to_bytes("a", "a"), b"a")
        self.assertEqual(key_to_bytes("enter", "\r"), b"\r")
        self.assertEqual(key_to_bytes("backspace", "\x08"), b"\x7f")
        self.assertEqual(key_to_bytes("ctrl+c", "\x03"), b"\x03")
        self.assertEqual(key_to_bytes("ctrl+d", "\x04"), b"\x04")
        self.assertEqual(key_to_bytes("up", None), b"\x1b[A")
        self.assertEqual(key_to_bytes("up", None, app_cursor=True), b"\x1bOA")
        self.assertEqual(key_to_bytes("f5", None), b"\x1b[15~")
        self.assertEqual(key_to_bytes("é", "é"), "é".encode())
        self.assertIsNone(key_to_bytes("shift", None))

    def test_styles(self):
        self.assertIsNone(char_style("default", "default", False, False, False, False, False).color)
        self.assertEqual(char_style("brown", "default", False, False, False, False, False).color.name, "yellow")
        self.assertEqual(char_style("brightred", "default", True, False, False, False, False).color.name, "bright_red")
        self.assertEqual(char_style("ff8800", "default", False, False, False, False, False).color.triplet.hex, "#ff8800")


class TestShellScreen(unittest.TestCase):
    def feed(self, screen, data):
        import pyte
        pyte.ByteStream(screen).feed(data)

    def test_alternate_screen_restores_shell(self):
        screen = ShellScreen(20, 5)
        self.feed(screen, b"prompt$ nano\r\n")
        self.feed(screen, b"\x1b[?1049h")
        self.assertEqual(screen.display[0].strip(), "")
        self.feed(screen, b"EDITOR")
        self.feed(screen, b"\x1b[?1049l")
        self.assertEqual(screen.display[0].strip(), "prompt$ nano")
        self.assertEqual((screen.cursor.x, screen.cursor.y), (0, 1))

    def test_private_sequences_ignored(self):
        screen = ShellScreen(20, 5)
        self.feed(screen, b"\x1b[>4;2m\x1b[?4mok\x1b[1mB")
        self.assertEqual(screen.display[0].strip(), "okB")
        self.assertTrue(screen.buffer[0][2].bold)

    def test_replies_sent(self):
        replies = []
        screen = ShellScreen(20, 5, on_reply=replies.append)
        self.feed(screen, b"\x1b[6n")  # cursor position query
        self.assertEqual(replies, ["\x1b[1;1R"])


class FakeSession:
    def __init__(self, exit_code=0):
        self.sent, self.sizes = [], []
        self.output = queue.Queue()
        self.closed = False
        self.code = exit_code

    def send(self, data):
        self.sent.append(data)

    def recv(self, size=65536):
        return self.output.get(timeout=10)

    def resize(self, rows, cols):
        self.sizes.append((rows, cols))

    def exit_code(self):
        return self.code

    def close(self):
        self.closed = True
        self.output.put(b"")


def make_container(status="running", labels=None):
    return SimpleNamespace(
        id="cid000000001", short_id="cid000", name="vaultos-x", status=status,
        labels=labels or {}, attrs={"NetworkSettings": {"Ports": None}, "Config": {"Image": ""}},
    )


class FakeManager:
    engine_version = "1"
    api_version = "1"

    def __init__(self, container, session, error=None):
        self.container = container
        self.session = session
        self.error = error
        self.opened = []

    def get_and_prune_containers(self):
        return [self.container]

    def effective_expiry(self, c):
        return None

    def get_stats(self, cs):
        return {}

    def get_system_info(self, c=None):
        return {"engine_version": "1", "api_version": "1", "total": 1, "running": 1, "stopped": 0, "connected": True}

    def open_shell(self, cid, user=None):
        self.opened.append((cid, user))
        if self.error:
            raise self.error
        return self.session


class TestShellPopup(unittest.TestCase):
    def run_app(self, container, key, steps=None, session=None, error=None):
        session = session or FakeSession()
        manager = FakeManager(container, session, error)
        notes, result = [], {}

        async def go():
            with mock.patch.object(main, "DockerManager", lambda: manager):
                app = main.VaultOSApp()
                app.notify = lambda msg, **kw: notes.append(msg)
                async with app.run_test(size=(140, 40)) as pilot:
                    await pilot.pause(0.5)
                    await pilot.press(key)
                    await pilot.pause(0.3)
                    if steps:
                        await steps(app, pilot, session)
                    result["screen"] = app.screen

        asyncio.run(go())
        return manager, session, notes, result

    def test_user_shell_in_popup(self):
        async def steps(app, pilot, session):
            self.assertIsInstance(app.screen, ShellModal)
            view = app.screen.query_one(TerminalView)
            self.assertTrue(view.has_focus)
            self.assertTrue(session.sizes)  # Shell sized to the popup
            session.output.put(b"dev@box:~$ ")
            await pilot.pause(0.3)
            self.assertEqual(view.text()[0], "dev@box:~$")
            await pilot.press("l", "s", "enter", "up", "tab", "ctrl+c", "escape", "ctrl+q")
            await pilot.pause(0.1)
            self.assertEqual(b"".join(session.sent), b"ls\r\x1b[A\t\x03\x1b\x11")
            self.assertIsInstance(app.screen, ShellModal)  # ctrl+q went to the shell, VaultOS still runs

        manager, _, _, _ = self.run_app(make_container(labels={"vaultos.user": "dev"}), "s", steps)
        self.assertEqual(manager.opened, [("cid000000001", "dev")])

    def test_root_shell(self):
        manager, _, _, result = self.run_app(make_container(), "S")
        self.assertEqual(manager.opened, [("cid000000001", None)])
        self.assertIsInstance(result["screen"], ShellModal)

    def test_exit_closes_popup(self):
        async def steps(app, pilot, session):
            session.output.put(b"")
            await pilot.pause(0.3)

        _, session, notes, result = self.run_app(make_container(), "s", steps)
        self.assertNotIsInstance(result["screen"], ShellModal)
        self.assertTrue(session.closed)
        self.assertFalse(any("could not start" in n for n in notes))

    def test_close_key(self):
        async def steps(app, pilot, session):
            await pilot.press("ctrl+right_square_bracket")
            await pilot.pause(0.3)

        _, session, _, result = self.run_app(make_container(), "s", steps)
        self.assertNotIsInstance(result["screen"], ShellModal)
        self.assertTrue(session.closed)

    def test_start_failure_reported(self):
        async def steps(app, pilot, session):
            session.output.put(b"")
            await pilot.pause(0.3)

        _, _, notes, _ = self.run_app(make_container(), "s", steps, session=FakeSession(exit_code=127))
        self.assertTrue(any("could not start (exit code 127)" in n for n in notes))

    def test_last_command_status_not_reported(self):
        async def steps(app, pilot, session):
            app.screen._started -= 60  # The user worked in the shell for a minute
            session.output.put(b"bash: nano: command not found\r\n")
            session.output.put(b"")
            await pilot.pause(0.3)

        _, _, notes, _ = self.run_app(make_container(), "s", steps, session=FakeSession(exit_code=127))
        self.assertFalse(any("could not start" in n for n in notes))

    def test_open_error_reported(self):
        manager, _, notes, result = self.run_app(make_container(), "s", error=RuntimeError("boom"))
        self.assertTrue(any("Shell failed: boom" in n for n in notes))
        self.assertNotIsInstance(result["screen"], ShellModal)

    def test_stopped_container(self):
        manager, _, notes, _ = self.run_app(make_container(status="exited"), "s")
        self.assertEqual(manager.opened, [])
        self.assertTrue(any("Start the container" in n for n in notes))


if __name__ == "__main__":
    unittest.main()
