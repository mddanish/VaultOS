from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Label, Input, RadioSet, RadioButton, Select, Checkbox, ProgressBar
from textual.screen import ModalScreen
from textual import on
import os
import sys
from templates import validate_template_name
from config import (
    OS_OPTIONS, OS_DESKTOP_MAP, get_desktop_label, is_app_group, DEFAULT_CPUS, DEFAULT_MEMORY_GB, VERSION,
    parse_timer_seconds, validate_port, validate_username, host_mode_ports,
    validate_cpus, validate_image_ref, validate_memory_gb, validate_web_login,
)

def select_is_blank(select):
    """True when a Select has no choice (works across Textual versions)."""
    if hasattr(select, "is_blank"):
        return select.is_blank()
    return select.value in (Select.BLANK, None)


def select_clear(select):
    """Clears a Select's choice (works across Textual versions)."""
    if hasattr(select, "clear"):
        select.clear()
    else:
        select.value = Select.BLANK


class AboutModal(ModalScreen):
    """Modal to show about information."""
    CSS = """
    AboutModal {
        align: center middle;
    }
    #about_dialog {
        width: 50;
        height: auto;
        border: heavy $accent;
        background: $surface;
        padding: 1 2;
    }
    #about_title {
        text-style: bold;
        width: 100%;
        text-align: center;
        margin-bottom: 1;
        background: $primary;
        color: $text;
        padding: 1;
    }
    .about-item {
        width: 100%;
        text-align: center;
        margin-bottom: 1;
    }
    #close_btn {
        width: 100%;
        margin-top: 1;
    }
    """
    def compose(self) -> ComposeResult:
        with Vertical(id="about_dialog"):
            yield Label(f"VaultOS v{VERSION}", id="about_title")
            yield Label("Desktop Container Manager", classes="about-item")
            yield Label("", classes="about-item") # Spacer
            yield Label("Developer: Mohammed Danish Amber", classes="about-item")
            yield Label("Email: md.danish.amber@live.com", classes="about-item")
            yield Label("Repo: github.com/mddanish/vaultos", classes="about-item")
            yield Button("Close", id="close_btn")
    
    @on(Button.Pressed, "#close_btn")
    def on_close(self):
        self.dismiss()

class DownloadProgressModal(ModalScreen):
    """Modal to show download progress."""
    CSS = """
    DownloadProgressModal {
        align: center middle;
    }
    #download_dialog {
        width: 60;
        height: auto;
        border: heavy $accent;
        background: $surface;
        padding: 1 2;
    }
    #dl_title {
        text-style: bold;
        width: 100%;
        text-align: center;
        margin-bottom: 1;
    }
    #dl_status {
        width: 100%;
        text-align: center;
    }
    #dl_bar {
        width: 100%;
        margin-top: 1;
    }
    """
    def compose(self) -> ComposeResult:
        with Vertical(id="download_dialog"):
            yield Label("Downloading Image...", id="dl_title")
            yield Label("Connecting to the registry...", id="dl_status", markup=False)
            yield ProgressBar(total=100, show_eta=False, id="dl_bar")

    def update_status(self, msg: str):
        self.query_one("#dl_status", Label).update(msg)

    def update_percent(self, value: int):
        self.query_one("#dl_bar", ProgressBar).update(progress=value)

class CreateContainerModal(ModalScreen):
    """Modal dialog to create a new container with a Wizard flow."""

    def __init__(self, templates=None):
        super().__init__()
        self.templates = templates  # TemplateStore or None
        self.pending_desktop = None
    CSS = """
    CreateContainerModal {
        align: center middle;
    }
    #dialog {
        width: 70%;
        max-width: 80;
        height: auto;
        max-height: 90%;
        border: heavy $accent;
        background: $surface;
        padding: 0 1; 
    }
    #wizard_title {
        text-style: bold;
        background: $primary-darken-2;
        color: $text;
        width: 100%;
        text-align: center;
        padding: 1;
        margin-bottom: 1;
    }
    .step-container {
        height: 1fr;
        width: 100%;
        padding: 0 1;
        overflow-y: auto; /* Allow scrolling within the step if needed */
    }
    .hidden {
        display: none;
    }
    Label {
        margin-top: 1;
        color: $text-muted;
    }
    Input {
        margin-bottom: 0;
        border: tall $primary; 
        height: 3;
    }
    Select {
        margin-bottom: 1;
    }
    RadioSet {
        margin-bottom: 1;
        border: none;
    }
    .pair {
        height: auto;
    }
    #template_pick {
        height: auto;
    }
    #template_pick Select {
        width: 1fr;
    }
    #btn_tpl_delete {
        width: 8;
        min-width: 8;
        height: 3;
        margin-left: 1;
    }
    .pair Vertical {
        width: 1fr;
        height: auto;
        padding-right: 1;
    }
    #buttons {
        margin-top: 2;
        margin-bottom: 1;
        align: center middle;
        height: auto;
        dock: bottom; /* Ensure it stays at bottom if content grows */
        width: 100%;
    }
    #buttons Button {
        margin: 0 1; 
        height: 1;
        border: none;
        padding: 0;
        width: 14;
        content-align: center middle;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label("Create Container - Step 1/3", id="wizard_title")
            
            # --- STEP 1: BASICS ---
            with Vertical(id="step_1", classes="step-container"):
                if self.templates is not None:
                    with Horizontal(classes="pair", id="template_row"):
                        with Vertical():
                            yield Label("Template")
                            with Horizontal(id="template_pick"):
                                yield Select(self._template_options(), prompt="None", id="template_select")
                                yield Button("Delete", id="btn_tpl_delete", disabled=True)
                        with Vertical():
                            yield Label("Save settings as template (optional)")
                            yield Input(placeholder="template name", id="template_save_name")

                with Horizontal(classes="pair"):
                    with Vertical():
                        yield Label("Container Name")
                        yield Input(placeholder="my-vault", id="name")
                    with Vertical():
                        yield Label("Port (https://localhost:<port>)")
                        yield Input(placeholder="3001", id="port", type="integer")

                with Horizontal(classes="pair"):
                    with Vertical():
                        yield Label("CPU Cores")
                        yield Input(value=str(DEFAULT_CPUS), id="cpus", type="number")
                    with Vertical():
                        yield Label("Memory (GB)")
                        yield Input(value=str(DEFAULT_MEMORY_GB), id="memory_gb", type="number")

                yield Label("Desktop Login (optional, leave password empty for no login)")
                with Horizontal(classes="pair"):
                    with Vertical():
                        yield Label("Login User")
                        yield Input(placeholder="abc", id="web_user")
                    with Vertical():
                        yield Label("Password (min 8)")
                        yield Input(placeholder="password", id="web_password", password=True)

                with Horizontal(classes="pair"):
                    with Vertical():
                        yield Label("Mode")
                        with RadioSet(id="mode_select"):
                            yield RadioButton("Default", id="mode-default", value=True)
                            yield RadioButton("Persistent", id="mode-persistent")
                            yield RadioButton("Ephemeral", id="mode-ephemeral")
                    with Vertical():
                        yield Label("Network")
                        with RadioSet(id="network_select"):
                            yield RadioButton("Bridge (port mapped)", id="net-bridge", value=True)
                            yield RadioButton("Host (uses port, port+1)", id="net-host")

                yield Checkbox("Harden desktop (no sudo, terminals or file transfers)", id="chk_harden")
                yield Checkbox("GPU acceleration (passes /dev/dri, Linux only)", id="chk_gpu")

            # --- STEP 2: DETAILS ---
            with Vertical(id="step_2", classes="step-container hidden"):
                yield Label("OS or app type:")
                yield Select(OS_OPTIONS, prompt="Select OS", id="os_select")
                
                yield Label("Desktop Environment:", id="desktop_label")
                yield Select([], prompt="Select OS First", id="desktop_select", disabled=True)

                yield Label("Custom image (optional, replaces OS and Desktop):")
                yield Input(placeholder="lscr.io/linuxserver/webtop:ubuntu-kde", id="custom_image")
                
                # Ephemeral Fields
                with Vertical(id="ephemeral_fields", classes="hidden"):
                    yield Label("Timer (e.g. 30s, 15m, 2h, 1d):")
                    yield Input(placeholder="30s", id="timer")

                # Persistent Fields
                with Vertical(id="persistent_fields", classes="hidden"):
                    yield Label("Volume Path (Host):")
                    vol_ph = "C:/data/config" if sys.platform == "win32" else "/data/config"
                    yield Input(placeholder=vol_ph, id="volume_path")
                    yield Checkbox("Enable Advanced Options", id="chk_advanced")

            # --- STEP 3: ADVANCED ---
            with Vertical(id="step_3", classes="step-container hidden"):
                yield Label("Advanced Configuration")
                yield Label("Username:")
                yield Input(placeholder="devuser", id="adv_user")
                yield Label("Home Directory Map (Host):")
                home_ph = "C:/data/home" if sys.platform == "win32" else "/data/home"
                yield Input(placeholder=home_ph, id="adv_home")

            # --- BUTTONS ---
            with Horizontal(id="buttons"):
                yield Button("Cancel", variant="error", id="btn_wiz_cancel")
                yield Button("Back", variant="default", id="btn_wiz_back", disabled=True)
                yield Button("Next", variant="primary", id="btn_wiz_next", disabled=True)
                yield Button("Create", variant="success", id="btn_wiz_create", disabled=True)

    def on_mount(self):
        self.current_step = 1
        self.mode = "default"
        # Trigger validation/UI update
        self.refresh_ui()

    # ---------- templates ----------

    def _template_options(self):
        return [(n, n) for n in self.templates.names()] if self.templates else []

    @on(Select.Changed, "#template_select")
    def on_template_change(self, event: Select.Changed):
        chosen = not select_is_blank(event.select)
        self.query_one("#btn_tpl_delete", Button).disabled = not chosen
        if chosen:
            self.apply_template(self.templates.get(event.value))

    @on(Button.Pressed, "#btn_tpl_delete")
    def on_template_delete(self):
        select = self.query_one("#template_select", Select)
        if select_is_blank(select):
            return
        name = select.value
        self.templates.delete(name)
        select.set_options(self._template_options())
        select_clear(select)
        self.query_one("#btn_tpl_delete", Button).disabled = True
        self.notify(f"Template '{name}' deleted.")

    def apply_template(self, t):
        """Fills the wizard from a template dict (keys as in templates.TEMPLATE_FIELDS)."""
        def set_input(widget_id, key):
            if key in t:
                self.query_one(widget_id, Input).value = str(t[key])

        set_input("#cpus", "cpus")
        set_input("#memory_gb", "memory_gb")
        set_input("#web_user", "web_user")
        set_input("#timer", "timer")
        set_input("#custom_image", "image")
        set_input("#volume_path", "volume")
        set_input("#adv_user", "username")
        set_input("#adv_home", "homedir")
        self.query_one("#chk_advanced", Checkbox).value = bool(t.get("advanced"))
        self.query_one("#chk_harden", Checkbox).value = bool(t.get("harden"))
        self.query_one("#chk_gpu", Checkbox).value = bool(t.get("gpu"))

        mode = t.get("type", "default")
        if mode in ("default", "persistent", "ephemeral"):
            self.query_one(f"#mode-{mode}", RadioButton).value = True
            self.mode = mode
        network = t.get("network", "bridge")
        if network in ("bridge", "host"):
            self.query_one(f"#net-{network}", RadioButton).value = True

        os_select = self.query_one("#os_select", Select)
        if t.get("os") in OS_DESKTOP_MAP:
            # Desktop options load when the OS changes; set the desktop then.
            self.pending_desktop = t.get("desktop")
            if os_select.value == t["os"]:
                self._apply_pending_desktop()
            else:
                os_select.value = t["os"]
        self.refresh_ui()

    def _apply_pending_desktop(self):
        desktop, self.pending_desktop = self.pending_desktop, None
        os_val = self.query_one("#os_select", Select).value
        if desktop and desktop in OS_DESKTOP_MAP.get(os_val, []):
            self.query_one("#desktop_select", Select).value = desktop

    @on(Select.Changed, "#os_select")
    def on_os_change(self, event: Select.Changed):
        os_val = event.value
        desktop_select = self.query_one("#desktop_select", Select)
        
        if select_is_blank(event.select) or not os_val:
            desktop_select.set_options([])
            desktop_select.disabled = True
            desktop_select.prompt = "Select OS First"
        else:
            # Populate based on map
            options_keys = OS_DESKTOP_MAP.get(os_val, [])
            # Format options
            options = [(get_desktop_label(k), k) for k in options_keys]
            
            desktop_select.set_options(options)
            desktop_select.disabled = False
            app = is_app_group(os_val)
            desktop_select.prompt = "Select App" if app else "Select Desktop"
            self.query_one("#desktop_label", Label).update("App:" if app else "Desktop Environment:")
            # A custom user and home folder are for desktops, not single-app images
            advanced = self.query_one("#chk_advanced", Checkbox)
            advanced.disabled = app
            if app:
                advanced.value = False
            
            # Reset value to blank to force user selection (unless a template set it)
            if options:
                select_clear(desktop_select)
            if self.pending_desktop:
                self._apply_pending_desktop()

    @on(RadioSet.Changed, "#mode_select")
    def on_mode_change(self, event):
        sid = event.pressed.id 
        if "default" in sid: self.mode = "default"
        elif "persistent" in sid: self.mode = "persistent"
        elif "ephemeral" in sid: self.mode = "ephemeral"
        self.refresh_ui()

    @on(Button.Pressed, "#btn_wiz_cancel")
    def on_cancel(self):
        self.dismiss()

    @on(Button.Pressed, "#btn_wiz_back")
    def on_back(self):
        if self.current_step > 1:
            self.current_step -= 1
            self.refresh_ui()

    @on(Button.Pressed, "#btn_wiz_next")
    def on_next(self):
        # Validate before moving next
        if not self.validate_current_step():
            return
            
        if self.current_step < 3:
            self.current_step += 1
            self.refresh_ui()

    @on(Button.Pressed, "#btn_wiz_create")
    def on_create_btn(self):
        # Validate current step before finishing
        if not self.validate_current_step():
            return
        self.finish_creation()

    def _network(self):
        return "host" if self.query_one("#net-host", RadioButton).value else "bridge"

    def validate_current_step(self) -> bool:
        if self.current_step == 1:
            name = self.query_one("#name", Input).value
            port = self.query_one("#port", Input).value
            if not name or not port:
                self.notify("Name and Port are required!", severity="error")
                return False
            try:
                validate_port(port)
                if self._network() == "host":
                    host_mode_ports(port)
                validate_cpus(self.query_one("#cpus", Input).value, os.cpu_count())
                validate_memory_gb(self.query_one("#memory_gb", Input).value)
                validate_web_login(
                    self.query_one("#web_user", Input).value,
                    self.query_one("#web_password", Input).value,
                )
            except ValueError as e:
                self.notify(str(e), severity="error")
                return False
            if self.templates is not None:
                save_name = self.query_one("#template_save_name", Input).value
                if save_name.strip():
                    try:
                        validate_template_name(save_name)
                    except ValueError as e:
                        self.notify(str(e), severity="error")
                        return False

        elif self.current_step == 2:
            custom = self.query_one("#custom_image", Input).value.strip()
            if custom:
                try:
                    validate_image_ref(custom)
                except ValueError as e:
                    self.notify(str(e), severity="error")
                    return False
            elif select_is_blank(self.query_one("#os_select", Select)) or \
                    select_is_blank(self.query_one("#desktop_select", Select)):
                self.notify("OS and Desktop (or a custom image) are required!", severity="error")
                return False
            
            if self.mode == "ephemeral":
                timer = self.query_one("#timer", Input).value
                if not timer:
                    self.notify("Timer is required!", severity="error")
                    return False
                try:
                    parse_timer_seconds(timer)
                except ValueError as e:
                    self.notify(str(e), severity="error")
                    return False
            
            if self.mode == "persistent":
                vol = self.query_one("#volume_path", Input).value
                if not vol:
                     self.notify("Volume Path is required!", severity="error")
                     return False

        elif self.current_step == 3:
            user = self.query_one("#adv_user", Input).value
            home = self.query_one("#adv_home", Input).value
            if not user or not home:
                self.notify("Username and Home Path are required!", severity="error")
                return False
            try:
                validate_username(user)
            except ValueError as e:
                self.notify(str(e), severity="error")
                return False
                 
        return True

    @on(Checkbox.Changed, "#chk_advanced")
    def on_advanced_toggle(self, event: Checkbox.Changed):
        # Just refresh UI to update buttons
        self.refresh_ui()

    def refresh_ui(self):
        # Update Steps Visibility
        for i in range(1, 4):
            step = self.query_one(f"#step_{i}")
            if i == self.current_step:
                step.remove_class("hidden")
            else:
                step.add_class("hidden")
        
        # Update Title
        self.query_one("#wizard_title", Label).update(f"Create Container - Step {self.current_step}/3")
        
        # Button Logic
        btn_back = self.query_one("#btn_wiz_back")
        btn_next = self.query_one("#btn_wiz_next")
        btn_create = self.query_one("#btn_wiz_create")
        
        # Back Button
        btn_back.disabled = (self.current_step == 1)
        btn_back.remove_class("hidden")

        # Next / Create Logic
        if self.current_step == 1:
            if self.mode == "default":
                btn_next.disabled = True
                btn_create.disabled = False
            else: # Ephemeral or Persistent
                btn_next.disabled = False
                btn_create.disabled = True
        
        elif self.current_step == 2:
            if self.mode == "ephemeral":
                btn_next.disabled = True
                btn_create.disabled = False
            elif self.mode == "persistent":
                # Check Advanced Checkbox
                try:
                    is_adv = self.query_one("#chk_advanced", Checkbox).value
                    if is_adv:
                        btn_next.disabled = False
                        btn_create.disabled = True
                    else:
                        btn_next.disabled = True
                        btn_create.disabled = False
                except Exception:
                    # Safeguard if widget not ready
                    pass
        
        elif self.current_step == 3:
            btn_next.disabled = True
            btn_create.disabled = False

        # Update Step 2 dynamic visibility for fields
        if self.current_step == 2:
            eph = self.query_one("#ephemeral_fields")
            pers = self.query_one("#persistent_fields")
            if self.mode == "ephemeral":
                eph.remove_class("hidden")
                pers.add_class("hidden")
            elif self.mode == "persistent":
                eph.add_class("hidden")
                pers.remove_class("hidden")

    def finish_creation(self):
        # Gather all data
        config = {
            "name": self.query_one("#name", Input).value,
            "port": self.query_one("#port", Input).value,
            "type": self.mode,
            "network": self._network(),
            "harden": self.query_one("#chk_harden", Checkbox).value,
            "gpu": self.query_one("#chk_gpu", Checkbox).value,
            "cpus": self.query_one("#cpus", Input).value,
            "memory_gb": self.query_one("#memory_gb", Input).value,
            "web_user": self.query_one("#web_user", Input).value,
            "web_password": self.query_one("#web_password", Input).value,
        }
        
        if self.mode != "default":
            custom = self.query_one("#custom_image", Input).value.strip()
            if custom:
                config["image"] = validate_image_ref(custom)
            else:
                config["os"] = self.query_one("#os_select", Select).value
                config["desktop"] = self.query_one("#desktop_select", Select).value
        
        if self.mode == "ephemeral":
            config["timer"] = self.query_one("#timer", Input).value
            
        if self.mode == "persistent":
            config["volume"] = self.query_one("#volume_path", Input).value
            is_adv = self.query_one("#chk_advanced", Checkbox).value
            config["advanced"] = is_adv
            if is_adv:
                config["username"] = self.query_one("#adv_user", Input).value
                config["homedir"] = self.query_one("#adv_home", Input).value

        if self.templates is not None:
            save_name = self.query_one("#template_save_name", Input).value.strip()
            if save_name:
                try:
                    saved = self.templates.save(save_name, config)
                    self.notify(f"Template '{saved}' saved.")
                except (ValueError, OSError) as e:
                    self.notify(f"Template not saved: {e}", severity="error")

        self.dismiss(config)


class ConfirmModal(ModalScreen):
    """Yes/No question. Dismisses with True or False."""
    CSS = """
    ConfirmModal {
        align: center middle;
    }
    #confirm_dialog {
        width: 60;
        height: auto;
        border: heavy $error;
        background: $surface;
        padding: 1 2;
    }
    #confirm_msg {
        width: 100%;
        margin-bottom: 1;
    }
    #confirm_buttons {
        height: auto;
        align: center middle;
    }
    #confirm_buttons Button {
        margin: 0 1;
    }
    """
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, message: str, confirm_label: str = "Delete"):
        super().__init__()
        self.message = message
        self.confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm_dialog"):
            yield Label(self.message, id="confirm_msg")
            with Horizontal(id="confirm_buttons"):
                yield Button("Cancel", id="btn_confirm_no")
                yield Button(self.confirm_label, variant="error", id="btn_confirm_yes")

    def on_mount(self):
        self.query_one("#btn_confirm_no", Button).focus()

    def action_cancel(self):
        self.dismiss(False)

    @on(Button.Pressed, "#btn_confirm_no")
    def on_no(self):
        self.dismiss(False)

    @on(Button.Pressed, "#btn_confirm_yes")
    def on_yes(self):
        self.dismiss(True)


class ExpiryModal(ModalScreen):
    """
    Changes a container's expiry.
    Dismisses with ("set", seconds), ("never", None), or None when cancelled.
    """
    CSS = """
    ExpiryModal {
        align: center middle;
    }
    #expiry_dialog {
        width: 60;
        height: auto;
        border: heavy $accent;
        background: $surface;
        padding: 1 2;
    }
    #expiry_buttons {
        height: auto;
        align: center middle;
        margin-top: 1;
    }
    #expiry_buttons Button {
        margin: 0 1;
    }
    """
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, container_name: str, current: str):
        super().__init__()
        self.container_name = container_name
        self.current = current

    def compose(self) -> ComposeResult:
        with Vertical(id="expiry_dialog"):
            yield Label(f"Expiry for {self.container_name}")
            yield Label(f"Current: {self.current}")
            yield Label("New time left from now (e.g. 30m, 2h, 1d):")
            yield Input(placeholder="1h", id="expiry_timer")
            with Horizontal(id="expiry_buttons"):
                yield Button("Cancel", id="btn_expiry_cancel")
                yield Button("Never Expire", variant="warning", id="btn_expiry_never")
                yield Button("Set", variant="primary", id="btn_expiry_set")

    def action_cancel(self):
        self.dismiss(None)

    @on(Button.Pressed, "#btn_expiry_cancel")
    def on_cancel(self):
        self.dismiss(None)

    @on(Button.Pressed, "#btn_expiry_never")
    def on_never(self):
        self.dismiss(("never", None))

    @on(Input.Submitted, "#expiry_timer")
    @on(Button.Pressed, "#btn_expiry_set")
    def on_set(self):
        try:
            seconds = parse_timer_seconds(self.query_one("#expiry_timer", Input).value)
        except ValueError as e:
            self.notify(str(e), severity="error")
            return
        self.dismiss(("set", seconds))
