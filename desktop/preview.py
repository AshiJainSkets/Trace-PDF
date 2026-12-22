"""Preview before saving (3 December 2026, client request). Every file the app saves can be looked at first: the result is
made in a temporary folder and shown in the Preview window; Save… asks where to put it and copies it there, Cancel throws
it away. On by default. The tick in the window, or View › Preview before saving, turns it off (QSettings
preview_before_save); then each tool asks where to save first and writes there, as before.

The window shows PDF pages (thumbnails on the left, the chosen page large on the right, mouse wheel to zoom, drag to move;
since 8 December 2026 drawn like the main sheets, sharp at any zoom),
JPG pictures, CSV and Excel tables, the text of JSON and XFDF files, and for Word and PowerPoint files a button that opens
the copy in Word or PowerPoint (the app cannot draw those itself).

Two ways in: save_file() for one-file saves outside the PDF tools (Review & Takeoff, Markup Comparison, Merge PDFs), and
pdf_tools.ToolPage.save_target / save_folder / finished for the twelve PDF tools."""
import csv
import os
import shutil
import tempfile
from itertools import islice
from pathlib import Path

from PySide6.QtCore import QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from . import engine
from .canvas import PageLayer, PdfCanvas, page_rect
from .widgets import image_from_png, run_async

settings = QSettings("SKETS Studio", "Trace PDF")
MAX_ROWS = 2000      # ponytail: a table preview shows this many rows (the saved file has them all)
MAX_TEXT = 200_000   # characters of a text file shown
PROGRAMS = {".docx": "Word", ".pptx": "PowerPoint", ".xlsx": "Excel"}
menu_action = None   # View › Preview before saving (set by app.py)


def enabled():
    return settings.value("preview_before_save", True, type=bool)


def set_enabled(on):
    settings.setValue("preview_before_save", bool(on))
    if menu_action is not None:
        menu_action.setChecked(bool(on))


def scratch(name=""):
    """A new temporary folder, or the path for `name` inside one."""
    folder = Path(tempfile.mkdtemp(prefix="tracepdf-preview-"))
    return folder / name if name else folder


def discard(folder):
    """Removes a temporary folder a little later: the PDF worker may still be drawing a thumbnail from it."""
    QTimer.singleShot(10_000, lambda: shutil.rmtree(folder, ignore_errors=True))


def size_text(size):
    return f"{size / 1e6:.1f} MB" if size >= 100_000 else f"{max(1, round(size / 1000))} KB"


class PageView(QGraphicsView):
    """One page or picture, fitted to the window until you zoom with the mouse wheel; drag to move around."""

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setRenderHints(self.renderHints() | QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.item, self.zoomed = None, False

    def show_image(self, image):
        self.scene().clear()
        self.item = self.scene().addPixmap(image if isinstance(image, QPixmap) else QPixmap.fromImage(image))
        self.scene().setSceneRect(self.item.boundingRect())
        self.zoomed = False
        self.fit()

    def fit(self):
        if self.item is not None:
            self.resetTransform()
            self.fitInView(self.item, Qt.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.zoomed:
            self.fit()

    def wheelEvent(self, event):
        if not event.modifiers() & Qt.ControlModifier:   # 18 Dec 2026: the wheel scrolls, Ctrl+wheel zooms
            super().wheelEvent(event)
            return
        steps = event.angleDelta().y() / 120
        if steps and self.item is not None:
            self.zoomed = True
            self.scale(1.2 ** steps, 1.2 ** steps)


class PageCanvas(PdfCanvas):
    """A PDF page in the preview, drawn like the main sheets (8 December 2026): a sharp picture of what is on screen comes
    a moment after each zoom or move, so text stays clear at any zoom (before, one 1 px-per-point picture was stretched).
    Fitted to the window until you zoom with the mouse wheel; drag to move."""

    def __init__(self):
        super().__init__()
        self.pan_tool, self.user_zoomed = True, False
        self.update_cursor()

    def show_page(self, path, info):
        layer = PageLayer(info, lambda: engine.preview(path, info), lambda box, d: engine.detail(path, info, box, d))
        self.set_layers([layer], page_rect(info))
        self.user_zoomed = False
        self.fit()
        layer.load(on_ready=lambda: self.layers and self.layers[0] is layer and self.refresh_detail())

    def clear(self):
        """Takes the page out before the window is deleted, so a picture that arrives late lands on nothing."""
        self.set_layers([], QRectF())

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:   # only Ctrl+wheel zooms (18 Dec 2026); the plain wheel scrolls
            self.user_zoomed = True
        super().wheelEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.user_zoomed:
            self.fit()


class PreviewWindow(QDialog):
    """What is about to be saved: `path` is a file or a folder of files (Split PDF, PDF to JPG). exec() is true for Save."""

    def __init__(self, parent, path, save_text="Save…"):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)   # exec() deletes it when it returns: the page pictures are big
        self.path, self.rows, self.shown, self.closed, self.started = Path(path), [], -1, False, False
        files = sorted(p for p in self.path.iterdir() if p.is_file()) if self.path.is_dir() else [self.path]
        self.setWindowTitle(f"Preview: {self.path.name}" if self.path.is_file() else f"Preview: {len(files)} files")
        self.resize(1180, 800)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"<b>Check the result before it is saved.</b> Nothing is saved until you click "
                                f"<b>{save_text.rstrip('…')}</b>; Cancel throws it away.", wordWrap=True))
        self.summary = QLabel(objectName="Muted", wordWrap=True)
        layout.addWidget(self.summary)
        split = QSplitter(Qt.Horizontal)
        self.list = QListWidget()
        self.list.setIconSize(QSize(96, 72))
        self.list.setMinimumWidth(190)
        self.list.setMaximumWidth(300)
        self.list.currentRowChanged.connect(self.show_row)
        self.stack = QStackedWidget()
        self.view, self.page, self.table, self.text = PageView(), PageCanvas(), QTableWidget(), QPlainTextEdit(readOnly=True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.other = QWidget()
        column = QVBoxLayout(self.other)
        column.addStretch(1)
        self.other_note = QLabel(wordWrap=True, alignment=Qt.AlignCenter)
        self.open_button = QPushButton()
        self.open_button.clicked.connect(lambda: self.open_outside(self.rows[self.shown][1]))
        column.addWidget(self.other_note)
        column.addWidget(self.open_button, 0, Qt.AlignHCenter)
        column.addStretch(1)
        for widget in (self.view, self.page, self.table, self.text, self.other):
            self.stack.addWidget(widget)
        split.addWidget(self.list)
        split.addWidget(self.stack)
        split.setStretchFactor(1, 1)
        split.setSizes([230, 950])
        layout.addWidget(split, 1)
        row = QHBoxLayout()
        again = QCheckBox("Show this preview before saving", checked=enabled())
        again.setToolTip("Untick to save straight away next time. View › Preview before saving turns it back on.")
        again.toggled.connect(set_enabled)
        row.addWidget(again)
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton(save_text, objectName="Primary")
        save.setDefault(True)
        save.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(save)
        layout.addLayout(row)
        self.finished.connect(lambda _result: (setattr(self, "closed", True), self.page.clear()))
        self.fill(files)

    # ---- what is in the result ----
    def add(self, label, kind, payload):
        self.rows.append((kind, payload))
        self.list.addItem(QListWidgetItem(label))

    def fill(self, files):
        pages, notes = 0, []
        for file in files:
            suffix, prefix = file.suffix.lower(), (f"{file.name}\n" if len(files) > 1 else "")
            if suffix == ".pdf":
                from app.core import aec
                infos = aec.pdf_pages(str(file))
                for info in infos:
                    self.add(f"{prefix}Page {info['page'] + 1}", "page", (file, info))
                pages += len(infos)
            elif suffix in (".jpg", ".jpeg", ".png"):
                self.add(file.name, "image", file)
            elif suffix == ".csv":
                with open(file, newline="", encoding="utf-8-sig", errors="replace") as handle:
                    self.add(file.name, "table", list(islice(csv.reader(handle), MAX_ROWS + 1)))
            elif suffix == ".xlsx":
                from openpyxl import load_workbook
                book = load_workbook(file, read_only=True, data_only=True)
                for sheet in book.worksheets:
                    rows = [["" if v is None else str(v) for v in values] for values in islice(sheet.iter_rows(values_only=True), MAX_ROWS + 1)]
                    self.add(f"Sheet: {sheet.title}", "table", rows)
                book.close()
            elif suffix in (".json", ".xfdf", ".xml", ".txt"):
                self.add(file.name, "text", file.read_text(encoding="utf8", errors="replace")[:MAX_TEXT])
            else:
                self.add(file.name, "other", file)
        if pages:
            notes.append(f"{pages} page{'s' if pages != 1 else ''}")
        if len(files) > 1:
            notes.append(f"{len(files)} files")
        notes.append(size_text(sum(p.stat().st_size for p in files)))
        self.summary.setText("  ·  ".join(notes))
        if self.rows:
            self.list.setCurrentRow(0)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.started:   # thumbnails, one after another, while the window is open
            self.started = True
            self.load_icon(0)

    def load_icon(self, row):
        if self.closed or row >= len(self.rows):
            return
        kind, payload = self.rows[row]
        follow = lambda image: (not self.closed and self.list.item(row).setIcon(QIcon(QPixmap.fromImage(image))), self.load_icon(row + 1))
        if kind == "page":
            run_async(engine.thumbnail, str(payload[0]), payload[1], True, done=lambda png: follow(image_from_png(png)),
                      failed=lambda _message: self.load_icon(row + 1))
        elif kind == "image":
            run_async(lambda: QImage(str(payload)).scaled(192, 144, Qt.KeepAspectRatio, Qt.SmoothTransformation), done=follow,
                      failed=lambda _message: self.load_icon(row + 1))
        else:
            self.load_icon(row + 1)

    # ---- the chosen page, table or file ----
    def show_row(self, row):
        if row < 0:
            return
        self.shown = row
        kind, payload = self.rows[row]
        if kind == "page":   # annotations included (engine.preview / detail default): exported markups must show
            self.stack.setCurrentWidget(self.page)
            self.page.show_page(str(payload[0]), payload[1])
        elif kind == "image":
            self.stack.setCurrentWidget(self.view)
            self.view.show_image(QPixmap(str(payload)))
        elif kind == "table":
            self.show_table(payload)
            self.stack.setCurrentWidget(self.table)
        elif kind == "text":
            self.text.setPlainText(payload)
            self.stack.setCurrentWidget(self.text)
        else:
            program = PROGRAMS.get(payload.suffix.lower(), "its own program")
            self.other_note.setText(f"<b>{payload.name}</b><br><br>A {program} file cannot be drawn here. Click the button to look "
                                    f"at it in {program}, close it there, then click Save… here.")
            self.open_button.setText(f"Open in {program}")
            self.stack.setCurrentWidget(self.other)

    def show_table(self, rows):
        header, body = (rows[0], rows[1:]) if rows else ([], [])
        width = max((len(r) for r in rows), default=0)
        self.table.clear()
        self.table.setColumnCount(width)
        self.table.setRowCount(len(body))
        self.table.setHorizontalHeaderLabels([str(h) for h in header] + [""] * (width - len(header)))
        for r, values in enumerate(body):
            for c, value in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()

    @staticmethod
    def open_outside(path):
        try:
            os.startfile(str(path))   # noqa: S606  Windows only, like the rest of the desktop app
        except OSError as exc:
            QMessageBox.warning(None, "Preview", f"Windows could not open it: {exc}")


def save_file(parent, make, suggested, file_filter, caption, done, *, target=None, busy=None, failed=None, forbid=()):
    """The save flow for one file. make(path) writes the file (on the thread pool); done(path) gets the saved file.
    Preview on: make it in a temporary folder, show it, then Save… asks where (unless `target` is already known, as for
    Ctrl+S) and copies it there. Preview off: ask first, then make it there. `forbid`: files it must not replace."""
    busy = busy or (lambda on: None)
    failed = failed or (lambda message: QMessageBox.warning(parent, caption, message))
    blocked = {Path(p).resolve() for p in forbid}

    def ask():
        if target:
            return str(target)
        while True:
            chosen, _ = QFileDialog.getSaveFileName(parent, caption, str(suggested), file_filter)
            if not chosen or Path(chosen).resolve() not in blocked:
                return chosen or None
            QMessageBox.warning(parent, caption, "Choose another name: that PDF is open in this tool, so it cannot be replaced.")

    if not enabled():
        path = ask()
        if path:
            busy(True)
            run_async(make, path, done=lambda _result: (busy(False), done(path)), failed=lambda message: (busy(False), failed(message)))
        return
    made = scratch(Path(suggested).name)

    def show(_result):
        busy(False)
        try:
            if PreviewWindow(parent, made, "Save" if target else "Save…").exec():
                path = ask()
                if path:
                    shutil.copyfile(made, path)
                    done(path)
        except Exception as exc:   # not only OSError (9 Dec 2026): any error says so, the file is never dropped unseen
            failed(f"Could not save: {exc}")
        finally:
            discard(made.parent)
    busy(True)
    run_async(make, str(made), done=show, failed=lambda message: (discard(made.parent), busy(False), failed(message)))
