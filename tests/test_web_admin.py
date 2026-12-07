import asyncio
import json
import os
import sys
import tempfile
import unittest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.app import App  # noqa: E402
from textual.widgets import Button, DataTable, Input, Label  # noqa: E402

from ui.web_admin import WebAdminModal, WebUserModal  # noqa: E402
from web.admin import TUI_USER, WebAdmin  # noqa: E402
from web.auth import HistoryLog, SessionManager, UserStore, WebSessionsView, requests_path  # noqa: E402

PASSWORD = "correct horse"


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "web_sessions.json")
        self.clock = Clock()

    def tearDown(self):
        self.tmp.cleanup()


class TestSharedSessions(TmpCase):
    def server(self):
        return SessionManager(clock=self.clock, path=self.path)

    def test_published_without_tokens(self):
        server = self.server()
        token = server.create("olive", "10.0.0.5")
        with open(self.path) as f:
            text = f.read()
        self.assertNotIn(token, text)
        self.assertEqual(oct(os.stat(self.path).st_mode & 0o777), "0o600")
        updated, sessions = WebSessionsView(self.path, self.clock).list()
        self.assertEqual(updated, 1000.0)
        self.assertEqual([(s["user"], s["ip"]) for s in sessions], [("olive", "10.0.0.5")])

    def test_tui_ends_one_session(self):
        server = self.server()
        olive, other = server.create("olive"), server.create("olive")
        view = WebSessionsView(self.path, self.clock)
        sid = server.session_id(olive)
        self.assertTrue(view.end(sid))
        self.assertEqual([s["id"] for s in view.list()[1]], [server.session_id(other)])
        self.assertIsNone(server.get(olive))
        self.assertEqual(server.get(other), "olive")
        self.assertEqual(len(json.load(open(self.path))["sessions"]), 1)
        self.assertFalse(view.end("nosuchid"))

    def test_tui_ends_user_sessions_before_now_only(self):
        server = self.server()
        old = server.create("olive")
        view = WebSessionsView(self.path, self.clock)
        self.clock.now += 5
        view.end_user("olive")
        self.assertEqual(view.list()[1], [])
        self.clock.now += 5
        new = server.create("olive")  # a login after the request survives
        self.assertIsNone(server.get(old))
        self.assertEqual(server.get(new), "olive")
        self.assertEqual([s["user"] for s in view.list()[1]], ["olive"])

    def test_partial_line_waits(self):
        server = self.server()
        token = server.create("olive")
        sid = server.session_id(token)
        with open(requests_path(self.path), "w") as f:
            f.write('{"id": "%s"' % sid)
        self.assertEqual(server.get(token), "olive")
        with open(requests_path(self.path), "a") as f:
            f.write('}\nnot json\n')
        self.assertIsNone(server.get(token))

    def test_new_server_resets_and_close_removes(self):
        server = self.server()
        server.create("olive")
        WebSessionsView(self.path, self.clock).end_user("vic")
        server = self.server()
        self.assertFalse(os.path.exists(requests_path(self.path)))
        self.assertEqual(WebSessionsView(self.path, self.clock).list()[1], [])
        server.close()
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(WebSessionsView(self.path, self.clock).list(), (None, []))

    def test_expired_sessions_hidden(self):
        server = self.server()
        server.create("olive")
        self.clock.now += server.lifetime + 1
        self.assertEqual(WebSessionsView(self.path, self.clock).list()[1], [])

    def test_memory_only_without_path(self):
        server = SessionManager(clock=self.clock)
        self.assertEqual(server.get(server.create("olive")), "olive")
        self.assertEqual(os.listdir(self.tmp.name), [])


class TestWebAdmin(TmpCase):
    def setUp(self):
        super().setUp()
        self.users = UserStore(os.path.join(self.tmp.name, "web.json"), iterations=1000)
        self.users.set_password("admin", PASSWORD)
        self.history = HistoryLog(os.path.join(self.tmp.name, "h.jsonl"))
        self.server = SessionManager(clock=self.clock, path=self.path)
        self.admin = WebAdmin(self.users, WebSessionsView(self.path, self.clock), self.history)

    def actions(self):
        return [(h["user"], h["action"], h["target"], h["ok"]) for h in reversed(self.history.recent())]

    def test_changes_logged_and_end_sessions(self):
        self.admin.add_user(" Dana ", PASSWORD, "viewer")
        token = self.server.create("dana")
        self.admin.set_role("dana", "operator")
        self.assertIsNone(self.server.get(token))
        token = self.server.create("dana")
        self.clock.now += 1
        self.admin.reset_password("dana", "new password")
        self.assertIsNone(self.server.get(token))
        self.assertEqual(self.users.verify("dana", "new password"), "operator")
        self.admin.remove_user("dana")
        self.assertIsNone(self.users.role("dana"))
        self.assertEqual(self.actions(), [
            (TUI_USER, "add user", "dana (viewer)", True), (TUI_USER, "change role", "dana -> operator", True),
            (TUI_USER, "reset password", "dana", True), (TUI_USER, "remove user", "dana", True)])
        self.assertNotIn(PASSWORD, json.dumps(self.history.recent()))

    def test_failures_logged(self):
        with self.assertRaises(ValueError):
            self.admin.remove_user("admin")
        with self.assertRaises(ValueError):
            self.admin.add_user("olive", "short", "viewer")
        with self.assertRaises(ValueError):
            self.admin.end_session("nosuchid")
        self.assertEqual([a[1:] for a in self.actions()], [
            ("remove user", "admin", False), ("add user", "olive (viewer)", False), ("end session", "nosuchid", False)])
        self.assertEqual(self.users.role("admin"), "admin")

    def test_end_session(self):
        token = self.server.create("admin", "1.2.3.4")
        self.admin.end_session(self.server.session_id(token))
        self.assertIsNone(self.server.get(token))
        self.assertEqual(self.actions()[-1][1], "end session")


class TestWebAdminScreen(TestWebAdmin):
    def run_screen(self, steps):
        async def go():
            app = App()
            async with app.run_test(size=(140, 40)) as pilot:
                modal = WebAdminModal(self.admin)
                await app.push_screen(modal)
                await pilot.pause()
                await steps(app, pilot, modal)
        asyncio.run(go())

    def test_lists_and_adds_user(self):
        token = self.server.create("admin", "1.2.3.4")
        self.history.add("admin", "login", ip="1.2.3.4")
        seen = {}

        async def steps(app, pilot, modal):
            seen["users"] = modal.query_one("#webusers_table", DataTable).row_count
            seen["sessions"] = modal.query_one("#websessions_table", DataTable).row_count
            seen["history"] = modal.query_one("#webhistory_table", DataTable).row_count
            modal.query_one("#btn_webuser_add", Button).press()
            await pilot.pause()
            form = app.screen
            self.assertIsInstance(form, WebUserModal)
            form.query_one("#webuser_name", Input).value = "olive"
            form.query_one("#webuser_password", Input).value = PASSWORD
            form.query_one("#webuser_confirm", Input).value = PASSWORD
            form.query_one("#btn_webuser_save", Button).press()
            await pilot.pause()
            seen["after"] = modal.query_one("#webusers_table", DataTable).row_count
            seen["history_after"] = modal.query_one("#webhistory_table", DataTable).row_count

        self.run_screen(steps)
        self.assertEqual((seen["users"], seen["sessions"], seen["history"]), (1, 1, 1))
        self.assertEqual((seen["after"], seen["history_after"]), (2, 2))
        self.assertEqual(self.users.role("olive"), "viewer")
        self.assertEqual(self.server.get(token), "admin")

    def test_mismatched_password_stays_open(self):
        async def steps(app, pilot, modal):
            modal.query_one("#btn_webuser_add", Button).press()
            await pilot.pause()
            form = app.screen
            form.query_one("#webuser_name", Input).value = "olive"
            form.query_one("#webuser_password", Input).value = PASSWORD
            form.query_one("#webuser_confirm", Input).value = "other password"
            form.query_one("#btn_webuser_save", Button).press()
            await pilot.pause()
            self.assertIs(app.screen, form)

        self.run_screen(steps)
        self.assertIsNone(self.users.role("olive"))

    def test_end_session_and_not_running(self):
        token = self.server.create("vic", "1.2.3.4")
        seen = {}

        async def steps(app, pilot, modal):
            modal.query_one("#btn_websession_end", Button).press()
            await pilot.pause()
            seen["rows"] = modal.query_one("#websessions_table", DataTable).row_count
            seen["user"] = self.server.get(token)
            self.server.close()
            modal.load_sessions()
            seen["status"] = str(modal.query_one("#websessions_status", Label).render())

        self.run_screen(steps)
        self.assertIsNone(seen["user"])
        self.assertEqual(seen["rows"], 0)
        self.assertIn("not running", seen["status"])


if __name__ == "__main__":
    unittest.main()
