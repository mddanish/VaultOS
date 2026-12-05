import time

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Label, TabbedContent, TabPane

from config import format_bytes, format_desktop_label, format_os_label
from ui.modals import ConfirmModal


class ImagesModal(ModalScreen):
    """
    Installed: lists VaultOS images and removes unused ones.
    Store: every webtop desktop, to download ahead of time or update.
    """
    CSS = """
    ImagesModal {
        align: center middle;
    }
    #images_dialog {
        width: 90%;
        max-width: 120;
        height: 80%;
        border: heavy $accent;
        background: $surface;
        padding: 0 1;
    }
    #images_title {
        width: 100%;
        text-style: bold;
        background: $primary-darken-2;
        padding: 0 1;
    }
    TabbedContent, TabPane {
        height: 1fr;
    }
    #images_table, #store_table {
        height: 1fr;
        border: solid $primary;
    }
    #images_status, #store_status {
        height: auto;
        color: $text-muted;
    }
    .image-buttons {
        height: auto;
        align: center middle;
    }
    .image-buttons Button {
        margin: 0 1;
        height: 1;
        border: none;
        padding: 0;
        width: 20;
    }
    """
    BINDINGS = [("escape", "close", "Close")]

    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.images = []
        self.catalog = []
        self.catalog_loaded = False
        self.busy = False
        self._last_progress = 0.0

    def compose(self) -> ComposeResult:
        with Vertical(id="images_dialog"):
            yield Label("VaultOS Images (sizes include layers shared between images)", id="images_title")
            with TabbedContent(id="images_tabs"):
                with TabPane("Installed", id="tab_installed"):
                    yield DataTable(id="images_table", cursor_type="row", zebra_stripes=True)
                    yield Label("Loading...", id="images_status")
                    with Horizontal(id="images_buttons", classes="image-buttons"):
                        yield Button("Remove Selected", variant="warning", id="btn_img_remove")
                        yield Button("Remove All Unused", variant="error", id="btn_img_prune")
                        yield Button("Close", variant="primary", id="btn_img_close")
                with TabPane("Store", id="tab_store"):
                    yield DataTable(id="store_table", cursor_type="row", zebra_stripes=True)
                    yield Label("Loading...", id="store_status")
                    with Horizontal(id="store_buttons", classes="image-buttons"):
                        yield Button("Download / Update", variant="primary", id="btn_store_pull")
                        yield Button("Update All", variant="warning", id="btn_store_update_all")
                        yield Button("Close", variant="default", id="btn_store_close")

    def on_mount(self):
        table = self.query_one("#images_table", DataTable)
        table.add_column("Image", key="image")
        table.add_column("Size", key="size", width=9)
        table.add_column("Created", key="created", width=19)
        table.add_column("Status", key="status", width=8)
        store = self.query_one("#store_table", DataTable)
        store.add_column("OS", key="os", width=8)
        store.add_column("Desktop", key="desktop", width=8)
        store.add_column("Image", key="image")
        store.add_column("Status", key="status", width=16)
        self.load_images()

    @on(TabbedContent.TabActivated, "#images_tabs")
    def on_tab(self, event):
        if event.pane.id == "tab_store" and not self.catalog_loaded:
            self.load_catalog()

    # ---------- data ----------

    @work(thread=True, exclusive=True, group="images")
    def load_images(self, message=None):
        try:
            images = self.manager.list_images()
            error = None
        except Exception as e:
            images, error = [], str(e)
        self.app.call_from_thread(self._show, images, error or message)

    def _show(self, images, message=None):
        self.images = images
        table = self.query_one("#images_table", DataTable)
        table.clear()
        for img in images:
            table.add_row(
                ", ".join(img["tags"]),
                format_bytes(img["size"]),
                img["created"][:19].replace("T", " "),
                "in use" if img["in_use"] else "unused",
                key=img["id"],
            )
        unused = [i for i in images if not i["in_use"]]
        summary = f"{len(images)} images, {len(unused)} unused ({format_bytes(sum(i['size'] for i in unused))})."
        self.query_one("#images_status", Label).update(f"{message}  {summary}" if message else summary)
        self.busy = False

    def _selected(self):
        table = self.query_one("#images_table", DataTable)
        if not self.images or table.cursor_row is None or table.cursor_row >= len(self.images):
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return next((i for i in self.images if i["id"] == key), None)

    # ---------- actions ----------

    @on(Button.Pressed, "#btn_img_remove")
    def on_remove(self):
        if self.busy:
            return
        image = self._selected()
        if not image:
            self.notify("Select an image first.", severity="warning")
            return
        if image["in_use"]:
            self.notify("This image is used by a container. Delete the container first.", severity="warning")
            return
        name = ", ".join(image["tags"])

        def confirmed(ok):
            if ok:
                self.busy = True
                self.remove_worker([image])

        self.app.push_screen(ConfirmModal(f"Remove image {name}?", confirm_label="Remove"), confirmed)

    @on(Button.Pressed, "#btn_img_prune")
    def on_prune(self):
        if self.busy:
            return
        unused = [i for i in self.images if not i["in_use"]]
        if not unused:
            self.notify("No unused images.")
            return
        size = format_bytes(sum(i["size"] for i in unused))

        def confirmed(ok):
            if ok:
                self.busy = True
                self.remove_worker(None)

        self.app.push_screen(
            ConfirmModal(f"Remove {len(unused)} unused VaultOS images (up to {size})?\n"
                         "They will be downloaded again when needed.", confirm_label="Remove"),
            confirmed,
        )

    @work(thread=True, exclusive=True, group="images")
    def remove_worker(self, images):
        """images=None removes all unused images."""
        try:
            if images is None:
                removed, errors = self.manager.remove_unused_images()
            else:
                removed, errors = [], []
                for img in images:
                    try:
                        self.manager.remove_image(img)
                        removed.extend(img["tags"])
                    except RuntimeError as e:
                        errors.append(str(e))
        except Exception as e:
            removed, errors = [], [str(e)]
        message = f"Removed {len(removed)} tag(s)."
        if errors:
            message += f" {len(errors)} failed: {errors[0]}"
            self.app.call_from_thread(self.notify, errors[0], severity="error", timeout=10)
        self.app.call_from_thread(self.load_images, message)

    # ---------- store ----------

    @work(thread=True, exclusive=True, group="store")
    def load_catalog(self, message=None):
        try:
            catalog = self.manager.catalog()
            error = None
        except Exception as e:
            catalog, error = [], str(e)
        self.app.call_from_thread(self._show_catalog, catalog, error or message)

    def _show_catalog(self, catalog, message=None):
        self.catalog = catalog
        self.catalog_loaded = True
        table = self.query_one("#store_table", DataTable)
        table.clear()
        for entry in catalog:
            if entry["in_use"]:
                status = f"in use {format_bytes(entry['size'])}"
            elif entry["downloaded"]:
                status = format_bytes(entry["size"])
            else:
                status = "not downloaded"
            table.add_row(
                format_os_label(entry["os"]), format_desktop_label(entry["desktop"]),
                entry["image"], status, key=entry["image"],
            )
        have = sum(1 for e in catalog if e["downloaded"])
        summary = f"{len(catalog)} desktops, {have} downloaded."
        self.query_one("#store_status", Label).update(f"{message}  {summary}" if message else summary)
        self.busy = False

    def _selected_entry(self):
        table = self.query_one("#store_table", DataTable)
        if not self.catalog or table.cursor_row is None or table.cursor_row >= len(self.catalog):
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return next((e for e in self.catalog if e["image"] == key), None)

    @on(Button.Pressed, "#btn_store_pull")
    def on_store_pull(self):
        if self.busy:
            return
        entry = self._selected_entry()
        if not entry:
            self.notify("Select a desktop first.", severity="warning")
            return
        self.busy = True
        self.pull_worker([entry["image"]])

    @on(Button.Pressed, "#btn_store_update_all")
    def on_store_update_all(self):
        if self.busy:
            return
        refs = [e["image"] for e in self.catalog if e["downloaded"]]
        if not refs:
            self.notify("No downloaded desktops to update.")
            return
        self.busy = True
        self.pull_worker(refs)

    def _progress(self, ref, message):
        # Pull output is very chatty: show at most a few updates per second
        now = time.monotonic()
        if now - self._last_progress >= 0.25:
            self._last_progress = now
            self.app.call_from_thread(self.query_one("#store_status", Label).update, f"{ref}: {message}")

    @work(thread=True, exclusive=True, group="store")
    def pull_worker(self, refs):
        results, errors = [], []
        for ref in refs:
            try:
                outcome = self.manager.pull_image(ref, lambda m, r=ref: self._progress(r, m))
                results.append(f"{ref.rsplit(':', 1)[-1]} {outcome}")
            except Exception as e:
                errors.append(str(e))
        message = "; ".join(results)
        if any(r.endswith(" updated") for r in results):
            message += ". Re-create containers to use updated images"
        if errors:
            message += f" {len(errors)} failed: {errors[0]}"
            self.app.call_from_thread(self.notify, errors[0], severity="error", timeout=10)
        self.app.call_from_thread(self.load_catalog, message.strip("; ") + ".")
        self.app.call_from_thread(self.load_images)

    def action_close(self):
        self.dismiss()

    @on(Button.Pressed, "#btn_img_close")
    @on(Button.Pressed, "#btn_store_close")
    def on_close(self):
        self.dismiss()
