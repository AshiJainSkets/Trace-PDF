"""Markup Comparison (native): client markups on the marked PDF checked against the updated PDF.

The pipeline, rules, reviewer actions and report writers are the existing engine; this is the new screen:
request list, the two sheets with result boxes (Side-by-side, or one sheet with a Split line), and a detail / reviewer panel.
Differences (4 December 2026): every place where the two clean drawings differ (core/differences.py) is a magenta cloud on
the sheets, also where nobody commented; the list shows them under "Differences", the ribbon steps through them.
"""
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QGraphicsLineItem,
                               QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsRectItem,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpacerItem, QSplitter, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from app import db
from app.config import GENERATED
from app.core import differences, review
from app.models import CHANGE_LABELS, CHANGE_RGB, DIFF_RGB, STATUS_LABELS, STATUS_RGB
from app.outputs.annotated_pdf import build_annotated_pdf
from app.outputs.reports import build_csv, build_pdf, build_xlsx

from . import engine, preview
from .canvas import PageLayer, PdfCanvas, affine, page_rect
from .overlay_tool import FilePicker, start_page
from .review import cloud_path
from .widgets import PageStrip, colours, icon, image_from_png, make_action, run_async, swap_scroll_widget

STALL_SECONDS = 60   # no progress for this long: the status line suggests Refresh

settings = QSettings("SKETS Studio", "Trace PDF")
rgb = lambda value: QColor.fromRgbF(*value)
STATUS_ORDER = ["GREEN", "RED", "YELLOW", "BLUE"]
DARK_YELLOW = "#9a6700"   # 18 Dec 2026: "Needs human review" as text; the box yellow on white could hardly be read
DIFFS = "DIFFERENCES"   # the list filter that shows the differences instead of the requests
VIEW_MODES = {"side": ("Side-by-side", "compare", "The two PDFs next to each other, zoomed and panned together."),
              "split": ("Split line", "splitline", "One sheet: drag the line across to reveal the marked PDF (left) and the updated PDF (right).")}
PAGES_WIDTH = 160   # the open Pages panel, as wide as Overlay's page rail; drag the splitter for bigger pictures


class PagesBar(QToolButton):
    """The closed Pages panel (9 Dec 2026): a slim bar with the pages icon and "Show all pages" written down it.
    A click anywhere on it opens the panel again."""
    WIDTH = 28

    def __init__(self, open_panel):
        super().__init__(objectName="PagesBar")
        self.setFixedWidth(self.WIDTH)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Show all pages: open the page panel again")
        self.setAccessibleName("Show all pages")
        self.clicked.connect(open_panel)

    def paintEvent(self, event):
        super().paintEvent(event)   # the themed background, lighter under the mouse
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            icon("pages", size=18).paint(painter, (self.WIDTH - 18) // 2, 8, 18, 18)
            metrics = self.fontMetrics()
            painter.setPen(QColor(colours()["ink"]))
            # turned a quarter clockwise: read from the top down; the letters are centred across the bar
            painter.translate(self.WIDTH / 2 - (metrics.ascent() - metrics.descent()) / 2, 36)
            painter.rotate(90)
            painter.drawText(0, 0, "Show all pages")
        finally:
            painter.end()


class SheetView(QWidget):
    def __init__(self, caption):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.caption = QLabel(caption, objectName="PanelTitle")
        self.canvas = PdfCanvas()
        column.addWidget(self.caption)
        column.addWidget(self.canvas, 1)
        self.boxes, self.clouds = [], []
        self.key = None

    def show_page(self, key, path, info, annots):
        if key == self.key:
            return
        self.key = key
        layer = PageLayer(info, lambda: engine.preview(path, info, annots=annots), lambda box, d: engine.detail(path, info, box, d, annots=annots))
        self.canvas.set_layers([layer], page_rect(info))
        layer.load(on_ready=self.canvas.first_view)
        self.canvas.fit()

    def clear_page(self):
        self.key = None
        self.canvas.set_layers([], QRectF())

    def set_boxes(self, boxes):
        for box in self.boxes:
            self.canvas.scene().removeItem(box)
        self.boxes = []
        for rect, colour, selected, dashed, request_id in boxes:
            item = QGraphicsRectItem(QRectF(rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]))
            pen = QPen(colour, 3 if selected else 1.6)
            pen.setCosmetic(True)
            if dashed:
                pen.setStyle(Qt.DashLine)
            item.setPen(pen)
            fill = QColor(colour)
            fill.setAlphaF(.18 if selected else .07)
            item.setBrush(QBrush(fill))
            item.setData(0, request_id)
            item.setZValue(6 if selected else 5)
            self.canvas.scene().addItem(item)
            self.boxes.append(item)

    def set_clouds(self, clouds):
        """Difference clouds [(rect, selected, difference id)] in page points, under the result boxes."""
        for cloud in self.clouds:
            self.canvas.scene().removeItem(cloud)
        self.clouds = []
        colour = rgb(DIFF_RGB)
        for rect, selected, diff_id in clouds:
            x0, y0, x1, y1 = (rect[0] - differences.PAD, rect[1] - differences.PAD, rect[2] + differences.PAD, rect[3] + differences.PAD)
            bump = max(3.0, min(9.0, min(x1 - x0, y1 - y0) / 3))   # small clouds get small scallops
            item = QGraphicsPathItem(cloud_path([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], bump))
            pen = QPen(colour, 3 if selected else 1.5)
            pen.setCosmetic(True)
            item.setPen(pen)
            fill = QColor(colour)
            fill.setAlphaF(.16 if selected else .05)
            item.setBrush(QBrush(fill))
            item.setData(0, diff_id)
            item.setZValue(4)
            self.canvas.scene().addItem(item)
            self.clouds.append(item)


class SplitView(SheetView):
    """Split line: the updated sheet, with the marked sheet drawn over it only left of a line the user drags.

    The marked sheet is placed with the comparison's own page alignment (marked -> updated affine matrix, the one
    the rules used), so both halves line up and the line wipes from one revision to the other."""

    def __init__(self):
        super().__init__("SPLIT LINE")
        self.marked, self.matrix = None, affine([[1, 0, 0], [0, 1, 0]])
        self.fraction, self.dragging = .5, False      # the line's place as a share of the sheet width, kept page to page
        self.on_click = lambda point: None
        pen = QPen(QColor(colours()["accent"]), 2.5)
        pen.setCosmetic(True)
        self.line = QGraphicsLineItem()
        self.line.setPen(pen)
        self.line.setZValue(20)
        self.line.hide()
        self.canvas.scene().addItem(self.line)
        self.canvas.pressed.connect(self.press)
        self.canvas.moved.connect(self.drag_line)
        self.canvas.released.connect(lambda *_: setattr(self, "dragging", False))

    def show_pair(self, key, marked, updated, matrix):
        """marked / updated: (path, page info); updated is None when the marked page has no matching updated page."""
        if key == self.key:
            return
        self.key = key
        m_path, m_info = marked
        top = PageLayer(m_info, lambda: engine.preview(m_path, m_info, annots=True), lambda box, d: engine.detail(m_path, m_info, box, d, annots=True))
        if updated:
            u_path, u_info = updated
            base = PageLayer(u_info, lambda: engine.preview(u_path, u_info, annots=False),
                             lambda box, d: engine.detail(u_path, u_info, box, d, annots=False))
            self.matrix = affine(matrix)
            top.setTransform(self.matrix)
            self.canvas.set_layers([base, top], page_rect(u_info))
            base.load(on_ready=self.canvas.first_view)
            top.load()
            self.marked = top
        else:
            self.matrix = affine([[1, 0, 0], [0, 1, 0]])
            self.canvas.set_layers([top], page_rect(m_info))
            top.load(on_ready=self.canvas.first_view)
            self.marked = None
        self.place_line()
        self.canvas.fit()

    def clear_page(self):
        super().clear_page()
        self.marked = None
        self.place_line()

    def to_scene(self, rect):
        """A rect on the marked page -> where it sits on screen (the updated page's coordinates)."""
        mapped = self.matrix.mapRect(QRectF(rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]))
        return [mapped.left(), mapped.top(), mapped.right(), mapped.bottom()]

    def place_line(self):
        self.line.setVisible(self.marked is not None)
        if self.marked is None:
            return
        rect = self.canvas.page_rect
        x = rect.left() + rect.width() * self.fraction
        self.marked.set_clip(x)
        self.line.setLine(x, rect.top(), x, rect.bottom())

    def near_line(self, point):
        return self.marked is not None and abs(point.x() - self.line.line().x1()) * self.canvas.scale_factor() <= 8

    def press(self, point, _event):
        if self.near_line(point):
            self.dragging = True
        else:
            self.on_click(point)

    def drag_line(self, point, _event):
        if self.dragging:
            rect = self.canvas.page_rect
            self.fraction = min(1.0, max(0.0, (point.x() - rect.left()) / rect.width()))
            self.place_line()
        elif not self.canvas.pan_tool:
            self.canvas.viewport().setCursor(Qt.SplitHCursor if self.near_line(point) else Qt.ArrowCursor)


class MarkupTool(QWidget):
    title = "Markup Comparison"
    key = "markup"

    def __init__(self, shell):
        super().__init__()
        self.shell = shell
        self.job, self.requests, self.selected = None, [], None
        # clouds start hidden for every comparison (user, 8 December 2026); Show differences turns them on (not remembered)
        self.diffs, self.show_diffs = [], False
        # 15 Dec 2026 (user): "Highlight selected tag only": off at every start; on, the other result boxes are grey
        self.focus_only = False
        self.spot, self.spot_key = None, None   # the selected request's markups, cut out of the page in colour
        self.poll = QTimer(self, interval=800, timeout=self.check_job)
        self.marked_pick, self.updated_pick = FilePicker("Client-marked PDF"), FilePicker("Updated PDF")
        self.start, self.start_status, self.start_button = start_page(
            "markup", "Markup Comparison", "Choose the client-marked PDF and the updated PDF (up to 500 pages each). Each markup is "
            "grouped into a request and checked against the updated drawing.",
            [("Marked PDF", self.marked_pick), ("Updated PDF", self.updated_pick)], "Run comparison", self.run, self.leave_start,
            [("open", "Choose the two PDFs", "The client-marked PDF and the updated PDF, up to 500 pages each."),
             ("cloud", "Comments are grouped", "Each markup becomes a request with its text, read by OCR where needed."),
             ("check", "Each request is checked", "Against the updated drawing: Verified resolved, Verified unresolved, "
                                                  "Needs human review or Unreadable."),
             ("export", "Review and report", "Correct a reading, override a verdict, then export an annotated PDF or a report.")])
        self.progress = QProgressBar()
        self.progress.hide()
        card = self.start_status.parentWidget().layout()  # the progress bar sits under the status line, over the main button
        card.insertWidget(card.indexOf(self.start_status) + 1, self.progress)
        # Refresh is only on the top bar (MainWindow.refresh, F5); the button that was here under the progress bar was removed
        # at the user's request (8 December 2026)
        # how the two PDFs are shown: chosen here before the run, and switchable later from the ribbon (View)
        self.mode = settings.value("markup/view_mode", "side")
        self.mode = self.mode if self.mode in VIEW_MODES else "side"
        self.mode_buttons, self.mode_actions = {}, {}
        self.start.section("2   View")
        self.start.side.addWidget(self.view_choice())
        self.start.side.addStretch(1)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["ID", "Result", "Request", "Page", "Interpretation"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.on_selection)
        self.filter_status = QComboBox()
        self.filter_status.addItem("All results", "")
        for key in STATUS_ORDER:
            self.filter_status.addItem(STATUS_LABELS[key], key)
        self.filter_status.addItem("Differences (drawing changed)", DIFFS)
        self.search = QLineEdit(placeholderText="Search requests")
        self.filter_status.currentIndexChanged.connect(self.fill_table)
        self.search.textChanged.connect(self.fill_table)
        self.counts = QLabel(objectName="Muted", wordWrap=True)
        left = self.left_panel = QWidget(objectName="Panel")
        lcol = QVBoxLayout(left)
        lcol.addWidget(QLabel("REQUESTS", objectName="PanelTitle"))
        lcol.addWidget(self.counts)
        lcol.addWidget(self.filter_status)
        lcol.addWidget(self.search)
        self.focus_box = QCheckBox("Highlight selected tag only")
        self.focus_box.setToolTip("On: the selected request's box keeps its colour and every other box turns grey, so the "
                                  "active one stands out on a crowded sheet. Off (the default): every box in its colour.")
        self.focus_box.toggled.connect(self.set_focus_only)
        lcol.addWidget(self.focus_box)
        lcol.addWidget(self.table, 1)

        self.marked_view, self.updated_view = SheetView("MARKED PDF (client comments)"), SheetView("UPDATED PDF (result boxes)")
        self.sync = True
        for source, target in ((self.marked_view, self.updated_view), (self.updated_view, self.marked_view)):
            source.canvas.view_changed.connect(lambda s=source, t=target: self.mirror(s, t))
            source.canvas.pressed.connect(lambda point, _e, s=source: self.pick_box(s, point))
        sheets = QSplitter(Qt.Horizontal)
        sheets.addWidget(self.marked_view)
        sheets.addWidget(self.updated_view)
        self.split_view = SplitView()
        self.split_view.on_click = lambda point: self.pick_box(self.split_view, point)
        self.views = QStackedWidget()
        self.views.addWidget(sheets)
        self.views.addWidget(self.split_view)

        # Pages panel (9 Dec 2026, by request): the marked PDF's pages, so you can move between pages yourself, not only by
        # choosing a request. Its x (top right) closes it to the slim "Show all pages" bar, which opens it again; remembered.
        self.pages_shown = None   # (marked page, updated page, pair index) on screen: boxes and clouds are drawn for these
        self.sheet_numbers = {}   # marked page -> sheet number read from its title block (read_sheet_numbers)
        self.page_strip = PageStrip(self.browse_page)
        self.page_strip.setToolTip("Click a page to see it next to its matching updated page")
        self.pages_title = QLabel("PAGES", objectName="PanelTitle")
        close = QToolButton(autoRaise=True, objectName="PagesClose")
        close.setIcon(icon("dismiss", size=16))
        close.setIconSize(QSize(16, 16))
        close.setFixedSize(24, 24)
        close.setToolTip("Close the page panel (Show all pages opens it again)")
        close.clicked.connect(lambda: self.show_pages(False))
        self.pages_panel = QWidget(objectName="Panel")
        pcol = QVBoxLayout(self.pages_panel)
        pcol.setContentsMargins(0, 0, 0, 0)
        pcol.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 4, 0)
        head.addWidget(self.pages_title, 1)
        head.addWidget(close)
        pcol.addLayout(head)
        pcol.addWidget(self.page_strip, 1)
        self.pages_bar = PagesBar(lambda: self.show_pages(True))
        self.pages_box = QWidget()
        prow = QHBoxLayout(self.pages_box)
        prow.setContentsMargins(0, 0, 0, 0)
        prow.setSpacing(0)
        prow.addWidget(self.pages_panel)
        prow.addWidget(self.pages_bar)

        self.detail = QScrollArea(widgetResizable=True, objectName="Panel")
        self.detail.setMinimumWidth(320)
        self.detail.setMaximumWidth(420)
        split = self.split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(self.pages_box)
        split.addWidget(self.views)
        split.addWidget(self.detail)
        split.setCollapsible(1, False)
        split.setStretchFactor(2, 1)
        pages_open = settings.value("markup/pages_open", True, type=bool)
        self.show_pages(pages_open, remember=False)
        split.setSizes([330, PAGES_WIDTH if pages_open else PagesBar.WIDTH, 900, 360])
        self.stack = QStackedWidget()
        self.stack.addWidget(self.start)  # the start screen: before the first comparison, and for New comparison
        self.stack.addWidget(split)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stack)
        self.sync_box = QCheckBox("Sync views", checked=True)
        self.sync_box.toggled.connect(lambda on: setattr(self, "sync", on))
        self.sync_box.setToolTip("Zoom and pan both PDFs together (side-by-side view)")
        self.status_widgets = [self.sync_box]
        self.set_mode(self.mode)
        self.render_detail()

    def view_choice(self):
        """The two view cards in the start dialog (icon, name, one line on what it does); the chosen one is outlined."""
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        for key, (name, icon_name, tip) in VIEW_MODES.items():
            button = QToolButton(objectName="ViewChoice", checkable=True)
            button.setToolTip(tip)
            button.setMinimumHeight(170)   # room for the wrapped line in the start screen's narrow options panel
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            inner = QVBoxLayout(button)
            inner.setContentsMargins(12, 10, 12, 10)
            picture = QLabel(alignment=Qt.AlignCenter)
            picture.setPixmap(icon(icon_name, colours()["accent"], 30).pixmap(30, 30))
            labels = [picture, QLabel(f"<b>{name}</b>", alignment=Qt.AlignCenter),
                      QLabel(tip, objectName="Muted", wordWrap=True, alignment=Qt.AlignCenter)]
            for label in labels:
                label.setAttribute(Qt.WA_TransparentForMouseEvents)
                inner.addWidget(label)
            button.clicked.connect(lambda _=False, k=key: self.set_mode(k))
            row.addWidget(button)
            self.mode_buttons[key] = button
        return box

    def show_pages(self, on, remember=True):
        """Open the Pages panel, or close it to the slim Show all pages bar; the sheets get the width it frees."""
        if remember:
            settings.setValue("markup/pages_open", on)
        sizes = self.split.sizes()
        self.pages_panel.setVisible(on)
        self.pages_bar.setVisible(not on)
        self.pages_box.setMinimumWidth(self.page_strip.minimumWidth() if on else PagesBar.WIDTH)
        self.pages_box.setMaximumWidth(self.page_strip.maximumWidth() if on else PagesBar.WIDTH)
        if self.split.isVisible():   # before the window is shown its sizes are not real yet (that shrank the request list)
            width = PAGES_WIDTH if on else PagesBar.WIDTH
            sizes[2] = max(200, sizes[2] + sizes[1] - width)
            sizes[1] = width
            self.split.setSizes(sizes)
        if on and self.pages_shown:
            self.page_strip.set_current(self.pages_shown[0])

    def page_label(self, info):
        """Page number, sheet number (when found) and how many requests are on it, as the panel shows it."""
        count = sum(1 for r in self.requests if r.marked_page == info["page"])
        number = self.sheet_numbers.get(info["page"]) or info.get("drawing_number")
        return (f"Page {info['page'] + 1}" + (f"\n{number}" if number else "")
                + (f"\n{count} request{'s' if count != 1 else ''}" if count else ""))

    def read_sheet_numbers(self, job):
        """The engine's page facts miss many sheet numbers (Z-110.0); read them from the title block as Overlay's page rail
        does (PDF text only, no OCR), in the background, then put them in the labels."""
        from app.core import aec
        run_async(aec.sheet_labels, f"{job['id']}/marked", job["marked_path"], job["marked_info"],
                  done=lambda labels: self.got_sheet_numbers(job["id"], labels))

    def got_sheet_numbers(self, job_id, labels):
        if self.job and self.job["id"] == job_id:
            self.sheet_numbers = {page: label.split("  ")[0] for page, label in labels.items() if label}
            self.page_strip.relabel()

    def browse_page(self, page):
        """A click on a page in the Pages panel: that marked page next to its matching updated page, the whole sheet in view.
        No request stays selected; every result box on the page is drawn, and a click on one selects its request."""
        if not self.job:
            return
        pairs = self.job.get("pairs") or []
        index = next((i for i, p in enumerate(pairs) if p["marked_page"] == page), -1)
        self.selected = None
        self.table.blockSignals(True)   # no row left lit, so a later click on the same row selects it again
        self.table.clearSelection()
        self.table.blockSignals(False)
        self.show_sheets(page, pairs[index]["updated_page"] if index >= 0 else -1, index)
        for canvas in self.canvases():
            canvas.fit()
        self.render_detail()

    def set_mode(self, mode):
        """Side-by-side or Split line; remembered for the next comparison."""
        self.mode = mode
        settings.setValue("markup/view_mode", mode)
        for key in VIEW_MODES:
            self.mode_buttons[key].setChecked(key == mode)
            if key in self.mode_actions:
                self.mode_actions[key].setChecked(key == mode)
        self.views.setCurrentIndex(1 if mode == "split" else 0)
        self.sync_box.setEnabled(mode == "side")
        if self.job and (self.selected or self.pages_shown):
            self.marked_view.key = self.updated_view.key = self.split_view.key = None
            if self.selected:
                self.select(self.selected)
            else:   # a page opened from the Pages panel, nothing selected: the same page in the other view
                self.browse_page(self.pages_shown[0])

    # ---- ribbon / shell ----
    def build_ribbon(self, ribbon):
        page = ribbon.page("Markup Comparison")
        page.group("Comparison", [make_action(self, "New comparison", "compare", triggered=self.new_comparison)])
        self.mode_actions = {key: make_action(self, name, icon_name, checkable=True, tip=tip, triggered=lambda _on, k=key: self.set_mode(k))
                             for key, (name, icon_name, tip) in VIEW_MODES.items()}
        for key, action in self.mode_actions.items():
            action.setChecked(key == self.mode)
        page.group("View", list(self.mode_actions.values()))
        self.focus_action = make_action(self, "Selected tag only", "select", checkable=True, triggered=self.set_focus_only,
                                        tip="Highlight the selected tag in colour and show every other tag in grey (off by default)")
        self.focus_action.setChecked(self.focus_only)
        page.group("Review", [make_action(self, "Merge selected", "merge", triggered=self.merge),
                              make_action(self, "Show all", "list", triggered=lambda: self.filter_status.setCurrentIndex(0)),
                              self.focus_action])
        self.diff_toggle = make_action(self, "Show differences", "cloud", checkable=True, triggered=self.toggle_differences,
                                       tip="Magenta clouds where the two PDFs differ anywhere on the sheet, also where nobody commented")
        self.diff_toggle.setChecked(self.show_diffs)
        page.group("Differences", [self.diff_toggle,
                                   make_action(self, "Previous difference", "prev", triggered=lambda: self.step_difference(-1),
                                               tip="Go to the previous difference cloud"),
                                   make_action(self, "Next difference", "next", triggered=lambda: self.step_difference(1),
                                               tip="Go to the next difference cloud (all sheets, top to bottom)")])
        page.group("Export", [make_action(self, "Annotated PDF", "pdf", triggered=lambda: self.export("annotated")),
                              make_action(self, "Excel report", "export", triggered=lambda: self.export("xlsx")),
                              make_action(self, "PDF report", "export", triggered=lambda: self.export("pdf")),
                              make_action(self, "CSV report", "export", triggered=lambda: self.export("csv"))], big=False)
        return ["Markup Comparison"]

    def ribbon_default(self):
        return "Markup Comparison"

    def panels(self):
        return {"left": self.left_panel, "right": self.detail}

    def canvases(self):
        return [self.split_view.canvas] if self.mode == "split" else [self.marked_view.canvas, self.updated_view.canvas]

    def command(self, name):
        if name == "open":
            self.new_comparison()
        elif name in ("select", "pan"):
            for canvas in self.canvases():
                canvas.pan_tool = name == "pan"
                canvas.update_cursor(Qt.ArrowCursor)
        elif name == "fit":
            for canvas in self.canvases():
                canvas.fit()
        elif name in ("zoomin", "zoomout"):
            self.canvases()[0].zoom_by(1.25 if name == "zoomin" else .8)
        elif name in ("save", "saveas"):
            self.save_annotated(ask=name == "saveas")
        elif name == "print":
            self.canvases()[-1].print_page(self, f"{self.job['updated_name']} - results")
        elif name == "close":
            self.job, self.requests, self.selected, self.diffs, self.pages_shown = None, [], None, [], None
            self.page_strip.set_pages([], None)
            self.marked_view.clear_page()
            self.updated_view.clear_page()
            self.split_view.clear_page()
            self.table.setRowCount(0)
            self.render_detail()
            self.stack.setCurrentIndex(0)
            self.shell.switch("home")

    def enabled(self, name):
        return name == "open" or (self.job is not None and name in ("select", "pan", "fit", "zoomin", "zoomout", "save", "saveas", "print", "close"))

    def export_entries(self):
        return [("Annotated PDF…", lambda: self.export("annotated")), ("Excel report…", lambda: self.export("xlsx")),
                ("PDF report…", lambda: self.export("pdf")), ("CSV report…", lambda: self.export("csv"))] if self.job else []

    def save_annotated(self, ask=False):
        """Ctrl+S here saves the annotated PDF (the updated PDF with the results on it) to the file chosen the first time."""
        path = "" if ask else settings.value(f"saved_annotated/{self.job['id']}", "")
        self.export("annotated", path or None)

    def checked_tool(self):
        return "pan" if self.marked_view.canvas.pan_tool else "select"

    def open_paths(self, paths):
        pdfs = [p for p in paths if p.lower().endswith(".pdf")]
        if len(pdfs) >= 2:
            self.marked_pick.edit.setText(pdfs[0])
            self.updated_pick.edit.setText(pdfs[1])
            self.new_comparison()

    # ---- running ----
    def new_comparison(self):
        if not self.poll.isActive():   # a running comparison keeps its progress on the start screen
            self.start_button.setEnabled(True)
            self.progress.hide()
            self.start_status.setText("")
        self.start.back.setText("  Back to comparison" if self.job else "  Home")
        self.stack.setCurrentIndex(0)
        self.shell.reveal(self.key)

    def leave_start(self):
        """Home / Back to comparison on the start screen: stops watching a run and goes back to the open comparison (or Home)."""
        self.poll.stop()
        self.start_button.setEnabled(True)
        self.progress.hide()
        if self.job:
            self.stack.setCurrentIndex(1)
        else:
            self.shell.switch("home")

    def run(self):
        marked, updated = self.marked_pick.path(), self.updated_pick.path()
        if not marked or not updated:
            self.start_status.setText("Choose both PDFs first.")
            return
        self.start_button.setEnabled(False)
        self.start_status.setText("Checking the two PDFs…")
        # 15 Dec 2026 (user): if the Updated PDF has markups and the Marked PDF has none, the two PDFs are probably in the
        # wrong boxes: ask first. Only this check is new; the comparison itself runs exactly as before.
        from app.core.extraction import count_markups

        def counted(counts):
            if counts and counts[0] == 0 and counts[1] > 0 and not self.swap_warning(marked, updated, counts[1]):
                self.start_status.setText("Comparison not started. Put the client-marked PDF in Marked PDF and the new "
                                          "drawing in Updated PDF, then click Run comparison.")
                self.start_button.setEnabled(True)
                return
            self.begin(marked, updated)
        run_async(lambda: (count_markups(marked), count_markups(updated)), done=counted,
                  failed=lambda _message: self.begin(marked, updated))   # a PDF that cannot be read: the run reports it

    def begin(self, marked, updated):   # not start: self.start is the start screen
        self.start_button.setEnabled(False)
        self.start_status.setText("Uploading…")
        run_async(engine.start_markup, marked, updated, done=self.watch,
                  failed=lambda message: (self.start_status.setText(message), self.start_button.setEnabled(True)))

    def swap_warning(self, marked, updated, count):
        """The window shown when the Marked PDF has no markups and the Updated PDF has some. True = Run anyway."""
        box = QMessageBox(self)
        box.setObjectName("SwapWarning")
        box.setWindowTitle("Check the two PDFs")
        box.setIcon(QMessageBox.Warning)
        box.setTextFormat(Qt.RichText)
        box.setText("<b>The Updated PDF has markups, but the Marked PDF has none.</b><br>The two PDFs may be the wrong way round.")
        word = "markup" if count == 1 else "markups"
        box.setInformativeText(
            f"<table cellspacing='4'><tr><td>Marked PDF:</td><td><b>{Path(marked).name}</b></td><td>no markups</td></tr>"
            f"<tr><td>Updated PDF:</td><td><b>{Path(updated).name}</b></td><td>{count:,} {word}</td></tr></table>"
            "<p>The client's comments are read from the <b>Marked PDF</b> only. Put the client-marked PDF in <b>Marked PDF</b> "
            "and the new drawing in <b>Updated PDF</b>.</p>"
            "<p><b>Run anyway</b> compares the PDFs as they are now. <b>Close</b> stops here so you can swap them.</p>")
        run = box.addButton("Run anyway", QMessageBox.AcceptRole)
        close = box.addButton("Close", QMessageBox.RejectRole)
        run.setToolTip("Compare the two PDFs in the boxes they are in now")
        close.setToolTip("Do not compare; go back to the two PDFs")
        box.setDefaultButton(close)
        box.setEscapeButton(close)
        grid = box.layout()   # wide enough for long file names on one line (a QMessageBox ignores setMinimumWidth)
        grid.addItem(QSpacerItem(560, 0, QSizePolicy.Minimum, QSizePolicy.Expanding), grid.rowCount(), 0, 1, grid.columnCount())
        box.exec()
        return box.clickedButton() is run

    def watch(self, job_id):
        self.job_id = job_id
        self.best_progress, self.error_since, self.restarted = 0, None, False
        self.seen, self.seen_at = None, time.monotonic()
        self.progress.setValue(0)
        self.progress.show()
        self.poll.start()

    def refresh_tool(self):
        """Top bar Refresh (MainWindow.refresh has just restarted the PDF worker). On the start screen with a comparison that
        is not done: a stuck run starts again from the top by itself, a gone one (Trace PDF closed during it, or it failed)
        is run again. Otherwise None: the window draws the open comparison's pages again."""
        job = engine.get_job(getattr(self, "job_id", None) or "") if self.stack.currentIndex() == 0 else None
        if not job or job.get("state") == "done":
            return None
        rerun = engine.rerun_job(self.job_id)
        self.watch(self.job_id)
        self.start_button.setEnabled(False)
        text = "Running the comparison again…" if rerun else "PDF engine restarted; the comparison starts again from the beginning…"
        self.start_status.setText(text)
        return text

    def check_job(self):
        job = engine.get_job(self.job_id)
        if not job:
            return
        progress = int(job.get("progress") or 0)
        message = job.get("message") or ""
        if (progress, message, job["state"]) != self.seen:
            self.seen, self.seen_at = (progress, message, job["state"]), time.monotonic()
        if job["state"] in ("queued", "running") and not engine.job_running(self.job_id):
            # saved as running by a Trace PDF that was closed (or stopped) during the run: nothing will move it on
            self.start_status.setText("This comparison is not running any more (Trace PDF was closed while it ran). "
                                      "Press Refresh on the top bar (F5) to run it again.")
            self.start_button.setEnabled(True)
            return
        if job["state"] != "done" and time.monotonic() - self.seen_at > STALL_SECONDS:
            message += f"  (No progress for {int(time.monotonic() - self.seen_at)} s. If it stays stuck, press Refresh on the top bar (F5).)"
        if progress + 2 < self.best_progress and job["state"] != "done":
            # The PDF engine crashed and the job restarted from the top: keep the bar where it was and say what happened.
            self.restarted = True
        self.best_progress = max(self.best_progress, progress)
        self.progress.setValue(self.best_progress)
        if self.restarted and job["state"] == "running":
            message = "The PDF engine stopped unexpectedly and is retrying automatically. " + message
        if job["state"] == "done":
            self.poll.stop()
            self.open_job(job)
        elif job["state"] == "error":
            # The engine marks a job "error" for a moment before an automatic retry; only a lasting error is a failure.
            self.error_since = self.error_since or time.monotonic()
            if time.monotonic() - self.error_since < 4:
                self.start_status.setText("The PDF engine reported an error; checking whether it is retrying…")
                return
            self.poll.stop()
            self.start_status.setText(job.get("error") or message or "The comparison failed.")
            self.start_button.setEnabled(True)
            return
        else:
            self.error_since = None
        self.start_status.setText(message)

    def open_job(self, job):
        if job.get("state") != "done":
            self.watch(job["id"])
            self.new_comparison()
            return
        self.job = job
        self.shell.reveal(self.key)
        self.selected, self.pages_shown = None, None
        self.show_diffs = False
        self.diff_toggle.setChecked(False)
        if self.filter_status.currentData() == DIFFS:   # the Differences list would turn the clouds straight back on
            self.filter_status.blockSignals(True)
            self.filter_status.setCurrentIndex(0)
            self.filter_status.blockSignals(False)
        self.marked_view.key = self.updated_view.key = self.split_view.key = None
        self.stack.setCurrentWidget(self.stack.widget(1))
        self.shell.set_document(f"{job['marked_name']}  ✓  {job['updated_name']}")
        self.table.clearSelection()   # else re-selecting the old job's row 0 sends no signal and the sheets keep the old job
        self.reload()
        marked_path, marked_info = job["marked_path"], job["marked_info"]
        self.sheet_numbers = {}
        self.page_strip.set_pages(marked_info, lambda p, px=190: engine.thumbnail(marked_path, marked_info[p], px=px), self.page_label)
        self.pages_title.setText(f"PAGES ({len(marked_info)})")
        self.read_sheet_numbers(job)
        if self.requests:
            self.table.selectRow(0)
        elif self.diffs:
            self.select(self.diffs[0]["id"])
        elif marked_info:   # nothing commented and no differences: still show the first page
            self.browse_page(marked_info[0]["page"])
        self.shell.update_actions()
        if differences.outdated(self.job):   # an older comparison (before 4 or 7 December 2026): find them once, in the background
            job_id = self.job["id"]
            self.shell.busy("Finding the differences between the two PDFs (once for this older comparison)…")
            run_async(differences.find_for_job, job_id, done=lambda _count: self.differences_found(job_id),
                      failed=lambda message: (self.shell.busy(""), self.shell.status_message.setText(f"Differences could not be found: {message}")))

    def differences_found(self, job_id):
        self.shell.busy("")
        if self.job and self.job["id"] == job_id:
            self.reload()
            if self.pages_shown:   # the sheets again: an older comparison's pages may have a workspace now
                self.marked_view.key = self.updated_view.key = self.split_view.key = None
                self.show_sheets(*self.pages_shown)
            self.draw_boxes()

    def reload(self):
        self.job = db.get_job(self.job["id"])
        self.requests = db.list_requests(self.job["id"])
        counts = {key: sum(1 for r in self.requests if r.final_status == key) for key in STATUS_ORDER}
        marks = len(self.job.get("marks", {}))
        accounted = len({m for r in self.requests for m in r.mark_ids})
        self.diffs = self.job.get("differences") or []
        if "differences" in self.job:
            alone = sum(1 for d in self.diffs if not differences.requests_at(d, self.requests))
            failed = self.job.get("differences_failed") or []
            diff_line = (f"<br><span style='color:{rgb(DIFF_RGB).name()}'>●</span> {len(self.diffs)} differences between the two PDFs"
                         f" ({alone} with no client comment on them)"
                         + (f"; not checked on page {', '.join(map(str, failed))}" if failed else "") + ".")
        else:
            diff_line = "<br>Differences: being found…"
        self.filter_status.setItemText(self.filter_status.findData(DIFFS), f"Differences ({len(self.diffs)})")
        # 18 Dec 2026: one counter per line (it was one dense paragraph)
        self.counts.setText("<br>".join(f"<span style='color:{rgb(STATUS_RGB[k]).name()}'>●</span> <b style='color:{self.text_colour(k).name()}'>"
                                        f"{counts[k]}</b> {STATUS_LABELS[k]}" for k in STATUS_ORDER)
                            + f"<br><br>{accounted} of {marks} detected marks accounted for." + diff_line)
        self.fill_table()
        self.page_strip.relabel()   # a merge changes how many requests a page has

    def fill_table(self):
        if not self.job:
            return
        wanted, text = self.filter_status.currentData(), self.search.text().strip().lower()
        if wanted == DIFFS:   # the difference clouds: ID, "Difference", Added / Removed / Changed, marked page, what changed
            if self.job and not self.show_diffs:
                self.show_diffs = True   # listing them shows them; fill_table is called by reload(), boxes are drawn after
                self.diff_toggle.setChecked(True)
                QTimer.singleShot(0, self.draw_boxes)
            rows = [(d["id"], "Difference", differences.KINDS[d["kind"]], d["marked_page"] + 1, differences.summary(d), rgb(DIFF_RGB))
                    for d in self.diffs if not text or text in f"{d['id']} {differences.summary(d)}".lower()]
        else:
            rows = [(r.id, STATUS_LABELS[r.final_status] + (" (override)" if r.override_status else ""), r.kind.replace("_", " "),
                     r.marked_page + 1, r.interpreted or r.comment_text, self.text_colour(r.final_status)) for r in self.requests
                    if (not wanted or r.final_status == wanted) and
                    (not text or text in " ".join([r.id, r.kind, r.interpreted, r.comment_text, r.found]).lower())]
        self.table.blockSignals(True)
        self.table.clearSelection()   # else the old row number stays lit on another item and picking it sends no signal
        self.table.setRowCount(len(rows))
        for row, (*values, colour) in enumerate(rows):
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setData(Qt.UserRole, values[0])
                cell.setToolTip(f"{values[0]}, page {values[3]}: {values[4]}")   # the narrow list cuts Page and Interpretation
                if column == 1:
                    cell.setForeground(colour)
                self.table.setItem(row, column, cell)
            if values[0] == self.selected:
                self.table.selectRow(row)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.blockSignals(False)

    @staticmethod
    def text_colour(status):
        return QColor(DARK_YELLOW) if status == "YELLOW" else rgb(STATUS_RGB[status])

    def request(self, request_id):
        return next((r for r in self.requests if r.id == request_id), None)

    def diff(self, diff_id):
        return next((d for d in self.diffs if d["id"] == diff_id), None)

    def chosen(self):
        return list(dict.fromkeys(self.table.item(i.row(), 0).data(Qt.UserRole) for i in self.table.selectedIndexes()))

    def on_selection(self):
        ids = self.chosen()
        if ids:
            self.select(ids[0])

    def select(self, item_id):
        """Show a request (R…) or a difference (D…): its two sheets, its box or cloud, its detail."""
        d = self.diff(item_id)
        if d:
            self.selected = item_id
            self.show_sheets(d["marked_page"], d["updated_page"], d["pair"])
            corners = [(d["rect"][0], d["rect"][1]), (d["rect"][2], d["rect"][3])]
            if self.mode == "split":
                self.split_view.canvas.focus(corners)
            else:
                self.updated_view.canvas.focus(corners)
                self.mirror(self.updated_view, self.marked_view)
            self.render_detail()
            return
        request = self.request(item_id)
        if not request:
            return
        self.selected = item_id
        self.show_sheets(request.marked_page, request.updated_page, request.pair_index)
        rect = request.target_rect or request.marked_rect
        if rect and self.mode == "split":
            x0, y0, x1, y1 = self.split_view.to_scene(rect)
            self.split_view.canvas.focus([(x0, y0), (x1, y1)])
        elif rect:
            self.marked_view.canvas.focus([(rect[0], rect[1]), (rect[2], rect[3])])
            self.mirror(self.marked_view, self.updated_view)
        self.render_detail()

    def show_sheets(self, marked_page, updated_page, pair_index):
        """The page pair in the current view: both sheets (Side-by-side) or one sheet with the Split line; then the boxes."""
        job = self.job
        marked_info = job["marked_info"][marked_page]
        updated = (job["updated_path"], job["updated_info"][updated_page]) if updated_page >= 0 else None
        if self.mode == "split":
            pairs = job.get("pairs") or []
            pair = pairs[pair_index] if 0 <= pair_index < len(pairs) else {}
            matrix = (pair.get("alignment") or {}).get("matrix") or [[1, 0, 0], [0, 1, 0]]
            self.split_view.show_pair(("s", marked_page, updated_page), (job["marked_path"], marked_info), updated, matrix)
            self.split_view.caption.setText(
                f"SPLIT LINE · left of the line: MARKED page {marked_page + 1} · right: UPDATED page {updated_page + 1} · drag the line"
                if updated else f"MARKED PDF · page {marked_page + 1} · no matching updated sheet")
        else:
            self.marked_view.show_page(("m", marked_page), job["marked_path"], marked_info, True)
            if updated:
                self.updated_view.show_page(("u", updated_page), *updated, False)
                self.updated_view.caption.setText(f"UPDATED PDF · page {updated_page + 1}")
            else:
                self.updated_view.clear_page()
                self.updated_view.caption.setText("UPDATED PDF · no matching sheet")
            self.marked_view.caption.setText(f"MARKED PDF · page {marked_page + 1}")
        self.pages_shown = (marked_page, updated_page, pair_index)
        self.page_strip.set_current(marked_page)   # the Pages panel follows (no click signal, so no loop)
        self.draw_boxes()

    def current_pages(self):
        """(marked page, updated page) on screen, or None. Since the Pages panel (9 Dec 2026) these are the pages shown,
        not the selected item's: a page opened from the panel has no selection."""
        return self.pages_shown[:2] if self.pages_shown else None

    # ---- Find bar (Ctrl+F, find.FindBar, 10 December 2026): both PDFs, PDF text ----
    def find_documents(self):
        if not self.job:
            return []
        from .find import search_job
        return [{"label": "Marked PDF", "job": search_job(f"{self.job['id']}-marked", self.job["marked_path"], self.job["marked_info"])},
                {"label": "Updated PDF", "job": search_job(f"{self.job['id']}-updated", self.job["updated_path"], self.job["updated_info"])}]

    def show_find(self, index, hit, page_hits):
        """A Marked match: that page with its updated sheet. An Updated match: the marked page paired with it; an updated
        page that no marked page pairs with is shown alone on the right (Side by side)."""
        self.clear_find()   # the last match may have been on the other sheet
        page, shown = hit["page"], self.current_pages() or (None, None)
        if shown[index] != page:
            marked = page if index == 0 else next((p["marked_page"] for p in self.job.get("pairs") or [] if p["updated_page"] == page), None)
            if marked is not None:
                self.browse_page(marked)
            else:
                if self.mode == "split":
                    self.set_mode("side")
                self.updated_view.show_page(("u", page), self.job["updated_path"], self.job["updated_info"][page], False)
                self.updated_view.caption.setText(f"UPDATED PDF · page {page + 1} · no marked page pairs with it")
                self.pages_shown = (self.pages_shown or (-1, -1, -1))[:1] + (page, -1)
        if self.mode == "split":
            view = self.split_view
            layer = (view.marked or view.canvas.layers[0]) if index == 0 else (view.canvas.layers[0] if view.marked else None)
        else:
            view = self.marked_view if index == 0 else self.updated_view
            layer = view.canvas.layers[0] if view.canvas.layers else None
        if layer is not None:
            view.canvas.show_marks(layer, [h["rect"] for h in page_hits if h.get("rect")], hit.get("rect"))

    def clear_find(self):
        for view in (self.marked_view, self.updated_view, self.split_view):
            view.canvas.clear_marks()

    def draw_boxes(self):
        pages = self.current_pages()
        marked, updated, marked_clouds, updated_clouds = [], [], [], []
        for request in self.requests:
            if pages and request.marked_page == pages[0] and request.marked_rect:
                marked.append((request.marked_rect, rgb(CHANGE_RGB[request.requested_change]), request.id == self.selected, False, request.id))
            if pages and request.updated_page == pages[1] and request.updated_page >= 0:
                if request.updated_rect:
                    updated.append((request.updated_rect, rgb(CHANGE_RGB[request.drawing_change]), request.id == self.selected,
                                    request.drawing_change == "UNCLASSIFIED", request.id))
                elif request.findings.get("mapped_rect"):
                    updated.append((request.findings["mapped_rect"], QColor("#868e96"), request.id == self.selected, True, request.id))
        if self.focus_only:   # every box but the selected one in grey; the selected one keeps its colour, drawn on top
            grey = QColor("#9aa0a6")
            marked = [(r, c if sel else grey, sel, dash, i) for r, c, sel, dash, i in marked]
            updated = [(r, c if sel else grey, sel, dash, i) for r, c, sel, dash, i in updated]
        for d in self.diffs if pages and self.show_diffs else []:
            if d["marked_page"] == pages[0]:   # one cloud per part of a large difference (7 December 2026)
                marked_clouds += [(r, d["id"] == self.selected, d["id"]) for r in differences.clouds(d, marked=True)]
            if d["updated_page"] == pages[1] and pages[1] >= 0:
                updated_clouds += [(r, d["id"] == self.selected, d["id"]) for r in differences.clouds(d)]
        self.focus_page()
        if self.mode == "split":
            # one sheet: the updated page's result boxes (the marked half already shows the client's own markups);
            # with no matching updated page, the request boxes on the marked page
            on_updated = bool(pages) and pages[1] >= 0
            self.split_view.set_boxes(updated if on_updated else marked)
            self.split_view.set_clouds(updated_clouds if on_updated else [])
            return
        self.marked_view.set_boxes(marked)
        self.updated_view.set_boxes(updated)
        self.marked_view.set_clouds(marked_clouds)
        self.updated_view.set_clouds(updated_clouds)

    def pick_box(self, view, point):
        """A click on a result box selects its request; elsewhere inside a difference cloud, that difference."""
        for item in list(reversed(view.boxes)) + list(reversed(view.clouds)):
            if item.boundingRect().contains(point):
                self.go_to(item.data(0))
                return

    def go_to(self, item_id):
        """Select a request or difference: through its row when the list shows it (the row lights up), else directly."""
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(Qt.UserRole) == item_id:
                self.table.selectRow(row)
                return
        self.table.blockSignals(True)   # no row left lit, so a click on the earlier row selects it again
        self.table.clearSelection()
        self.table.blockSignals(False)
        self.select(item_id)

    def step_difference(self, step):
        if not self.job:
            return
        if not self.diffs:
            self.shell.status_message.setText("No differences between the two PDFs." if "differences" in self.job else "The differences are still being found…")
            return
        self.clouds_on()
        ids = [d["id"] for d in self.diffs]
        index = (ids.index(self.selected) + step) % len(ids) if self.selected in ids else (0 if step > 0 else len(ids) - 1)
        self.go_to(ids[index])
        self.shell.status_message.setText(f"Difference {index + 1} of {len(ids)}")

    def set_focus_only(self, on):
        """Highlight selected tag only (panel check box and ribbon button, kept in step)."""
        self.focus_only = bool(on)
        for widget in (self.focus_box, getattr(self, "focus_action", None)):
            if widget is not None and widget.isChecked() != self.focus_only:
                widget.blockSignals(True)
                widget.setChecked(self.focus_only)
                widget.blockSignals(False)
        self.draw_boxes()

    def focus_page(self):
        """Highlight selected tag only, on the marked sheet: the client's own markups are part of the page picture, so the
        picture is drawn grey (PageLayer.set_grey: each picture greyed once and kept, no new render) and the selected
        request's area is laid over it in colour (a small sharp render of that box only)."""
        if self.mode == "split":
            layer = self.split_view.marked
            canvas = self.split_view.canvas
        else:
            canvas = self.marked_view.canvas
            layer = canvas.layers[0] if canvas.layers else None
        for view in (self.marked_view, self.split_view):   # a layer of the other view or of an earlier page loses it
            for other in view.canvas.layers:
                if other is not layer:
                    other.set_grey(False)
        if layer is not None:
            layer.set_grey(self.focus_only)
        request = self.request(self.selected) if self.focus_only and self.selected else None
        pages = self.current_pages()
        if not (layer is not None and request and request.marked_rect and pages and request.marked_page == pages[0]):
            self.clear_spot()
            return
        info = self.job["marked_info"][request.marked_page]
        x0, y0, x1, y1 = request.marked_rect
        box = (max(0, int(x0) - 6), max(0, int(y0) - 6), min(int(info["width"]), int(x1) + 7), min(int(info["height"]), int(y1) + 7))
        key = (id(layer), request.id, box)
        if key == self.spot_key and self.spot is not None:
            return
        self.clear_spot()
        self.spot_key = key
        if box[2] <= box[0] or box[3] <= box[1]:
            return
        density = min(8.0, 3000 / max(box[2] - box[0], box[3] - box[1]))
        path = self.job["marked_path"]

        def show(data):
            if self.spot_key != key or data is None:
                return
            item = QGraphicsPixmapItem(QPixmap.fromImage(image_from_png(data)))
            item.setTransformationMode(Qt.SmoothTransformation)
            item.setScale(1 / density)
            item.setPos(box[0], box[1])
            item.setTransform(layer.transform())   # Split line: the marked sheet's alignment
            item.setZValue(layer.zValue() + .5)    # over the grey page, under the result boxes
            if self.mode == "split" and layer.clip_x is not None:   # only where the marked half shows (left of the line)
                item.setVisible(layer.mapToScene(QRectF(*box[:2], box[2] - box[0], box[3] - box[1])).boundingRect().right() <= layer.clip_x)
            canvas.scene().addItem(item)
            self.spot = item
        run_async(engine.detail, path, info, box, density, True, False, done=show, failed=lambda _m: None)

    def clear_spot(self):
        if self.spot is not None and self.spot.scene() is not None:
            self.spot.scene().removeItem(self.spot)
        self.spot, self.spot_key = None, None

    def toggle_differences(self, on):
        self.show_diffs = on
        self.diff_toggle.setChecked(on)
        self.draw_boxes()

    def clouds_on(self):
        """Stepping through differences or listing them needs the clouds: turn them on (as if Show differences was clicked)."""
        if not self.show_diffs:
            self.toggle_differences(True)

    def mirror(self, source, target):
        if self.sync and not getattr(self, "_mirroring", False) and target.key:
            self._mirroring = True
            target.canvas.setTransform(source.canvas.transform())
            middle = lambda canvas: QPointF(canvas.viewport().width() / 2, canvas.viewport().height() / 2)
            centre = source.canvas.viewportTransform().inverted()[0].map(middle(source.canvas))
            off = middle(target.canvas) - target.canvas.viewportTransform().map(centre)   # exact: centerOn is a pixel out
            target.canvas.shift(off.x(), off.y())
            target.canvas.detail_timer.start()
            self._mirroring = False

    # ---- detail panel ----
    def render_detail(self):
        body = QWidget()
        column = QVBoxLayout(body)
        column.addWidget(QLabel("DETAIL", objectName="PanelTitle"))
        d = self.diff(self.selected)
        if d:
            self.difference_detail(column, d)
            swap_scroll_widget(self.detail, body)
            return
        request = self.request(self.selected)
        if not request:
            text = "Select a request to see what was asked, what was found and the verdict."
            if self.job and self.pages_shown:   # a page opened from the Pages panel
                count = sum(1 for r in self.requests if r.marked_page == self.pages_shown[0])
                text = (f"Marked page {self.pages_shown[0] + 1}: {count or 'no'} request{'s' if count != 1 else ''} on it. "
                        + ("Click a result box on the drawing, or a row in the list, to see what was asked, what was found and the verdict."
                           if count else "Choose another page in the Pages panel" + (", or a request in the list." if self.requests else ".")))
            column.addWidget(QLabel(text, objectName="Muted", wordWrap=True))
            column.addStretch(1)
            swap_scroll_widget(self.detail, body)
            return
        colour = rgb(STATUS_RGB[request.final_status]).name()
        badge = QLabel(f"{request.id} · {STATUS_LABELS[request.final_status]}")
        text = "#3b2f00" if request.final_status == "YELLOW" else "white"   # white on yellow could hardly be read (18 Dec 2026)
        badge.setStyleSheet(f"background:{colour}; color:{text}; padding:6px 10px; border-radius:5px; font-weight:600")
        column.addWidget(badge)
        if request.override_status:
            column.addWidget(QLabel(f"Machine verdict: {STATUS_LABELS[request.status]}. Overridden by {request.reviewer_name}: {request.override_reason}",
                                    objectName="Muted", wordWrap=True))
        info = QFormLayout()
        info.addRow("Request", QLabel(request.kind.replace("_", " ")))
        info.addRow("Requested", QLabel(request.interpreted or request.comment_text or "—", wordWrap=True))
        info.addRow("Found", QLabel(request.found or "—", wordWrap=True))
        info.addRow("Verdict", QLabel(request.explanation or request.evidence or request.reason or "—", wordWrap=True))
        info.addRow("Change", QLabel(CHANGE_LABELS[request.drawing_change]))
        here = [d["id"] for d in self.diffs if d["updated_page"] == request.updated_page >= 0 and
                differences.overlaps(d, request.updated_rect or request.findings.get("mapped_rect"))]
        info.addRow("Differences here", QLabel(", ".join(here) if here else "none (the drawing did not change here)", wordWrap=True))
        column.addLayout(info)
        crops = QHBoxLayout()
        for name, side in ((request.crop_marked, "Marked PDF (client comment)"), (request.crop_updated, "Updated PDF (same place)")):
            path = GENERATED / self.job["id"] / name if name else None   # name is "crops/R003_marked.png" (an extra "crops" hid them until 8 Dec 2026)
            if path and path.exists():
                label, ratio = QLabel(toolTip=side), self.devicePixelRatioF()
                width = max(110, min(190, (self.detail.viewport().width() - 44) // 2))   # two fit the panel side by side
                picture = QPixmap(str(path)).scaledToWidth(round(width * ratio), Qt.SmoothTransformation)
                picture.setDevicePixelRatio(ratio)   # sharp at 125 / 150 % Windows scaling (it was stretched there)
                label.setPixmap(picture)
                crops.addWidget(label)
        column.addLayout(crops)
        edit = QGroupBox("Correct the reading")
        eform = QFormLayout(edit)
        original, requested = QLineEdit(request.original_value), QLineEdit(request.requested_value)
        transcription = QPlainTextEdit(request.transcription)
        transcription.setFixedHeight(54)
        eform.addRow("Original tag/value", original)
        eform.addRow("Requested tag/value", requested)
        eform.addRow("Transcription", transcription)
        rerun = QPushButton("Re-check this request")
        rerun.clicked.connect(lambda: self.act(review.rerun, self.job["id"], request.id,
                                               {k: v for k, v in (("original_value", original.text()), ("requested_value", requested.text()),
                                                                  ("transcription", transcription.toPlainText())) if v}))
        eform.addRow(rerun)
        column.addWidget(edit)
        override = QGroupBox("Reviewer override")
        oform = QFormLayout(override)
        status = QComboBox()
        status.addItem("No override (machine verdict)", "")
        for key in STATUS_ORDER:
            status.addItem(STATUS_LABELS[key], key)
        status.setCurrentIndex(max(0, status.findData(request.override_status)))
        name = QLineEdit(request.reviewer_name or settings.value("author", ""))
        reason = QLineEdit(request.override_reason)
        oform.addRow("Result", status)
        oform.addRow("Reviewer", name)
        oform.addRow("Reason", reason)
        apply = QPushButton("Apply override")
        apply.clicked.connect(lambda: self.act(review.override, self.job["id"], request.id, status.currentData(), name.text().strip(), reason.text().strip()))
        oform.addRow(apply)
        column.addWidget(override)
        column.addStretch(1)
        swap_scroll_widget(self.detail, body)

    def difference_detail(self, column, d):
        """A difference cloud: what changed, how much ink, and which client comment (if any) covers it. Not a verdict."""
        badge = QLabel(f"{d['id']} · Difference ({differences.KINDS[d['kind']]})")
        badge.setStyleSheet(f"background:{rgb(DIFF_RGB).name()}; color:white; padding:6px 10px; border-radius:5px; font-weight:600")
        column.addWidget(badge)
        here = differences.requests_at(d, self.requests)
        info = QFormLayout()
        info.addRow("What changed", QLabel(differences.summary(d), wordWrap=True))
        if d.get("outside"):   # a markup round the sheet (21 Dec 2026): no ink was counted
            info.addRow("Where", QLabel("Outside the sheet", wordWrap=True))
        else:
            info.addRow("Changed ink", QLabel(f"{d['added']} px added, {d['removed']} px removed (1 px = 1 pt)", wordWrap=True))
        info.addRow("Sheets", QLabel(f"Marked page {d['marked_page'] + 1} · updated page {d['updated_page'] + 1}"))
        info.addRow("Client comment", QLabel(", ".join(here) if here else "None: nobody commented on this change", wordWrap=True))
        column.addLayout(info)
        for request_id in here:
            button = QPushButton(f"Open request {request_id}")
            button.clicked.connect(lambda _=False, r=request_id: self.go_to(r))
            column.addWidget(button)
        column.addWidget(QLabel(
            "Found by comparing the markups round the sheet of both PDFs (pictures, callouts, arrows): their type, look and "
            "place, matched through the sheets' alignment. It shows what changed there, not whether the change was wanted."
            if d.get("outside") else
            "Found by comparing the two clean drawings over the whole sheet, client markups left out (as the "
            "Difference clouds of Bluebeam's Compare Documents). It shows that the drawing changed here, not "
            "whether the change was wanted.", objectName="Muted", wordWrap=True))
        column.addStretch(1)

    def act(self, function, *args):
        self.shell.busy("Working…")

        def done(_result):
            self.shell.busy("")
            self.reload()
            self.draw_boxes()
            self.render_detail()
        run_async(function, *args, done=done, failed=lambda message: (self.shell.busy(""), QMessageBox.warning(self, "Markup Comparison", message)))

    def merge(self):
        ids = [i for i in self.chosen() if self.request(i)]   # difference rows cannot be merged
        if len(ids) < 2:
            QMessageBox.information(self, "Merge", "Select two or more requests (Ctrl+click) from the same marked page.")
            return
        self.act(review.merge, self.job["id"], ids)

    def choose_statuses(self):
        """Excel report (14 Dec 2026): tick the results to list (Verified resolved, Verified unresolved, Needs human review,
        Unreadable). The last choice is remembered. Returns the chosen keys, or None when cancelled."""
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout
        dialog = QDialog(self)
        dialog.setWindowTitle("Excel report")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Which results should the Requests sheet list?\nThe Summary sheet still counts all of them."))
        last = settings.value("report_statuses", "") or ",".join(STATUS_ORDER)
        boxes = {}
        for key in STATUS_ORDER:
            count = sum(1 for r in self.requests if r.final_status == key)
            boxes[key] = QCheckBox(f"{STATUS_LABELS[key]}  ({count})")
            boxes[key].setChecked(key in last.split(","))
            layout.addWidget(boxes[key])
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Export…")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        follow = lambda: buttons.button(QDialogButtonBox.Ok).setEnabled(any(b.isChecked() for b in boxes.values()))
        for box in boxes.values():
            box.toggled.connect(follow)
        follow()
        try:
            if dialog.exec() != QDialog.Accepted:
                return None
            chosen = [key for key, box in boxes.items() if box.isChecked()]
        finally:
            dialog.deleteLater()
        settings.setValue("report_statuses", ",".join(chosen))
        return chosen

    def export(self, kind, path=None, statuses=None):
        """statuses: the results the Excel report lists (asked when not given)."""
        if not self.job:
            return
        if kind == "xlsx" and statuses is None:
            statuses = self.choose_statuses()
            if statuses is None:
                return
        names = {"annotated": ("updated_annotated.pdf", "PDF (*.pdf)"), "xlsx": ("review_report.xlsx", "Excel workbook (*.xlsx)"),
                 "pdf": ("review_report.pdf", "PDF (*.pdf)"), "csv": ("review_report.csv", "CSV file (*.csv)")}
        default, pattern = names[kind]
        builder = {"annotated": build_annotated_pdf, "xlsx": lambda job, reqs, target: build_xlsx(job, reqs, target, statuses),
                   "pdf": build_pdf, "csv": build_csv}[kind]
        job = self.job

        def saved(target):
            if kind == "annotated":
                settings.setValue(f"saved_annotated/{job['id']}", target)
            self.shell.status_message.setText(f"Saved {target}")
        # built straight into this save's own temporary file (9 Dec 2026): two exports at once used to write the same
        # review_report file in the job folder together, and could copy a mixed-up file to your folder
        preview.save_file(self, lambda target: builder(job, db.list_requests(job["id"]), target),
                          path or Path(settings.value("last_dir", "")) / default, pattern, "Save", saved, target=path,
                          busy=lambda on: self.shell.busy("Building…" if on else ""),
                          failed=lambda message: QMessageBox.warning(self, "Export", message))
