import time

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Label, Select, TabbedContent, TabPane

from ui.modals import ConfirmModal
from web.auth import MIN_PASSWORD_LENGTH, ROLES

HISTORY_LIMIT = 500


def format_time(ts):
    if not isinstance(ts, (int, float)):
        return ""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


class WebUserModal(ModalScreen):
    """
    Asks for a web user's details. ask = the fields to show: "name", "role", "password".
    Dismisses with a dict of the fields, or None when cancelled.
    """
    CSS = """
    WebUserModal {
        align: center middle;
    }
    #webuser_dialog {
        width: 64;
        height: auto;
        border: heavy $accent;
        background: $surface;
        padding: 1 2;
    }
    #webuser_dialog Input, #webuser_dialog Select {
        margin-bottom: 1;
    }
    #webuser_buttons {
        height: auto;
        align: center middle;
    }
    #webuser_buttons Button {
        margin: 0 1;
    }
    """
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, title, ask, role="viewer", submit="Save"):
        super().__init__()
        self.title_text = title
        self.ask = ask
        self.role = role
        self.submit = submit

    def compose(self) -> ComposeResult:
        with Vertical(id="webuser_dialog"):
            yield Label(self.title_text)
            if "name" in self.ask:
                yield Input(placeholder="Username (lowercase)", id="webuser_name")
            if "role" in self.ask:
                yield Select([(r, r) for r in ROLES], value=self.role, allow_blank=False, id="webuser_role")
            if "password" in self.ask:
                yield Input(placeholder=f"Password (min {MIN_PASSWORD_LENGTH} characters)", password=True,
                            id="webuser_password")
                yield Input(placeholder="Repeat password", password=True, id="webuser_confirm")
            with Horizontal(id="webuser_buttons"):
                yield Button("Cancel", id="btn_webuser_cancel")
                yield Button(self.submit, variant="primary", id="btn_webuser_save")

    def action_cancel(self):
        self.dismiss(None)

    @on(Button.Pressed, "#btn_webuser_cancel")
    def on_cancel(self):
        self.dismiss(None)

    @on(Input.Submitted)
    @on(Button.Pressed, "#btn_webuser_save")
    def on_save(self):
        result = {}
        if "name" in self.ask:
            result["name"] = self.query_one("#webuser_name", Input).value.strip().lower()
            if not result["name"]:
                self.notify("Enter a username.", severity="error")
                return
        if "role" in self.ask:
            result["role"] = self.query_one("#webuser_role", Select).value
        if "password" in self.ask:
            password = self.query_one("#webuser_password", Input).value
            if len(password) < MIN_PASSWORD_LENGTH:
                self.notify(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.", severity="error")
                return
            if password != self.query_one("#webuser_confirm", Input).value:
                self.notify("The passwords do not match.", severity="error")
                return
            result["password"] = password
        self.dismiss(result)


class WebAdminModal(ModalScreen):
    """
    VaultOS Web users, sessions and history, like the web's admin tabs.
    Changes are logged in the web History as the user 'tui'.
    """
    CSS = """
    WebAdminModal {
        align: center middle;
    }
    #webadmin_dialog {
        width: 95%;
        height: 90%;
        border: heavy $accent;
        background: $surface;
        padding: 0 1;
    }
    #webadmin_title {
        width: 100%;
        text-style: bold;
        background: $primary-darken-2;
        padding: 0 1;
    }
    TabbedContent, TabPane {
        height: 1fr;
    }
    #webusers_table, #websessions_table, #webhistory_table {
        height: 1fr;
    }
    .webadmin_buttons {
        height: auto;
        align: center middle;
    }
    .webadmin_buttons Button {
        margin: 0 1;
        height: 1;
        border: none;
        padding: 0;
        min-width: 10;
    }
    #websessions_status {
        width: 100%;
        color: $text-muted;
    }
    #webhistory_filter {
        width: 40;
    }
    """
    BINDINGS = [
        ("escape", "close", "Close"),
        ("r", "refresh", "Refresh"),
    ]

    def __init__(self, admin):
        super().__init__()
        self.admin = admin

    def compose(self) -> ComposeResult:
        with Vertical(id="webadmin_dialog"):
            yield Label("VaultOS Web: users, sessions and history — r: refresh, Esc: close", id="webadmin_title")
            with TabbedContent(id="webadmin_tabs"):
                with TabPane("Users", id="tab_webusers"):
                    yield DataTable(id="webusers_table", cursor_type="row", zebra_stripes=True)
                    with Horizontal(classes="webadmin_buttons"):
                        yield Button("Add", variant="primary", id="btn_webuser_add")
                        yield Button("Role", id="btn_webuser_role")
                        yield Button("Password", id="btn_webuser_password")
                        yield Button("Remove", variant="error", id="btn_webuser_remove")
                with TabPane("Sessions", id="tab_websessions"):
                    yield Label("", id="websessions_status")
                    yield DataTable(id="websessions_table", cursor_type="row", zebra_stripes=True)
                    with Horizontal(classes="webadmin_buttons"):
                        yield Button("End session", variant="error", id="btn_websession_end")
                        yield Button("Refresh", id="btn_websessions_refresh")
                with TabPane("History", id="tab_webhistory"):
                    with Horizontal(classes="webadmin_buttons"):
                        yield Input(placeholder="Filter by user", id="webhistory_filter")
                        yield Button("Refresh", id="btn_webhistory_refresh")
                    yield DataTable(id="webhistory_table", cursor_type="row", zebra_stripes=True)
            with Horizontal(classes="webadmin_buttons"):
                yield Button("Close", variant="primary", id="btn_webadmin_close")

    def on_mount(self):
        self.query_one("#webusers_table", DataTable).add_columns("Name", "Role")
        self.query_one("#websessions_table", DataTable).add_columns("User", "IP", "Since", "Last activity")
        self.query_one("#webhistory_table", DataTable).add_columns("Time", "User", "Action", "Target", "IP", "Result")
        self.action_refresh()

    # ---------- loading ----------

    def action_refresh(self):
        self.load_users()
        self.load_sessions()
        self.load_history()

    def _error(self, e):
        self.notify(str(e), severity="error")

    def load_users(self):
        table = self.query_one("#webusers_table", DataTable)
        table.clear()
        try:
            for u in self.admin.list_users():
                table.add_row(u["name"], u["role"], key=u["name"])
        except OSError as e:
            self._error(e)

    def load_sessions(self):
        table = self.query_one("#websessions_table", DataTable)
        table.clear()
        updated, sessions = self.admin.list_sessions()
        status = self.query_one("#websessions_status", Label)
        if updated is None:
            status.update("VaultOS Web is not running (start it with `vaultos web`).")
            return
        status.update(f"{len(sessions)} active session(s), as of {format_time(updated)}.")
        for s in sessions:
            table.add_row(s.get("user", ""), s.get("ip", ""), format_time(s.get("created")),
                          format_time(s.get("last_seen")), key=s.get("id"))

    def load_history(self):
        table = self.query_one("#webhistory_table", DataTable)
        table.clear()
        user = self.query_one("#webhistory_filter", Input).value.strip()
        for h in self.admin.recent_history(HISTORY_LIMIT, user):
            result = "ok" if h.get("ok") else f"failed: {h.get('detail', '')}"
            table.add_row(format_time(h.get("time")), h.get("user", ""), h.get("action", ""),
                          h.get("target", ""), h.get("ip", ""), result)

    def _selected(self, table_id):
        table = self.query_one(table_id, DataTable)
        if table.row_count == 0:
            return None
        try:
            return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        except Exception:
            return None

    def _do(self, work, done):
        """Runs a change; reloads the lists and shows the result."""
        try:
            work()
        except ValueError as e:
            self._error(e)
            return
        self.notify(done)
        self.action_refresh()

    # ---------- users ----------

    @on(Button.Pressed, "#btn_webuser_add")
    def on_add(self):
        def handle(r):
            if r:
                self._do(lambda: self.admin.add_user(r["name"], r["password"], r["role"]),
                         f"User '{r['name']}' added.")
        self.app.push_screen(WebUserModal("Add a web user", ("name", "role", "password"), submit="Add"), handle)

    def _user(self):
        name = self._selected("#webusers_table")
        if not name:
            self.notify("Select a user first.", severity="warning")
        return name

    @on(Button.Pressed, "#btn_webuser_role")
    def on_role(self):
        name = self._user()
        if not name:
            return
        current = next((u["role"] for u in self.admin.list_users() if u["name"] == name), "viewer")

        def handle(r):
            if r:
                self._do(lambda: self.admin.set_role(name, r["role"]), f"'{name}' is now {r['role']}.")
        self.app.push_screen(WebUserModal(f"Role for {name}", ("role",), role=current), handle)

    @on(Button.Pressed, "#btn_webuser_password")
    def on_password(self):
        name = self._user()
        if not name:
            return

        def handle(r):
            if r:
                self._do(lambda: self.admin.reset_password(name, r["password"]), f"Password for '{name}' changed.")
        self.app.push_screen(WebUserModal(f"New password for {name}", ("password",)), handle)

    @on(Button.Pressed, "#btn_webuser_remove")
    def on_remove(self):
        name = self._user()
        if not name:
            return

        def handle(yes):
            if yes:
                self._do(lambda: self.admin.remove_user(name), f"User '{name}' removed.")
        self.app.push_screen(ConfirmModal(f"Remove the web user '{name}'? Their sessions end.", "Remove"), handle)

    # ---------- sessions and history ----------

    @on(Button.Pressed, "#btn_websession_end")
    def on_end_session(self):
        session_id = self._selected("#websessions_table")
        if not session_id:
            self.notify("Select a session first.", severity="warning")
            return
        self._do(lambda: self.admin.end_session(session_id), "Session ended.")

    @on(Button.Pressed, "#btn_websessions_refresh")
    def on_sessions_refresh(self):
        self.load_sessions()

    @on(Input.Submitted, "#webhistory_filter")
    @on(Button.Pressed, "#btn_webhistory_refresh")
    def on_history_refresh(self):
        self.load_history()

    def action_close(self):
        self.dismiss()

    @on(Button.Pressed, "#btn_webadmin_close")
    def on_close(self):
        self.dismiss()
