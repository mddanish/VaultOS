"""Interactive container shell shown in a popup inside the TUI.

The shell runs through the Docker API (exec with a TTY). Its output is fed into
a pyte terminal emulator and drawn by TerminalView; keys go back to the shell.
"""
import time
import inspect
from functools import lru_cache

import pyte
from rich.segment import Segment
from rich.style import Style
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Button, Label

# Private modes, stored by pyte as mode << 5
APP_CURSOR_MODE = 1 << 5          # DECCKM: arrows send ESC O x
BRACKETED_PASTE_MODE = 2004 << 5
ALT_SCREEN_MODES = (47, 1047, 1049)

CLOSE_KEY = "ctrl+right_square_bracket"   # Ctrl+]

# Keys that do not arrive as a plain character
KEY_SEQUENCES = {
    "enter": "\r",
    "tab": "\t",
    "shift+tab": "\x1b[Z",
    "backspace": "\x7f",
    "escape": "\x1b",
    "delete": "\x1b[3~",
    "insert": "\x1b[2~",
    "home": "\x1b[H",
    "end": "\x1b[F",
    "pageup": "\x1b[5~",
    "pagedown": "\x1b[6~",
    "up": "\x1b[A",
    "down": "\x1b[B",
    "right": "\x1b[C",
    "left": "\x1b[D",
    "f1": "\x1bOP", "f2": "\x1bOQ", "f3": "\x1bOR", "f4": "\x1bOS",
    "f5": "\x1b[15~", "f6": "\x1b[17~", "f7": "\x1b[18~", "f8": "\x1b[19~",
    "f9": "\x1b[20~", "f10": "\x1b[21~", "f11": "\x1b[23~", "f12": "\x1b[24~",
    "ctrl+@": "\x00", "ctrl+space": "\x00",
}
APP_CURSOR_KEYS = {"up": "\x1bOA", "down": "\x1bOB", "right": "\x1bOC", "left": "\x1bOD"}


def key_to_bytes(key, character, app_cursor=False):
    """Bytes a terminal sends for a key press, or None for keys it does not send."""
    if app_cursor and key in APP_CURSOR_KEYS:
        return APP_CURSOR_KEYS[key].encode()
    if key in KEY_SEQUENCES:
        return KEY_SEQUENCES[key].encode()
    if character:
        return character.encode("utf-8", errors="replace")
    return None


def _color(name):
    if not name or name == "default":
        return None
    if len(name) == 6 and all(c in "0123456789abcdefABCDEF" for c in name):
        return f"#{name}"
    bright = name.startswith("bright")
    base = name[6:] if bright else name
    base = "yellow" if base == "brown" else base
    return f"bright_{base}" if bright else base


@lru_cache(maxsize=4096)
def char_style(fg, bg, bold, italics, underscore, strikethrough, reverse):
    """Rich style for one pyte character's attributes."""
    return Style(
        color=_color(fg), bgcolor=_color(bg), bold=bold or None, italic=italics or None,
        underline=underscore or None, strike=strikethrough or None, reverse=reverse or None,
    )


class ShellScreen(pyte.Screen):
    """pyte screen with the alternate screen used by full-screen programs (nano, vim, htop)."""

    def __init__(self, columns, lines, on_reply=None):
        self._saved = None
        self._on_reply = on_reply
        super().__init__(columns, lines)

    def write_process_input(self, data):
        # Replies to terminal queries (cursor position, device attributes)
        if self._on_reply:
            self._on_reply(data)

    def set_mode(self, *modes, **kwargs):
        if kwargs.get("private") and any(m in ALT_SCREEN_MODES for m in modes) and self._saved is None:
            self._saved = ({y: dict(row) for y, row in self.buffer.items()}, self.cursor.x, self.cursor.y)
            self.erase_in_display(2)
        super().set_mode(*modes, **kwargs)

    def reset_mode(self, *modes, **kwargs):
        if kwargs.get("private") and any(m in ALT_SCREEN_MODES for m in modes) and self._saved is not None:
            rows, x, y = self._saved
            self._saved = None
            self.buffer.clear()
            for row_y, row in rows.items():
                if row_y < self.lines:
                    self.buffer[row_y].update({x_: c for x_, c in row.items() if x_ < self.columns})
            self.cursor.x, self.cursor.y = min(x, self.columns - 1), min(y, self.lines - 1)
            self.dirty.update(range(self.lines))
        super().reset_mode(*modes, **kwargs)


def _ignore_private(name):
    original = getattr(pyte.Screen, name)

    def method(self, *args, **kwargs):
        # Private variants (for example "CSI > 4 m", sent by vim and top) are not supported
        if kwargs.pop("private", False):
            return None
        return original(self, *args, **kwargs)

    method.__name__ = name
    return method


# pyte passes private=True to every CSI handler, but some do not accept it
for _name in set(pyte.Stream.csi.values()):
    _params = inspect.signature(getattr(pyte.Screen, _name)).parameters.values()
    if not any(p.kind == p.VAR_KEYWORD or p.name == "private" for p in _params):
        setattr(ShellScreen, _name, _ignore_private(_name))


class TerminalView(Widget, can_focus=True):
    """Draws a pyte screen and sends key presses to a shell session."""
    DEFAULT_CSS = """
    TerminalView {
        height: 1fr;
        width: 1fr;
        background: black;
        color: white;
    }
    """

    class Output(Message):
        """Shell output arrived."""

        def __init__(self, data):
            super().__init__()
            self.data = data

    class Ended(Message):
        """The shell session closed."""

    def __init__(self, session, **kwargs):
        super().__init__(**kwargs)
        self.session = session
        self.screen_ = ShellScreen(80, 24, on_reply=self._send_text)
        self.stream = pyte.ByteStream(self.screen_)
        self._term_size = None

    def on_mount(self):
        self.read_output()

    def on_unmount(self):
        # Unblocks the reader thread
        try:
            self.session.close()
        except Exception:
            pass

    # ---------- output ----------

    @work(thread=True, exclusive=True, group="shell")
    def read_output(self):
        # post_message is thread safe and never blocks, also while the app shuts down
        while True:
            try:
                data = self.session.recv()
            except Exception:
                break
            if not data:
                break
            self.post_message(self.Output(data))
        self.post_message(self.Ended())

    def on_terminal_view_output(self, message):
        message.stop()
        self.feed(message.data)

    def feed(self, data):
        try:
            self.stream.feed(data)
        except Exception:
            # An unsupported sequence must not end the shell: restart the parser, keep the screen
            self.stream = pyte.ByteStream(self.screen_)
        self.refresh()

    def text(self):
        """Screen content as plain lines (for tests and debugging)."""
        return [line.rstrip() for line in self.screen_.display]

    # ---------- size ----------

    def on_resize(self, event):
        cols, rows = max(event.size.width, 2), max(event.size.height, 2)
        if (cols, rows) == self._term_size:
            return
        self._term_size = (cols, rows)
        self.screen_.resize(rows, cols)
        try:
            self.session.resize(rows, cols)
        except Exception:
            pass  # Session already closed
        self.refresh()

    # ---------- drawing ----------

    def render_line(self, y):
        width = self.size.width
        screen = self.screen_
        if y >= screen.lines:
            return Strip.blank(width)
        row = screen.buffer[y]
        cursor_x = screen.cursor.x if (self.has_focus and not screen.cursor.hidden and screen.cursor.y == y) else -1
        segments, text, style = [], "", None
        for x in range(min(screen.columns, width)):
            ch = row[x]
            st = char_style(ch.fg, ch.bg, ch.bold, ch.italics, ch.underscore, ch.strikethrough, ch.reverse)
            if x == cursor_x:
                st = st + Style(reverse=not ch.reverse)
            if st is not style and text:
                segments.append(Segment(text, style))
                text = ""
            style = st
            text += ch.data
        if text:
            segments.append(Segment(text, style))
        return Strip(segments).adjust_cell_length(width)

    # ---------- input ----------

    def _send(self, data):
        try:
            self.session.send(data)
        except Exception:
            pass  # Session closed; Ended follows

    def _send_text(self, text):
        self._send(text.encode("utf-8", errors="replace"))

    def on_key(self, event):
        if event.key == CLOSE_KEY:
            return  # Handled by the popup
        data = key_to_bytes(event.key, event.character, APP_CURSOR_MODE in self.screen_.mode)
        if data is None:
            return
        event.stop()
        event.prevent_default()
        self._send(data)

    def on_paste(self, event):
        event.stop()
        text = event.text.replace("\r\n", "\r").replace("\n", "\r")
        if BRACKETED_PASTE_MODE in self.screen_.mode:
            text = f"\x1b[200~{text}\x1b[201~"
        self._send_text(text)

    def on_focus(self):
        self.refresh()

    def on_blur(self):
        self.refresh()


class ShellModal(ModalScreen):
    """
    Popup with an interactive shell. When the shell ends by itself, dismisses with
    {"code": exit code, "seconds": how long it ran, "message": last line shown};
    when the user closes the popup, dismisses with None.
    """
    CSS = """
    ShellModal {
        align: center middle;
    }
    #shell_dialog {
        width: 95%;
        height: 90%;
        border: heavy $accent;
        background: $surface;
    }
    #shell_title {
        width: 100%;
        text-style: bold;
        background: $primary-darken-2;
        padding: 0 1;
    }
    #shell_buttons {
        height: auto;
        align: center middle;
    }
    #shell_buttons Button {
        margin: 0 1;
        height: 1;
        border: none;
        padding: 0;
        width: 14;
    }
    """
    # Priority, so these keys reach the shell instead of quitting VaultOS or moving focus
    BINDINGS = [
        Binding(CLOSE_KEY, "close", "Close", priority=True),
        Binding("ctrl+q", "send('\x11')", show=False, priority=True),
        Binding("ctrl+c", "send('\x03')", show=False, priority=True),
        Binding("tab", "send('\t')", show=False, priority=True),
        Binding("shift+tab", "send('\x1b[Z')", show=False, priority=True),
    ]

    def __init__(self, session, title):
        super().__init__()
        self.session = session
        self.title_text = title
        self._closed = False
        self._started = time.monotonic()

    def compose(self) -> ComposeResult:
        with Vertical(id="shell_dialog"):
            yield Label(f"{self.title_text} — type 'exit' or press Ctrl+] to close", id="shell_title")
            yield TerminalView(self.session, id="shell_view")
            with Horizontal(id="shell_buttons"):
                yield Button("Close", variant="primary", id="btn_shell_close")

    def on_mount(self):
        self.query_one(TerminalView).focus()

    def action_send(self, text):
        self.query_one(TerminalView)._send_text(text)

    def _finish(self, exit_code):
        if self._closed:
            return
        self._closed = True
        try:
            self.session.close()
        except Exception:
            pass
        self.dismiss(exit_code)

    def on_terminal_view_ended(self, message):
        try:
            code = self.session.exit_code()
        except Exception:
            code = None
        lines = [line for line in self.query_one(TerminalView).text() if line]
        self._finish({
            "code": code,
            "seconds": time.monotonic() - self._started,
            "message": lines[-1] if lines else "",
        })

    def action_close(self):
        # Run in this screen's own message loop, like the Ended handler
        self.call_later(self._finish, None)

    @on(Button.Pressed, "#btn_shell_close")
    def on_close_button(self):
        self.action_close()

    def on_unmount(self):
        if not self._closed:
            self._closed = True
            try:
                self.session.close()
            except Exception:
                pass
