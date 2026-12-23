"""Review & Takeoff side panels: Tool Chest, Search (text/OCR + sheet index), symbol drawing, the pages dialog of
Erase Content and Snapshot, and the Watermark dialog."""
import json
import re
import uuid
from math import ceil
from pathlib import Path

from PySide6.QtCore import QByteArray, QMimeData, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetricsF, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QRadioButton, QSlider, QSpinBox, QTableWidget, QTableWidgetItem,
                               QTabWidget, QToolButton, QVBoxLayout, QWidget)

from app.config import STORAGE
from app.core import aec, symbols

from .widgets import image_from_png, run_async

CHEST_FILE = STORAGE / "toolchest.json"
MIME = "application/x-tracepdf-tool"
SYMBOL_FONT = "Arial"   # the same letter widths as Helvetica, the font of symbol text in the exported PDF

STAMPS = [("APPROVED", "#2f9e44"), ("APPROVED AS NOTED", "#2f9e44"), ("REVISED", "#e8590c"), ("FOR CONSTRUCTION", "#1971c2"),
          ("NOT FOR CONSTRUCTION", "#c92a2a"), ("REJECTED", "#c92a2a"), ("SUPERSEDED", "#c92a2a"), ("FOR REVIEW", "#7048e8")]
COMMENTS = ["Check dimension", "Verify on site", "Provide detail", "Coordinate with MEP", "Clash with structure - resolve",
            "Missing tag", "Update to latest revision", "Refer to specification"]


def symbol_tools(keys, colour):
    """Tool Chest templates for drawing symbols (core/symbols.py): their design size, default text and colour."""
    return [{"name": symbols.name(key), "kind": "symbol", "symbol": key, "size": list(symbols.size(key)),
             "text": symbols.default_text(key), "style": {"color": colour, "width": 1}} for key in keys]


def builtin_sets():
    return [
        {"name": "Stamps", "builtin": True, "tools": [{"name": text, "kind": "stamp", "size": [170, 48], "style": {"color": colour}}
                                                     for text, colour in STAMPS]},
        {"name": "Design symbols", "builtin": True, "tools": symbol_tools(symbols.DESIGN, "#e03131")},
        {"name": "Construction symbols", "builtin": True, "tools": symbol_tools(symbols.CONSTRUCTION, "#e03131")},
        {"name": "AEC symbols", "builtin": True, "tools": symbol_tools(symbols.AEC, "#1b2733")},
        {"name": "Review comments", "builtin": True, "tools": [{"name": text, "kind": "label", "size": [0, 0], "style": {"color": "#e03131"}}
                                                              for text in COMMENTS]},
    ]


def load_custom():
    try:
        data = json.loads(CHEST_FILE.read_text(encoding="utf8"))
        return [s for s in data.get("sets", []) if isinstance(s, dict) and isinstance(s.get("tools"), list)]
    except (OSError, ValueError):
        return []


def save_custom(sets):
    CHEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    CHEST_FILE.write_text(json.dumps({"format": "tracepdf-toolchest/1", "sets": sets}, indent=2), encoding="utf8")


def paint_symbol(painter, key, rect, colour, width, text=None, turn=0, mirror=False, fill=None):
    """A drawing symbol in `rect` (page points), from the same shapes as the PDF export (core/symbols.py): lines in
    `colour` at `width`, solid parts filled, `fill` (a QColor with alpha, or None) inside the closed shapes, and the
    text lines in their places, each sized to fit."""
    box = (rect.left(), rect.top(), rect.right(), rect.bottom())
    shapes = symbols.shapes(key, box, turn or 0, bool(mirror))
    colour = QColor(colour)
    if fill is not None:   # one path, so overlapping shapes are not filled twice
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)
        for points, closed, solid in shapes:
            if closed and not solid:
                path.addPolygon(QPolygonF([QPointF(*p) for p in points]))
                path.closeSubpath()
        painter.fillPath(path, fill)
    painter.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    for points, closed, solid in shapes:
        painter.setBrush(colour if solid else Qt.NoBrush)
        polygon = QPolygonF([QPointF(*p) for p in points])
        painter.drawPolygon(polygon) if closed else painter.drawPolyline(polygon)
    painter.setBrush(Qt.NoBrush)
    font = QFont(SYMBOL_FONT)
    font.setPixelSize(100)
    metrics = QFontMetricsF(font)
    for place, line in zip(symbols.places(key, box, turn or 0, bool(mirror)), symbols.texts(text, symbols.place_count(key))):
        size = symbols.fit(place, line, metrics.horizontalAdvance(line) / 100)
        if size:
            glyphs = QPainterPath()
            glyphs.addText(0, 0, font, line)   # baseline at 0, 100 px font
            left = (place[0] + place[2]) / 2 - metrics.horizontalAdvance(line) * size / 200
            baseline = (place[1] + place[3]) / 2 + symbols.CAP_HEIGHT * size / 2
            painter.fillPath(QTransform(size / 100, 0, 0, size / 100, left, baseline).map(glyphs), colour)


def tool_icon(tool):
    pixmap = QPixmap(40, 40)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    try:   # 9 Dec 2026: a painter left open by an error outlives its picture and crashes Qt later (Qt6Gui)
        painter.setRenderHint(QPainter.Antialiasing)
        # a white paper tile under every tool (9 Dec 2026): the dark AEC symbols vanished on the dark theme
        painter.setPen(QPen(QColor("#c9cfd6"), 1))
        painter.setBrush(QColor("white"))
        painter.drawRoundedRect(QRectF(.5, .5, 39, 39), 5, 5)
        painter.setBrush(Qt.NoBrush)
        colour = QColor((tool.get("style") or {}).get("color") or "#e03131")
        painter.setPen(QPen(colour, 2))
        if tool["kind"] == "symbol":
            w, h = symbols.size(tool.get("symbol"), tool.get("turn") or 0)
            fit = min(34 / w, 34 / h)
            paint_symbol(painter, tool.get("symbol"), QRectF(20 - w * fit / 2, 20 - h * fit / 2, w * fit, h * fit), colour, 1.3,
                         tool.get("text"), tool.get("turn") or 0, tool.get("mirror"))
        elif tool["kind"] == "stamp":
            painter.drawRoundedRect(QRectF(2, 12, 36, 16), 3, 3)
            icon_text(painter, tool["name"][:3], QRectF(2, 12, 36, 16), colour, 10)
        else:
            icon_text(painter, "Aa", QRectF(0, 0, 40, 40), colour, 15)
    finally:
        painter.end()
    return QIcon(pixmap)


def icon_text(painter, text, box, colour, size):
    """Letters on a Tool Chest icon as outlines, centred in `box` (10 Dec 2026): drawn as text on the small picture,
    "APP" was cut off by its box and "FOR" / "NOT" came out as dashes."""
    font = QFont(SYMBOL_FONT)
    font.setPixelSize(size)
    font.setBold(True)
    path = QPainterPath()
    path.addText(0, 0, font, text)
    rect = path.boundingRect()
    path.translate(box.center().x() - rect.center().x(), box.center().y() - rect.center().y())
    painter.fillPath(path, colour)


class ChestList(QListWidget):
    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setIconSize(QSize(32, 32))

    def startDrag(self, actions):
        item = self.currentItem()
        if not item:
            return
        mime = QMimeData()
        mime.setData(MIME, QByteArray(json.dumps(item.data(Qt.UserRole)).encode()))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(item.icon().pixmap(32, 32))
        drag.exec(Qt.CopyAction)


class ToolChest(QWidget):
    """Reusable markups: click one then click the drawing, or drag it onto the drawing."""

    def __init__(self, tool):
        super().__init__()
        self.tool = tool
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 8)
        column.addWidget(QLabel("TOOL CHEST", objectName="PanelTitle"))
        self.sets = QComboBox()
        self.sets.currentIndexChanged.connect(self.show_set)
        column.addWidget(self.sets)
        self.list = ChestList()
        self.list.itemClicked.connect(lambda item: tool.arm_template(item.data(Qt.UserRole)))
        column.addWidget(self.list, 1)
        column.addWidget(QLabel("Click a tool, then click the drawing — or drag it onto the drawing.", objectName="Muted", wordWrap=True))
        row = QHBoxLayout()
        for text, function in (("Add selected", self.add_selected), ("New set", self.new_set), ("Remove", self.remove)):
            button = QPushButton(text)
            button.clicked.connect(function)
            row.addWidget(button)
        column.addLayout(row)
        row = QHBoxLayout()
        # 10 Dec 2026: "Export…" read as "export the tool I clicked"; it saves your own sets, so the buttons say so
        for text, function, tip in (
                ("Import sets…", self.import_sets, "Add tool sets from a .json file that you or a colleague exported.\n"
                                                   "Your own sets are kept; a set with the same name is added as “(imported)”."),
                ("Export my sets…", self.export_sets, "Save all your own sets (marked “(mine)” in the list above) to one .json file,\n"
                                                      "to share with colleagues or keep as a backup. Built-in sets are not included:\n"
                                                      "everyone already has them. The tool you clicked does not matter.")):
            button = QPushButton(text, toolTip=tip)
            button.clicked.connect(function)
            row.addWidget(button)
        column.addLayout(row)
        self.reload()

    def all_sets(self):
        return builtin_sets() + self.custom

    def reload(self, select=None):
        self.custom = load_custom()
        current = select or self.sets.currentText()
        self.sets.blockSignals(True)
        self.sets.clear()
        for chest in self.all_sets():
            self.sets.addItem(chest["name"] + ("" if chest.get("builtin") else "  (mine)"))
        index = next((i for i, s in enumerate(self.all_sets()) if s["name"] == current.replace("  (mine)", "")), 0)
        self.sets.setCurrentIndex(index)
        self.sets.blockSignals(False)
        self.show_set()

    def current_set(self):
        sets = self.all_sets()
        return sets[self.sets.currentIndex()] if 0 <= self.sets.currentIndex() < len(sets) else None

    def show_set(self):
        self.list.clear()
        chest = self.current_set()
        for tool in (chest or {}).get("tools", []):
            item = QListWidgetItem(tool_icon(tool), tool["name"])
            item.setData(Qt.UserRole, tool)
            self.list.addItem(item)

    def writable_set(self):
        chest = self.current_set()
        if chest and not chest.get("builtin"):
            return chest
        name, ok = QInputDialog.getText(self, "Tool Chest", "Built-in sets are read-only. Name for your new tool set:", text="My tools")
        if not ok or not name.strip():
            return None
        chest = {"name": name.strip(), "tools": []}
        self.custom.append(chest)
        return chest

    def add_selected(self):
        item = self.tool.item(self.tool.selected)
        if not item:
            QMessageBox.information(self, "Tool Chest", "Select a markup on the drawing first.")
            return
        if item["kind"] == "snapshot":
            QMessageBox.information(self, "Tool Chest", "A snapshot stays with its drawing. Copy (Ctrl+C) and paste it instead.")
            return
        chest = self.writable_set()
        if chest is None:
            return
        xs, ys = [p[0] for p in item["points"]], [p[1] for p in item["points"]]
        template = {"name": item["name"], "kind": item["kind"], "style": item.get("style") or {}, "symbol": item.get("symbol"),
                    "size": [max(xs) - min(xs), max(ys) - min(ys)], "points": [[x - min(xs), y - min(ys)] for x, y in item["points"]]}
        if item["kind"] == "symbol":
            template.update(text=item.get("text"), turn=item.get("turn"), mirror=item.get("mirror"))
        chest["tools"].append(template)
        save_custom(self.custom)
        self.reload(chest["name"])

    def new_set(self):
        name, ok = QInputDialog.getText(self, "Tool Chest", "Name of the new tool set:")
        if ok and name.strip():
            self.custom.append({"name": name.strip(), "tools": []})
            save_custom(self.custom)
            self.reload(name.strip())

    def remove(self):
        chest = self.current_set()
        if not chest or chest.get("builtin"):
            QMessageBox.information(self, "Tool Chest", "Built-in sets cannot be changed.")
            return
        row = self.list.currentRow()
        if row >= 0:
            del chest["tools"][row]
        elif QMessageBox.question(self, "Tool Chest", f"Delete the empty set {chest['name']}?") == QMessageBox.Yes:
            self.custom.remove(chest)
        save_custom(self.custom)
        self.reload()

    def import_sets(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import tool sets", "", "Skets Trace PDF tool chest (*.json)")
        if not path:
            return
        try:
            data = json.loads(open(path, encoding="utf8").read())
            sets = [s for s in data.get("sets", []) if isinstance(s.get("tools"), list) and s.get("name")]
        except (OSError, ValueError, AttributeError) as error:
            QMessageBox.warning(self, "Tool Chest", f"Not a tool chest file: {error}")
            return
        if not sets:
            QMessageBox.warning(self, "Import sets", "This file has no tool sets in it, so nothing was added.")
            return
        names = {s["name"] for s in self.custom}
        for chest in sets:
            chest.pop("builtin", None)
            while chest["name"] in names:
                chest["name"] += " (imported)"
            names.add(chest["name"])
            self.custom.append(chest)
        save_custom(self.custom)
        self.reload(select=sets[0]["name"])   # show what came in
        QMessageBox.information(self, "Import sets", f"Added {len(sets)} set{'s' if len(sets) != 1 else ''}: {describe_sets(sets)}. "
                                "They are in the list above, marked “(mine)”.")

    def export_sets(self):
        from . import preview
        if not self.custom:
            QMessageBox.information(self, "Export my sets",
                                    "You have no tool sets of your own yet, so there is nothing to export.\n\n"
                                    "Export saves only your own sets. The built-in ones (Stamps, Design, Construction and AEC "
                                    "symbols, Review comments) are not exported, because everyone already has them.\n\n"
                                    "To make a set: click New set, select a markup on the drawing, then click Add selected.")
            return
        data = json.dumps({"format": "tracepdf-toolchest/1", "sets": self.custom}, indent=2)
        preview.save_file(self, lambda target: open(target, "w", encoding="utf8").write(data), "toolchest.json",
                          "Skets Trace PDF tool chest (*.json)", f"Export my tool sets: {describe_sets(self.custom)}", lambda _path: None)


def describe_sets(sets):
    """'test (1 tool), Site (3 tools)' for the Import / Export messages."""
    return ", ".join(f"{s['name']} ({len(s['tools'])} tool{'s' if len(s['tools']) != 1 else ''})" for s in sets)


def place_template(template, at):
    """Points for a Tool Chest template placed with its top-left at `at`."""
    if template.get("points"):
        return [[round(at[0] + x, 3), round(at[1] + y, 3)] for x, y in template["points"]]
    w, h = template.get("size") or (0, 0)
    if template["kind"] == "label":
        return [[round(at[0], 3), round(at[1], 3)]]
    return [[round(at[0], 3), round(at[1], 3)], [round(at[0] + w, 3), round(at[1] + h, 3)]]


class PagesDialog(QDialog):
    """Erase Content and Snapshot: a picture of the picked box and where to apply it. `choices` are (key, text):
    "this", "all", "others", "range" (adds a box for pages such as 2-5, 8) or "place" (click where it goes)."""

    def __init__(self, parent, title, message, picture, choices, count, current, ok_text, reason=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.count, self.current = count, current
        column = QVBoxLayout(self)
        column.addWidget(QLabel(message, wordWrap=True))
        if picture is not None and not picture.isNull():
            shown = QLabel(alignment=Qt.AlignCenter, objectName="Picture")
            ratio = self.devicePixelRatioF()   # sharp at 125 / 150 % Windows scaling (8 December 2026)
            small = picture.scaled(QSize(round(420 * ratio), round(220 * ratio)), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            small.setDevicePixelRatio(ratio)
            shown.setPixmap(small)
            shown.setStyleSheet("border: 1px solid #9aa5b1; background: white")
            column.addWidget(shown)
        self.options = {}
        for key, text in choices:
            button = QRadioButton(text)
            self.options[key] = button
            column.addWidget(button)
            if key == "range":
                self.range = QLineEdit(placeholderText="for example 2-5, 8")
                self.range.textEdited.connect(lambda _text, b=button: b.setChecked(True))
                column.addWidget(self.range)
        next(iter(self.options.values())).setChecked(True)
        self.reason = None
        if reason:   # Erase Content (15 Dec 2026): why, kept with the erase as an entry in the Markups list
            column.addWidget(QLabel("Reason for erasure"))
            self.reason = QLineEdit(placeholderText="for example: wall removed as per RFI 12", maxLength=4000, objectName="EraseReason")
            column.addWidget(self.reason)
        self.note = QLabel(objectName="Muted", wordWrap=True)
        column.addWidget(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(ok_text)
        buttons.accepted.connect(self.check)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)

    def choice(self):
        return next(key for key, button in self.options.items() if button.isChecked())

    def pages(self):
        """The chosen 0-based pages, or None for "place". Raises ValueError for a bad page range."""
        choice = self.choice()
        if choice == "place":
            return None
        if choice == "range":
            return sorted({p for group in aec.parse_page_ranges(self.range.text(), self.count) for p in group})
        return {"this": [self.current], "all": list(range(self.count)),
                "others": [p for p in range(self.count) if p != self.current]}[choice]

    def check(self):
        try:
            pages = self.pages()
        except ValueError as error:
            self.note.setText(str(error))
            return
        if pages == []:
            self.note.setText("There are no other pages in this PDF.")
            return
        self.accept()


class SearchPanel(QWidget):
    """Find text (PDF text, or OCR on scanned sheets) and list sheet numbers."""

    def __init__(self, tool):
        super().__init__()
        self.tool = tool
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 8)
        column.addWidget(QLabel("SEARCH", objectName="PanelTitle"))
        row = QHBoxLayout()
        self.query = QLineEdit(placeholderText="Room name, tag, note…")
        self.query.returnPressed.connect(self.search)
        go = QPushButton("Find")
        go.clicked.connect(self.search)
        row.addWidget(self.query, 1)
        row.addWidget(go)
        column.addLayout(row)
        self.results = QListWidget()
        self.results.itemClicked.connect(lambda item: tool.show_hit(item.data(Qt.UserRole)))
        column.addWidget(self.results, 1)
        self.note = QLabel(objectName="Muted", wordWrap=True)
        column.addWidget(self.note)
        row = QHBoxLayout()
        for text, function in (("OCR this page", lambda: tool.run_ocr([tool.page])), ("Sheet index…", tool.open_sheet_index)):
            button = QPushButton(text)
            button.clicked.connect(function)
            row.addWidget(button)
        column.addLayout(row)

    def search(self):
        self.tool.search_text(self.query.text())

    def show_index(self, index, separator="   "):
        self.results.clear()
        for entry in index:
            text = f"Page {entry['page'] + 1}   " + (separator.join(p for p in (entry["number"], entry["title"]) if p) or "—") + (f"   Rev {entry['revision']}" if entry["revision"] else "")
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, {"page": entry["page"], "rect": None, "text": text})
            item.setToolTip(text)
            self.results.addItem(item)
        found = sum(1 for e in index if e["number"])
        self.note.setText(f"Sheet index: numbers on {found} of {len(index)} pages. Click a sheet to open it. Export PDF adds these as bookmarks.")

    def show_results(self, hits):
        self.results.clear()
        for hit in hits[:500]:
            item = QListWidgetItem(f"Page {hit['page'] + 1}:  {hit['text']}")
            item.setData(Qt.UserRole, hit)
            self.results.addItem(item)
        self.note.setText(f"{len(hits)} match{'es' if len(hits) != 1 else ''}." + (" Showing the first 500." if len(hits) > 500 else ""))

    def state(self):
        """What this panel shows, kept per drawing tab: results always belong to one drawing."""
        rows = [(self.results.item(i).text(), self.results.item(i).data(Qt.UserRole), self.results.item(i).toolTip())
                for i in range(self.results.count())]
        return self.query.text(), rows, self.note.text()

    def set_state(self, state=None):
        query, rows, note = state or ("", [], "")
        self.query.setText(query)
        self.results.clear()
        for text, data, tip in rows:
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, data)
            item.setToolTip(tip)
            self.results.addItem(item)
        self.note.setText(note)


def new_id():
    return str(uuid.uuid4())


class SheetIndexDialog(QDialog):
    """Sheet index (14 Dec 2026). Default: number, title and revision read from each title block, as before. Manual: pick
    a box around the sheet number, then one around the title, on any page (like Page labels' Select); both are read from
    the same place on every page and joined with the separator ("A-101 - GROUND FLOOR PLAN"). Add part (15 Dec 2026)
    adds more boxes, up to six (a revision, a date, a second title line). Export to Excel saves the index. Modeless, so
    the drawing can be used for picking."""

    ORDINALS = ("First", "Second", "Third", "Fourth", "Fifth", "Sixth")
    EXAMPLES = ("sheet number, e.g. A-101", "title, e.g. GROUND FLOOR PLAN")

    def __init__(self, tool):
        super().__init__(tool, Qt.Tool)
        self.tool = tool
        self.setWindowTitle("Sheet index")
        self.setMinimumWidth(560)
        self.index = []
        self.boxes = []   # [{"rect": [...], "page": p, "text": "..."}], 0 = first part, 1 = second part
        column = QVBoxLayout(self)
        column.setSpacing(10)
        self.default = QRadioButton("Default: read the sheet number and title from each title block")
        self.manual = QRadioButton("Manual: pick where the sheet number and the title are")
        self.default.setChecked(True)
        for button in (self.default, self.manual):
            button.toggled.connect(self.mode_changed)
            column.addWidget(button)
        self.manual_box = QWidget()
        grid = QVBoxLayout(self.manual_box)
        grid.setContentsMargins(22, 0, 0, 0)
        grid.addWidget(QLabel("Click Select, then drag a box around the text on the drawing. Each box is read from the same place "
                              "on every page.", objectName="Muted", wordWrap=True))
        self.part_text, self.part_count = [], 2
        self.rows = QWidget()
        QVBoxLayout(self.rows).setContentsMargins(0, 0, 0, 0)
        grid.addWidget(self.rows)
        self.add_part = QPushButton("+ Add part")
        self.add_part.setToolTip("Add another box, such as a revision, a date or a second title line (up to six parts)")
        self.add_part.clicked.connect(self.more)
        row = QHBoxLayout()
        row.addWidget(self.add_part)
        row.addStretch(1)
        grid.addLayout(row)
        self.make_rows()
        row = QHBoxLayout()
        row.addWidget(QLabel("Between the parts:"))
        self.separator = QLineEdit(" - ")
        self.separator.setMaximumWidth(80)
        row.addWidget(self.separator)
        row.addStretch(1)
        grid.addLayout(row)
        self.ocr = QCheckBox("Use OCR where a box has no text (scanned sheets, slower)")
        grid.addWidget(self.ocr)
        column.addWidget(self.manual_box)
        self.note = QLabel(objectName="Muted", wordWrap=True)
        column.addWidget(self.note)
        buttons = QHBoxLayout()
        build = QPushButton("Build index", objectName="Primary")
        build.clicked.connect(self.build)
        self.export = QPushButton("Export to Excel…")
        self.export.setToolTip("Save the sheet index as an Excel file (.xlsx)")
        self.export.clicked.connect(self.export_xlsx)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        buttons.addWidget(build)
        buttons.addWidget(self.export)
        buttons.addStretch(1)
        buttons.addWidget(close)
        column.addLayout(buttons)

    def make_rows(self):
        """One row per part: its name, the text read from its box, Select and ✕."""
        layout = self.rows.layout()
        while layout.count():
            row = layout.takeAt(0).widget()
            row.setParent(None)
            row.deleteLater()
        self.part_text = []
        for part in range(self.part_count):
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(QLabel(f"{self.ORDINALS[part]} part:"))
            text = QLabel(objectName="Muted")
            self.part_text.append(text)
            line.addWidget(text, 1)
            select = QPushButton("Select")
            select.setToolTip("Drag a box around this part on the drawing")
            select.clicked.connect(lambda _=False, p=part: self.select(p))
            line.addWidget(select)
            clear = QToolButton(text="✕", autoRaise=True)
            clear.setToolTip("Remove this box" if part < 2 else "Remove this part")
            clear.clicked.connect(lambda _=False, p=part: self.clear(p))
            line.addWidget(clear)
            layout.addWidget(row)
        self.add_part.setEnabled(self.part_count < len(self.ORDINALS))
        self.show_boxes()

    def more(self):
        """Add part: a new row, and straight on to picking its box."""
        self.part_count = min(len(self.ORDINALS), max(self.part_count, len(self.boxes)) + 1)
        self.make_rows()
        self.adjustSize()
        self.select(self.part_count - 1)

    def load(self):
        template = self.tool.job.get("sheet_index_template") or {}
        self.boxes = [dict(b) for b in template.get("regions_info", [])]
        self.part_count = min(len(self.ORDINALS), max(2, len(self.boxes)))
        self.make_rows()
        (self.manual if template.get("mode") == "manual" else self.default).setChecked(True)
        self.separator.setText(template.get("separator", " - "))
        self.ocr.setChecked(bool(template.get("ocr")))
        self.index = []
        self.show_boxes()
        self.mode_changed()

    def mode_changed(self):
        self.manual_box.setEnabled(self.manual.isChecked())
        self.export.setEnabled(bool(self.index))
        self.note.setText("Pick the first part (and, if you like, the second), then Build index." if self.manual.isChecked() and not self.boxes
                          else "Build index reads every page; the list appears in the Search panel." if not self.index else self.note.text())

    def show_boxes(self):
        for part, label in enumerate(self.part_text):
            box = self.boxes[part] if part < len(self.boxes) else None
            label.setText(f"<b>{box.get('text') or '(no text in this box)'}</b>  (picked on page {box['page'] + 1})" if box
                          else f"({self.EXAMPLES[part]})" if part < 2 else "(e.g. a revision, a date or a second title line)")

    def select(self, part):
        part = min(part, len(self.boxes))   # parts are picked in order: no gaps
        self.hide()
        what = ("sheet number (first part)", "title (second part)")[part] if part < 2 else f"{self.ORDINALS[part].lower()} part"
        self.tool.pick_region(lambda rect: self.picked(part, rect), f"Drag a box around the {what}. Esc cancels.")

    def picked(self, part, rect):
        self.show()
        self.raise_()
        if rect is None:
            return
        box = {"rect": [round(v, 2) for v in rect], "page": self.tool.page, "text": "…"}
        self.boxes[part:part + 1] = [box]
        self.show_boxes()
        self.mode_changed()
        run_async(aec.region_text, self.tool.job, self.tool.page, box["rect"], True,
                  done=lambda value: (box.update(text=value), self.show_boxes()))
        if part == 0 and len(self.boxes) == 1:   # easy flow: straight on to the second box (Esc skips it)
            QTimer.singleShot(0, lambda: self.select(1))

    def clear(self, part):
        if part < len(self.boxes):
            del self.boxes[part]
        if part >= 2:   # an added part: its row goes too
            self.part_count = max(2, len(self.boxes), self.part_count - 1)
        self.make_rows()
        self.mode_changed()

    def template(self):
        manual = self.manual.isChecked() and bool(self.boxes)
        return {"mode": "manual" if manual else "default", "regions": [b["rect"] for b in self.boxes] if manual else [],
                "regions_info": self.boxes, "separator": self.separator.text() or " - ", "ocr": self.ocr.isChecked()}

    def build(self):
        if self.manual.isChecked() and not self.boxes:
            self.note.setText("Pick the first part with Select first.")
            return
        self.note.setText(f"Reading {len(self.tool.job['pages'])} page(s)…")
        self.tool.build_sheet_index(self.template(), done=self.built)

    def built(self, index):
        self.index = index
        found = sum(1 for e in index if e["number"])
        self.note.setText(f"Sheet index built: a first part on {found} of {len(index)} pages. Export to Excel saves it.")
        self.export.setEnabled(True)

    def export_xlsx(self):
        from . import preview
        job, index, separator = self.tool.job, list(self.index), self.template()["separator"]
        suggested = Path(preview.settings.value("last_dir", "")) / (Path(job["name"]).stem + " - sheet index.xlsx")
        preview.save_file(self, lambda target: aec.sheet_index_xlsx(index, target, job.get("page_labels"), separator), suggested,
                          "Excel workbook (*.xlsx)", "Export sheet index", lambda path: self.note.setText(f"Saved {path}"),
                          failed=lambda message: self.note.setText(message))


class PageLabelDialog(QDialog):
    """Page Labels (Name Builder): a name pattern with {Box 1}, {Box 2}... tokens (18 Dec 2026; {OCR1} before, which read
    as if only scans worked), each read from a box picked on the sheet
    and read from the same place on every page. Modeless, so Select can hand the drawing back for picking a box."""

    def __init__(self, tool):
        super().__init__(tool, Qt.Tool)
        self.tool = tool
        self.setWindowTitle("Page labels")
        self.setMinimumWidth(620)
        self.regions = []          # [{"token": n, "rect": [...], "page": p, "text": "..."}]
        self.read_pattern = None   # pattern + regions the preview table was read with
        column = QVBoxLayout(self)
        column.setSpacing(10)
        column.addWidget(QLabel('Type the page name in the field. "Select" picks text on the page: it is inserted as {Box 1}, {Box 2}… '
                                "and read from the same place on every page. Example: {Box 1} - {Box 2}", objectName="Muted", wordWrap=True))
        row = QHBoxLayout()
        row.addWidget(QLabel("Page name:"))
        self.pattern = QLineEdit(placeholderText="{Box 1} - {Box 2}")
        self.pattern.textChanged.connect(self.changed)
        row.addWidget(self.pattern, 1)
        select = QPushButton("Select")
        select.setToolTip("Drag a box around text on the drawing (sheet number, title…)")
        select.clicked.connect(self.select)
        row.addWidget(select)
        column.addLayout(row)
        self.tokens = QTableWidget(0, 4)
        self.tokens.setHorizontalHeaderLabels(["Token", "Text in the box", "Picked on", ""])
        self.tokens.verticalHeader().hide()
        self.tokens.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tokens.setSelectionMode(QAbstractItemView.NoSelection)
        self.tokens.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tokens.setMaximumHeight(150)
        column.addWidget(self.tokens)
        self.example = QLabel("Example: -")
        column.addWidget(self.example)
        self.ocr = QCheckBox("Use OCR where a box has no text (scanned sheets, slower)")
        self.ocr.toggled.connect(self.changed)
        column.addWidget(self.ocr)
        read = QPushButton("Read all pages")
        read.clicked.connect(self.read_all)
        row = QHBoxLayout()
        row.addWidget(read)
        self.progress = QLabel(objectName="Muted")
        row.addWidget(self.progress, 1)
        column.addLayout(row)
        self.preview = QTableWidget(0, 2)
        self.preview.setHorizontalHeaderLabels(["Page", "Page label (double-click to edit)"])
        self.preview.verticalHeader().hide()
        self.preview.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.preview.setMinimumHeight(160)
        column.addWidget(self.preview, 1)
        buttons = QHBoxLayout()
        reset = QPushButton("Reset to page numbers")
        reset.clicked.connect(self.reset)
        buttons.addWidget(reset)
        buttons.addStretch(1)
        apply = QPushButton("Apply", objectName="Primary")
        apply.clicked.connect(self.apply)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.close)
        buttons.addWidget(apply)
        buttons.addWidget(cancel)
        column.addLayout(buttons)
        self.example_timer = QTimer(self, singleShot=True, interval=300, timeout=self.update_example)

    # ---- state ----
    def load(self):
        job = self.tool.job
        template = job.get("label_template") or {}
        self.regions = [dict(r) for r in template.get("regions", [])]
        self.pattern.blockSignals(True)
        self.pattern.setText(template.get("pattern", ""))
        self.pattern.blockSignals(False)
        self.ocr.setChecked(bool(template.get("ocr")))
        labels = job.get("page_labels")
        self.fill_preview(labels) if labels else self.preview.setRowCount(0)
        self.read_pattern = self.signature() if labels else None
        self.fill_tokens()
        self.changed()

    def signature(self):
        return (self.pattern.text(), tuple((r["token"], tuple(r["rect"])) for r in self.regions), self.ocr.isChecked())

    def fill_tokens(self):
        self.tokens.setRowCount(len(self.regions))
        for row, region in enumerate(self.regions):
            token = QTableWidgetItem("{Box %d}" % region["token"])
            token.setForeground(QColor("#e03131"))
            self.tokens.setItem(row, 0, token)
            self.tokens.setItem(row, 1, QTableWidgetItem(region.get("text") or "(no text in this box)"))
            self.tokens.setItem(row, 2, QTableWidgetItem(f"Page {region.get('page', 0) + 1}"))
            remove = QToolButton(text="✕", autoRaise=True)
            remove.setToolTip("Remove this box")
            remove.clicked.connect(lambda _=False, r=region: self.remove(r))
            self.tokens.setCellWidget(row, 3, remove)
        self.tokens.resizeColumnToContents(0)
        self.tokens.resizeColumnToContents(2)

    def changed(self):
        self.example_timer.start()

    # ---- picking boxes ----
    def select(self):
        self.hide()
        self.tool.pick_region(self.picked)

    def picked(self, rect):
        if rect is None:
            self.show()
            return
        token = max([r["token"] for r in self.regions], default=0) + 1
        region = {"token": token, "rect": [round(v, 2) for v in rect], "page": self.tool.page, "text": "…"}
        self.regions.append(region)
        text = self.pattern.text().strip()
        self.pattern.setText((text + " - " if text else "") + "{Box %d}" % token)
        self.fill_tokens()
        self.show()
        self.raise_()
        job, page, ocr = self.tool.job, self.tool.page, self.ocr.isChecked()
        run_async(aec.region_text, job, page, region["rect"], True,
                  done=lambda value: (region.update(text=value), self.fill_tokens(), self.changed()))

    def remove(self, region):
        self.regions.remove(region)
        self.pattern.setText(re.sub(r"\{(?:Box|OCR) ?%d\}" % region["token"], "", self.pattern.text(), flags=re.I).strip(" -"))
        self.fill_tokens()
        self.changed()

    # ---- reading ----
    def update_example(self):
        if not self.tool.job:
            return
        pattern, regions, ocr, page = self.pattern.text(), list(self.regions), self.ocr.isChecked(), self.tool.page
        if not pattern.strip():
            self.example.setText("Example: -")
            return
        self.example_request = getattr(self, "example_request", 0) + 1
        token = self.example_request  # only the newest read may update the example
        run_async(aec.build_labels, self.tool.job, pattern, regions, ocr, [page],
                  done=lambda labels: token == self.example_request and self.example.setText(f"Example (page {page + 1}): <b>{labels[0]}</b>"))

    def read_all(self, then=None):
        if not self.pattern.text().strip():
            self.progress.setText("Type a page name or pick a box first.")
            return
        signature = self.signature()
        pattern, regions, ocr = self.pattern.text(), list(self.regions), self.ocr.isChecked()
        count = len(self.tool.job["pages"])
        self.progress.setText(f"Reading {count} page(s)…")
        self.tool.shell.busy("Reading page labels…")

        def done(labels):
            self.tool.shell.busy("")
            self.progress.setText(f"{count} page(s) read. Check the labels, edit any cell, then Apply.")
            self.fill_preview(labels)
            self.read_pattern = signature
            if then:
                then()
        run_async(aec.build_labels, self.tool.job, pattern, regions, ocr,
                  done=done, failed=lambda message: (self.tool.shell.busy(""), self.progress.setText(message)))

    def fill_preview(self, labels):
        self.preview.setRowCount(len(labels))
        for row, label in enumerate(labels):
            page = QTableWidgetItem(str(row + 1))
            page.setFlags(page.flags() & ~Qt.ItemIsEditable)
            self.preview.setItem(row, 0, page)
            self.preview.setItem(row, 1, QTableWidgetItem(label))
        self.preview.resizeColumnToContents(0)

    def labels(self):
        return [self.preview.item(row, 1).text() for row in range(self.preview.rowCount())]

    def apply(self):
        if not self.pattern.text().strip() and not self.preview.rowCount():
            self.progress.setText("Type a page name or pick a box first.")
            return
        if self.read_pattern != self.signature() or self.preview.rowCount() != len(self.tool.job["pages"]):
            self.read_all(then=self.apply)
            return
        template = {"pattern": self.pattern.text(), "ocr": self.ocr.isChecked(),
                    "regions": [{"token": r["token"], "rect": r["rect"], "page": r.get("page", 0), "text": r.get("text", "")} for r in self.regions]}
        if self.tool.apply_page_labels(self.labels(), template):
            self.close()

    def reset(self):
        if self.tool.apply_page_labels(None, None):
            self.preview.setRowCount(0)
            self.close()


class MergeDialog(QDialog):
    """File › Merge PDFs: choose PDFs, put them in order, save one combined PDF and open it in Review & Takeoff."""

    def __init__(self, shell):
        super().__init__(shell)
        from pathlib import Path
        from PySide6.QtCore import QSettings
        self.shell, self.Path, self.settings = shell, Path, QSettings("SKETS Studio", "Trace PDF")
        self.setWindowTitle("Merge PDFs")
        self.setMinimumSize(560, 380)
        column = QVBoxLayout(self)
        column.addWidget(QLabel("<b>Merge PDFs</b><br>Add the PDFs and put them in order. Every page of each file is kept; "
                                "the merged PDF gets a bookmark per file. Your files are not changed.", wordWrap=True))
        row = QHBoxLayout()
        self.files = QListWidget()
        self.files.setDragDropMode(QAbstractItemView.InternalMove)   # drag rows to reorder
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        row.addWidget(self.files, 1)
        buttons = QVBoxLayout()
        for text, function in (("Add PDFs…", self.add), ("Remove", self.remove), ("Move up", lambda: self.move(-1)),
                               ("Move down", lambda: self.move(1))):
            button = QPushButton(text)
            button.clicked.connect(function)
            buttons.addWidget(button)
        buttons.addStretch(1)
        row.addLayout(buttons)
        column.addLayout(row, 1)
        self.status = QLabel(objectName="Muted", wordWrap=True)
        column.addWidget(self.status)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.merge_button = QPushButton("Merge and save…", objectName="Primary")
        self.merge_button.clicked.connect(self.merge)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        actions.addWidget(self.merge_button)
        actions.addWidget(cancel)
        column.addLayout(actions)

    def paths(self):
        return [self.files.item(i).data(Qt.UserRole) for i in range(self.files.count())]

    def add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "PDFs to merge", self.settings.value("last_dir", ""), "PDF files (*.pdf)")
        for path in paths:
            item = QListWidgetItem(self.Path(path).name)
            item.setToolTip(path)
            item.setData(Qt.UserRole, path)
            self.files.addItem(item)
        if paths:
            self.settings.setValue("last_dir", str(self.Path(paths[0]).parent))
        self.status.setText(f"{self.files.count()} file{'s' if self.files.count() != 1 else ''} in the list.")

    def remove(self):
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))

    def move(self, step):
        row = self.files.currentRow()
        if 0 <= row + step < self.files.count() and row >= 0:
            self.files.insertItem(row + step, self.files.takeItem(row))
            self.files.setCurrentRow(row + step)

    def merge(self):
        paths = self.paths()
        if len(paths) < 2:
            self.status.setText("Add at least two PDFs.")
            return
        from . import preview
        suggested = self.Path(paths[0]).with_name(self.Path(paths[0]).stem + "-merged.pdf")

        def done(out):
            self.accept()
            self.shell.switch("review")
            self.shell.tools["review"].open_path(str(out))

        def busy(on):
            self.merge_button.setEnabled(not on)
            self.status.setText("Merging…" if on else "")
        preview.save_file(self, lambda target: aec.merge_pdfs(paths, target), suggested, "PDF (*.pdf)", "Save merged PDF", done,
                          busy=busy, failed=self.status.setText, forbid=paths)


# ---- Review & Takeoff › Content › Watermark (7 December 2026) ---------------------------------------------------------
class WatermarkPreview(QWidget):
    """The page with the watermark. While settings change or the watermark is dragged it is drawn here from the stamp
    picture (quick); a moment later the real result (aec.watermark_preview) replaces it, so a watermark behind white
    fills shows as hidden, exactly as it will be. Dragging anywhere on the page moves the watermark there."""

    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog
        self.page_image = self.exact = self.stamp = None
        self.stamp_size = (1, 1)
        self.dragging, self.grab = False, (0.0, 0.0)
        self.shown_page, self.loaded_px = None, 0
        self.setMinimumSize(420, 340)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("Drag the watermark to place it anywhere on the page")

    def page_rect(self):
        info = self.dialog.page_info()
        area = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        k = min(area.width() / info["width"], area.height() / info["height"])
        w, h = info["width"] * k, info["height"] * k
        return QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h), k

    def wanted_px(self):
        """The page's long side on screen in real pixels (at least 760, at most 2600): a 760 px picture was blurred in a
        maximized dialog (8 December 2026)."""
        if not self.dialog.page_info():
            return 760
        rect, _k = self.page_rect()
        return int(min(2600, max(760, ceil(max(rect.width(), rect.height()) * self.devicePixelRatioF() / 100) * 100)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.shown_page is not None and self.wanted_px() > self.loaded_px:   # grew past the picture: draw it again, sharper
            self.dialog.show_page(self.shown_page)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor("#5c6670"))
        info = self.dialog.page_info()
        if not info:
            return
        rect, k = self.page_rect()
        if self.exact is not None and not self.dragging:
            painter.drawImage(rect, self.exact)
            return
        painter.fillRect(rect, QColor("white"))
        if self.page_image is not None:
            painter.drawImage(rect, self.page_image)
        if self.stamp is None or not self.dialog.applies():
            return
        spec = self.dialog.spec()
        cx, cy, w, h = aec.watermark_box(spec, self.stamp_size, (info["width"], info["height"]))
        painter.save()
        painter.setClipRect(rect)
        if spec["layer"] == "behind":   # dark lines stay on top, white paper takes the colour
            painter.setCompositionMode(QPainter.CompositionMode_Darken)
        painter.translate(rect.left() + cx * k, rect.top() + cy * k)
        painter.rotate(-float(spec["rotation"]))   # the spec turns counter-clockwise; Qt turns clockwise
        painter.drawImage(QRectF(-w * k / 2, -h * k / 2, w * k, h * k), self.stamp)
        painter.restore()

    def _fraction(self, pos):
        rect, _k = self.page_rect()
        return (pos.x() - rect.left()) / max(rect.width(), 1), (pos.y() - rect.top()) / max(rect.height(), 1)

    def mousePressEvent(self, event):
        info = self.dialog.page_info()
        if event.button() != Qt.LeftButton or not info or self.stamp is None:
            return
        cx, cy, _w, _h = aec.watermark_box(self.dialog.spec(), self.stamp_size, (info["width"], info["height"]))
        fx, fy = self._fraction(event.position())
        here = (cx / info["width"], cy / info["height"])
        inside = abs(fx - here[0]) < .15 and abs(fy - here[1]) < .15
        self.grab = (here[0] - fx, here[1] - fy) if inside else (0.0, 0.0)   # grabbed: keep the offset; elsewhere: jump
        self.dragging = True
        self.setCursor(Qt.ClosedHandCursor)
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        if not self.dragging:
            return
        fx, fy = self._fraction(event.position())
        self.dialog.set_custom(min(1.0, max(0.0, fx + self.grab[0])), min(1.0, max(0.0, fy + self.grab[1])))

    def mouseReleaseEvent(self, _event):
        if self.dragging:
            self.dragging = False
            self.setCursor(Qt.OpenHandCursor)
            self.dialog.changed(stamp=False)


class WatermarkDialog(QDialog):
    """Add Watermark: text or image, font, size (or auto-fit), colour, opacity, rotation, position (nine places, or
    anywhere by dragging it in the preview), behind or on top of the drawing, and the pages. `last` is the spec used
    last time (QSettings), so a repeated watermark needs no retyping."""

    POSITIONS = list(aec.WATERMARK_POSITIONS) + ["Custom (dragged)"]

    def __init__(self, tool, last=None, found=None):
        super().__init__(tool)
        self.tool, self.page, self.at = tool, tool.page, None
        self.found = found or {}   # aec.dominant_font of this PDF (17 Dec 2026)
        self.image_path = ""
        self.colour = "#ff0000"
        self.serial = 0
        self.setWindowTitle("Add Watermark")
        self.resize(980, 600)
        top = QHBoxLayout(self)
        left = QVBoxLayout()
        top.addLayout(left, 0)
        self.tabs = QTabWidget()
        text_tab, image_tab = QWidget(), QWidget()
        self.tabs.addTab(text_tab, "Text")
        self.tabs.addTab(image_tab, "Image")
        left.addWidget(self.tabs)

        def row(layout, label, widget, *more):
            line = QHBoxLayout()
            name = QLabel(label)
            name.setFixedWidth(92)
            line.addWidget(name)
            line.addWidget(widget, 1)
            for extra in more:
                line.addWidget(extra)
            layout.addLayout(line)

        def slider(low, high, value, suffix):
            box = QSlider(Qt.Horizontal)
            box.setRange(low, high)
            box.setValue(value)
            shown = QLabel(f"{value}{suffix}")
            shown.setFixedWidth(44)
            box.valueChanged.connect(lambda v: shown.setText(f"{v}{suffix}"))
            return box, shown

        form = QVBoxLayout(text_tab)
        self.text = QLineEdit("DRAFT")
        row(form, "Text", self.text)
        self.font = QComboBox(placeholderText="Choose a font")
        for name in aec.watermark_fonts():   # 17 Dec 2026: common Windows fonts too, each shown in its own face
            self.font.addItem(name)
            face = QFont({"Helvetica": "Arial", "Times": "Times New Roman", "Courier": "Courier New"}.get(
                name.replace(" Bold", ""), name.replace(" Bold", "")))
            face.setBold(name.endswith(" Bold"))
            self.font.setItemData(self.font.count() - 1, face, Qt.FontRole)
        self.font.setMaxVisibleItems(16)
        self.font.setToolTip("The font of the watermark text. The font most of this PDF's text uses is chosen when this PC has it")
        row(form, "Font", self.font)
        self.font_note = QLabel(objectName="Muted", wordWrap=True)
        self.font_note.setMaximumWidth(380)
        form.addWidget(self.font_note)
        self.font.activated.connect(self.font_picked)
        self.size = QSpinBox(minimum=4, maximum=2000, value=72, suffix=" pt")
        self.autofit = QCheckBox("Auto-fit to page")
        row(form, "Font size", self.size, self.autofit)
        self.colour_button = QPushButton()
        self.colour_button.setFixedSize(56, 22)
        self.colour_button.setToolTip("Choose the text colour")
        self.colour_button.clicked.connect(self.pick_colour)
        row(form, "Colour", self.colour_button, QLabel(""))
        form.addStretch(1)

        form = QVBoxLayout(image_tab)
        choose = QPushButton("Choose Image…")
        choose.clicked.connect(self.pick_image)
        self.image_name = QLabel("No image chosen", objectName="Muted", wordWrap=True)
        row(form, "Image", choose)
        form.addWidget(self.image_name)
        self.scale, scale_shown = slider(2, 100, 40, " %")
        self.scale.setToolTip("Image width as a share of the page width")
        row(form, "Width", self.scale, scale_shown)
        form.addStretch(1)

        shared = QVBoxLayout()
        left.addLayout(shared)
        self.opacity, opacity_shown = slider(5, 100, 30, " %")
        row(shared, "Opacity", self.opacity, opacity_shown)
        self.rotation = QSpinBox(minimum=-180, maximum=180, value=-45, suffix=" °", wrapping=True)
        self.rotation.setToolTip("Degrees, counter-clockwise (-45 runs down to the right, 45 up to the right)")
        row(shared, "Rotation", self.rotation)
        self.position = QComboBox()
        self.position.addItems(self.POSITIONS)
        row(shared, "Position", self.position)
        self.layer = QComboBox()
        self.layer.addItems(["Behind content", "On top of content"])
        row(shared, "Layer", self.layer)
        self.pages_choice = QComboBox()
        self.pages_choice.addItems(["All pages", "This page", "Pages…"])
        row(shared, "Pages", self.pages_choice)
        self.range = QLineEdit(placeholderText="for example 2-5, 8")
        self.range.setVisible(False)
        shared.addWidget(self.range)
        self.note = QLabel("Drag the watermark in the preview to place it anywhere. Behind content: hidden where the sheet "
                           "is filled white; the preview shows the real result.", objectName="Muted", wordWrap=True)
        self.note.setMaximumWidth(380)
        shared.addWidget(self.note)
        left.addStretch(1)

        right = QVBoxLayout()
        top.addLayout(right, 1)
        nav = QHBoxLayout()
        self.prev_button, self.next_button = QPushButton("‹"), QPushButton("›")
        self.page_label = QLabel(alignment=Qt.AlignCenter)
        self.prev_button.clicked.connect(lambda: self.show_page(self.page - 1))
        self.next_button.clicked.connect(lambda: self.show_page(self.page + 1))
        nav.addWidget(self.prev_button)
        nav.addWidget(self.page_label, 1)
        nav.addWidget(self.next_button)
        right.addLayout(nav)
        self.preview = WatermarkPreview(self)
        right.addWidget(self.preview, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Add")
        buttons.accepted.connect(self.check)
        buttons.rejected.connect(self.reject)
        right.addWidget(buttons)

        self.stamp_timer, self.exact_timer = QTimer(self, singleShot=True), QTimer(self, singleShot=True)
        self.stamp_timer.timeout.connect(self.load_stamp)
        self.exact_timer.timeout.connect(self.load_exact)
        if last:
            self.restore(last)
        self.use_found_font()
        self.set_colour(self.colour)
        for signal in (self.text.textChanged, self.font.currentIndexChanged, self.size.valueChanged, self.autofit.toggled,
                       self.scale.valueChanged, self.opacity.valueChanged, self.tabs.currentChanged):
            signal.connect(lambda *_a: self.changed())
        for signal in (self.rotation.valueChanged, self.position.currentIndexChanged, self.layer.currentIndexChanged):
            signal.connect(lambda *_a: self.changed(stamp=False))
        self.pages_choice.currentIndexChanged.connect(lambda i: (self.range.setVisible(i == 2), self.changed(stamp=False)))
        self.range.textChanged.connect(lambda _t: self.changed(stamp=False))
        self.autofit.toggled.connect(lambda on: self.size.setEnabled(not on))
        self.size.setEnabled(not self.autofit.isChecked())
        self.show_page(self.page)
        self.changed()

    # ---- settings ----
    def spec(self):
        position = self.position.currentText()
        spec = {"kind": "image" if self.tabs.currentIndex() == 1 else "text", "text": self.text.text(),
                "font": self.font.currentText(), "size": self.size.value(), "autofit": self.autofit.isChecked(),
                "color": self.colour, "image": self.image_path, "scale": self.scale.value(),
                "opacity": self.opacity.value() / 100, "rotation": self.rotation.value(),
                "position": "custom" if position.startswith("Custom") else position,
                "layer": "behind" if self.layer.currentIndex() == 0 else "front"}
        if self.at:
            spec["at"] = list(self.at)
        return spec

    def restore(self, spec):
        self.tabs.setCurrentIndex(1 if spec.get("kind") == "image" else 0)
        self.text.setText(spec.get("text") or "DRAFT")
        self.font.setCurrentText(spec.get("font") or "Helvetica")
        self.size.setValue(int(spec.get("size") or 72))
        self.autofit.setChecked(bool(spec.get("autofit")))
        self.colour = spec.get("color") or "#ff0000"
        if spec.get("image") and Path(spec["image"]).is_file():
            self.image_path = spec["image"]
            self.image_name.setText(Path(self.image_path).name)
        self.scale.setValue(int(spec.get("scale") or 40))
        self.opacity.setValue(round(float(spec.get("opacity", .3)) * 100))
        self.rotation.setValue(int(spec.get("rotation", -45)))
        if spec.get("position") == "custom" and spec.get("at"):
            self.at = tuple(spec["at"][:2])
            self.position.setCurrentIndex(len(self.POSITIONS) - 1)
        elif spec.get("position") in aec.WATERMARK_POSITIONS:
            self.position.setCurrentText(spec["position"])
        self.layer.setCurrentIndex(0 if spec.get("layer", "behind") == "behind" else 1)

    def use_found_font(self):
        """The PDF's own font is chosen when this PC has that font (same family and weight); otherwise the box is left blank
        for the user to choose, and the watermark is drawn in the fallback font until they do."""
        found, fallback = self.found, aec.WATERMARK_FALLBACK
        match = found.get("match")
        if match and self.font.findText(match) >= 0:
            self.font.setCurrentText(match)
            share = round(100 * found["chars"] / max(found["total"], 1))
            self.font_note.setText(f"Font of this PDF: {found['font']} ({share} % of its text). Chosen; pick another if you like.")
            return
        self.font.setCurrentIndex(-1)
        if found.get("chars"):
            self.font_note.setText(f"Font of this PDF: {found['font']}, not available on this PC. Choose a font; until you "
                                   f"do, {fallback} is used.")
        elif found:
            self.font_note.setText(f"This PDF has no readable text to take a font from. Choose a font; until you do, {fallback} "
                                   "is used.")
        else:
            self.font_note.setText(f"Choose a font; until you do, {fallback} is used.")

    def font_picked(self):
        """The user chose a font (18 Dec 2026: the note kept saying the PDF's font was chosen)."""
        found = getattr(self, "found", None) or {}
        if found.get("match") and self.font.currentText() == found["match"]:
            self.use_found_font()
            return
        self.font_note.setText((f"Font of this PDF: {found['font']}. " if found.get("chars") else "")
                               + f"You chose {self.font.currentText()}.")

    def set_custom(self, fx, fy):
        """The watermark was dragged in the preview: its centre is now (fx, fy) of the page, on every chosen page."""
        self.at = (round(fx, 4), round(fy, 4))
        self.position.blockSignals(True)
        self.position.setCurrentIndex(len(self.POSITIONS) - 1)
        self.position.blockSignals(False)
        self.preview.update()

    def set_colour(self, colour):
        self.colour = colour
        self.colour_button.setStyleSheet(f"background: {colour}; border: 1px solid #9aa5b1")

    def pick_colour(self):
        colour = QColorDialog.getColor(QColor(self.colour), self, "Watermark colour")
        if colour.isValid():
            self.set_colour(colour.name())
            self.changed()

    def pick_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose watermark image", str(Path.home()),
                                              "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)")
        if path:
            self.image_path = path
            self.image_name.setText(Path(path).name)
            self.tabs.setCurrentIndex(1)
            self.changed()

    # ---- preview ----
    def page_info(self):
        pages = (self.tool.job or {}).get("pages") or []
        return pages[self.page] if 0 <= self.page < len(pages) else None

    def show_page(self, page):
        from . import engine
        count = len(self.tool.job["pages"])
        self.page = max(0, min(count - 1, page))
        self.prev_button.setEnabled(self.page > 0)
        self.next_button.setEnabled(self.page < count - 1)
        if self.preview.shown_page != self.page:
            self.preview.page_image = None
        page, job, px = self.page, self.tool.job, self.preview.wanted_px()
        self.preview.shown_page, self.preview.loaded_px = page, px

        def done(png):
            if page == self.page:
                self.preview.page_image = image_from_png(png)
                self.preview.update()
        run_async(engine.thumbnail, job["path"], job["pages"][page], True, px, self.tool.natives()[1].get(page), done=done, failed=lambda _m: None)
        self.changed(stamp=False)

    def changed(self, stamp=True):
        """A setting changed: redraw at once from the stamp picture, and ask for the exact result after a pause."""
        self.serial += 1
        count = len(self.tool.job["pages"])
        self.page_label.setText(f"Page {self.page + 1} of {count}" + ("" if self.applies() else "  (not in Pages: no watermark here)"))
        self.preview.exact = None
        self.preview.update()
        if stamp:
            self.stamp_timer.start(120)
        self.exact_timer.start(450)

    def load_stamp(self):
        spec = self.spec()
        if spec["kind"] == "image" and not self.image_path:
            self.preview.stamp = None
            self.preview.update()
            return

        def done(result):
            png, w, h = result
            self.preview.stamp, self.preview.stamp_size = image_from_png(png), (w, h)
            self.preview.update()
        run_async(aec.watermark_stamp, spec, done=done, failed=lambda _m: None)

    def load_exact(self):
        if self.preview.dragging:
            self.exact_timer.start(300)
            return
        spec, serial, page = self.spec(), self.serial, self.page
        if spec["kind"] == "image" and not self.image_path or not self.applies():
            return

        def done(png):
            if serial == self.serial and page == self.page:
                self.preview.exact = image_from_png(png)
                self.preview.update()
        run_async(aec.watermark_preview, self.tool.job["path"], page, spec, self.preview.wanted_px(), self.tool.natives()[1].get(page),
                  done=done, failed=lambda _m: None)

    def applies(self):
        """Whether the page in the preview is one of the chosen pages (a half-typed page range counts as yes)."""
        try:
            return self.page in self.pages()
        except ValueError:
            return True

    # ---- result ----
    def pages(self):
        count = len(self.tool.job["pages"])
        choice = self.pages_choice.currentIndex()
        if choice == 0:
            return list(range(count))
        if choice == 1:
            return [self.tool.page]
        return sorted({p for group in aec.parse_page_ranges(self.range.text(), count) for p in group})

    def check(self):
        spec = self.spec()
        if spec["kind"] == "image" and not self.image_path:
            self.note.setText("Choose an image first (Image tab › Choose Image…).")
            return
        if spec["kind"] == "text" and not spec["text"].strip():
            self.note.setText("Type the watermark text first.")
            return
        try:
            if not self.pages():
                raise ValueError("Choose at least one page.")
        except ValueError as error:
            self.note.setText(str(error))
            return
        self.accept()
