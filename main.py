from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Header, Footer, DataTable, Button, Static
from textual import on, work
from docker_manager import (
    DockerManager, get_host_port, get_network_mode, get_os_desktop, get_shell_user,
    display_name, has_persistent_data,
)
from config import format_os_label, format_desktop_label, format_bytes
from ui.modals import DownloadProgressModal, CreateContainerModal, AboutModal, ConfirmModal, ExpiryModal
from ui.logs import LogViewerModal
from ui.images import ImagesModal
from ui.shell import ShellModal
from templates import TemplateStore
import asyncio
import sys
import time
import webbrowser

POLL_INTERVAL = 3   # seconds between Docker polls (also prunes expired containers)
STATS_INTERVAL = 5  # seconds between CPU/memory samples
DOCKER_STATUS_INTERVAL = 30  # seconds between Docker host / image summary updates

SEP = "│"

# Exit codes of a shell that could not start (cannot run, not found). Other codes
# are the shell's last command status and are not errors of VaultOS.
SHELL_START_ERRORS = (126, 127)
SHELL_START_SECONDS = 3

# (header, key, fixed width). Name (None) takes the remaining width.
COLUMNS = [
    ("ID", "id", 12),
    ("Name", "name", None),
    ("Status", "status", 10),
    ("OS", "os", 10),
    ("Desktop", "desktop", 18),
    ("Port", "port", 10),
    ("CPU", "cpu", 6),
    ("Memory", "mem", 13),
    ("Expires", "expires", 11),
]
NAME_MIN_WIDTH = 12


def format_remaining(expiry_ts, now):
    """DD:HH:MM:SS until expiry_ts, 'Expired', or 'No Expire' when there is no expiry."""
    if expiry_ts is None:
        return "No Expire"
    remaining = expiry_ts - now
    if remaining <= 0:
        return "Expired"
    m, s = divmod(int(remaining), 60)
    h, m = divmod(m, 60)
    d, h = divmod(h, 24)
    return f"{d:02d}:{h:02d}:{m:02d}:{s:02d}"


def format_cpu(stats):
    return f"{stats[0]:.1f}%" if stats else "-"


def format_mem(stats):
    if not stats:
        return "-"
    _, used, limit = stats
    return f"{format_bytes(used)}/{format_bytes(limit)}" if limit else format_bytes(used)


class VaultOSApp(App):
    """A TUI to manage vaultOS containers."""
    TITLE = "VaultOS"
    SUB_TITLE = "Desktop Container Manager"
    CSS = """
    Screen {
        layout: vertical;
    }
    DataTable {
        height: 1fr;
        border: solid cyan;
    }
    #bottom_container {
        height: auto;
    }
    #statusbar {
        height: 1;
        background: $surface;
        color: $text;
        content-align: center middle;
    }
    #toolbar {
        height: 3;
        padding: 1 0;
        background: $boost;
        align: center middle;
    }
    #toolbar Button {
        margin: 0 1;
        height: 1;
        border: none;
        padding: 0;
        width: 9;
        min-width: 9;  /* Textual's default min-width (16) would override width */
        content-align: center middle;
    }
    #btn_refresh {
        background: cyan;
        color: black;
    }
    """
    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "refresh_list", "Refresh"),
        ("c", "create_container", "Create"),
        ("o", "open_browser", "Open"),
        ("e", "edit_expiry", "Expiry"),
        ("l", "show_logs", "Logs"),
        ("s", "open_shell", "Shell"),
        ("S", "open_root_shell", "Root Shell"),
        ("i", "manage_images", "Images"),
        ("w", "web_admin", "Web"),
        ("d", "delete_container", "Delete"),
        ("?", "show_about", "About"),
    ]

    def action_show_about(self):
        self.push_screen(AboutModal())

    def on_mount(self):
        self.manager = None
        self.rows = {}   # container id -> {"name", "port", "expiry", "persistent"}
        self.stats = {}  # container id -> (cpu_pct, mem_used, mem_limit)
        self.containers = []
        self.docker_status = None  # Host details and image summary (get_docker_status)
        try:
            self.manager = DockerManager()
        except RuntimeError as e:
            self.notify(str(e), severity="error", timeout=10)

        table = self.query_one(DataTable)

        # Fixed widths for short columns; Name gets what is left. Each column (data and
        # separator) also takes 2 cells of padding; border + scrollbar take ~4.
        n_cols = 2 * len(COLUMNS) - 1
        fixed = sum(w for _, _, w in COLUMNS if w) + (len(COLUMNS) - 1)
        name_width = max(NAME_MIN_WIDTH, self.app.console.size.width - fixed - 2 * n_cols - 4)
        for i, (header, key, width) in enumerate(COLUMNS):
            if i:
                table.add_column(SEP, width=1)
            table.add_column(header, width=width or name_width, key=key)
        table.cursor_type = "row"
        table.zebra_stripes = True

        self.action_refresh_list()
        self.set_interval(POLL_INTERVAL, self.action_refresh_list)  # Poll Docker + prune expired
        self.set_interval(1, self.tick_countdown)                  # Local countdown, no Docker call
        self.set_interval(STATS_INTERVAL, self.refresh_stats)       # CPU / memory
        self.refresh_docker_status()
        self.set_interval(DOCKER_STATUS_INTERVAL, self.refresh_docker_status)

    # ---------- periodic updates ----------

    def tick_countdown(self):
        """Updates only the Expires column every second from cached data."""
        table = self.query_one(DataTable)
        now = time.time()
        for cid, row in self.rows.items():
            if row["expiry"] is None:
                continue
            try:
                table.update_cell(cid, "expires", format_remaining(row["expiry"], now))
            except Exception:
                pass  # Row removed between polls

    @work(exclusive=True, group="stats")
    async def refresh_stats(self):
        if not self.manager or not self.containers:
            return
        try:
            self.stats = await asyncio.to_thread(self.manager.get_stats, list(self.containers))
        except Exception:
            return
        table = self.query_one(DataTable)
        for cid in self.rows:
            st = self.stats.get(cid)
            try:
                table.update_cell(cid, "cpu", format_cpu(st))
                table.update_cell(cid, "mem", format_mem(st))
            except Exception:
                pass

    @work(exclusive=True, group="docker_status")
    async def refresh_docker_status(self):
        if not self.manager:
            return
        try:
            self.docker_status = await asyncio.to_thread(self.manager.get_docker_status)
        except Exception:
            self.docker_status = None
        self.update_status_bar(self.containers)

    def update_status_bar(self, containers=None):
        status_bar = self.query_one("#statusbar", Static)
        if not self.manager:
            status_bar.update("🔴 Docker Disconnected | Ver: N/A")
            return

        info = self.manager.get_system_info(containers)
        icon = "🟢" if info['connected'] else "🔴"
        ver = f"Docker v{info['engine_version']} (API {info['api_version']})"
        stats = f"Containers: {info['total']} ({info['running']} running, {info['stopped']} stopped)"
        parts = [f"{icon} {ver}"]
        ds = self.docker_status
        if ds and info['connected']:
            host = [p for p in (ds['os'], ds['arch']) if p]
            if ds['cpus']:
                host.append(f"{ds['cpus']} CPU")
            if ds['memory']:
                host.append(format_bytes(ds['memory']))
            if host:
                parts.append(" · ".join(host))
        parts.append(stats)
        if ds and info['connected']:
            img = ds['images']
            parts.append(f"Images: {img['count']} ({format_bytes(img['size'])})")
        status_bar.update(" | ".join(parts))

    @work(exclusive=True, group="refresh")
    async def action_refresh_list(self):
        if not self.manager:
            self.update_status_bar()
            return

        try:
            # Run blocking Docker IO in a separate thread to keep UI responsive
            containers = await asyncio.to_thread(self.manager.get_and_prune_containers)
        except Exception as e:
            self.notify(f"Error fetching containers: {e}", severity="error")
            self.query_one("#statusbar", Static).update("🔴 Error fetching data")
            return

        try:
            table = self.query_one(DataTable)
        except Exception:
            return

        selected_row = table.cursor_row
        table.clear()
        self.containers = containers
        self.rows = {}

        try:
            now = time.time()
            for c in containers:
                os_name, desktop = get_os_desktop(c)
                expiry = self.manager.effective_expiry(c)
                port = get_host_port(c)
                self.rows[c.id] = {
                    "name": c.name,
                    "status": c.status,
                    "user": get_shell_user(c),
                    "port": port,
                    "expiry": expiry,
                    "persistent": has_persistent_data(c),
                }
                st = self.stats.get(c.id) if c.status == "running" else None
                values = [
                    c.short_id, display_name(c), c.status,
                    format_os_label(os_name), format_desktop_label(desktop),
                    f"{port} host" if get_network_mode(c) == "host" else port,
                    format_cpu(st), format_mem(st), format_remaining(expiry, now),
                ]
                cells = []
                for i, v in enumerate(values):
                    if i:
                        cells.append(SEP)
                    cells.append(v)
                table.add_row(*cells, key=c.id)

            if selected_row is not None and selected_row < len(containers):
                table.cursor_coordinate = (selected_row, 0)

            self.update_status_bar(containers)

        except Exception as e:
            self.notify(f"Error updating UI: {e}", severity="error")

    # ---------- selection ----------

    def get_selected_container_id(self):
        table = self.query_one(DataTable)
        try:
            if table.cursor_row is None or table.row_count == 0:
                return None
            row_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
            return row_key.value  # key was passed as string c.id
        except Exception:
            return None

    def _selected(self):
        """(container id, cached row) for the highlighted row, or (None, None) with a notice."""
        cid = self.get_selected_container_id()
        if not cid or cid not in self.rows or not self.manager:
            self.notify("Select a container first.", severity="warning")
            return None, None
        return cid, self.rows[cid]

    # ---------- create ----------

    @on(Button.Pressed, "#btn_create")
    def on_create_btn(self):
        self.action_create_container()

    def action_create_container(self):
        if not self.manager:
            self.notify("Docker not connected.", severity="error")
            return

        def handle_create(result):
            if result:
                self.notify(f"Creating container {result['name']}... (Mode: {result['type']})")
                self.create_container_worker(result)

        try:
            templates = TemplateStore()
        except Exception:
            templates = None  # Wizard still works without templates
        self.push_screen(CreateContainerModal(templates), handle_create)

    @work(thread=True, group="create")
    def create_container_worker(self, config):
        dl_modal = DownloadProgressModal()
        is_downloading = False

        def progress_handler(msg: str):
            # Runs in worker thread. Schedule update on main thread.
            nonlocal is_downloading
            if not is_downloading:
                self.app.call_from_thread(self.push_screen, dl_modal)
                is_downloading = True
            self.app.call_from_thread(dl_modal.update_status, msg)

        def percent_handler(value: int):
            if is_downloading:
                self.app.call_from_thread(dl_modal.update_percent, value)

        try:
            cid = self.manager.create_container(
                config, progress_callback=progress_handler, percent_callback=percent_handler
            )
            if is_downloading:
                self.app.call_from_thread(dl_modal.dismiss)
            port = config.get('port')
            self.app.call_from_thread(
                self.notify, f"Container created: {cid[:12]} — open https://localhost:{port}", timeout=10
            )
            self.app.call_from_thread(self.action_refresh_list)
        except Exception as e:
            if is_downloading:
                self.app.call_from_thread(dl_modal.dismiss)
            self.app.call_from_thread(self.notify, f"Creation failed: {e}", severity="error", timeout=10)

    # ---------- start / stop ----------

    @on(Button.Pressed, "#btn_start")
    async def on_start_btn(self):
        cid = self.get_selected_container_id()
        if cid and self.manager:
            try:
                self.manager.start_container(cid)
                self.notify(f"Started {cid[:12]}")
                self.action_refresh_list()
            except Exception as e:
                self.notify(f"Start failed: {e}", severity="error")

    @on(Button.Pressed, "#btn_stop")
    async def on_stop_btn(self):
        cid = self.get_selected_container_id()
        if cid and self.manager:
            try:
                self.manager.stop_container(cid)
                self.notify(f"Stopped {cid[:12]}")
                self.action_refresh_list()
            except Exception as e:
                self.notify(f"Stop failed: {e}", severity="error")

    # ---------- open in browser ----------

    @on(Button.Pressed, "#btn_open")
    def on_open_btn(self):
        self.action_open_browser()

    def action_open_browser(self):
        cid, row = self._selected()
        if not cid:
            return
        if row["port"] == "N/A":
            self.notify("Container has no published port (is it running?).", severity="warning")
            return
        url = f"https://localhost:{row['port']}"
        try:
            opened = webbrowser.open(url)
        except Exception:
            opened = False
        if opened:
            self.notify(f"Opened {url} (accept the self-signed certificate)")
        else:
            self.notify(f"Could not open a browser. Go to {url}", severity="warning", timeout=10)

    # ---------- logs ----------

    @on(Button.Pressed, "#btn_logs")
    def on_logs_btn(self):
        self.action_show_logs()

    def action_show_logs(self):
        cid, row = self._selected()
        if not cid:
            return
        self.push_screen(LogViewerModal(self.manager, cid, row["name"]))

    # ---------- shell ----------

    @on(Button.Pressed, "#btn_shell")
    def on_shell_btn(self):
        self.action_open_shell()

    def action_open_shell(self):
        self._open_shell(as_root=False)

    def action_open_root_shell(self):
        self._open_shell(as_root=True)

    def _open_shell(self, as_root):
        cid, row = self._selected()
        if not cid:
            return
        if row["status"] != "running":
            self.notify("Start the container before opening a shell.", severity="warning")
            return
        user = None if as_root else row["user"]
        self._start_shell(cid, row["name"], user)

    @work(thread=True, exclusive=True, group="shell")
    def _start_shell(self, cid, name, user):
        try:
            session = self.manager.open_shell(cid, user)
        except Exception as e:
            self.call_from_thread(self.notify, f"Shell failed: {e}", severity="error")
            return
        title = f"Shell: {name} as {user or 'root'}"
        self.call_from_thread(self.push_screen, ShellModal(session, title), self._shell_closed)

    def check_action(self, action, parameters):
        # In the shell popup, Ctrl+Q goes to the shell instead of quitting VaultOS
        if action == "quit" and isinstance(self.screen, ShellModal):
            return False
        return True

    def _shell_closed(self, result):
        # A shell that ends at once with 126/127 could not start. Later, those codes
        # are only the status of the user's last command (for example a typo before exit).
        if result and result["code"] in SHELL_START_ERRORS and result["seconds"] < SHELL_START_SECONDS:
            detail = f": {result['message']}" if result["message"] else "."
            self.notify(f"The shell could not start (exit code {result['code']}){detail}", severity="error", timeout=10)
        self.action_refresh_list()

    # ---------- images ----------

    def action_manage_images(self):
        if not self.manager:
            self.notify("Docker not connected.", severity="error")
            return
        # Image changes show in the status bar when the manager closes
        self.push_screen(ImagesModal(self.manager), lambda _=None: self.refresh_docker_status())

    # ---------- expiry ----------

    @on(Button.Pressed, "#btn_expiry")
    def on_expiry_btn(self):
        self.action_edit_expiry()

    def action_web_admin(self):
        """VaultOS Web users, sessions and history (same files as `vaultos web`)."""
        from ui.web_admin import WebAdminModal
        from web.admin import WebAdmin
        self.push_screen(WebAdminModal(WebAdmin()))

    def action_edit_expiry(self):
        cid, row = self._selected()
        if not cid:
            return

        def handle(result):
            if not result:
                return
            action, seconds = result
            try:
                expiry = self.manager.set_expiry(cid, seconds if action == "set" else None)
            except Exception as e:
                self.notify(f"Could not save expiry: {e}", severity="error")
                return
            if cid in self.rows:
                self.rows[cid]["expiry"] = expiry
                try:
                    self.query_one(DataTable).update_cell(cid, "expires", format_remaining(expiry, time.time()))
                except Exception:
                    pass
            if expiry is None:
                self.notify(f"{row['name']} will not expire.")
            else:
                self.notify(f"{row['name']} expires in {format_remaining(expiry, time.time())}.")

        self.push_screen(ExpiryModal(row["name"], format_remaining(row["expiry"], time.time())), handle)

    # ---------- delete ----------

    @on(Button.Pressed, "#btn_delete")
    def on_delete_btn(self):
        self.action_delete_container()

    def action_delete_container(self):
        cid, row = self._selected()
        if not cid:
            return
        msg = f"Delete container '{row['name']}'? This cannot be undone."
        if row["persistent"]:
            msg += "\nFiles in mapped host folders are kept."

        def handle(confirmed):
            if not confirmed:
                return
            try:
                self.manager.delete_container(cid)
                self.notify(f"Deleted {row['name']}")
                self.action_refresh_list()
            except Exception as e:
                self.notify(f"Delete failed: {e}", severity="error")

        self.push_screen(ConfirmModal(msg), handle)

    # ---------- layout ----------

    @on(Button.Pressed, "#btn_refresh")
    def on_refresh_btn(self):
        self.action_refresh_list()

    def compose(self) -> ComposeResult:
        yield Header()
        yield DataTable()
        with Vertical(id="bottom_container"):
            yield Static(id="statusbar")
            with Horizontal(id="toolbar"):
                yield Button("Create", variant="primary", id="btn_create")
                yield Button("Start", variant="success", id="btn_start")
                yield Button("Stop", variant="warning", id="btn_stop")
                yield Button("Open", id="btn_open")
                yield Button("Logs", id="btn_logs")
                yield Button("Shell", id="btn_shell")
                yield Button("Expiry", id="btn_expiry")
                yield Button("Delete", variant="error", id="btn_delete")
                yield Button("Refresh", id="btn_refresh")
        yield Footer()


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "web":
        from web.cli import run
        sys.exit(run(sys.argv[2:]))
    VaultOSApp().run()


if __name__ == "__main__":
    main()
