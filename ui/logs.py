from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Log

MAX_LINES = 5000


class LogViewerModal(ModalScreen):
    """Shows a container's logs and follows new lines until closed."""
    CSS = """
    LogViewerModal {
        align: center middle;
    }
    #log_dialog {
        width: 95%;
        height: 90%;
        border: heavy $accent;
        background: $surface;
        padding: 0 1;
    }
    #log_title {
        width: 100%;
        text-style: bold;
        background: $primary-darken-2;
        padding: 0 1;
    }
    #log_view {
        height: 1fr;
        border: solid $primary;
    }
    #log_buttons {
        height: auto;
        align: center middle;
    }
    #log_buttons Button {
        margin: 0 1;
        height: 1;
        border: none;
        padding: 0;
        width: 14;
    }
    """
    BINDINGS = [
        ("escape", "close", "Close"),
        ("f", "toggle_follow", "Follow"),
    ]

    def __init__(self, manager, container_id: str, container_name: str):
        super().__init__()
        self.manager = manager
        self.container_id = container_id
        self.container_name = container_name
        self.stream = None
        self.follow = True

    def compose(self) -> ComposeResult:
        with Vertical(id="log_dialog"):
            yield Label(self._title(), id="log_title")
            yield Log(id="log_view", max_lines=MAX_LINES, auto_scroll=True)
            with Horizontal(id="log_buttons"):
                yield Button("Follow: On", id="btn_log_follow")
                yield Button("Close", variant="primary", id="btn_log_close")

    def _title(self):
        state = "following" if self.follow else "paused scroll"
        return f"Logs: {self.container_name} ({state}) — f: toggle follow, Esc: close"

    def on_mount(self):
        self.read_logs()

    @work(thread=True, exclusive=True, group="logs")
    def read_logs(self):
        try:
            self.stream = self.manager.open_log_stream(self.container_id)
        except Exception as e:
            try:
                self.app.call_from_thread(self._write, f"[VaultOS] {e}\n")
            except Exception:
                pass
            return
        try:
            for chunk in self.stream:
                text = chunk.decode("utf-8", errors="replace") if isinstance(chunk, bytes) else str(chunk)
                self.app.call_from_thread(self._write, text)
        except Exception:
            pass  # Stream closed or container removed
        try:
            self.app.call_from_thread(self._write, "\n[VaultOS] Log stream ended.\n")
        except Exception:
            pass  # App already shut down

    def _write(self, text):
        try:
            self.query_one("#log_view", Log).write(text, scroll_end=self.follow)
        except Exception:
            pass  # Screen already closed

    def _close_stream(self):
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass

    def action_toggle_follow(self):
        self.follow = not self.follow
        self.query_one("#log_view", Log).auto_scroll = self.follow
        self.query_one("#btn_log_follow", Button).label = f"Follow: {'On' if self.follow else 'Off'}"
        self.query_one("#log_title", Label).update(self._title())

    @on(Button.Pressed, "#btn_log_follow")
    def on_follow(self):
        self.action_toggle_follow()

    def action_close(self):
        self._close_stream()
        self.dismiss()

    @on(Button.Pressed, "#btn_log_close")
    def on_close(self):
        self.action_close()

    def on_unmount(self):
        self._close_stream()
