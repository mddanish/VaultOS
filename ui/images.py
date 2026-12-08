import time

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Label, ProgressBar, TabbedContent, TabPane, Tab, Tabs

from config import format_bytes, format_desktop_label, format_os_label
from ui.modals import ConfirmModal


class ImagesModal(ModalScreen):
    """
    Installed: lists VaultOS images and removes unused ones.
    App Store: every desktop, filtered as Downloaded / Available / Updates, to
    download ahead of time, update or remove, with a percentage progress bar.
    """
    CSS = """
    ImagesModal {
        align: center middle;
    }
    #images_dialog {
        width: 90%;
        max-width: 130;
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
    #images_status, #store_status, #store_checked {
        height: auto;
        color: $text-muted;
    }
    #store_top {
        height: auto;
    }
    #store_filter {
        width: 1fr;
    }
    #store_checked {
        width: auto;
        padding: 1 1 0 1;
    }
    #store_progress_row {
        height: auto;
    }
    #store_progress_row.hidden {
        display: none;
    }
    #store_progress_label {
        width: 1fr;
        height: 1;
    }
    #store_progress {
        width: auto;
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
        width: 18;
    }
    """
    BINDINGS = [("escape", "close", "Close")]

    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.images = []
        self.catalog = []
        self.catalog_loaded = False
        self.updates = {}            # ref -> True / False / None (unknown)
        self.updates_checked = None  # time.time() of the last check
        self.filter = "downloaded"
        self.rows = []
        self._message = None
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
                with TabPane("App Store", id="tab_store"):
                    with Horizontal(id="store_top"):
                        yield Tabs(
                            Tab("Downloaded", id="downloaded"), Tab("Available", id="available"),
                            Tab("Updates", id="updates"), id="store_filter",
                        )
                        yield Label("", id="store_checked")
                    yield DataTable(id="store_table", cursor_type="row", zebra_stripes=True)
                    with Horizontal(id="store_progress_row", classes="hidden"):
                        yield Label("", id="store_progress_label", markup=False)
                        yield ProgressBar(total=100, show_eta=False, id="store_progress")
                    yield Label("Loading...", id="store_status", markup=False)
                    with Horizontal(id="store_buttons", classes="image-buttons"):
                        yield Button("Download", variant="primary", id="btn_store_pull")
                        yield Button("Check Updates", variant="default", id="btn_store_check")
                        yield Button("Update All", variant="warning", id="btn_store_update_all")
                        yield Button("Remove", variant="error", id="btn_store_remove")
                        yield Button("Close", variant="default", id="btn_store_close")

    def on_mount(self):
        table = self.query_one("#images_table", DataTable)
        table.add_column("Image", key="image")
        table.add_column("Size", key="size", width=9)
        table.add_column("Created", key="created", width=19)
        table.add_column("Status", key="status", width=8)
        store = self.query_one("#store_table", DataTable)
        store.add_column("OS", key="os", width=10)
        store.add_column("Desktop", key="desktop", width=18)
        store.add_column("Image", key="image")
        store.add_column("Status", key="status", width=36)
        self.load_images()

    @on(TabbedContent.TabActivated, "#images_tabs")
    def on_tab(self, event):
        if event.pane.id == "tab_store" and not self.catalog_loaded:
            self.busy = True
            self.load_catalog(check=True)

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

    # ---------- app store ----------

    @work(thread=True, exclusive=True, group="store")
    def load_catalog(self, message=None, check=False):
        """Loads the catalog; check=True also asks the registry for updates of downloaded images."""
        try:
            catalog = self.manager.catalog()
            error = None
        except Exception as e:
            catalog, error = [], str(e)
        updates = None
        if check and not error:
            refs = [e["image"] for e in catalog if e["downloaded"]]
            try:
                updates = self.manager.check_updates(refs) if refs else {}
            except Exception as e:
                error = f"Update check failed: {e}"
        self.app.call_from_thread(self._show_catalog, catalog, error or message, updates)

    def _show_catalog(self, catalog, message=None, updates=None):
        self.catalog = catalog
        self.catalog_loaded = True
        if updates is not None:
            self.updates = dict(updates)
            self.updates_checked = time.time()
        if message is not None:
            self._message = message
        self._render_store()
        self.busy = False

    def _lists(self):
        downloaded = [e for e in self.catalog if e["downloaded"]]
        return {
            "downloaded": downloaded,
            "available": [e for e in self.catalog if not e["downloaded"]],
            "updates": [e for e in downloaded if self.updates.get(e["image"])],
        }

    def _status(self, entry):
        if not entry["downloaded"]:
            return "not downloaded"
        parts = [format_bytes(entry["size"])]
        if entry["in_use"]:
            parts.append("in use")
        update = self.updates.get(entry["image"])
        if update:
            parts.append("update available")
        elif update is False:
            parts.append("up to date")
        return " · ".join(parts)

    def _render_store(self):
        lists = self._lists()
        tabs = self.query_one("#store_filter", Tabs)
        names = {"downloaded": "Downloaded", "available": "Available", "updates": "Updates"}
        for key, label in names.items():
            tabs.query_one(f"#{key}", Tab).label = f"{label} ({len(lists[key])})"
        table = self.query_one("#store_table", DataTable)
        table.clear()
        self.rows = lists[self.filter]
        for entry in self.rows:
            table.add_row(
                format_os_label(entry["os"]), format_desktop_label(entry["desktop"]),
                entry["image"], self._status(entry), key=entry["image"],
            )
        self.query_one("#btn_store_pull", Button).label = (
            "Download" if self.filter == "available" else "Update")
        checked = time.strftime("%H:%M:%S", time.localtime(self.updates_checked)) if self.updates_checked else "never"
        self.query_one("#store_checked", Label).update(f"Updates checked: {checked}")
        empty = {
            "downloaded": "No desktops downloaded yet. See Available.",
            "available": "Every desktop is downloaded.",
            "updates": "No updates found for downloaded desktops.",
        }
        summary = (f"{len(self.catalog)} desktops, {len(lists['downloaded'])} downloaded, "
                   f"{len(lists['updates'])} with updates.")
        if not self.rows:
            summary = f"{empty[self.filter]}  {summary}"
        message = self._message
        self.query_one("#store_status", Label).update(f"{message}  {summary}" if message else summary)

    @on(Tabs.TabActivated, "#store_filter")
    def on_filter(self, event):
        event.stop()
        self.filter = event.tab.id
        if self.catalog_loaded:
            self._render_store()

    def _selected_entry(self):
        table = self.query_one("#store_table", DataTable)
        rows = self.rows
        if not rows or table.cursor_row is None or table.cursor_row >= len(rows):
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return next((e for e in rows if e["image"] == key), None)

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

    @on(Button.Pressed, "#btn_store_check")
    def on_store_check(self):
        if self.busy:
            return
        self.busy = True
        self._message = "Checking for updates..."
        self.query_one("#store_status", Label).update(self._message)
        self.load_catalog("Update check done.", check=True)

    @on(Button.Pressed, "#btn_store_update_all")
    def on_store_update_all(self):
        if self.busy:
            return
        refs = [e["image"] for e in self._lists()["updates"]]
        if not refs:
            self.notify("No updates found. Press Check Updates first.")
            return
        self.busy = True
        self.pull_worker(refs)

    @on(Button.Pressed, "#btn_store_remove")
    def on_store_remove(self):
        if self.busy:
            return
        entry = self._selected_entry()
        if not entry or not entry["downloaded"]:
            self.notify("Select a downloaded desktop first.", severity="warning")
            return
        if entry["in_use"]:
            self.notify("This image is used by a container. Delete the container first.", severity="warning")
            return

        def confirmed(ok):
            if ok:
                self.busy = True
                self.store_remove_worker(entry["image"])

        self.app.push_screen(ConfirmModal(f"Remove {entry['image']}?", confirm_label="Remove"), confirmed)

    @work(thread=True, exclusive=True, group="store")
    def store_remove_worker(self, ref):
        try:
            image = next((i for i in self.manager.list_images() if ref in i["tags"]), None)
            if image is None:
                message = f"{ref} is not downloaded."
            else:
                self.manager.remove_image(image)
                message = f"Removed {ref}."
        except Exception as e:
            message = f"Remove failed: {e}"
            self.app.call_from_thread(self.notify, message, severity="error", timeout=10)
        self.updates.pop(ref, None)
        self.app.call_from_thread(self.load_catalog, message)
        self.app.call_from_thread(self.load_images)

    def _show_progress(self, label=None, percent=None, visible=True):
        row = self.query_one("#store_progress_row")
        row.set_class(not visible, "hidden")
        if label is not None:
            self.query_one("#store_progress_label", Label).update(label)
        if percent is not None:
            self.query_one("#store_progress", ProgressBar).update(progress=percent)

    def _progress(self, title, message):
        # Pull output is very chatty: show at most a few updates per second
        now = time.monotonic()
        if now - self._last_progress >= 0.25:
            self._last_progress = now
            self.app.call_from_thread(self._show_progress, f"{title}: {message}"[:200])

    @work(thread=True, exclusive=True, group="store")
    def pull_worker(self, refs):
        results, errors = [], []
        for n, ref in enumerate(refs, 1):
            title = ref.rsplit(":", 1)[-1] + (f" ({n}/{len(refs)})" if len(refs) > 1 else "")
            self.app.call_from_thread(self._show_progress, f"{title}: starting", 0)
            try:
                outcome = self.manager.pull_image(
                    ref,
                    lambda m, t=title: self._progress(t, m),
                    lambda p: self.app.call_from_thread(self._show_progress, None, p),
                )
                self.updates[ref] = False
                results.append(f"{ref.rsplit(':', 1)[-1]} {outcome}")
            except Exception as e:
                errors.append(str(e))
        self.app.call_from_thread(self._show_progress, "", 0, False)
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
