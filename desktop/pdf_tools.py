"""All PDF Tools: Organize PDF (Merge, Split, Remove Pages, Crop, Extract, Organize Pages), Optimize PDF (Compress, OCR) and Convert from PDF
(JPG, Word, PowerPoint, Excel).

Each tool is its own screen in the main window, built on ToolPage (widgets.ToolScreen): a top bar (Home, the tool's icon and
name), an options panel on the left (1 PDF, 2 options, the main button) and the pages of the PDF on the right. Pick (or drop)
a PDF, choose pages or options, run the work on the thread pool (the PDF itself is read and written in the isolated PDF worker,
backend/app/core/aec.py and pdf_convert.py) and save the result. The Home page cards and the All PDF Tools ribbon tab both call
MainWindow.open_pdf_tool(key), so they open the same screen."""
import os
import shutil
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QRect, QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QCursor, QIcon, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QFrame, QGraphicsRectItem, QGraphicsScene, QGraphicsView, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QProgressBar, QPushButton, QRadioButton,
                               QSpinBox, QStackedWidget, QTabBar, QToolBar, QVBoxLayout, QWidget)
from PySide6.QtWidgets import QApplication

from app.core import aec
from . import engine, preview
from .widgets import PaperSize, ToolScreen, badge, colours, icon, image_from_png, run_async, tooltip

settings = QSettings("SKETS Studio", "Trace PDF")
MM = 72 / 25.4   # points per millimetre
KEEP_ONE = "You cannot remove every page: at least one page must stay."   # Remove Pages and Organize Pages


def last_dir():
    return settings.value("last_dir", "")


def show_in_folder(path):
    """Opens File Explorer at the file (or folder)."""
    path = Path(path)
    try:
        if path.is_file():
            import subprocess
            subprocess.Popen(["explorer", "/select,", str(path)])
        else:
            os.startfile(str(path))   # noqa: S606  Windows only, like the rest of the desktop app
    except OSError:
        pass


def button(text, tip, function, icon_name=None, primary=False, colour=None):
    """colour: a fixed icon colour for icons that have none of their own (they would take the theme's ink and vanish in the
    other theme)."""
    widget = QPushButton(text, objectName="Primary" if primary else "")
    widget.setToolTip(tooltip(text.replace("&&", "&").rstrip("…"), tip))
    widget.setCursor(Qt.PointingHandCursor)
    if icon_name:
        widget.setIcon(icon(icon_name, colour, 16))
    widget.clicked.connect(function)
    return widget


def choice(text, note, tip=None):
    """A radio button with a muted line under it (radio buttons do not wrap their text)."""
    box = QWidget()
    column = QVBoxLayout(box)
    column.setContentsMargins(0, 0, 0, 2)
    column.setSpacing(0)
    radio = QRadioButton(text)
    radio.setToolTip(tip or note)
    column.addWidget(radio)
    if note:
        label = QLabel(note, objectName="Muted", wordWrap=True)
        label.setContentsMargins(24, 0, 0, 0)
        column.addWidget(label)
    return box, radio


class PageGrid(QListWidget):
    """Thumbnails of every page of one PDF; thumbnails load lazily on the thread pool. Selection = the chosen pages."""

    def __init__(self, pick_many=True):
        super().__init__(objectName="ToolPages")
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setIconSize(QSize(150, 150))
        self.setGridSize(QSize(172, 190))
        self.setSpacing(4)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection if pick_many else QAbstractItemView.SingleSelection)
        self.generation = 0

    def set_pdf(self, path, pages):
        self.generation += 1
        generation = self.generation
        self.clear()
        blank = QPixmap(150, 150)
        blank.fill(QColor(colours()["panel2"]))
        for info in pages:
            label = info.get("label") or ""
            item = QListWidgetItem(QIcon(blank), f"Page {info['page'] + 1}" + (f"\n{label}" if label and label != str(info["page"] + 1) else ""))
            item.setData(Qt.UserRole, info["page"])
            item.setTextAlignment(Qt.AlignHCenter)
            self.addItem(item)

            def show(png, item=item):
                if generation == self.generation:   # an answer for a PDF that is no longer shown is dropped
                    item.setIcon(QIcon(QPixmap.fromImage(image_from_png(png))))
            run_async(engine.thumbnail, path, info, False, done=show)

    def selected_pages(self):
        return sorted(item.data(Qt.UserRole) for item in self.selectedItems())

    def select_pages(self, pages):
        wanted = set(pages)
        self.blockSignals(True)
        for i in range(self.count()):
            self.item(i).setSelected(self.item(i).data(Qt.UserRole) in wanted)
        self.blockSignals(False)


class ToolPage(ToolScreen):
    """A PDF tool's screen: 1 PDF (Choose PDF or drop one), 2 the tool's options (self.side), the main button and the result
    (self.footer); the work area shows a drop zone until a PDF is open, then the tool's own view (self.body: page thumbnails,
    the crop preview, the merge list). Tools without their own view show a preview of the pages."""
    KEY, TITLE, BLURB, ACTION, ACTION_TIP = "", "", "", "Run", ""
    SINGLE_FILE = True     # Merge works on a list of files instead
    PREVIEW = True         # tools that add no page grid of their own get a read-only preview of the pages
    OPTIONS = "2   Options"

    def __init__(self, shell):
        super().__init__(self.KEY, self.TITLE, self.BLURB, lambda: shell.switch("home"))
        self.shell, self.path, self.pages, self.result_path = shell, None, [], None
        self.pending = None   # (kind, temporary folder, ask) while a result is made for the preview (save_target)
        self.document_name = ""
        self.setAcceptDrops(True)
        if self.SINGLE_FILE:
            self.section("1   PDF")
            pick = QHBoxLayout()
            self.file_box = QLineEdit(readOnly=True, placeholderText="No PDF chosen yet")
            self.file_box.setToolTip("The PDF this tool works on (your file is never changed)")
            pick.addWidget(self.file_box, 1)
            pick.addWidget(button("Choose PDF…", "Pick a PDF from your computer (or drop one anywhere on this screen)", self.browse, "open"))
            self.side.addLayout(pick)
            self.info = QLabel(objectName="Muted", wordWrap=True)
            self.side.addWidget(self.info)
            self.section(self.OPTIONS)
        self.work = QStackedWidget()
        self.work.addWidget(self.drop_zone())
        view = QWidget()
        self.body = QVBoxLayout(view)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(8)
        self.work.addWidget(view)
        self.main.addWidget(self.work, 1)
        self.build()
        if self.PREVIEW and not hasattr(self, "grid"):
            self.body.addWidget(QLabel("PAGES IN THIS PDF", objectName="StepTitle"))
            self.grid = PageGrid()
            self.grid.setSelectionMode(QAbstractItemView.NoSelection)
            self.grid.setToolTip("A preview of the PDF's pages; the whole PDF is used")
            self.body.addWidget(self.grid, 1)
        self.side.addStretch(1)
        self.progress = QProgressBar(maximum=0, textVisible=False)   # maximum 0 = moving "busy" bar
        self.progress.setFixedHeight(6)
        self.progress.hide()
        self.status = QLabel(objectName="Muted", wordWrap=True)
        self.action = button(self.ACTION, self.ACTION_TIP or self.BLURB, self.run, primary=True)
        self.action.setEnabled(False)
        self.result = QWidget()
        row = QHBoxLayout(self.result)
        row.setContentsMargins(0, 0, 0, 0)
        self.open_review = button("Open in Review && Takeoff", "Open the new PDF in Review & Takeoff", self.open_in_review, "area")
        self.open_file = button("Open file", "Open the new file in the program Windows uses for it (Word, PowerPoint, Excel)",
                                self.open_with_windows, "open")
        self.folder = button("Show in folder", "Show the result in File Explorer", lambda: show_in_folder(self.result_path), "pages")
        for widget in (self.open_review, self.open_file, self.folder):
            row.addWidget(widget)
        self.result.hide()
        for widget in (self.progress, self.status, self.result, self.action):
            self.footer.addWidget(widget)

    def drop_zone(self):
        zone = QFrame(objectName="DropZone")
        column = QVBoxLayout(zone)
        column.addStretch(1)
        column.addWidget(badge(self.icon_name, self.colour, 72, 40), 0, Qt.AlignHCenter)
        column.addSpacing(10)
        text = "Drop PDFs here, or use Add PDFs… on the left" if not self.SINGLE_FILE else "Drop a PDF here, or click Choose PDF…"
        column.addWidget(QLabel(f"<span style='font-size:13pt; font-weight:600'>{text}</span>", alignment=Qt.AlignCenter))
        column.addWidget(QLabel("Your original file is never changed: the result is always saved as a new file.",
                                objectName="Muted", alignment=Qt.AlignCenter))
        if self.SINGLE_FILE:
            column.addSpacing(8)
            column.addWidget(button("Choose PDF…", "Pick a PDF from your computer", self.browse, "open", primary=True), 0, Qt.AlignHCenter)
        column.addStretch(1)
        return zone

    # ---- hooks for the tools ----
    def build(self):
        """Adds the tool's view to self.body and its options to self.side."""

    def loaded(self):
        """Called after a PDF was read; self.path and self.pages are set."""

    def run(self):
        """The main button."""

    # ---- the main window asks these (quick bar, Ctrl+O, files dropped on the window) ----
    def enabled(self, name):
        return name == "open"

    def command(self, name):
        if name == "open":   # Open PDF means the same everywhere: a drawing in Review & Takeoff (Choose PDF… is on the screen)
            self.shell.tools["home"].command("open")

    def refresh_tool(self):
        """Top bar Refresh (8 December 2026; the window has just restarted the PDF worker): draw the page thumbnails again.
        The chosen pages, the page on screen (Crop PDF draws it again) and the options stay as they are."""
        grid = getattr(self, "grid", None)
        if self.path and isinstance(grid, PageGrid):
            chosen, row = grid.selected_pages(), grid.currentRow()
            grid.blockSignals(True)   # emptying the grid must not clear the Pages boxes that follow its selection
            grid.set_pdf(self.path, self.pages)
            grid.blockSignals(False)
            grid.select_pages(chosen)
            if row >= 0:
                grid.setCurrentRow(row, QItemSelectionModel.NoUpdate)
        return None

    def open_paths(self, paths):
        pdfs = [p for p in paths if p.lower().endswith(".pdf")]
        if pdfs:
            self.dropped(pdfs)

    # ---- PDF picking ----
    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, f"{self.TITLE}: choose a PDF", last_dir(), "PDF files (*.pdf)")
        if path:
            self.load(path)

    def dragEnterEvent(self, event):
        if any(u.toLocalFile().lower().endswith(".pdf") for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.open_paths([u.toLocalFile() for u in event.mimeData().urls()])

    def dropped(self, paths):
        self.load(paths[0])

    def load(self, path):
        settings.setValue("last_dir", str(Path(path).parent))
        self.busy(f"Reading {Path(path).name}…")

        def done(pages):
            self.path, self.pages = str(path), pages
            self.file_box.setText(Path(path).name)
            self.file_box.setCursorPosition(0)
            self.file_box.setToolTip(str(path))
            size = Path(path).stat().st_size
            first = pages[0]
            self.info.setText(f"{Path(path).name}\n{len(pages)} page{'s' if len(pages) != 1 else ''}  ·  {preview.size_text(size)}  ·  "
                              f"page 1: {first['width'] / MM:.0f} × {first['height'] / MM:.0f} mm")
            self.document_name = Path(path).name
            if self.shell.current() is self:
                self.shell.set_document(self.document_name)
            self.work.setCurrentIndex(1)
            self.idle("")
            if hasattr(self, "grid"):
                self.grid.set_pdf(self.path, pages)   # thumbnails of every page
            self.loaded()
        run_async(aec.pdf_pages, path, done=done, failed=self.fail)

    # ---- Find bar (Ctrl+F, find.FindBar, 10 December 2026): the chosen PDF, PDF text ----
    def find_documents(self):
        if not self.path or not self.pages:
            return []
        from .find import search_job
        return [{"label": "", "job": search_job(f"tool-{self.KEY}", self.path, self.pages)}]

    def show_find(self, _index, hit, page_hits):
        """The page's thumbnail is scrolled into view and labelled "found"; the chosen pages are left as they are."""
        self.clear_find()
        grid = getattr(self, "grid", None)
        item = next((grid.item(i) for i in range(grid.count()) if grid.item(i).data(Qt.UserRole) == hit["page"]), None) \
            if isinstance(grid, PageGrid) else None
        if item is not None:
            self._found = (item, item.text())
            item.setText(f"{item.text()}\n{len(page_hits)} match{'es' if len(page_hits) != 1 else ''} found")
            grid.scrollToItem(item, QAbstractItemView.PositionAtCenter)

    def clear_find(self):
        item, text = getattr(self, "_found", (None, ""))
        self._found = (None, "")
        if item is not None:
            try:
                item.setText(text)
            except RuntimeError:   # the grid was filled again (another PDF): the item is gone
                pass

    # ---- states ----
    def busy(self, message):
        self.action.setEnabled(False)
        self.result.hide()
        self.progress.show()
        self.set_status(message, "muted")

    def idle(self, message, kind="muted"):
        self.progress.hide()
        self.action.setEnabled(bool(self.path))
        self.set_status(message, kind)

    def fail(self, message):
        if self.pending:   # the work into the preview folder failed: nothing to show
            preview.discard(self.pending[1])
            self.pending = None
        self.idle(message, "error")

    def set_status(self, message, kind):
        colour = {"error": "#e03131", "ok": "#2f9e44"}.get(kind)
        self.status.setStyleSheet(f"color: {colour}; font-weight: 600;" if colour else "")
        self.status.setText(message)

    def save_target(self, suffix, file_filter="PDF (*.pdf)", base=None, caption=None):
        """Where the tool writes its result. With Preview before saving on (preview.py) this is a file in a temporary folder:
        finished() shows it and only then asks where to save it. With it off, the Save dialog comes first, as before."""
        base = Path(base or self.path)
        suggested, caption = base.with_name(base.stem + suffix), caption or f"{self.TITLE}: save as"
        if preview.enabled():
            made = preview.scratch(suggested.name)
            self.pending = ("file", made.parent, lambda: self.ask_target(suggested, file_filter, caption))
            return str(made)
        return self.ask_target(suggested, file_filter, caption)

    def ask_target(self, suggested, file_filter, caption):
        while True:
            target, _ = QFileDialog.getSaveFileName(self, caption, str(suggested), file_filter)
            if not target or Path(target).resolve() not in self.sources():
                return target or None
            QMessageBox.warning(self, self.TITLE, "Save the result under a new name: it cannot replace a PDF it is made from.")

    def save_folder(self, caption):
        """The folder for tools that write several files (Split PDF, PDF to JPG); a temporary one with the preview on."""
        ask = lambda: QFileDialog.getExistingDirectory(self, caption, str(Path(self.path).parent)) or None
        if preview.enabled():
            made = preview.scratch()
            self.pending = ("folder", made, ask)
            return str(made)
        return ask()

    def sources(self):
        """The PDFs the result is made from: it may not replace them."""
        return {Path(self.path).resolve()} if self.path else set()

    def finished(self, message, path, can_open=True):
        """Success: a green status line and, under it, buttons for the result. can_open: True = Open in Review & Takeoff (a new
        PDF); "file" = Open file in its own program (Word, PowerPoint, Excel); False = Show in folder only.
        With the preview on, the result is shown first and copied to the place chosen after Save…"""
        if self.pending:
            kind, folder, ask = self.pending
            self.pending = None
            try:
                target = ask() if preview.PreviewWindow(self, folder if kind == "folder" else path).exec() else None
                if not target:
                    self.idle("Nothing was saved: the preview was closed without saving.")
                    return
                if kind == "folder":
                    for file in Path(folder).iterdir():
                        shutil.copyfile(file, Path(target) / file.name)
                    message = message.replace(Path(folder).name, Path(target).name)
                    path = Path(target) / Path(path).name if Path(path).parent == Path(folder) else target
                else:
                    shutil.copyfile(path, target)
                    message = message.replace(Path(path).name, Path(target).name)
                    path = target
            except Exception as exc:   # not only OSError (9 Dec 2026): any error says so and the tool is usable again
                self.idle(f"Could not save: {exc}", "error")
                return
            finally:
                preview.discard(folder)
        self.idle(message, "ok")
        self.result_path = str(path)
        self.open_review.setVisible(can_open is True)
        self.open_file.setVisible(can_open == "file")
        self.result.show()
        return True

    def open_in_review(self):
        self.shell.switch("review")
        self.shell.tools["review"].open_path(self.result_path)

    def open_with_windows(self):
        try:
            os.startfile(self.result_path)   # noqa: S606  the program Windows associates with .docx / .pptx / .xlsx
        except OSError as exc:
            self.fail(f"Saved, but Windows could not open it: {exc}")


class RangePicker(QWidget):
    """'Pages' box kept in step with the page grid selection (type 1-3, 5 or click thumbnails)."""

    def __init__(self, page, grid, label="Pages:"):
        super().__init__()
        self.page, self.grid = page, grid
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        if label:
            column.addWidget(QLabel(label))
        row = QHBoxLayout()
        self.box = QLineEdit(placeholderText="for example 1-3, 5, 8-")
        self.box.setToolTip("Pages and ranges, separated by commas: 1-3, 5, 8- (8- = page 8 to the end)")
        row.addWidget(self.box, 1)
        row.addWidget(button("All", "Select every page", self.select_all))
        row.addWidget(button("Clear", "Clear the selection", self.clear))
        column.addLayout(row)
        grid.itemSelectionChanged.connect(lambda: self.box.setText(aec.pages_text(grid.selected_pages())))
        self.box.editingFinished.connect(self.typed)

    def typed(self):
        try:
            pages = [p for g in aec.parse_page_ranges(self.box.text(), self.grid.count()) for p in g]
        except ValueError as exc:
            if self.box.text().strip():
                self.page.fail(str(exc))
            return
        self.grid.select_pages(pages)
        self.page.idle("")

    def select_all(self):
        self.grid.selectAll()

    def clear(self):
        self.grid.clearSelection()

    def groups(self):
        """The ranges as typed (each range its own list); raises ValueError with a readable message."""
        return aec.parse_page_ranges(self.box.text(), self.grid.count())


def page_grid(page, title, tip):
    grid = PageGrid()
    grid.setToolTip(tip)
    page.body.addWidget(QLabel(title, objectName="StepTitle"))
    page.body.addWidget(grid, 1)
    return grid


# ---- Split PDF ----------------------------------------------------------------------------------------------------
class SplitTool(ToolPage):
    KEY, TITLE, ACTION = "split", "Split PDF", "Split PDF…"
    BLURB = "Make several PDFs out of one: every page on its own, every N pages, or the page ranges you type (one PDF per range)."
    ACTION_TIP = "Choose a folder; the new PDFs are saved there"

    def build(self):
        self.grid = page_grid(self, "PAGES  ·  Ctrl+click or Shift+click to make ranges", "Click pages to fill the custom ranges box")
        self.modes = QButtonGroup(self)
        box1, self.every_page = choice("Every page as its own PDF", "One PDF per page.")
        box2, self.every_n = choice("A new PDF every N pages", "", "Put this many pages into each new PDF")
        box3, self.custom = choice("Custom ranges, one PDF per range", "Type ranges or click the pages on the right.")
        for i, radio in enumerate((self.every_page, self.every_n, self.custom)):
            self.modes.addButton(radio, i)
        self.n = QSpinBox(minimum=1, maximum=9999, value=2, suffix=" pages")
        self.n.setToolTip("How many pages go into each new PDF")
        self.n.valueChanged.connect(lambda: self.every_n.setChecked(True))
        self.ranges = RangePicker(self, self.grid, "")
        self.ranges.box.textEdited.connect(lambda: self.custom.setChecked(True))
        self.grid.itemSelectionChanged.connect(lambda: self.grid.selectedItems() and self.custom.setChecked(True))
        self.side.addWidget(box1)
        self.side.addWidget(box2)
        n_row = QHBoxLayout()
        n_row.setContentsMargins(24, 0, 0, 0)
        n_row.addWidget(self.n)
        n_row.addStretch(1)
        self.side.addLayout(n_row)
        self.side.addWidget(box3)
        self.side.addWidget(self.ranges)
        self.every_page.setChecked(True)
        self.hint("Each new PDF keeps its pages in the original order.")

    def groups(self):
        count = len(self.pages)
        if self.every_page.isChecked():
            return [[p] for p in range(count)]
        if self.every_n.isChecked():
            return aec.every_n(count, self.n.value())
        return self.ranges.groups()

    def run(self):
        try:
            groups = self.groups()
        except ValueError as exc:
            self.fail(str(exc))
            return
        folder = self.save_folder("Split PDF: folder for the new PDFs")
        if not folder:
            return
        self.busy(f"Writing {len(groups)} PDF{'s' if len(groups) != 1 else ''}…")
        run_async(aec.split_pdf, self.path, groups, folder,
                  done=lambda paths: self.finished(f"{len(paths)} PDF{'s' if len(paths) != 1 else ''} saved in the folder '{Path(folder).name}' (Show in folder opens it).", folder, can_open=False),
                  failed=self.fail)


# ---- Remove Pages -------------------------------------------------------------------------------------------------
class RemovePagesTool(ToolPage):
    KEY, TITLE, ACTION = "remove", "Remove Pages", "Remove pages and save…"
    BLURB = "Click the pages to delete (they turn red), or type them. A new PDF without those pages is saved; your file is not changed."
    ACTION_TIP = "Save a copy of the PDF without the marked pages"

    def build(self):
        self.grid = page_grid(self, "PAGES  ·  click to mark for removal", "Click (Ctrl / Shift for more) to mark pages to remove")
        self.grid.setProperty("remove", True)   # red selection, see widgets.apply_theme (#ToolPages[remove="true"])
        self.ranges = RangePicker(self, self.grid, "Pages to remove")
        self.side.addWidget(self.ranges)
        self.hint("At least one page must stay.")
        self.grid.itemSelectionChanged.connect(self.count)

    def count(self):
        chosen = len(self.grid.selected_pages())
        if self.pages:
            self.idle(f"{chosen} page{'s' if chosen != 1 else ''} will be removed, {len(self.pages) - chosen} kept." if chosen else "")

    def run(self):
        try:
            remove = sorted({p for g in self.ranges.groups() for p in g})
        except ValueError as exc:
            self.fail(str(exc))
            return
        if len(remove) >= len(self.pages):
            self.fail(KEEP_ONE)
            return
        target = self.save_target("-pages-removed.pdf")
        if not target:
            return
        self.busy(f"Removing {len(remove)} page{'s' if len(remove) != 1 else ''}…")
        run_async(aec.remove_pages, self.path, target, remove,
                  done=lambda out: self.finished(f"Saved {Path(out).name}: {len(self.pages) - len(remove)} pages "
                                                 f"({len(remove)} removed).", out), failed=self.fail)


# ---- Extract Pages ------------------------------------------------------------------------------------------------
class ExtractTool(ToolPage):
    KEY, TITLE, ACTION = "extract", "Extract Pages", "Extract and save…"
    BLURB = "Choose pages or ranges to copy into a new PDF. The pages keep their order from the original; your file is not changed."
    ACTION_TIP = "Save the chosen pages as a new PDF"

    def build(self):
        self.grid = page_grid(self, "PAGES  ·  click to choose", "Click (Ctrl / Shift for more) to choose pages to extract")
        self.ranges = RangePicker(self, self.grid, "Pages to extract")
        self.side.addWidget(self.ranges)
        self.hint("Pages are copied at full quality, each page once, in their original order.")

    def run(self):
        try:
            pages = sorted({p for g in self.ranges.groups() for p in g})   # original order, each page once
        except ValueError as exc:
            self.fail(str(exc))
            return
        target = self.save_target("-extract.pdf")
        if not target:
            return
        self.busy(f"Extracting {len(pages)} page{'s' if len(pages) != 1 else ''}…")
        run_async(aec.write_pages, self.path, target, pages,
                  done=lambda out: self.finished(f"Saved {Path(out).name} with {len(pages)} page{'s' if len(pages) != 1 else ''} "
                                                 f"({aec.pages_text(pages)}).", out), failed=self.fail)


# ---- Crop PDF -----------------------------------------------------------------------------------------------------
class CropView(QGraphicsView):
    """One page picture in PDF points; drag to draw the crop box. The box is kept in visible page coordinates (pt)."""

    def __init__(self, changed):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(self.renderHints() | QPainter.Antialiasing | QPainter.SmoothPixmapTransform)   # the page was drawn jagged
        self.setToolTip("Drag a box: the part inside is kept")
        from .canvas import precision_cursor
        self.setCursor(precision_cursor())   # the same fine cross as the drawing tools
        self.changed, self.size, self.start = changed, (0, 0), None
        self.box = None

    def show_page(self, image, width, height):
        """image: a QImage of the page as shown (Organize Pages passes a turned one)."""
        self.scene().clear()
        item = self.scene().addPixmap(QPixmap.fromImage(image))
        item.setScale(width / max(image.width(), 1))   # picture pixels -> PDF points
        self.size = (width, height)
        self.scene().setSceneRect(0, 0, width, height)
        pen = QPen(QColor("#4c6ef5"), 2, Qt.DashLine)
        pen.setCosmetic(True)
        self.box = QGraphicsRectItem()
        self.box.setPen(pen)
        self.box.setBrush(QColor(76, 110, 245, 40))
        self.scene().addItem(self.box)
        self.fitInView(self.scene().sceneRect(), Qt.KeepAspectRatio)

    def set_box(self, rect):
        if self.box is not None:
            self.box.setRect(QRectF(rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.size[0]:
            self.fitInView(self.scene().sceneRect(), Qt.KeepAspectRatio)

    def clamp(self, point):
        return min(max(point.x(), 0), self.size[0]), min(max(point.y(), 0), self.size[1])

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.size[0]:
            self.start = self.clamp(self.mapToScene(event.position().toPoint()))

    def mouseMoveEvent(self, event):
        if self.start:
            x, y = self.clamp(self.mapToScene(event.position().toPoint()))
            self.changed([min(self.start[0], x), min(self.start[1], y), max(self.start[0], x), max(self.start[1], y)])

    def mouseReleaseEvent(self, event):
        self.start = None


class CropControls(QWidget):
    """The crop box editor shared by Crop PDF and Organize Pages: the page picture (self.view: drag a box there) and the four
    margins in millimetres, kept in step, with Reset and the size that is kept. The box (self.rect) is in the shown page's
    visible coordinates (pt); self.size is that page's size. `page` is the tool screen that shows problems (fail / idle)."""

    def __init__(self, page):
        super().__init__()
        self.page, self.size, self.rect, self._syncing = page, (0, 0), None, False
        self.view = CropView(self.drawn)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        controls = QGridLayout()
        controls.setHorizontalSpacing(8)
        self.margins = {}
        for i, side in enumerate(("Left", "Right", "Top", "Bottom")):
            spin = QDoubleSpinBox(decimals=1, maximum=5000, suffix=" mm")
            spin.setToolTip(f"Distance cut off at the {side.lower()} edge")
            spin.valueChanged.connect(self.typed)
            controls.addWidget(QLabel(side), i // 2, 2 * (i % 2))
            controls.addWidget(spin, i // 2, 2 * (i % 2) + 1)
            self.margins[side] = spin
        column.addWidget(QLabel("Margins (or drag a box on the page)"))
        column.addLayout(controls)
        reset_row = QHBoxLayout()
        reset_row.addStretch(1)
        reset_row.addWidget(button("Reset", "Back to the whole page", self.reset, "reset"))
        column.addLayout(reset_row)
        self.size_label = QLabel(objectName="Hint", wordWrap=True)
        column.addWidget(self.size_label)

    def set_page(self, image, width, height, rect=None):
        """Shows a page picture (QImage) of width × height pt with the box `rect` (None = the whole page)."""
        self.size = (width, height)
        self.view.show_page(image, width, height)
        self.drawn(rect or [0, 0, width, height])

    def whole(self):
        return self.rect == [0, 0, *self.size]

    def reset(self):
        self.drawn([0, 0, *self.size])

    def drawn(self, rect):
        """Crop box changed by dragging (or Reset): show it and write the four margins."""
        w, h = self.size
        rect = [max(0, rect[0]), max(0, rect[1]), min(w, rect[2]), min(h, rect[3])]
        self.rect = rect
        self.view.set_box(rect)
        self._syncing = True
        for side, value in zip(("Left", "Top", "Right", "Bottom"), (rect[0], rect[1], w - rect[2], h - rect[3])):
            self.margins[side].setValue(value / MM)
        self._syncing = False
        self.size_label.setText(f"Kept area: {(rect[2] - rect[0]) / MM:.0f} × {(rect[3] - rect[1]) / MM:.0f} mm of {w / MM:.0f} × {h / MM:.0f} mm")

    def typed(self):
        if self._syncing or not self.size[0]:
            return
        w, h = self.size
        m = {k: v.value() * MM for k, v in self.margins.items()}
        rect = [m["Left"], m["Top"], w - m["Right"], h - m["Bottom"]]
        if rect[2] - rect[0] < 1 or rect[3] - rect[1] < 1:
            self.page.fail("The margins leave nothing of the page.")
            return
        self.page.idle("")
        self.drawn(rect)


class CropTool(ToolPage):
    KEY, TITLE, ACTION = "crop", "Crop PDF", "Crop and save…"
    BLURB = ("Drag a box on the page, or type margins in millimetres, then apply it to this page, all pages or a list. "
             "Cropping hides the outside (the CropBox); the drawing itself is kept at full quality.")
    ACTION_TIP = "Save a copy with the crop box applied"

    def build(self):
        row = QHBoxLayout()
        self.grid = PageGrid(pick_many=False)
        self.grid.setIconSize(QSize(80, 80))
        self.grid.setGridSize(QSize(100, 116))
        self.grid.setFixedWidth(126)
        self.grid.setFlow(QListWidget.TopToBottom)
        self.grid.setWrapping(False)   # one scrolling column of pages
        self.grid.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid.setToolTip("Click a page to show it on the right")
        self.grid.currentRowChanged.connect(self.show_page)
        row.addWidget(self.grid)
        self.crop = CropControls(self)   # the box editor (also used by Organize Pages)
        self.view, self.margins, self.size_label = self.crop.view, self.crop.margins, self.crop.size_label
        row.addWidget(self.view, 1)
        self.body.addLayout(row, 1)
        self.side.addWidget(self.crop)
        self.side.addWidget(QLabel("Apply to"))
        self.apply_to = QComboBox()
        self.apply_to.addItems(["This page", "All pages", "Pages:"])
        self.apply_to.setToolTip("Which pages get this crop box")
        self.pages_box = QLineEdit(placeholderText="for example 1-3, 5")
        self.pages_box.setToolTip("The pages to crop when Apply to is 'Pages:'")
        self.pages_box.setEnabled(False)
        self.apply_to.currentIndexChanged.connect(lambda i: self.pages_box.setEnabled(i == 2))
        self.side.addWidget(self.apply_to)
        self.side.addWidget(self.pages_box)

    def drawn(self, rect):
        self.crop.drawn(rect)
        if self.status.styleSheet():   # 18 Dec 2026: an old red "drag a box" message stayed after the box was drawn
            self.set_status("", "muted")

    def loaded(self):
        self.crop.rect = None
        self.grid.setCurrentRow(0)

    def show_page(self, row):
        if row < 0 or not self.pages:
            return
        info = self.pages[row]
        self.crop.size = (info["width"], info["height"])   # margins typed before the picture arrives use this page's size
        run_async(engine.preview, self.path, info, False,
                  done=lambda png: self.crop.set_page(image_from_png(png), info["width"], info["height"], self.crop.rect))

    def run(self):
        rect = self.crop.rect
        if not rect:
            self.fail("Drag a box on the page first.")
            return
        if self.crop.whole():
            self.fail("The box is the whole page; drag a smaller box or type margins.")
            return
        choice_index = self.apply_to.currentIndex()
        try:
            pages = ([max(self.grid.currentRow(), 0)] if choice_index == 0 else list(range(len(self.pages))) if choice_index == 1 else
                     sorted({p for g in aec.parse_page_ranges(self.pages_box.text(), len(self.pages)) for p in g}))
        except ValueError as exc:
            self.fail(str(exc))
            return
        target = self.save_target("-cropped.pdf")
        if not target:
            return
        self.busy(f"Cropping {len(pages)} page{'s' if len(pages) != 1 else ''}…")
        run_async(aec.crop_pdf, self.path, target, pages, rect,
                  done=lambda out: self.finished(f"Saved {Path(out).name}: {len(pages)} page{'s' if len(pages) != 1 else ''} cropped.", out),
                  failed=self.fail)


# ---- Merge PDF ----------------------------------------------------------------------------------------------------
class MergeTool(ToolPage):
    """Several PDFs in a list (Add, drag and drop, reorder by dragging or Move up/down, Remove), merged in that order."""
    KEY, TITLE, ACTION = "merge", "Merge PDF", "Merge and save…"
    BLURB = ("Add PDFs (button or drag and drop), put them in order by dragging or with Move up / Move down, then merge. "
             "Every page of each file is kept and the merged PDF gets a bookmark per file. Your files are not changed.")
    ACTION_TIP = "Join the PDFs in the order shown and save the result"
    SINGLE_FILE, PREVIEW = False, False

    def build(self):
        self.section("1   PDFs to merge")
        self.body.addWidget(QLabel("FILES  ·  merged from top to bottom; drag rows to reorder", objectName="StepTitle"))
        self.files = QListWidget(objectName="MergeList")
        self.files.setDragDropMode(QAbstractItemView.InternalMove)   # drag rows to reorder
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setIconSize(QSize(44, 44))
        self.files.setToolTip("Drag a row to change the order")
        self.files.model().rowsMoved.connect(lambda *_: self.refresh())
        self.body.addWidget(self.files, 1)
        grid = QGridLayout()
        for i, (text, tip, function, icon_name) in enumerate((
                ("Add PDFs…", "Add one or more PDFs to the end of the list", self.add, "open"),
                ("Remove", "Take the selected files out of the list", self.remove, "delete"),
                ("Move up", "Move the selected file one place up", lambda: self.move(-1), None),
                ("Move down", "Move the selected file one place down", lambda: self.move(1), None),
                ("Clear", "Empty the list", self.clear_all, "reset"))):
            grid.addWidget(button(text, tip, function, icon_name), i // 2, i % 2)
        self.side.addLayout(grid)
        self.section("2   Merge")
        self.hint("Every page of each file is kept. The merged PDF gets one bookmark per file.")

    def paths(self):
        return [self.files.item(i).data(Qt.UserRole) for i in range(self.files.count())]

    def add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "PDFs to merge", last_dir(), "PDF files (*.pdf)")
        self.dropped(paths)

    def dropped(self, paths):
        for path in paths:
            settings.setValue("last_dir", str(Path(path).parent))
            item = QListWidgetItem(icon("pdf", "#e03131", 44), f"{Path(path).name}\nreading…")
            item.setToolTip(path)
            item.setData(Qt.UserRole, path)
            self.files.addItem(item)

            def done(pages, item=item, path=path):
                item.setText(f"{Path(path).name}\n{len(pages)} page{'s' if len(pages) != 1 else ''}  ·  {preview.size_text(Path(path).stat().st_size)}")
                item.setData(Qt.UserRole + 1, len(pages))
                self.refresh()
                run_async(engine.thumbnail, path, pages[0], False,
                          done=lambda png, item=item: item.setIcon(QIcon(QPixmap.fromImage(image_from_png(png)))))

            def failed(message, item=item):
                row = self.files.row(item)
                if row >= 0:
                    self.files.takeItem(row)
                self.fail(message)
            run_async(aec.pdf_pages, path, done=done, failed=failed)
        self.refresh()

    def remove(self):
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))
        self.refresh()

    def clear_all(self):
        self.files.clear()
        self.refresh()

    def move(self, step):
        row = self.files.currentRow()
        if row >= 0 and 0 <= row + step < self.files.count():
            self.files.insertItem(row + step, self.files.takeItem(row))
            self.files.setCurrentRow(row + step)
        self.refresh()

    def sources(self):
        return {Path(p).resolve() for p in self.paths()}

    def refresh(self):
        total = sum(self.files.item(i).data(Qt.UserRole + 1) or 0 for i in range(self.files.count()))
        self.work.setCurrentIndex(1 if self.files.count() else 0)
        self.action.setEnabled(self.files.count() >= 2)
        count = self.files.count()
        self.set_status(f"{count} file{'s' if count != 1 else ''}, {total} pages in total, merged in the order shown." if count else
                        "Add at least two PDFs.", "muted")

    def idle(self, message, kind="muted"):
        self.progress.hide()
        self.action.setEnabled(self.files.count() >= 2)
        self.set_status(message, kind)

    def run(self):
        paths = self.paths()
        if len(paths) < 2:
            self.fail("Add at least two PDFs.")
            return
        target = self.save_target("-merged.pdf", base=paths[0], caption="Save merged PDF")
        if not target:
            return
        self.busy(f"Merging {len(paths)} PDFs…")
        run_async(aec.merge_pdfs, paths, target,
                  done=lambda out: self.finished(f"Saved {Path(out).name} ({len(paths)} files merged).", out), failed=self.fail)


# ---- Organize Pages -----------------------------------------------------------------------------------------------
def turn_rect(rect, width, height, degrees):
    """A box in a width × height page's visible coordinates -> the same box after the page is turned `degrees` clockwise (a
    multiple of 90). Turning back: turn_rect(box, *turned size, 360 - degrees)."""
    x0, y0, x1, y1 = rect
    for _ in range(degrees // 90 % 4):
        x0, y0, x1, y1 = height - y1, x0, height - y0, x1
        width, height = height, width
    return [x0, y0, x1, y1]


def turned_size(info, degrees):
    return (info["height"], info["width"]) if degrees % 180 else (info["width"], info["height"])


def moved(entries, rows, to):
    """The list with the entries at `rows` taken out and put back, in their order, before position `to` of the original
    list (len(entries) = at the end)."""
    picked = set(rows)
    rest = [e for i, e in enumerate(entries) if i not in picked]
    at = to - sum(1 for r in picked if r < to)
    return rest[:at] + [entries[r] for r in sorted(picked)] + rest[at:]


def page_look(image, entry):
    """A page picture (as rendered, before any change) as the page will be saved: cut to its crop box, then turned."""
    if entry["crop"]:
        scale = image.width() / entry["info"]["width"]
        x0, y0, x1, y1 = (round(v * scale) for v in entry["crop"])
        image = image.copy(QRect(x0, y0, max(x1 - x0, 1), max(y1 - y0, 1)))
    if entry["rotate"]:
        image = image.transformed(QTransform().rotate(entry["rotate"]))
    return image


class OrganizeGrid(PageGrid):
    """Organize Pages' page list: one thumbnail per page of the new PDF, drawn as it will be saved (the tool fills it). Drag
    thumbnails to move them (an accent line shows where they will go); Delete removes the selected pages. Item data = row."""

    def __init__(self, tool):
        super().__init__()
        self.tool, self.drop_row = tool, None
        self.setGridSize(QSize(172, 200))   # room for two caption lines under the 2 px border of a selected page
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)   # with Static movement this starts a real drag; the drop is ours
        self.viewport().setAcceptDrops(True)   # drag events go to the viewport (the list itself ignores them, QAbstractScrollArea)
        self.setDropIndicatorShown(False)      # the accent line in paintEvent shows where the pages go

    def select_pages(self, pages):
        super().select_pages(pages)
        self.itemSelectionChanged.emit()   # select_pages is silent: the pages box and the buttons follow selections made in code

    def startDrag(self, actions):
        # 15 Dec 2026: remember which open PDF (tab) the pages come from; the drag may end on another tab's pages
        self.tool.drag_from = (self.tool.current, self.selected_pages())
        try:
            super().startDrag(actions)
        finally:
            self.tool.drag_from = None

    def target_row(self, pos):
        """Where a drop at `pos` (viewport coordinates) goes: before the first page to the right of it or on a lower row."""
        for row in range(self.count()):
            rect = self.visualItemRect(self.item(row))
            if pos.y() < rect.top() or (pos.y() < rect.bottom() and pos.x() < rect.center().x()):
                return row
        return self.count()

    def dragEnterEvent(self, event):
        if event.source() is self:
            event.accept()
        else:
            event.ignore()   # PDF files dragged in from Explorer go to the screen, which inserts them

    def dragMoveEvent(self, event):
        if event.source() is not self:
            event.ignore()
            return
        super().dragMoveEvent(event)   # Qt's part: scrolls the list when the pointer is near its edge
        self.drop_row = self.target_row(event.position().toPoint())
        self.viewport().update()
        event.setDropAction(Qt.MoveAction)
        event.accept()

    def dragLeaveEvent(self, event):
        self.drop_row = None
        self.viewport().update()

    def dropEvent(self, event):
        if event.source() is not self:
            event.ignore()
            return
        to, rows = self.target_row(event.position().toPoint()), self.selected_pages()
        self.drop_row = None
        self.viewport().update()
        event.setDropAction(Qt.CopyAction)   # not Move: Qt would delete the dragged items itself after a move
        event.accept()
        origin = self.tool.drag_from
        if origin and origin[0] != self.tool.current:   # pages of another tab (the drag rested on this PDF's tab)
            move = bool(shift_held(event))
            QTimer.singleShot(0, lambda: self.tool.transfer(origin[0], origin[1], self.tool.current, to, move))
            return
        QTimer.singleShot(0, lambda: self.tool.move_to(rows, to))   # after the drag has finished

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.drop_row is None or not self.count():
            return
        rect = self.visualItemRect(self.item(min(self.drop_row, self.count() - 1)))
        x = rect.left() - 3 if self.drop_row < self.count() else rect.right() + 3
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(colours()["accent"]), 3))
        painter.drawLine(x, rect.top(), x, rect.bottom())
        painter.end()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.selectedItems():
            self.tool.remove()
        else:
            super().keyPressEvent(event)


def shift_held(event):
    modifiers = getattr(event, "modifiers", None)
    return (modifiers() if modifiers else QApplication.keyboardModifiers()) & Qt.ShiftModifier


class OrganizeTabs(QTabBar):
    """Organize Pages' open PDFs, one tab each, like the document tabs of a PDF viewer (15 December 2026). Pages dragged from
    the page list and dropped on a tab are added at the end of that PDF (Shift held: moved, not copied). Resting on a tab
    for a moment during the drag opens it, so the pages can be dropped at an exact place among its pages. PDF files dropped
    on the tabs open as new tabs."""

    def __init__(self, tool):
        super().__init__()
        self.tool, self.hovered = tool, -1
        self.setTabsClosable(True)
        self.setExpanding(False)
        self.setDocumentMode(True)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.ElideMiddle)
        self.setAcceptDrops(True)
        self.hover = QTimer(self, singleShot=True, interval=600)
        self.hover.timeout.connect(lambda: self.hovered >= 0 and self.tool.show_session(self.hovered))

    def pages_drag(self, event):
        return event.source() is self.tool.page_list

    @staticmethod
    def pdfs(event):
        return [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile().lower().endswith(".pdf")]

    def dragEnterEvent(self, event):
        if self.pages_drag(event) or self.pdfs(event):
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        index = self.tabAt(event.position().toPoint())
        if self.pages_drag(event):
            if index != self.hovered:
                self.hovered = index
                if index >= 0 and index != self.currentIndex():
                    self.hover.start()
                else:
                    self.hover.stop()
            event.setDropAction(Qt.CopyAction)
        event.accept()

    def dragLeaveEvent(self, event):
        self.hover.stop()
        self.hovered = -1

    def dropEvent(self, event):
        self.hover.stop()
        self.hovered = -1
        index = self.tabAt(event.position().toPoint())
        event.setDropAction(Qt.CopyAction)
        event.accept()
        if self.pages_drag(event):
            origin = self.tool.drag_from or (self.tool.current, self.tool.page_list.selected_pages())
            if index >= 0 and index != origin[0]:
                move = bool(shift_held(event))
                QTimer.singleShot(0, lambda: self.tool.transfer(origin[0], origin[1], index, None, move))
            return
        paths = self.pdfs(event)
        QTimer.singleShot(0, lambda: self.tool.open_many(paths))


class OrganizeTool(ToolPage):
    """One workspace for a PDF's pages: reorder (drag, Move earlier / later), rotate, duplicate, insert or replace with pages of
    other PDFs, crop, extract and remove. Every change edits a page list (self.entries: {source, page, info, rotate, crop}) and
    can be undone; nothing is written until Save PDF…, which makes one new PDF (aec.organize_pdf). Reused from the other
    Organize tools: ToolPage (screen, file picking, save and result), PageGrid and RangePicker (thumbnails and page typing),
    Crop PDF's box editor (CropControls, CropView) and box maths (aec._set_crop), Remove Pages' rule that one page stays, and
    Extract's 'chosen pages into a new PDF' (here the chosen pages as they look in the list)."""
    KEY, TITLE, ACTION = "organize", "Organize Pages", "Save PDF…"
    BLURB = ("Reorder, rotate, duplicate, insert, replace, crop, extract and remove pages, and drag pages between several open "
             "PDFs (one tab each). Nothing is written until you save; your files are not changed.")
    # 15 Dec 2026: one session per open PDF. The fields below belong to the PDF on show (the current tab); the others wait in
    # self.sessions and are swapped in by show_session.
    FIELDS = ("path", "pages", "entries", "original", "saved", "history", "future", "document_name")
    ACTION_TIP = "Write the pages as they are shown here into a new PDF"
    OPTIONS, PREVIEW = "2   Select pages", False

    def build(self):
        self.entries, self.original, self.saved, self.history, self.future = [], [], [], [], []
        self.thumbs, self.waiting, self.cropping, self.crop_rows, self.queue = {}, set(), False, [], []
        self.sessions, self.current, self.drag_from, self.open_queue = [], None, None, []
        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(6)
        self.tabs = OrganizeTabs(self)
        self.tabs.setToolTip("The open PDFs. Drag pages onto a tab to copy them to the end of that PDF (hold Shift to move "
                             "them); rest on a tab while dragging to open it and drop them at an exact place.")
        self.tabs.currentChanged.connect(lambda i: i >= 0 and i != self.current and self.show_session(i))
        self.tabs.tabCloseRequested.connect(self.close_session)
        tabs_row.addWidget(self.tabs, 1)
        tabs_row.addWidget(button("Open PDF…", "Open another PDF in a new tab (the open ones stay, with their changes)",
                                  self.browse, "open"))
        self.body.addLayout(tabs_row)
        self.heading = QLabel("PAGES OF THE NEW PDF", objectName="StepTitle")
        self.body.addWidget(self.heading)
        self.page_list = OrganizeGrid(self)
        self.page_list.setToolTip("Drag pages to move them. Ctrl+click or Shift+click picks several; Delete removes the selected pages.")
        self.page_list.itemSelectionChanged.connect(self.selection_changed)
        self.needs_pick = []
        # the selected page's paper size as it will be saved (turned and cropped here), in the status bar (21 Dec 2026)
        self.paper = PaperSize()
        self.status_right = [self.paper]
        # 18 Dec 2026: the page commands sit in a bar over the pages (in the left panel they were below the fold); a narrow
        # window puts the ones that do not fit under the bar's » button
        self.page_bar = QToolBar(objectName="PageBar")
        self.page_bar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.page_bar.setIconSize(QSize(16, 16))
        for entry in [
                ("Rotate left", "Turn the selected pages 90° anticlockwise", lambda: self.rotate(270), "rotleft"),
                ("Rotate right", "Turn the selected pages 90° clockwise", lambda: self.rotate(90), "rotright"),
                ("Rotate 180°", "Turn the selected pages upside down", lambda: self.rotate(180), "reset"),
                ("Duplicate", "Add a copy of each selected page right after it", self.duplicate, "copy"),
                ("Move earlier", "Move the selected pages one place towards the start (or drag them)", lambda: self.step(-1), "prev"),
                ("Move later", "Move the selected pages one place towards the end (or drag them)", lambda: self.step(1), "next"),
                None,
                ("Crop…", "Drag a box (or type margins) to keep part of the selected pages", self.open_crop, "crop"),
                ("Extract…", "Save the selected pages, as shown here, as a new PDF", self.extract, "extract"),
                ("Remove", "Take the selected pages out (Delete key); at least one page stays", self.remove, "removepage")]:
            if entry is None:
                self.page_bar.addSeparator()
                continue
            text, tip, function, icon_name = entry
            action = QAction(icon(icon_name, "#4c6ef5" if icon_name in ("prev", "next") else None, 16), text, self)
            action.setToolTip(tooltip(text.rstrip("…"), tip))
            action.triggered.connect(function)
            self.page_bar.addAction(action)
            self.needs_pick.append(action)
        self.body.addWidget(self.page_bar)
        self.body.addWidget(self.page_list, 1)
        self.ranges = RangePicker(self, self.page_list, "")
        self.side.addWidget(self.ranges)
        undo_row = QHBoxLayout()
        self.undo_button = button("Undo", "Undo the last change (Ctrl+Z)", self.undo, "undo")
        self.redo_button = button("Redo", "Redo what was undone (Ctrl+Y)", self.redo, "redo")
        undo_row.addWidget(self.undo_button)
        undo_row.addWidget(self.redo_button)
        undo_row.addWidget(button("Start over", "Back to the pages of the PDF as it was opened (can be undone)", self.start_over, "reset"))
        self.side.addLayout(undo_row)
        self.hint("Rotate, duplicate, move, crop, extract and remove are in the bar over the pages.")
        self.section("3   Pages from another PDF")
        row = QHBoxLayout()
        self.copy_button = button("Copy to ▾", "Copy the selected pages to the end of another open PDF (or drag them onto its tab)",
                                  lambda: self.send_menu(False), "copy")
        self.move_button = button("Move to ▾", "Move the selected pages to the end of another open PDF (or Shift+drag them onto "
                                  "its tab); at least one page stays here", lambda: self.send_menu(True), "next")
        row.addWidget(self.copy_button)
        row.addWidget(self.move_button)
        self.side.addLayout(row)
        self.side.addWidget(QLabel("Pages of the other PDF"))
        self.other_pages = QLineEdit(placeholderText="empty = all pages, or 1-3, 5")
        self.other_pages.setToolTip("Which pages of the other PDF to bring in: empty = all, or pages and ranges such as 1-3, 5")
        self.side.addWidget(self.other_pages)
        row = QHBoxLayout()
        row.addWidget(button("Insert PDF…", "Insert pages of another PDF after the last selected page (or at the end)",
                             lambda: self.pick_other(False), "insert"))
        self.replace_button = button("Replace…", "Swap the selected pages for pages of another PDF", lambda: self.pick_other(True), "replace")
        self.needs_pick.append(self.replace_button)
        row.addWidget(self.replace_button)
        self.side.addLayout(row)
        self.hint("Drop PDFs on the pages to insert all their pages, or on the tabs to open them in new tabs.")
        self.hint("Changes stay on this screen until you click Save PDF…; Undo and Start over can take them back.")
        self.work.addWidget(self.crop_screen())   # work area page 2: the crop editor
        self.selection_changed()

    def crop_screen(self):
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        self.crop = CropControls(self)
        row.addWidget(self.crop.view, 1)
        panel = QWidget()
        panel.setFixedWidth(290)
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(QLabel("CROP THE SELECTED PAGES", objectName="StepTitle"))
        self.crop_note = QLabel(objectName="Muted", wordWrap=True)
        column.addWidget(self.crop_note)
        column.addWidget(self.crop)
        column.addWidget(button("Apply crop", "Use this box on every selected page (Undo takes it back)", self.apply_crop, "check", primary=True))
        column.addWidget(button("Cancel", "Back to the pages without changing anything", self.close_crop))
        column.addWidget(QLabel("Reset, then Apply crop, shows the whole page again.", objectName="Hint", wordWrap=True))
        column.addStretch(1)
        row.addWidget(panel)
        return page

    # ---- the page list ----
    def loaded(self):
        """A PDF was read: it opens in a new tab (the open ones keep their pages and changes)."""
        self.entries = [{"source": self.path, "page": info["page"], "info": info, "rotate": 0, "crop": None} for info in self.pages]
        self.original = self.saved = self.entries
        self.history, self.future = [], []
        self.sessions.append({"info_text": self.info.text()})
        self.current = len(self.sessions) - 1
        self.stash()
        self.tabs.blockSignals(True)
        self.tabs.addTab(Path(self.path).name)
        self.tabs.setCurrentIndex(self.current)
        self.tabs.blockSignals(False)
        self.refresh()
        others = len(self.sessions) - 1
        self.idle(f"{len(self.entries)} pages. Make your changes, then click Save PDF…." +
                  (f"  ·  {others + 1} PDFs open: drag pages onto another tab to copy them there." if others else ""))
        if self.open_queue:
            self.load(self.open_queue.pop(0))

    # ---- open PDFs (tabs) ----
    def stash(self):
        """Keeps the PDF on show (its pages, changes and undo steps) in its session."""
        if self.current is not None:
            session = self.sessions[self.current]
            session.update({f: getattr(self, f) for f in self.FIELDS})
            session["info_text"] = self.info.text()

    def unpack(self, index):
        self.current = index
        session = self.sessions[index]
        for f in self.FIELDS:
            setattr(self, f, session[f])
        self.file_box.setText(Path(self.path).name)
        self.file_box.setCursorPosition(0)
        self.file_box.setToolTip(str(self.path))
        self.info.setText(session.get("info_text", ""))
        self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(index)
        self.tabs.blockSignals(False)

    def show_session(self, index, select=(), message=None):
        """Shows the PDF of tab `index` (its pages, changes and undo steps)."""
        if self.cropping or not 0 <= index < len(self.sessions):
            return
        self.stash()
        self.unpack(index)
        self.refresh(select)
        if self.shell.current() is self:
            self.shell.set_document(self.document_name)
        self.idle(message if message is not None else
                  f"{Path(self.path).name}: {len(self.entries)} pages" + ("; changes not saved yet." if self.unsaved_here() else "."))

    def close_session(self, index):
        self.stash()
        session = self.sessions[index]
        if session["entries"] != session["saved"] and QMessageBox.question(
                self, self.TITLE, f"{Path(session['path']).name} has changes that are not saved yet.\n\nClose it and lose them?") \
                != QMessageBox.Yes:
            return
        del self.sessions[index]
        self.tabs.blockSignals(True)
        self.tabs.removeTab(index)
        self.tabs.blockSignals(False)
        if not self.sessions:   # the last one: back to the drop zone
            self.current, self.path, self.pages, self.document_name = None, None, [], ""
            self.entries, self.original, self.saved, self.history, self.future = [], [], [], [], []
            self.page_list.clear()
            self.paper.set_page(None)
            self.file_box.clear()
            self.info.clear()
            self.work.setCurrentIndex(0)
            if self.shell.current() is self:
                self.shell.set_document("")
            self.idle("")
            return
        if index == self.current:
            self.current = None   # its fields are gone with it: nothing to keep
            self.show_session(min(index, len(self.sessions) - 1))
        else:
            self.current -= index < self.current
            self.tabs.blockSignals(True)
            self.tabs.setCurrentIndex(self.current)
            self.tabs.blockSignals(False)

    def open_many(self, paths):
        """Opens PDFs in new tabs, one after the other (a PDF already open goes to its tab)."""
        if paths:
            self.open_queue = list(paths[1:])
            self.load(paths[0])

    def load(self, path):
        same = next((i for i, s in enumerate(self.sessions) if Path(s["path"]).resolve() == Path(path).resolve()), None)
        if same is not None:
            if same != self.current:
                self.show_session(same)
            self.idle(f"{Path(path).name} is already open (tab {same + 1}).")
            if self.open_queue:
                self.load(self.open_queue.pop(0))
            return
        self.stash()
        super().load(path)

    def tab_text(self, index):
        session = self.sessions[index]
        return Path(session["path"]).name + (" *" if session["entries"] != session["saved"] else "")

    def unsaved_here(self):
        return bool(self.entries) and self.entries != self.saved

    def unsaved(self):
        """Any open PDF with changes not saved yet (asked before the window closes)."""
        self.stash()
        return any(s["entries"] and s["entries"] != s["saved"] for s in self.sessions)

    def edit_session(self, index, entries):
        """A change to a PDF that may not be on show (pages copied or moved between tabs): its own undo step."""
        session = self.sessions[index]
        session["history"].append(session["entries"])
        session["future"].clear()
        session["entries"] = entries

    def transfer(self, origin, rows, target, at=None, move=False):
        """Copies (or moves) the pages `rows` of the PDF in tab `origin` into the PDF in tab `target`, before its page `at`
        (None = at the end). Each PDF gets its own undo step; the target is shown with the new pages selected."""
        self.stash()
        if origin == target or not (0 <= origin < len(self.sessions) and 0 <= target < len(self.sessions)):
            return
        source, goal = self.sessions[origin], self.sessions[target]
        rows = sorted(r for r in set(rows) if 0 <= r < len(source["entries"]))
        if not rows:
            self.fail("Select one or more pages first, then drag them onto another tab.")
            return
        if move and len(rows) >= len(source["entries"]):
            self.fail(f"{KEEP_ONE} Copy them instead (drop without Shift), or keep a page in {Path(source['path']).name}.")
            return
        pages = [dict(source["entries"][r]) for r in rows]
        at = len(goal["entries"]) if at is None else max(0, min(at, len(goal["entries"])))
        self.edit_session(target, goal["entries"][:at] + pages + goal["entries"][at:])
        if move:
            picked = set(rows)
            self.edit_session(origin, [e for i, e in enumerate(source["entries"]) if i not in picked])
        self.current = None   # the sessions hold the new lists; show_session must not write the old ones back
        names = Path(source["path"]).name, Path(goal["path"]).name
        where = "at the start" if at == 0 else "at the end" if at + len(pages) == len(self.sessions[target]["entries"]) \
            else f"after page {at}"
        self.show_session(target, range(at, at + len(pages)),
                          f"{self.pages_word(rows)} of {names[0]} {'moved' if move else 'copied'} to {names[1]} {where}  ·  "
                          f"not saved yet (Undo on each tab takes it back).")
        for i in {origin, target}:
            self.tabs.setTabText(i, self.tab_text(i))

    def send_menu(self, move):
        """Copy to ▾ / Move to ▾: the other open PDFs."""
        rows = self.picked()
        if rows is None:
            return
        others = [i for i in range(len(self.sessions)) if i != self.current]
        if not others:
            self.fail("Only one PDF is open. Click Open PDF… above the pages to open another; its tab can then take these pages.")
            return
        menu = QMenu(self)
        origin = self.current
        for i in others:
            menu.addAction(f"{'Move' if move else 'Copy'} to {Path(self.sessions[i]['path']).name} (tab {i + 1}), at the end",
                           lambda i=i: self.transfer(origin, rows, i, None, move))
        menu.exec(QCursor.pos())

    def refresh_tool(self):
        """Top bar Refresh: fetch every thumbnail again. The page order, turns, crops and undo history are kept (not saved yet)."""
        self.thumbs.clear()
        self.waiting.clear()
        self.refresh(select=self.page_list.selected_pages())
        return None

    def refresh(self, select=()):
        """Rebuilds the thumbnails from self.entries and selects the rows in `select`."""
        self.page_list.clear()
        for row, entry in enumerate(self.entries):
            item = QListWidgetItem(self.icon_for(entry), self.caption(row, entry))
            item.setData(Qt.UserRole, row)
            item.setTextAlignment(Qt.AlignHCenter)
            item.setToolTip(self.describe(row, entry))
            self.page_list.addItem(item)
        self.page_list.select_pages(select)
        self.page_list.itemSelectionChanged.emit()   # select_pages is silent; the Pages box and the buttons follow
        self.heading.setText(f"PAGES OF THE NEW PDF ({len(self.entries)})  ·  DRAG TO REORDER" +
                             ("  ·  OR ONTO ANOTHER TAB TO COPY" if len(self.sessions) > 1 else ""))
        if self.current is not None and self.current < self.tabs.count():
            self.stash()
            self.tabs.setTabText(self.current, self.tab_text(self.current))
            self.tabs.setTabToolTip(self.current, f"{self.path}\n{len(self.entries)} pages" +
                                    ("  ·  changes not saved yet" if self.unsaved_here() else ""))
        self.undo_button.setEnabled(bool(self.history))
        self.redo_button.setEnabled(bool(self.future))
        if self.shell.current() is self:
            self.shell.update_actions()

    def name_of(self, entry):
        return "" if entry["source"] == self.path else Path(entry["source"]).stem

    def caption(self, row, entry):
        stem = self.name_of(entry)
        marks = [(f"{stem[:10]}… " if len(stem) > 11 else f"{stem} " if stem else "") + f"p.{entry['page'] + 1}"]
        marks += [f"{entry['rotate']}°"] if entry["rotate"] else []
        marks += ["crop"] if entry["crop"] else []
        return f"Page {row + 1}\n" + " · ".join(marks)

    def describe(self, row, entry):
        lines = [f"<b>Page {row + 1} of the new PDF</b>",
                 f"From {Path(entry['source']).name}, page {entry['page'] + 1}"]
        if entry["rotate"]:
            lines.append(f"Turned {entry['rotate']}° clockwise")
        if entry["crop"]:
            lines.append("Cropped")
        return "<br>".join(lines)

    def icon_for(self, entry):
        """The page as it will be saved, centred in a 150 px square so every thumbnail cell has the same size."""
        ratio = self.devicePixelRatioF()   # drawn in real screen pixels: sharp at 125 / 150 % Windows scaling (8 December 2026)
        side = round(150 * ratio)
        canvas = QPixmap(side, side)
        image = self.thumbs.get((entry["source"], entry["page"]))
        if image is None:
            self.fetch(entry)
            canvas.fill(QColor(colours()["panel2"]))
            canvas.setDevicePixelRatio(ratio)
            return QIcon(canvas)
        canvas.fill(Qt.transparent)
        picture = QPixmap.fromImage(page_look(image, entry)).scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        painter = QPainter(canvas)
        x, y = (side - picture.width()) // 2, (side - picture.height()) // 2
        painter.drawPixmap(x, y, picture)
        painter.setPen(QColor(colours()["line"]))   # an outline, so white sheets stand out on white cells
        painter.drawRect(x, y, picture.width() - 1, picture.height() - 1)
        painter.end()
        canvas.setDevicePixelRatio(ratio)
        return QIcon(canvas)

    def fetch(self, entry):
        key = (entry["source"], entry["page"])
        if key in self.waiting:
            return
        self.waiting.add(key)

        def show(png):
            self.waiting.discard(key)
            self.thumbs[key] = image_from_png(png)
            for row, e in enumerate(self.entries):
                if (e["source"], e["page"]) == key and row < self.page_list.count():
                    self.page_list.item(row).setIcon(self.icon_for(e))
        run_async(engine.thumbnail, entry["source"], entry["info"], False, done=show, failed=lambda _m: self.waiting.discard(key))

    def selection_changed(self):
        self.show_paper()
        chosen = bool(self.page_list.selectedItems())
        for widget in self.needs_pick:
            widget.setEnabled(chosen)
        for widget in (self.copy_button, self.move_button):
            widget.setEnabled(chosen and len(self.sessions) > 1)
        if self.shell.current() is self:
            self.shell.update_actions()

    def show_paper(self):
        """The paper size of the first selected page (else the first page) as it is in the list: a turn of 90 or 270 degrees
        swaps width and height, a crop gives its box's size."""
        rows = self.page_list.selected_pages() or ([0] if self.entries else [])
        if not rows or rows[0] >= len(self.entries):
            self.paper.set_page(None)
            return
        entry = self.entries[rows[0]]
        info = entry["info"]
        if entry["crop"]:
            x0, y0, x1, y1 = entry["crop"]
            info = {"width": abs(x1 - x0), "height": abs(y1 - y0)}
        self.paper.set_page(turned_size(info, entry["rotate"]))

    def picked(self):
        rows = self.page_list.selected_pages()
        if not rows:
            self.fail("Select one or more pages first: click thumbnails, or type pages in the box.")
            return None
        return rows

    def change(self, entries, message, select=()):
        """Every edit goes through here: the old list goes on the undo stack."""
        self.history.append(self.entries)
        self.future.clear()
        self.entries = entries
        self.refresh(select)
        self.idle(f"{message}  ·  {len(entries)} page{'s' if len(entries) != 1 else ''}, not saved yet.")

    @staticmethod
    def pages_word(rows):
        return f"Page{'s' if len(rows) != 1 else ''} {aec.pages_text(rows)}"

    # ---- edits ----
    def rotate(self, degrees):
        rows = self.picked()
        if rows is None:
            return
        picked = set(rows)
        entries = [dict(e, rotate=(e["rotate"] + degrees) % 360) if i in picked else e for i, e in enumerate(self.entries)]
        way = {90: "turned right (90° clockwise)", 270: "turned left (90° anticlockwise)", 180: "turned upside down"}[degrees]
        self.change(entries, f"{self.pages_word(rows)} {way}.", rows)

    def duplicate(self):
        rows = self.picked()
        if rows is None:
            return
        picked, entries, copies = set(rows), [], []
        for i, entry in enumerate(self.entries):
            entries.append(entry)
            if i in picked:
                entries.append(dict(entry))
                copies.append(len(entries) - 1)
        self.change(entries, f"{self.pages_word(rows)} duplicated; each copy follows its page.", copies)

    def step(self, direction):
        rows = self.picked()
        if rows is None:
            return
        to = rows[0] - 1 if direction < 0 else rows[-1] + 2
        if not 0 <= to <= len(self.entries):
            self.idle("The selected pages are already at the " + ("start." if direction < 0 else "end."))
            return
        self.move_to(rows, to)

    def move_to(self, rows, to):
        """Moves the pages at `rows` before position `to` (drag and drop, Move earlier / later)."""
        if not rows:
            return
        entries = moved(self.entries, rows, to)
        at = to - sum(1 for r in rows if r < to)
        if [id(e) for e in entries] == [id(e) for e in self.entries]:
            self.page_list.select_pages(rows)
            return
        self.change(entries, f"{self.pages_word(rows)} moved to position {at + 1}.", range(at, at + len(rows)))

    def remove(self):
        rows = self.picked()
        if rows is None:
            return
        if len(rows) >= len(self.entries):
            self.fail(KEEP_ONE)
            return
        picked = set(rows)
        self.change([e for i, e in enumerate(self.entries) if i not in picked], f"{self.pages_word(rows)} removed.")

    def start_over(self):
        if self.entries != self.original:
            self.change(self.original, "Back to the pages of the PDF as it was opened.")

    def undo(self):
        if self.history:
            self.future.append(self.entries)
            self.entries = self.history.pop()
            self.refresh()
            self.idle("Undone.  ·  " + ("Not saved yet." if self.unsaved_here() else "Same as the last save."))

    def redo(self):
        if self.future:
            self.history.append(self.entries)
            self.entries = self.future.pop()
            self.refresh()
            self.idle("Redone.  ·  " + ("Not saved yet." if self.unsaved_here() else "Same as the last save."))

    # ---- pages of other PDFs ----
    def pick_other(self, replace):
        if replace and self.picked() is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Organize Pages: " + ("replace the selected pages with" if replace else "insert")
                                              + " pages of a PDF", last_dir(), "PDF files (*.pdf)")
        if path:
            self.add_from(path, replace, self.other_pages.text())

    def add_from(self, path, replace=False, pages=""):
        """Reads `path` and inserts its `pages` (text, empty = all) after the last selected page or at the end, or (replace)
        puts them where the selected pages were."""
        settings.setValue("last_dir", str(Path(path).parent))
        name, index = Path(path).name, self.current
        self.busy(f"Reading {name}…")

        def done(infos):
            if index is not None and index != self.current and index < len(self.sessions):
                self.show_session(index)   # another tab was opened while reading: the pages go where they were asked for
            try:
                chosen = [p for g in aec.parse_page_ranges(pages, len(infos)) for p in g] if pages.strip() else range(len(infos))
            except ValueError as exc:
                self.fail(f"Pages of {name}: {exc}")
                self.queue.clear()
                return
            new = [{"source": str(path), "page": p, "info": infos[p], "rotate": 0, "crop": None} for p in chosen]
            rows = self.page_list.selected_pages()
            if replace and rows:
                picked = set(rows)
                kept = [e for i, e in enumerate(self.entries) if i not in picked]
                at = rows[0]
                message = f"{self.pages_word(rows)} replaced with {len(new)} page{'s' if len(new) != 1 else ''} of {name}."
            else:
                kept, at = self.entries, rows[-1] + 1 if rows else len(self.entries)
                message = (f"{len(new)} page{'s' if len(new) != 1 else ''} of {name} inserted "
                           + (f"after page {rows[-1] + 1}." if rows else "at the end."))
            self.change(kept[:at] + new + kept[at:], message, range(at, at + len(new)))
            if self.queue:
                self.add_from(self.queue.pop(0))

        def failed(message):
            self.queue.clear()
            self.fail(message)
        run_async(aec.pdf_pages, path, done=done, failed=failed)

    def dropped(self, paths):
        """PDFs dropped on the screen: the first opens when nothing is open; otherwise each is inserted, one after the other."""
        if self.cropping:
            return
        if not self.entries:   # nothing open yet: each PDF opens in its own tab
            self.open_many(paths)
            return
        self.queue = list(paths[1:])
        self.add_from(paths[0])

    def browse(self):   # 15 Dec 2026: another PDF opens in a new tab; the open ones keep their changes
        if not self.cropping:
            super().browse()

    # ---- crop (Crop PDF's editor) ----
    def open_crop(self):
        rows = self.picked()
        if rows is None:
            return
        entry = self.entries[rows[0]]
        width, height = turned_size(entry["info"], entry["rotate"])
        box = turn_rect(entry["crop"], entry["info"]["width"], entry["info"]["height"], entry["rotate"]) if entry["crop"] else None
        self.cropping, self.crop_rows = True, rows
        self.crop.size = (width, height)
        self.crop_note.setText(f"Showing page {rows[0] + 1} as it looks now. Drag a box or type margins; Apply crop uses the box on "
                               f"{'this page' if len(rows) == 1 else f'all {len(rows)} selected pages'}.")
        self.side.parentWidget().setEnabled(False)   # the page list waits until the crop is applied or cancelled
        self.tabs.setEnabled(False)
        self.work.setCurrentIndex(2)
        self.idle("")
        run_async(engine.preview, entry["source"], entry["info"], False,
                  done=lambda png: self.crop.set_page(image_from_png(png).transformed(QTransform().rotate(entry["rotate"])),
                                                      width, height, box),
                  failed=self.fail)

    def apply_crop(self):
        rect, whole = self.crop.rect, self.crop.whole()
        entries = list(self.entries)
        for row in self.crop_rows:
            entry = entries[row]
            width, height = turned_size(entry["info"], entry["rotate"])
            box = [max(0, rect[0]), max(0, rect[1]), min(width, rect[2]), min(height, rect[3])]
            if not whole and (box[2] - box[0] < 1 or box[3] - box[1] < 1):
                self.fail(f"The box does not cover any part of page {row + 1}; draw it smaller or select fewer pages.")
                return
            # stored as drawn on the page before its turn (what aec.organize_pdf and Crop PDF take)
            entries[row] = dict(entry, crop=None if whole else turn_rect(box, width, height, (360 - entry["rotate"]) % 360))
        rows = self.crop_rows
        self.close_crop()
        self.change(entries, f"{self.pages_word(rows)} " + ("shown whole again (crop removed)." if whole else "cropped."), rows)

    def close_crop(self):
        self.cropping = False
        self.side.parentWidget().setEnabled(True)
        self.tabs.setEnabled(True)
        self.work.setCurrentIndex(1)
        self.idle("")

    def idle(self, message, kind="muted"):
        super().idle(message, kind)
        if self.cropping:
            self.action.setEnabled(False)

    # ---- saving ----
    @staticmethod
    def payload(entries):
        return [{"source": e["source"], "page": e["page"], "rotate": e["rotate"], "crop": e["crop"]} for e in entries]

    def run(self):
        target = self.save_target("-organized.pdf")
        if not target:
            return
        entries, index = self.entries, self.current
        self.busy(f"Writing {len(entries)} page{'s' if len(entries) != 1 else ''}…")

        def done(out):
            if self.finished(f"Saved {Path(out).name}: {len(entries)} page{'s' if len(entries) != 1 else ''}.", out):
                self.stash()   # not when the preview was closed without saving; the tab may have changed meanwhile
                if index is not None and index < len(self.sessions):
                    self.sessions[index]["saved"] = entries
                    if index == self.current:
                        self.saved = entries
                    self.tabs.setTabText(index, self.tab_text(index))   # the tab loses its * (changes not saved)
        run_async(aec.organize_pdf, self.path, self.payload(entries), target, done=done, failed=self.fail)

    def extract(self):
        rows = self.picked()
        if rows is None:
            return
        target = self.save_target("-extract.pdf")
        if not target:
            return
        chosen = [self.entries[r] for r in rows]
        self.busy(f"Extracting {len(rows)} page{'s' if len(rows) != 1 else ''}…")
        run_async(aec.organize_pdf, self.path, self.payload(chosen), target,
                  done=lambda out: self.finished(f"Saved {Path(out).name} with {self.pages_word(rows).lower()} as shown here; "
                                                 "the pages on this screen are unchanged.", out), failed=self.fail)

    # ---- the main window asks these (quick bar: Undo, Redo, Delete; Ctrl+S) ----
    def enabled(self, name):
        if self.cropping or not self.entries:
            return name == "open"
        return {"open": True, "undo": bool(self.history), "redo": bool(self.future), "delete": bool(self.page_list.selectedItems()),
                "save": True, "saveas": True}.get(name, False)

    def command(self, name):
        actions = {"undo": self.undo, "redo": self.redo, "delete": self.remove, "save": self.run, "saveas": self.run}
        if name in actions:
            actions[name]()
        else:
            super().command(name)


# ---- Optimize PDF and Convert from PDF -------------------------------------------------------------------------------
from app.core import pdf_convert  # noqa: E402


class CompressTool(ToolPage):
    KEY, TITLE, ACTION = "compress", "Compress PDF", "Compress and save…"
    BLURB = ("Make the PDF smaller. Pictures above the chosen resolution are resampled and re-saved as JPEG; unused objects are "
             "removed and every stream is compressed. Vector drawings and text keep full quality.")
    ACTION_TIP = "Save a smaller copy; the size before and after is shown"

    def build(self):
        self.levels = QButtonGroup(self)
        self.side.addWidget(QLabel("Compression level"))
        for i, (key, preset) in enumerate(pdf_convert.COMPRESS_LEVELS.items()):
            box, radio = choice(preset["label"], f"Pictures over {preset['dpi_threshold']} dpi become {preset['dpi_target']} dpi, "
                                                  f"JPEG quality {preset['quality']}.")
            radio.setProperty("level", key)
            self.levels.addButton(radio, i)
            self.side.addWidget(box)
            if key == "recommended":
                radio.setChecked(True)
        self.hint("PDFs without large pictures (most CAD drawings) shrink only a little.")

    def level(self):
        return self.levels.checkedButton().property("level")

    def run(self):
        target = self.save_target("-compressed.pdf")
        if not target:
            return
        self.busy("Compressing…")

        def done(result):
            before, after = result["before"], result["after"]
            saved = 100 * (1 - after / before) if before else 0
            note = (f"{preview.size_text(before)} → {preview.size_text(after)} ({saved:.0f}% smaller)" if after < 0.95 * before else
                    f"{preview.size_text(before)} → {preview.size_text(after)}: this PDF was already compact (no large pictures to shrink), so little could be saved")
            self.finished(f"Saved {Path(target).name}: {note}.", target)
        run_async(pdf_convert.compress_pdf, self.path, target, self.level(), done=done, failed=self.fail)


class OcrTool(ToolPage):
    KEY, TITLE, ACTION = "ocr", "OCR PDF", "Make searchable and save…"
    BLURB = ("Read the text of scanned pages and add it as an invisible, searchable text layer (the same OCR as Review & Takeoff). "
             "Pages that already have real text are skipped unless you tick 'Read every page again'.")
    ACTION_TIP = "Read the text (a few seconds per page) and save a searchable copy"

    def build(self):
        self.grid = page_grid(self, "PAGES  ·  click to choose (none chosen = all pages)", "Click pages to read only those")
        self.ranges = RangePicker(self, self.grid, "Pages (empty = all)")
        self.side.addWidget(self.ranges)
        self.force = QCheckBox("Read every page again")
        self.force.setToolTip("Also read pages that already have real text")
        self.side.addWidget(self.force)
        self.side.addWidget(QLabel("Also pages that already have text.", objectName="Muted", wordWrap=True))
        self.hint("The copy looks the same; its text can be searched, selected and copied in any PDF viewer.")

    def run(self):
        try:
            pages = sorted({p for g in self.ranges.groups() for p in g}) if self.ranges.box.text().strip() else None
        except ValueError as exc:
            self.fail(str(exc))
            return
        target = self.save_target("-searchable.pdf")
        if not target:
            return
        count = len(pages) if pages is not None else len(self.pages)
        self.busy(f"Reading text on up to {count} page{'s' if count != 1 else ''} (a few seconds per page)…")
        run_async(pdf_convert.ocr_pdf, self.path, target, pages, self.force.isChecked(),
                  done=lambda r: self.finished(f"Saved {Path(target).name}: {r['words']} words added on {r['pages']} page"
                                               f"{'s' if r['pages'] != 1 else ''}; the text can now be searched and copied.", target),
                  failed=self.fail)


class JpgTool(ToolPage):
    KEY, TITLE, ACTION = "jpg", "PDF to JPG", "Convert to JPG…"
    BLURB = "Save pages as JPG pictures, one file per page, at the resolution you choose."
    ACTION_TIP = "Choose a folder; one JPG per page is saved there"

    def build(self):
        self.grid = page_grid(self, "PAGES  ·  click to choose (none chosen = all pages)", "Click pages to convert only those")
        self.ranges = RangePicker(self, self.grid, "Pages (empty = all)")
        self.side.addWidget(self.ranges)
        form = QFormLayout()
        self.dpi = QComboBox()
        self.dpi.addItems(["72 dpi (screen)", "150 dpi (standard)", "300 dpi (print)"])
        self.dpi.setCurrentIndex(1)
        self.dpi.setToolTip("Higher = sharper pictures and bigger files")
        self.quality = QSpinBox(minimum=30, maximum=100, value=90)
        self.quality.setToolTip("JPEG quality: 90 is near-lossless, lower = smaller files")
        form.addRow("Resolution", self.dpi)
        form.addRow("JPEG quality", self.quality)
        self.side.addLayout(form)
        self.hint("Files are named after the PDF with the page number, e.g. plans-p001.jpg.")

    def run(self):
        try:
            pages = sorted({p for g in self.ranges.groups() for p in g}) if self.ranges.box.text().strip() else None
        except ValueError as exc:
            self.fail(str(exc))
            return
        folder = self.save_folder("PDF to JPG: folder for the pictures")
        if not folder:
            return
        dpi = (72, 150, 300)[self.dpi.currentIndex()]
        self.busy("Rendering pages…")
        run_async(pdf_convert.pdf_to_jpg, self.path, folder, pages, dpi, self.quality.value(),
                  done=lambda files: self.finished(f"{len(files)} JPG file{'s' if len(files) != 1 else ''} saved in the folder '{Path(folder).name}' ({dpi} dpi; Show in folder opens it).",
                                                   files[0] if files else folder, can_open=False), failed=self.fail)


class WordTool(ToolPage):
    KEY, TITLE, ACTION = "word", "PDF to Word", "Convert to Word…"
    BLURB = ("Make an editable Word document (.docx): text with its fonts, sizes, bold, italic and colours, tables as Word tables and "
             "pictures, page by page with the original page size. Drawings made of lines are not text; use Exact look for those.")
    ACTION_TIP = "Save the PDF as a Word document"

    def build(self):
        self.mode = QButtonGroup(self)
        self.side.addWidget(QLabel("Result"))
        box1, self.editable = choice("Editable", "Text, tables and pictures rebuilt in Word.")
        box2, self.picture = choice("Exact look", "One picture of each page (not editable); best for drawings.")
        for i, (box, radio) in enumerate(((box1, self.editable), (box2, self.picture))):
            self.mode.addButton(radio, i)
            self.side.addWidget(box)
        self.editable.setChecked(True)

    def run(self):
        target = self.save_target(".docx", "Word document (*.docx)")
        if not target:
            return
        self.busy("Converting to Word…")
        run_async(pdf_convert.pdf_to_word, self.path, target, "editable" if self.editable.isChecked() else "picture",
                  done=lambda out: self.finished(f"Saved {Path(out).name} ({len(self.pages)} page{'s' if len(self.pages) != 1 else ''}).",
                                                 out, can_open="file"), failed=self.fail)


class PowerPointTool(ToolPage):
    KEY, TITLE, ACTION = "ppt", "PDF to PowerPoint", "Convert to PowerPoint…"
    BLURB = ("Make a PowerPoint presentation (.pptx): one slide per page, the page shown exactly as in the PDF and its text in the "
             "slide notes. The slide size follows the first page.")
    ACTION_TIP = "Save the PDF as a PowerPoint presentation"

    def build(self):
        form = QFormLayout()
        self.dpi = QComboBox()
        self.dpi.addItems(["100 dpi (small file)", "150 dpi (standard)", "200 dpi (sharp)"])
        self.dpi.setCurrentIndex(1)
        self.dpi.setToolTip("Sharpness of each slide's page picture")
        form.addRow("Picture resolution", self.dpi)
        self.side.addLayout(form)
        self.hint("Each page's text goes into its slide notes.")

    def run(self):
        target = self.save_target(".pptx", "PowerPoint presentation (*.pptx)")
        if not target:
            return
        self.busy("Converting to PowerPoint…")
        run_async(pdf_convert.pdf_to_powerpoint, self.path, target, (100, 150, 200)[self.dpi.currentIndex()],
                  done=lambda out: self.finished(f"Saved {Path(out).name}: {len(self.pages)} slide{'s' if len(self.pages) != 1 else ''}.",
                                                 out, can_open="file"), failed=self.fail)


class ExcelTool(ToolPage):
    KEY, TITLE, ACTION = "excel", "PDF to Excel", "Convert to Excel…"
    BLURB = ("Find the tables in the PDF and put each on its own Excel sheet (numbers become real numbers). Pages without a table "
             "go to a Text sheet, one row per line, split into cells at wide gaps. A Summary sheet lists everything.")
    ACTION_TIP = "Save the tables of the PDF as an Excel workbook"

    def build(self):
        self.hint("Sheets: P1-T1 = page 1, table 1. Pages without a table go to the Text sheet; the Summary sheet lists everything.")

    def run(self):
        target = self.save_target(".xlsx", "Excel workbook (*.xlsx)")
        if not target:
            return
        self.busy("Looking for tables…")
        run_async(pdf_convert.pdf_to_excel, self.path, target,
                  done=lambda r: self.finished(f"Saved {Path(target).name}: {r['tables']} table{'s' if r['tables'] != 1 else ''}"
                                               + (f", {r['text_lines']} text lines" if r["text_lines"] else "") + ".", target, can_open="file"),
                  failed=self.fail)


TOOLS = {"merge": MergeTool, "split": SplitTool, "remove": RemovePagesTool, "crop": CropTool, "extract": ExtractTool,
         "organize": OrganizeTool, "compress": CompressTool, "ocr": OcrTool, "jpg": JpgTool, "word": WordTool, "ppt": PowerPointTool, "excel": ExcelTool}
