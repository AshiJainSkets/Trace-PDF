"""Overlay Pages (native): earlier linework red, revised blue, shared linework dark (multiply compositing).

Matching and automatic alignment are the existing engine (app.core.overlay); only the screen is new.
"""
from pathlib import Path

from PySide6.QtCore import QRectF, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap, QTransform
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea, QSlider,
                               QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from . import engine, preview
from .canvas import PageLayer, PdfCanvas, affine, page_rect
from .widgets import TOOL_STYLE, PageStrip, ToolScreen, confirm_delete, icon, make_action, page_actions, run_async, step_cards, tooltip

EARLIER_RGB, REVISED_RGB = (205, 35, 70), (25, 105, 175)
DEFAULT_RGB = {"earlier": EARLIER_RGB, "revised": REVISED_RGB}
SIDE_NAMES = {"earlier": "Earlier", "revised": "Revised"}
settings = QSettings("SKETS Studio", "Trace PDF")


def layer_rgb(side):
    """The ink colour of a layer: red / blue unless changed with right-click › Get Settings (remembered)."""
    colour = QColor(settings.value(f"overlay/{side}_colour", ""))
    return (colour.red(), colour.green(), colour.blue()) if colour.isValid() else DEFAULT_RGB[side]


def swatch(rgb, size=14):
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(*rgb))
    return QIcon(pixmap)


class LayerSettings(QDialog):
    """Right-click › Get Settings on the Earlier / Revised button: the layer's ink colour."""

    def __init__(self, parent, side):
        super().__init__(parent)
        self.side, self.rgb = side, layer_rgb(side)
        self.setWindowTitle(f"{SIDE_NAMES[side]} layer settings")
        form = QFormLayout(self)
        form.addRow(QLabel(f"Linework that is only in the <b>{SIDE_NAMES[side].lower()}</b> PDF is drawn in this colour.", wordWrap=True))
        row = QHBoxLayout()
        self.button = QPushButton("Change colour…")
        self.button.clicked.connect(self.choose)
        default = QPushButton(f"Default ({'red' if side == 'earlier' else 'blue'})")
        default.clicked.connect(lambda: self.set_rgb(DEFAULT_RGB[side]))
        row.addWidget(self.button)
        row.addWidget(default)
        form.addRow("Colour", row)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.set_rgb(self.rgb)

    def set_rgb(self, rgb):
        self.rgb = tuple(rgb)
        self.button.setIcon(swatch(self.rgb))

    def choose(self):
        colour = QColorDialog.getColor(QColor(*self.rgb), self, f"{SIDE_NAMES[self.side]} colour")
        if colour.isValid():
            self.set_rgb((colour.red(), colour.green(), colour.blue()))


class FilePicker(QWidget):
    def __init__(self, caption):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(placeholderText="Choose a PDF…", readOnly=True)
        self.edit.textChanged.connect(lambda text: self.edit.setToolTip(text))
        button = QPushButton("Browse…")
        button.setIcon(icon("open", None, 16))
        button.setToolTip(f"Choose the {caption.lower()} PDF")
        button.clicked.connect(lambda: self.browse(caption))
        row.addWidget(self.edit, 1)
        row.addWidget(button)

    def browse(self, caption):
        path, _ = QFileDialog.getOpenFileName(self, caption, settings.value("last_dir", ""), "PDF drawings (*.pdf)")
        if path:
            settings.setValue("last_dir", str(Path(path).parent))
            self.edit.setText(path)

    def path(self):
        return self.edit.text()


def parse_pages(text, count=0):
    """Pages typed in a Pages box: '4' or '1-3, 7' -> [0, 1, 2, 6] (0-based, in the order typed, '9-7' counts down).
    Blank or 'all' -> None (all pages). Raises ValueError with a plain message; `count` (when known) checks the range."""
    text = text.strip().lower()
    if text in ("", "all", "all pages"):
        return None
    pages = []
    for part in filter(None, (p.strip() for p in text.replace(";", ",").split(","))):
        first, _, last = (s.strip() for s in part.partition("-"))
        if not first.isdigit() or not (last or first).isdigit():
            raise ValueError(f'"{part}" is not a page number. Type pages like 4 or 1-3, 7.')
        first, last = int(first), int(last or first)
        for page in (first, last):
            if page < 1 or (count and page > count):
                raise ValueError(f"Page {page} is not in the PDF" + (f", which has {count} pages." if count else "."))
        step = 1 if last >= first else -1
        pages += range(first - 1, last - 1 + step, step)
    return pages


class PageChoice(QWidget):
    """The Pages box under a PDF picker, as in Bluebeam's Compare Documents: blank = all pages, or pages such as 4 or 1-3, 7.
    Shows "of 37 pages" once the PDF is chosen; choosing another PDF clears the box."""

    def __init__(self, picker):
        super().__init__()
        self.count = 0
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(placeholderText="All pages")
        self.edit.setToolTip("Leave blank for all pages, or type the pages to compare, such as 4 or 1-3, 7")
        self.total = QLabel(objectName="Muted")
        row.addWidget(QLabel("Pages"))
        row.addWidget(self.edit, 1)
        row.addWidget(self.total)
        self.picker = picker
        picker.edit.textChanged.connect(self.pdf_changed)

    def pdf_changed(self, path):
        self.edit.clear()
        self.count = 0
        self.total.setText("")
        if path:
            from app.core import extraction
            run_async(extraction.page_count, path, done=lambda n: self.got_count(path, n))

    def got_count(self, path, count):
        if path == self.picker.path():   # not a PDF that was replaced while it was being counted
            self.count = count
            self.total.setText(f"of {count} page{'s' if count != 1 else ''}")


def start_page(key, title, tip, pickers, run_label, run, back, steps):
    """The tool's start screen, a full screen like the PDF tools (widgets.ToolScreen): the PDF pickers on the left with the
    status line and the main button under them, and 'how it works' cards on the right. Returns (screen, status, button);
    the caller ends the options with screen.side.addStretch(1)."""
    screen = ToolScreen(key, title, tip, back, "Cancel and go back")
    screen.section("1   Choose the PDFs")
    for label, picker in pickers:
        screen.side.addWidget(QLabel(label))
        screen.side.addWidget(picker)
    status = QLabel(objectName="Muted", wordWrap=True)
    button = QPushButton(run_label, objectName="Primary")
    button.setToolTip(tooltip(run_label, "Upload both PDFs and start; the progress is shown above this button"))
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(run)
    screen.footer.addWidget(status)
    screen.footer.addWidget(button)
    screen.main.addWidget(QLabel("HOW IT WORKS", objectName="StepTitle"))
    screen.main.addWidget(step_cards(steps, screen.colour))
    screen.main.addSpacing(8)
    screen.main.addWidget(QLabel("Tip: drop two PDFs anywhere on this screen to fill both boxes at once.", objectName="Hint"))
    screen.main.addStretch(1)
    return screen, status, button


class OverlayTool(QWidget):
    title = "Overlay Pages"
    key = "overlay"

    def __init__(self, shell):
        super().__init__()
        self.shell = shell
        self.job = None
        self.adjustments = {}
        self.auto = None
        self.drag_align = False
        self._drag_from = None
        self._drag_before = None              # the pair's alignment when a drag started (one undo step per drag)
        self.undo_stack, self.redo_stack = [], []   # alignment changes of the sheet pair on screen: (pair, values)
        self.poll = QTimer(self, interval=800, timeout=self.check_job)

        self.earlier_pick, self.revised_pick = FilePicker("Earlier revision"), FilePicker("Revised revision")
        self.start, self.start_status, self.start_button = start_page(
            "overlay", "Overlay Pages", "Stack two revisions of a drawing set. Earlier linework shows red, revised blue, and unchanged "
            "linework dark. Each PDF can have up to 500 pages; sheets are matched by drawing number, or pick the pages yourself.",
            [("Earlier PDF", self.earlier_pick), ("Revised PDF", self.revised_pick)], "Compare revisions", self.run, self.leave_start,
            [("open", "Choose two revisions", "The earlier and the revised PDF of the same drawing set, up to 500 pages each."),
             ("list", "Sheets are matched", "Pages are paired by drawing number, so a re-ordered set still lines up. "
                                            "Or type the pages to compare in the Pages boxes."),
             ("layers", "See what changed", "Earlier linework is red, revised blue, unchanged dark. Fade, hide or re-colour each layer."),
             ("move", "Align if needed", "Automatic alignment, or drag the revised layer and type exact offsets.")])
        # Pages boxes under each PDF (Bluebeam-style page choice): blank = all pages, matched by drawing number
        self.earlier_pages, self.revised_pages = PageChoice(self.earlier_pick), PageChoice(self.revised_pick)
        for picker, pages in ((self.earlier_pick, self.earlier_pages), (self.revised_pick, self.revised_pages)):
            self.start.side.insertWidget(self.start.side.indexOf(picker) + 1, pages)
        self.start.side.addWidget(QLabel("Leave Pages blank to pair sheets by drawing number. To pick the pages yourself, type "
                                         "them in both boxes, for example 4 and 7, or 1-3 and 5-7. They are paired in that order.",
                                         objectName="Hint", wordWrap=True))
        self.start.side.addStretch(1)

        self.canvas = PdfCanvas()
        self.canvas.pressed.connect(self.on_press)
        self.canvas.moved.connect(self.on_move)
        self.canvas.released.connect(self.on_release)
        self.pages = PageStrip(self.choose_earlier)
        self.pages.menu_actions = page_actions(self.edit_page)   # the strip shows the Earlier PDF's pages
        self.side = self._build_side()
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.pages)
        split.addWidget(self.canvas)
        split.addWidget(self.side)
        split.setStretchFactor(1, 1)
        split.setSizes([160, 1000, 300])
        self.stack = QStackedWidget()
        self.stack.addWidget(self.start)  # the start screen: before the first comparison, and for New comparison
        self.stack.addWidget(split)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stack)
        self.zoom_label, self.align_label = QLabel(), QLabel()
        self.canvas.zoomed.connect(lambda s: self.zoom_label.setText(f"{s * 100:.0f}%"))
        self.status_widgets = [self.align_label]
        self.status_right = [self.zoom_label]

    def _build_side(self):
        panel = QWidget(objectName="Panel")
        column = QVBoxLayout(panel)
        column.addWidget(QLabel("SHEETS", objectName="PanelTitle"))
        self.earlier_combo, self.revised_combo = QComboBox(), QComboBox()
        self.earlier_combo.activated.connect(lambda i: self.choose_earlier(self.earlier_combo.itemData(i)))
        self.revised_combo.activated.connect(lambda _i: self.show_pair())
        # Each list gets the full panel width (label above it) and a Browse button that swaps in another PDF for that side.
        for side, combo in (("earlier", self.earlier_combo), ("revised", self.revised_combo)):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.currentIndexChanged.connect(lambda _i, c=combo: c.setToolTip(c.currentText()))
            browse = QPushButton("Browse…")
            browse.setToolTip(f"Choose another {side} PDF; the overlay is prepared again with it")
            browse.clicked.connect(lambda _=False, s=side: self.replace_pdf(s))
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addWidget(combo, 1)
            row.addWidget(browse)
            column.addWidget(QLabel(SIDE_NAMES[side], objectName="Muted"))
            column.addLayout(row)
        self.match_info = QLabel(objectName="Muted", wordWrap=True)
        column.addWidget(self.match_info)
        layers = QGroupBox("Layers")
        grid = QFormLayout(layers)
        self.show_earlier, self.show_revised = QCheckBox("Earlier", checked=True), QCheckBox("Revised", checked=True)
        self.earlier_opacity, self.revised_opacity = QSlider(Qt.Horizontal), QSlider(Qt.Horizontal)
        for side, check, slider in (("earlier", self.show_earlier, self.earlier_opacity), ("revised", self.show_revised, self.revised_opacity)):
            slider.setRange(0, 100)
            slider.setValue(100)
            check.setIcon(swatch(layer_rgb(side)))
            check.toggled.connect(lambda on, s=side: self.layer_toggled(s, on))
            slider.valueChanged.connect(self.apply_layers)
            grid.addRow(check, slider)
        column.addWidget(layers)
        align = QGroupBox("Alignment of the revised layer")
        aform = QFormLayout(align)
        self.use_auto = QCheckBox("Use automatic alignment")
        self.use_auto.toggled.connect(self.apply_transform)
        aform.addRow(self.use_auto)
        self.fields = {}
        for key, label, low, high, value in (("x", "Horizontal (pt)", -5000, 5000, 0), ("y", "Vertical (pt)", -5000, 5000, 0),
                                             ("angle", "Rotation (°)", -180, 180, 0), ("scale", "Scale (%)", 10, 1000, 100)):
            spin = QDoubleSpinBox(decimals=2, minimum=low, maximum=high, value=value)
            spin.valueChanged.connect(self.on_fields)
            aform.addRow(label, spin)
            self.fields[key] = spin
        reset = QPushButton("Reset adjustments")
        reset.clicked.connect(self.reset)
        aform.addRow(reset)
        column.addWidget(align)
        column.addStretch(1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(panel)
        scroll.setMaximumWidth(340)
        return scroll

    # ---- ribbon / shell ----
    def build_ribbon(self, ribbon):
        page = ribbon.page("Overlay Pages")
        self.prev_action = make_action(self, "Previous sheet", "prev", "Ctrl+PgUp", triggered=lambda: self.step(-1))
        self.next_action = make_action(self, "Next sheet", "next", "Ctrl+PgDown", triggered=lambda: self.step(1))
        self.drag_action = make_action(self, "Drag to align", "move", checkable=True, triggered=self.toggle_drag)
        self.reset_action = make_action(self, "Reset alignment", "reset", triggered=self.reset)
        new = make_action(self, "New comparison", "compare", colour=TOOL_STYLE["overlay"][1], triggered=self.new_comparison)
        for action in (self.prev_action, self.next_action):
            action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            self.addAction(action)
        page.group("Revisions", [new])
        page.group("Sheets", [self.prev_action, self.next_action])
        # Earlier / Revised show their layer: a coloured box around the button while it is on; right-click › Get Settings
        # changes the layer colour.
        self.layer_actions = {}
        for side, check in (("earlier", self.show_earlier), ("revised", self.show_revised)):
            action = make_action(self, SIDE_NAMES[side], None, checkable=True, triggered=lambda on, c=check: c.setChecked(on),
                                 tip=f"Show or hide the {side} PDF (right-click for Get Settings: colour)")
            action.setChecked(True)
            self.layer_actions[side] = action
        group = page.group("Layers", list(self.layer_actions.values()))
        self.layer_buttons = {side: next(b for b in group.findChildren(QToolButton) if b.defaultAction() is action)
                              for side, action in self.layer_actions.items()}
        for side, button in self.layer_buttons.items():
            button.setContextMenuPolicy(Qt.CustomContextMenu)
            button.customContextMenuRequested.connect(lambda pos, s=side: self.layer_menu(s, pos))
            self.paint_layer_button(side)
        page.group("Align", [self.drag_action, self.reset_action])
        return ["Overlay Pages"]

    # ---- layers: on/off, colours ----
    def paint_layer_button(self, side):
        r, g, b = layer_rgb(side)
        self.layer_actions[side].setIcon(icon("layers", QColor(r, g, b).name()))
        self.layer_buttons[side].setStyleSheet(
            f"QToolButton {{ border: 2px solid transparent; border-radius: 5px; }}"
            f"QToolButton:checked {{ background: rgba({r},{g},{b},0.16); border: 2px solid rgb({r},{g},{b}); }}"
            f"QToolButton:hover:!checked {{ border: 2px solid rgba({r},{g},{b},0.45); }}")

    def layer_menu(self, side, pos):
        menu = QMenu(self)
        menu.addAction("Get Settings…", lambda: self.layer_settings(side))
        menu.exec(self.layer_buttons[side].mapToGlobal(pos))
        menu.deleteLater()

    def layer_settings(self, side):
        dialog = LayerSettings(self, side)
        if not dialog.exec():
            return
        settings.setValue(f"overlay/{side}_colour", QColor(*dialog.rgb).name())
        self.paint_layer_button(side)
        (self.show_earlier if side == "earlier" else self.show_revised).setIcon(swatch(dialog.rgb))
        layer = getattr(self, f"{side}_layer", None)
        if layer is not None:
            layer.colour = dialog.rgb
            layer.load()                     # re-inks the sheet in the new colour
            self.canvas.detail_timer.start()

    def layer_toggled(self, side, on):
        if not on and not self.show_earlier.isChecked() and not self.show_revised.isChecked():
            # both off would leave a blank sheet: ask which one to view instead
            box = QMessageBox(QMessageBox.Information, "Overlay Pages",
                              "Both layers are turned off, so there is nothing to show.\nSelect the Earlier or the Revised PDF to view.",
                              parent=self)
            earlier = box.addButton("Show Earlier", QMessageBox.AcceptRole)
            revised = box.addButton("Show Revised", QMessageBox.AcceptRole)
            box.exec()
            chosen = {earlier: "earlier", revised: "revised"}.get(box.clickedButton(), side)
            (self.show_earlier if chosen == "earlier" else self.show_revised).setChecked(True)
        for name, check in (("earlier", self.show_earlier), ("revised", self.show_revised)):
            if hasattr(self, "layer_actions"):
                self.layer_actions[name].setChecked(check.isChecked())
        self.apply_layers()

    def ribbon_default(self):
        return "Overlay Pages"

    def panels(self):
        return {"left": self.pages, "right": self.side}

    def command(self, name):
        if name == "open":
            self.new_comparison()
        elif name in ("undo", "redo"):
            self.undo(name == "redo")
        elif name == "print":
            self.canvas.print_page(self, f"{self.job['earlier_name']} - {self.job['revised_name']}")
        elif name == "close":
            self.close_comparison()
        elif name == "pan":
            self.toggle_drag(False)
            self.canvas.pan_tool = True
            self.canvas.update_cursor()
        elif name == "select":
            self.canvas.pan_tool = False
            self.canvas.update_cursor(Qt.ArrowCursor)
        elif name in ("fit", "zoomin", "zoomout"):
            {"fit": self.canvas.fit, "zoomin": lambda: self.canvas.zoom_by(1.25), "zoomout": lambda: self.canvas.zoom_by(.8)}[name]()

    def enabled(self, name):
        if name == "undo":
            return bool(self.job and self.undo_stack)
        if name == "redo":
            return bool(self.job and self.redo_stack)
        return name == "open" or (bool(self.job and self.job.get("state") == "done") and
                                  name in ("select", "pan", "fit", "zoomin", "zoomout", "print", "close"))

    def close_comparison(self):
        self.job, self.adjustments, self.undo_stack, self.redo_stack = None, {}, [], []
        self.toggle_drag(False)
        self.canvas.set_layers([], QRectF())
        self.pages.set_pages([], None)
        self.stack.setCurrentIndex(0)
        self.shell.switch("home")

    def replace_pdf(self, side):
        """Browse… beside Earlier / Revised: pick another PDF for that side and prepare the overlay again with it."""
        if not self.job:
            return
        path, _ = QFileDialog.getOpenFileName(self, f"{SIDE_NAMES[side]} PDF", settings.value("last_dir", ""), "PDF drawings (*.pdf)")
        if not path:
            return
        settings.setValue("last_dir", str(Path(path).parent))
        files = {s: (self.job[f"{s}_path"], self.job[f"{s}_name"]) for s in ("earlier", "revised")}
        files[side] = (path, Path(path).name)
        self.earlier_pick.edit.setText(files["earlier"][0])
        self.revised_pick.edit.setText(files["revised"][0])
        self.new_comparison()
        self.start_button.setEnabled(False)
        self.start_status.setText("Uploading revisions…")
        run_async(engine.start_overlay, files["earlier"][0], files["revised"][0], (files["earlier"][1], files["revised"][1]),
                  done=self.watch, failed=lambda message: (self.start_status.setText(message), self.start_button.setEnabled(True)))

    def edit_page(self, action, page):
        """Page panel right-click (the Earlier PDF's pages): Add New Page / Copy Page / Delete Page. The changed Earlier PDF
        is saved to a file you choose (after the Preview, when it is on), then the overlay is prepared again with it (as
        Browse… does)."""
        if not self.job:
            return
        if action == "delete" and not confirm_delete(self, page, f"Earlier PDF, {self.job['earlier_name']}"):
            return
        from app.core import aec
        earlier, revised, revised_name = self.job["earlier_path"], self.job["revised_path"], self.job["revised_name"]
        suggested = Path(settings.value("last_dir", "")) / (Path(self.job["earlier_name"]).stem + "-edited.pdf")
        doing = {"add": "Adding a page…", "copy": "Copying the page…", "delete": "Deleting the page…"}[action]

        def saved(path):
            settings.setValue("last_dir", str(Path(path).parent))
            self.earlier_pick.edit.setText(path)
            self.new_comparison()
            self.start_button.setEnabled(False)
            self.start_status.setText("Uploading revisions…")
            run_async(engine.start_overlay, path, revised, (Path(path).name, revised_name),
                      done=self.watch, failed=lambda message: (self.start_status.setText(message), self.start_button.setEnabled(True)))
        preview.save_file(self, lambda target: aec.edit_pdf_pages(earlier, target, action, page), suggested, "PDF (*.pdf)",
                          "Save the changed Earlier PDF as", saved, forbid=[revised],
                          busy=lambda on: self.shell.busy(doing if on else ""))

    def checked_tool(self):
        return "pan" if self.canvas.pan_tool else "select"

    def open_paths(self, paths):
        pdfs = [p for p in paths if p.lower().endswith(".pdf")]
        if len(pdfs) >= 2:
            self.earlier_pick.edit.setText(pdfs[0])
            self.revised_pick.edit.setText(pdfs[1])
            self.new_comparison(keep=True)

    # ---- running a job ----
    def new_comparison(self, keep=False):
        if not self.poll.isActive():   # a running comparison keeps its progress on the start screen
            self.start_status.setText("")
            self.start_button.setEnabled(True)
        self.start.back.setText("  Back to comparison" if self.job else "  Home")
        self.stack.setCurrentIndex(0)
        self.shell.reveal(self.key)

    def leave_start(self):
        """Home / Back to comparison on the start screen: stops watching a run and goes back to the open comparison (or Home)."""
        self.poll.stop()
        self.start_button.setEnabled(True)
        if self.job:
            self.stack.setCurrentIndex(1)
        else:
            self.shell.switch("home")

    def run(self):
        earlier, revised = self.earlier_pick.path(), self.revised_pick.path()
        if not earlier or not revised:
            self.start_status.setText("Choose both PDFs first.")
            return
        try:
            chosen = [parse_pages(box.edit.text(), box.count) for box in (self.earlier_pages, self.revised_pages)]
        except ValueError as exc:
            self.start_status.setText(str(exc))
            return
        if (chosen[0] is None) != (chosen[1] is None):
            self.start_status.setText("Type pages in both Pages boxes, or leave both blank to pair sheets by drawing number.")
            return
        if chosen[0] is not None and len(chosen[0]) != len(chosen[1]):
            self.start_status.setText(f"Choose the same number of pages in both PDFs: {len(chosen[0])} earlier, "
                                      f"{len(chosen[1])} revised. They are paired in order.")
            return
        self.start_button.setEnabled(False)
        self.start_status.setText("Uploading revisions…")
        run_async(engine.start_overlay, earlier, revised, None, chosen if chosen[0] else None, done=self.watch,
                  failed=lambda message: (self.start_status.setText(message), self.start_button.setEnabled(True)))

    def watch(self, job_id):
        self.job_id = job_id
        self.poll.start()

    def refresh_tool(self):
        """Top bar Refresh (the PDF worker was just restarted). On the start screen with a run that is not done: a stuck run
        starts again by itself, a gone one is run again. Otherwise None: the window draws the open pair again."""
        job = engine.get_job(getattr(self, "job_id", None) or "") if self.stack.currentIndex() == 0 else None
        if not job or job.get("state") == "done":
            return None
        rerun = engine.rerun_job(self.job_id)
        self.watch(self.job_id)
        self.start_button.setEnabled(False)
        text = "Matching the revisions again…" if rerun else "PDF engine restarted; matching starts again…"
        self.start_status.setText(text)
        return text

    def check_job(self):
        job = engine.get_job(self.job_id)
        if not job:
            return
        self.start_status.setText(job.get("message", ""))
        if job["state"] in ("queued", "running") and not engine.job_running(self.job_id):
            # saved as running by a Trace PDF that was closed during it: nothing will move it on (8 December 2026)
            self.start_status.setText("This overlay is not being prepared any more (Trace PDF was closed while it ran). "
                                      "Press Refresh on the top bar to run it again.")
            self.start_button.setEnabled(True)
        elif job["state"] == "done":
            self.poll.stop()
            self.open_job(job)
        elif job["state"] == "error":
            self.poll.stop()
            self.start_button.setEnabled(True)

    def open_job(self, job):
        if job.get("state") != "done":
            self.job_id = job["id"]
            self.poll.start()
            self.new_comparison()
            return
        self.job = job
        self.adjustments = {}
        self.stack.setCurrentWidget(self.stack.widget(1))
        self.shell.reveal(self.key)
        self.shell.set_document(f"{job['earlier_name']}  →  {job['revised_name']}")
        label = lambda p: f"Page {p['page'] + 1}" + (f"\n{p['drawing_number']}" if p.get("drawing_number") else "")
        self.pages.set_pages(job["earlier_pages"], lambda p, px=190: engine.thumbnail(job["earlier_path"], job["earlier_pages"][p], annots=False, px=px), label)
        for combo, side in ((self.earlier_combo, "earlier"), (self.revised_combo, "revised")):
            combo.clear()
            for page in job[f"{side}_pages"]:
                combo.addItem(f"{page['page'] + 1}  {page.get('drawing_number') or ''}  {page.get('title') or ''}".strip(), page["page"])
        unmatched = []
        if job.get("unmatched_earlier"):
            unmatched.append("earlier pages " + ", ".join(str(p + 1) for p in job["unmatched_earlier"]))
        if job.get("unmatched_revised"):
            unmatched.append("revised pages " + ", ".join(str(p + 1) for p in job["unmatched_revised"]))
        if job.get("pages"):
            self.match_info.setText(f"{len(job['matches'])} page pair{'s' if len(job['matches']) != 1 else ''} you chose: "
                                    + ", ".join(f"{m['earlier_page'] + 1} → {m['revised_page'] + 1}" for m in job["matches"][:12])
                                    + (" …" if len(job["matches"]) > 12 else "") + ". Use Previous / Next sheet to step through them.")
        else:
            self.match_info.setText(f"{len(job['matches'])} matched sheet pairs." + (" Unmatched: " + "; ".join(unmatched) + "." if unmatched else ""))
        first = job["matches"][0]["earlier_page"] if job["matches"] else 0
        self.choose_earlier(first)
        self.shell.update_actions()
        # The engine's page facts know only long project codes and stop the title at the next field; read sheet number and
        # title from the title block the way Review & Takeoff's sheet index does, then relabel (PDF text only, no OCR).
        from app.core import aec

        def read_labels():
            return {side: aec.sheet_labels(f"{job['id']}/{side}", job[f"{side}_path"], job[f"{side}_pages"]) for side in ("earlier", "revised")}
        run_async(read_labels, done=lambda labels: self.relabel(job["id"], labels))

    def relabel(self, job_id, labels):
        if not self.job or self.job["id"] != job_id:
            return
        for combo, side in ((self.earlier_combo, "earlier"), (self.revised_combo, "revised")):
            for index in range(combo.count()):
                page = combo.itemData(index)
                if labels[side].get(page):
                    combo.setItemText(index, f"{page + 1}  {labels[side][page]}")
        names = labels["earlier"]
        self.pages.set_pages(self.job["earlier_pages"], lambda p, px=190: engine.thumbnail(self.job["earlier_path"], self.job["earlier_pages"][p], annots=False, px=px),
                             lambda p: f"Page {p['page'] + 1}" + ("\n" + names[p["page"]].split("  ")[0] if names.get(p["page"]) else ""))
        self.pages.set_current(self.earlier_combo.currentData() or 0)

    # ---- sheet pairs ----
    def suggested(self, earlier):
        return next((m["revised_page"] for m in self.job["matches"] if m["earlier_page"] == earlier), None)

    def choose_earlier(self, earlier):
        if not self.job:
            return
        self.earlier_combo.setCurrentIndex(earlier)
        revised = self.suggested(earlier)
        if revised is not None:
            self.revised_combo.setCurrentIndex(revised)
        self.show_pair()

    def step(self, direction):
        if not self.job or not self.job["matches"]:
            return
        pairs = [m["earlier_page"] for m in self.job["matches"]]
        current = self.earlier_combo.currentData()
        later = [p for p in pairs if (p > current if direction > 0 else p < current)]
        if later:
            self.choose_earlier(min(later) if direction > 0 else max(later))

    def pair(self):
        return self.earlier_combo.currentData(), self.revised_combo.currentData()

    # ---- Find bar (Ctrl+F, find.FindBar, 10 December 2026): both PDFs, PDF text ----
    def find_documents(self):
        if not self.job:
            return []
        from .find import search_job
        return [{"label": label, "job": search_job(f"{self.job['id']}-{side}", self.job[f"{side}_path"], self.job[f"{side}_pages"])}
                for label, side in (("Earlier", "earlier"), ("Revised", "revised"))]

    def show_find(self, index, hit, page_hits):
        """An Earlier match: that sheet with its matched revised sheet. A Revised match: the earlier sheet matched to it, else
        that revised sheet over the earlier sheet on screen. The marks sit on that PDF's layer, so they follow its alignment."""
        page = hit["page"]
        if self.pair()[index] != page:
            if index == 0:
                self.choose_earlier(page)
            else:
                earlier = next((m["earlier_page"] for m in self.job["matches"] if m["revised_page"] == page), None)
                if earlier is not None and earlier != self.pair()[0]:
                    self.choose_earlier(earlier)
                if self.pair()[1] != page:
                    self.revised_combo.setCurrentIndex(page)
                    self.show_pair()
        layer = self.earlier_layer if index == 0 else self.revised_layer
        self.canvas.show_marks(layer, [h["rect"] for h in page_hits if h.get("rect")], hit.get("rect"))

    def clear_find(self):
        self.canvas.clear_marks()

    def show_pair(self):
        job = self.job
        earlier, revised = self.pair()
        self.pages.set_current(earlier)
        e_info, r_info = job["earlier_pages"][earlier], job["revised_pages"][revised]
        from app.core import overlay
        # thin: View › Line weights (Ctrl+5), read at each render so a switch redraws both inks (22 Dec 2026)
        self.earlier_layer = PageLayer(e_info, lambda: overlay.layer_png(job["earlier_path"], e_info, raw=True, thin=engine.thin_lines()),
                                       lambda box, d: overlay.detail_png(job["earlier_path"], e_info, box, d, raw=True,
                                                                         thin=engine.thin_lines()), layer_rgb("earlier"))
        self.revised_layer = PageLayer(r_info, lambda: overlay.layer_png(job["revised_path"], r_info, raw=True, thin=engine.thin_lines()),
                                       lambda box, d: overlay.detail_png(job["revised_path"], r_info, box, d, raw=True,
                                                                         thin=engine.thin_lines()), layer_rgb("revised"))
        backdrop = PageLayer(e_info, lambda: b"", lambda *_: b"")  # white sheet under both inks
        backdrop.load = lambda *a, **k: None
        self.canvas.set_layers([backdrop, self.earlier_layer, self.revised_layer], page_rect(e_info))
        self.earlier_layer.load(on_ready=self.canvas.first_view)
        self.revised_layer.load()
        self.auto = None
        self.undo_stack, self.redo_stack = [], []   # undo covers the sheet pair on screen
        key = (earlier, revised)
        values = self.adjustments.get(key, {"x": 0, "y": 0, "angle": 0, "scale": 100, "auto": self.suggested(earlier) == revised})
        self.adjustments[key] = values
        for name, spin in self.fields.items():
            spin.blockSignals(True)
            spin.setValue(values[name])
            spin.blockSignals(False)
        self.use_auto.blockSignals(True)
        self.use_auto.setChecked(values["auto"])
        self.use_auto.setEnabled(False)
        self.use_auto.blockSignals(False)
        self.align_label.setText("Checking automatic alignment…")
        self.apply_layers()
        self.apply_transform()
        self.canvas.fit()
        run_async(engine.overlay_alignment, job, earlier, revised, done=lambda result: self.got_alignment(key, result),
                  failed=lambda message: self.align_label.setText("Automatic alignment unavailable: " + message))

    def got_alignment(self, key, result):
        if key != self.pair():
            return
        self.auto = result
        ok = result.get("ok")
        self.use_auto.setEnabled(bool(ok))
        if not ok:
            self.adjustments[key]["auto"] = False
            self.use_auto.setChecked(False)
        # 18 Dec 2026: plain words (it said "identity score 0.95")
        match = f"{round(100 * result.get('score', 0))} % match"
        self.align_label.setText("Automatic alignment: " + (
            f"too weak ({match}), not applied. Drag the revised layer to line them up." if not ok else
            f"the sheets already line up ({match})." if result.get("method") == "identity" else
            f"sheets lined up automatically ({match})."))
        self.apply_transform()

    def apply_layers(self):
        if not self.job or not hasattr(self, "earlier_layer"):
            return
        for layer, check, slider in ((self.earlier_layer, self.show_earlier, self.earlier_opacity),
                                     (self.revised_layer, self.show_revised, self.revised_opacity)):
            layer.setVisible(check.isChecked())
            layer.opacity_value = slider.value() / 100
            layer.update()

    def on_fields(self):
        key = self.pair()
        if self._drag_from is None:          # typed or arrowed in a box: one undo step; a drag is one step on release
            self.remember(dict(self.adjustments[key]))
        for name, spin in self.fields.items():
            self.adjustments[key][name] = spin.value()
        self.apply_transform()

    def apply_transform(self):
        if not self.job or not hasattr(self, "revised_layer"):
            return
        key = self.pair()
        values = self.adjustments[key]
        values["auto"] = self.use_auto.isChecked()
        transform = QTransform()
        if values["auto"] and self.auto and self.auto.get("ok"):
            inverse, invertible = affine(self.auto["matrix"]).inverted()
            if invertible:
                transform = inverse
        info = self.revised_layer.info
        cx, cy = info["width"] / 2, info["height"] / 2
        manual = QTransform().translate(cx + values["x"], cy + values["y"]).rotate(values["angle"]).scale(
            values["scale"] / 100, values["scale"] / 100).translate(-cx, -cy)
        self.revised_layer.setTransform(transform * manual)
        self.canvas.detail_timer.start()

    def reset(self):
        if not self.job:
            return
        key = self.pair()
        self.remember(dict(self.adjustments[key]))
        self.adjustments[key] = {"x": 0, "y": 0, "angle": 0, "scale": 100, "auto": bool(self.auto and self.auto.get("ok"))}
        for name, spin in self.fields.items():
            spin.blockSignals(True)
            spin.setValue(self.adjustments[key][name])
            spin.blockSignals(False)
        self.use_auto.setChecked(self.adjustments[key]["auto"])
        self.apply_transform()
        self.canvas.fit()

    def toggle_drag(self, on):
        self.drag_align = bool(on)
        self.drag_action.setChecked(self.drag_align)
        if on:
            self.canvas.pan_tool = False
        self.canvas.update_cursor(Qt.SizeAllCursor if on else Qt.ArrowCursor)
        self.shell.update_actions()

    def on_press(self, point, _event):
        if self.drag_align and self.job:
            self._drag_from = point
            self._drag_before = dict(self.adjustments[self.pair()])

    def on_move(self, point, _event):
        if self.drag_align and self._drag_from is not None:
            delta = point - self._drag_from
            self._drag_from = point
            self.fields["x"].setValue(self.fields["x"].value() + delta.x())
            self.fields["y"].setValue(self.fields["y"].value() + delta.y())

    def on_release(self, *_):
        before, self._drag_from, self._drag_before = self._drag_before, None, None
        if before is not None and before != self.adjustments.get(self.pair()):
            self.remember(before)

    # ---- undo / redo of alignment changes (Ctrl+Z / Ctrl+Y): drags, typed values, Reset ----
    def remember(self, values):
        self.undo_stack = (self.undo_stack + [(self.pair(), values)])[-200:]
        self.redo_stack = []
        self.shell.update_actions()

    def undo(self, redo=False):
        source, target = (self.redo_stack, self.undo_stack) if redo else (self.undo_stack, self.redo_stack)
        if not source or not self.job:
            return
        key, values = source.pop()
        if key != self.pair():
            return
        target.append((key, dict(self.adjustments[key])))
        self.adjustments[key] = dict(values)
        for name, spin in self.fields.items():
            spin.blockSignals(True)
            spin.setValue(values[name])
            spin.blockSignals(False)
        self.use_auto.blockSignals(True)
        self.use_auto.setChecked(values["auto"])
        self.use_auto.blockSignals(False)
        self.apply_transform()
        self.shell.update_actions()

    def theme_changed(self):
        pass
