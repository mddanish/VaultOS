from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Label

from config import format_bytes
from ui.modals import ConfirmModal


class ImagesModal(ModalScreen):
    """Lists VaultOS images and removes unused ones."""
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
    #images_table {
        height: 1fr;
        border: solid $primary;
    }
    #images_status {
        height: auto;
        color: $text-muted;
    }
    #images_buttons {
        height: auto;
        align: center middle;
    }
    #images_buttons Button {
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
        self.busy = False

    def compose(self) -> ComposeResult:
        with Vertical(id="images_dialog"):
            yield Label("VaultOS Images (sizes include layers shared between images)", id="images_title")
            yield DataTable(id="images_table", cursor_type="row", zebra_stripes=True)
            yield Label("Loading...", id="images_status")
            with Horizontal(id="images_buttons"):
                yield Button("Remove Selected", variant="warning", id="btn_img_remove")
                yield Button("Remove All Unused", variant="error", id="btn_img_prune")
                yield Button("Close", variant="primary", id="btn_img_close")

    def on_mount(self):
        table = self.query_one("#images_table", DataTable)
        table.add_column("Image", key="image")
        table.add_column("Size", key="size", width=9)
        table.add_column("Created", key="created", width=19)
        table.add_column("Status", key="status", width=8)
        self.load_images()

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

    def action_close(self):
        self.dismiss()

    @on(Button.Pressed, "#btn_img_close")
    def on_close(self):
        self.dismiss()
