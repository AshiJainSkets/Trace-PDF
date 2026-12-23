"""Review & Takeoff: markups, scales, quantity takeoff and the Markups list, drawn natively with QPainter.

Data is the same takeoff job JSON as before (tool: takeoff). Every change is validated and calculated by
backend/app/core/takeoff.py before it is stored, so quantities shown after a save are the engine's values.
"""
import copy
import getpass
import html
import json
import re
import time
import uuid
from math import atan2, ceil, cos, floor, sin
from pathlib import Path

from PySide6.QtCore import QLineF, QPointF, QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QFontMetricsF, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
                           QShortcut, QTransform)
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import (QApplication, QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGraphicsItem, QGridLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSlider, QSplitter, QStackedWidget, QTabBar, QTableWidget, QTableWidgetItem,
                               QTabWidget, QToolButton, QVBoxLayout, QWidget)

from app.core import aec, rendering, symbols, takeoff

from . import BATCH_LINK, COLLABORATION, engine, geometry as G, preview
from .canvas import (LAYOUTS, POINTER_SIZES, PageLayer, PdfCanvas, layout_pages, page_rect, pointer_pixmap, pointer_size,
                     work_box)
from .review_extras import (MIME, PageLabelDialog, SheetIndexDialog, PagesDialog, SearchPanel, ToolChest, WatermarkDialog, new_id, paint_symbol,
                            place_template)
from .widgets import (PageStrip, PaperSize, confirm_delete, current_theme, icon, image_from_png, make_action, page_actions,
                      run_async, swap_scroll_widget, tooltip)

# label, colour, fill, opacity, measure, closed, font
KINDS = {
    "length": ("Length", "#e8590c", None, .2, True, False, 10), "polylength": ("Polylength", "#e8590c", None, .2, True, False, 10),
    "area": ("Area", "#1971c2", "#1971c2", .22, True, True, 10), "perimeter": ("Perimeter", "#2f9e44", None, .2, True, True, 10),
    "volume": ("Volume", "#7048e8", "#7048e8", .22, True, True, 10), "count": ("Count", "#c2255c", None, .2, True, False, 10),
    "dimension": ("Dimension", "#e8590c", None, .2, True, False, 10), "angular": ("Angle", "#0c8599", None, .2, True, False, 10),
    "radius": ("Radius", "#0c8599", None, .2, True, False, 10), "diameter": ("Diameter", "#0c8599", None, .2, True, False, 10),
    "coordinate": ("Spot", "#0c8599", None, .2, True, False, 10), "label": ("Text", "#e03131", None, .2, False, False, 12),
    "leader": ("Callout", "#e03131", None, .2, False, False, 12), "cloud": ("Cloud", "#e03131", None, .2, False, True, 10),
    "rectangle": ("Rectangle", "#e03131", None, .2, False, True, 10), "ellipse": ("Ellipse", "#e03131", None, .2, False, True, 10),
    "polygon": ("Polygon", "#e03131", None, .2, False, True, 10), "polyline": ("Polyline", "#e03131", None, .2, False, False, 10),
    "arrow": ("Arrow", "#e03131", None, .2, False, False, 10), "highlight": ("Highlight", "#fab005", "#fab005", .38, False, True, 10),
    "link": ("Link", "#1c7ed6", "#1c7ed6", .08, False, True, 10), "stamp": ("Stamp", "#2f9e44", "#ffffff", .85, False, True, 14),
    "symbol": ("Symbol", "#1b2733", None, .2, False, True, 10), "snapshot": ("Snapshot", "#1c7ed6", None, .2, False, True, 10),
}
# kind saved, min/max points, scaled, box (two corners), text, ribbon icon, shortcut, hint
TOOLS = {
    "fill": dict(kind="area", min=1, max=1, scaled=True, icon="fill", key="D", label="Dynamic Fill",
                 hint="Click inside a room, or drag a box to fill every closed room in it. Each becomes an area named after its room."),
    # 16 Dec 2026: the separate Fill Area button (15 Dec) was removed: it gave the same markups as Dynamic Fill for a click and
    # for a box (same plan, same gap: identical areas, names, holes and stamps), so it was the same tool twice
    "labelpick": dict(min=2, max=2, box=True, icon="label", label="Page label box",
                      hint="Drag a box around the text to use in the page labels. Esc cancels."),
    # Edit Text (14 Dec 2026): point at a line of the sheet's own text, click, type the new words
    "edittext": dict(min=1, max=1, icon="text", label="Edit Text",
                     hint="Point at any text on the sheet: its line is outlined. Click it to type new words. Esc stops."),
    # Erase Content (14 Dec 2026): a dragged box as before, or clicked corners of any shape (a tilted box, an L ...)
    "erasepick": dict(min=3, icon="erase", label="Erase area",
                      hint="Drag a box around the content to erase, or click the corners of any shape (a tilted box, an L, a triangle). Click the first "
                           "point, press Enter or double-click to finish. Esc cancels."),
    "calibrate": dict(min=2, max=2, icon="calibrate", key="K", label="Calibrate", hint="Pick both ends of a dimension whose real length you know."),
    "length": dict(kind="length", min=2, max=2, scaled=True, icon="length", key="L", hint="Pick the start and end point."),
    "polylength": dict(kind="polylength", min=2, scaled=True, icon="polylength", key="P", hint="Pick points along the run. Enter, double-click or right-click finishes."),
    "area": dict(kind="area", min=3, scaled=True, icon="area", key="A", hint="Pick the corners. Click the first point or press Enter to close."),
    "perimeter": dict(kind="perimeter", min=3, scaled=True, icon="perimeter", key="R", hint="Pick the corners. Click the first point or press Enter to close."),
    "volume": dict(kind="volume", min=3, scaled=True, icon="volume", key="U", hint="Pick the footprint; set the depth in the Review & Takeoff ribbon (Volume / Fill)."),
    "count": dict(kind="count", min=1, icon="count", key="N", hint="Click each item. Enter or right-click finishes the group."),
    "dimension": dict(kind="dimension", min=2, max=2, scaled=True, icon="dimension", hint="Pick two points to dimension."),
    "angular": dict(kind="angular", min=3, max=3, icon="angle", hint="Pick the first arm, the vertex, then the second arm."),
    "radius": dict(kind="radius", min=2, max=2, scaled=True, icon="radius", hint="Pick the centre, then a point on the circle."),
    "diameter": dict(kind="diameter", min=2, max=2, scaled=True, icon="diameter", hint="Pick two opposite points on the circle."),
    "coordinate": dict(kind="coordinate", min=1, max=1, icon="spot", hint="Pick a spot to label its PDF coordinates."),
    "label": dict(kind="label", min=1, max=1, text=True, icon="text", key="T", hint="Click where the text goes, then type it."),
    "leader": dict(kind="leader", min=2, max=3, text=True, icon="callout", key="Q", hint="Pick the arrow tip, an optional bend, then the text position."),
    "cloud": dict(kind="cloud", min=2, max=2, box=True, icon="cloud", key="C", hint="Drag or pick opposite corners around the change."),
    "rectangle": dict(kind="rectangle", min=2, max=2, box=True, icon="rect", key="B", hint="Drag or pick opposite corners."),
    "ellipse": dict(kind="ellipse", min=2, max=2, box=True, icon="ellipse", key="E", hint="Drag or pick opposite corners of the bounding box."),
    "highlight": dict(kind="highlight", min=2, max=2, box=True, icon="highlight", key="I", hint="Drag across the area to highlight."),
    "polygon": dict(kind="polygon", min=3, icon="polygon", key="G", hint="Pick the corners. Click the first point or press Enter to close."),
    "line": dict(kind="polyline", min=2, max=2, icon="line", key="J", label="Line", hint="Pick the start and end point."),
    "polyline": dict(kind="polyline", min=2, icon="polyline", key="Y", hint="Pick points. Enter, double-click or right-click finishes."),
    "arrow": dict(kind="arrow", min=2, max=2, icon="arrow", key="W", hint="Pick the tail, then the tip."),
}
STAMP_GAP = 13   # pt from a Dynamic Fill number stamp's middle to the top of the area value under it (stamp 22 pt high)
SCALED = {"length", "polylength", "area", "perimeter", "volume", "dimension", "radius", "diameter"}
TEXT_KINDS = {"label", "leader"}
ADDITIVE = {"length", "polylength", "area", "perimeter", "volume", "count"}
STATUSES = ["Open", "In Review", "Resolved", "Rejected"]
STATUS_COLOURS = {"Open": "#e8590c", "In Review": "#1c7ed6", "Resolved": "#2f9e44", "Rejected": "#868e96"}
BOX_KINDS = {"rectangle", "cloud", "highlight", "ellipse", "scale-region", "link", "stamp", "symbol", "snapshot"}
RECT_HIT = {"link", "stamp", "symbol", "snapshot"}
KEEP_SHAPE = {"symbol", "snapshot"}   # a corner drag scales these evenly, so circles stay round and pictures undistorted
LINE_STYLES = {"solid": "Solid", "dashed": "Dashed", "dotted": "Dotted"}
DASH_PATTERN = {"dashed": [4, 2.5], "dotted": [0.01, 2]}   # in pen widths; the round caps make the dots round
NO_LINE_STYLE = {"label", "count", "highlight", "stamp", "symbol", "link", "coordinate", "snapshot"}   # outlines that are fixed
SNAPSHOT_IMAGES = {}   # snapshot id -> its picture (QImage), or None if its PDF is missing
SNAPSHOT_LEVELS = {}   # picture cacheKey -> [the picture, then halves of it]


def snapshot_level(picture, pixels):
    """The snapshot picture at most twice as wide as it is drawn (`pixels` wide). Qt shrinks a picture with one bilinear
    step, so a 3000 px picture drawn 300 px wide loses thin lines; halving it step by step keeps them."""
    levels = SNAPSHOT_LEVELS.setdefault(picture.cacheKey(), [picture])
    while levels[-1].width() > 2 * pixels and levels[-1].width() > 16:
        last = levels[-1]
        levels.append(last.scaled(last.width() // 2, max(1, last.height() // 2), Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
    return next((level for level in reversed(levels) if level.width() >= pixels), picture)
settings = QSettings("SKETS Studio", "Trace PDF")


def stroke(colour, width, line="solid"):
    """The pen of a markup's outline: solid, dashed or dotted."""
    pen = QPen(colour, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    if DASH_PATTERN.get(line):
        pen.setDashPattern(DASH_PATTERN[line])
    return pen


def line_style_box(current, changed):
    """Solid / Dashed / Dotted, each with a picture of the line (Properties › Appearance and the tool's defaults)."""
    from .widgets import colours
    box = QComboBox()
    box.setIconSize(QSize(44, 12))
    for key, text in LINE_STYLES.items():
        pixmap = QPixmap(44, 12)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(stroke(QColor(colours()["ink"]), 2, key))
        painter.drawLine(QPointF(4, 6), QPointF(40, 6))
        painter.end()
        box.addItem(QIcon(pixmap), text, key)
    box.setCurrentIndex(max(0, box.findData(current)))
    box.setToolTip("Solid, dashed or dotted outline")
    box.activated.connect(lambda _i: changed(box.currentData()))
    return box


def slider_row(value, low, high, step, live, commit, typed=False, decimals=2, suffix=""):
    """A slider with its value beside it (7 December 2026). `live(v)` runs while it is dragged, `commit(v)` on release
    or after a click / arrow-key step. typed=True puts a number box beside it (synced) instead of a plain label. The
    mouse wheel scrolls the panel, not the slider, so values do not change by accident."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    slider = QSlider(Qt.Horizontal, objectName="ValueSlider")
    slider.setRange(round(low / step), round(high / step))
    slider.setValue(round(value / step))
    slider.wheelEvent = lambda event: event.ignore()
    later = lambda v: QTimer.singleShot(0, lambda: commit(v))   # after the signal: commit may rebuild the panel
    if typed:
        shown = QDoubleSpinBox(decimals=decimals, minimum=low, maximum=high, singleStep=step, value=value, keyboardTracking=False)
        shown.setFixedWidth(72)

        def typed_in():
            slider.blockSignals(True)
            slider.setValue(round(shown.value() / step))
            slider.blockSignals(False)
            later(shown.value())
        shown.editingFinished.connect(typed_in)
        show = lambda n: (shown.blockSignals(True), shown.setValue(n * step), shown.blockSignals(False))
    else:
        shown = QLabel(minimumWidth=54)
        show = lambda n: shown.setText(f"{n * step:.{decimals}f}{suffix}")
        show(slider.value())

    def moved(n):
        show(n)
        live(round(n * step, 4))
        if not slider.isSliderDown():
            later(round(n * step, 4))
    slider.valueChanged.connect(moved)
    slider.sliderReleased.connect(lambda: later(round(slider.value() * step, 4)))
    layout.addWidget(slider, 1)
    layout.addWidget(shown)
    return row


def pointer_preview(size):
    """Properties › Pointer size: the pointer over a corner of two drawing lines, as it looks on a sheet."""
    n = POINTER_SIZES[1] + 12
    picture = QPixmap(n, n)
    picture.fill(QColor("white"))
    painter = QPainter(picture)
    painter.setPen(QPen(QColor("#333333"), 1))
    painter.drawLine(n // 2, n // 2, n, n // 2)
    painter.drawLine(n // 2, n // 2, n // 2, n)
    cursor = pointer_pixmap(size)
    painter.drawPixmap((n - cursor.width()) // 2, (n - cursor.height()) // 2, cursor)
    painter.setPen(QPen(QColor("#c7ccd1"), 1))
    painter.drawRect(0, 0, n - 1, n - 1)
    painter.end()
    return picture


def label_of(kind):
    return KINDS.get(kind, (kind.title(),))[0]


def is_line(item):
    """The Line tool draws a 2-point polyline (TOOLS["line"]); such a markup is a Line wherever its type is shown."""
    return item["kind"] == "polyline" and len(item.get("points") or []) == 2


def list_colour(value):
    """A kind's colour made readable on the Markups list (10 Dec 2026): on the dark theme a dark colour (Symbol #1b2733)
    vanished, so it is lifted to the same hue at a light tone; on the light theme a very pale colour is darkened."""
    colour = QColor(value)
    hue, sat, light, _ = colour.getHsl()
    if current_theme["name"] == "dark" and light < 70:   # only the really dark ones; the usual kind colours read on both
        colour.setHsl(max(hue, 0), sat, 175)
    elif current_theme["name"] != "dark" and light > 200:
        colour.setHsl(max(hue, 0), sat, 110)
    return colour


def room_middle(polygon, holes=()):
    """The middle of a Dynamic Fill room, where its number stamp is centred (15 Dec 2026): with desks, the free spot nearest
    the middle where the number and value fit (aec.label_point); else the middle of its box, or its centroid when that is
    outside an L-shaped room."""
    if holes:
        return aec.label_point(polygon, holes)
    ring = [tuple(p) for p in polygon]
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    middle = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    if aec._inside(middle, ring):
        return middle
    area = cx = cy = 0.0
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
        cross = ax * by - bx * ay
        area, cx, cy = area + cross, cx + (ax + bx) * cross, cy + (ay + by) * cross
    centre = (cx / (3 * area), cy / (3 * area)) if abs(area) > 1e-6 else middle
    return centre if aec._inside(centre, ring) else middle


def type_of(item):
    """The Type shown for one markup: its kind's name, but "Line" for a 2-point polyline (9 December 2026: a Line
    showed as Polyline in the Markups list)."""
    if item.get("erasure"):
        return "Erasure"
    return "Line" if is_line(item) else label_of(item["kind"])


def style_of(item):
    label, colour, fill, opacity, measure, closed, font = KINDS.get(item["kind"], ("", "#e03131", None, .2, False, False, 10))
    style = {k: v for k, v in (item.get("style") or {}).items() if v is not None}  # saved styles carry None for "default"
    return {"color": style.get("color") or colour, "fill": style.get("fill") or fill,
            "width": style.get("width") or (0 if item["kind"] == "highlight" else 1.5),
            "opacity": style.get("opacity", opacity), "font": style.get("font") or font, "line": style.get("line") or "solid"}


def is_closed(item):
    return item["kind"] == "scale-region" or KINDS.get(item["kind"], (0, 0, 0, 0, 0, False))[5]


def outline(item):
    p = item["points"]
    if len(p) < 2:
        return list(p)
    if item["kind"] in BOX_KINDS:
        (x0, y0), (x1, y1) = p[:2]
        if item.get("angle"):   # a turned snapshot
            return aec.box_corners(p, item["angle"])
        if item["kind"] == "ellipse":
            return [((x0 + x1) / 2 + (x1 - x0) * cos(i * 3.14159265 / 24) / 2,
                     (y0 + y1) / 2 + (y1 - y0) * sin(i * 3.14159265 / 24) / 2) for i in range(48)]
        l, r, t, b = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        return [(l, t), (r, t), (r, b), (l, b)]
    return [tuple(q) for q in p]


def pick_outline(item):
    """The outline a markup is picked and marked by: a text box's frame, the outline kept with a sticky note, pen strokes or
    odd-shaped cloud of another PDF program (it goes along when the markup is moved), else the markup's own outline."""
    if item.get("box"):
        x0, y0, x1, y1 = text_box(item)
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    native = item.get("native") or {}
    if native.get("hit"):
        dx, dy = (item["points"][0][i] - native["points"][0][i] for i in (0, 1))
        return [(x + dx, y + dy) for x, y in native["hit"]]
    return outline(item)


def text_box(item):
    """(x0, y0, x1, y1) of the frame of a text box or callout that came from another PDF program."""
    return tuple(item["points"][0][i % 2] + v for i, v in enumerate(item["box"]))


def fixed_shape(item):
    """A markup of another PDF program that has no equal here (sticky note icon, several pen strokes, odd-shaped cloud): it
    can be moved, deleted and answered, but not reshaped or restyled, so it never turns into something else."""
    return bool((item.get("native") or {}).get("hit"))


def box_handles(points, angle, px):
    """A snapshot's outer box on screen: its 4 corners, the middle of its top edge, and the rotate knob 24 screen pixels
    above that edge (it turns with the box)."""
    corners = aec.box_corners(points, angle or 0)
    (ax, ay), (bx, by) = corners[0], corners[1]
    top = ((ax + bx) / 2, (ay + by) / 2)
    a = (angle or 0) * 3.14159265 / 180
    return corners, top, (top[0] + 24 * px * sin(a), top[1] - 24 * px * cos(a))


def turned_angle(points, cursor, snap=15, within=2):
    """The rotate knob: the angle (clockwise from straight up) of the cursor about the box centre, in half degrees,
    pulled to the nearest 15 degrees when within 2 of it."""
    (x0, y0), (x1, y1) = points[:2]
    angle = atan2(cursor[0] - (x0 + x1) / 2, (y0 + y1) / 2 - cursor[1]) * 180 / 3.14159265
    nearest = round(angle / snap) * snap
    angle = nearest if abs(angle - nearest) <= within else round(angle * 2) / 2
    return round(angle % 360, 1) % 360


def turned_box(points, angle, handle, cursor, page):
    """A snapshot's box scaled evenly from the corner opposite `handle` (0-3: top-left, top-right, bottom-right,
    bottom-left of the turned box) towards the cursor. At least 4 pt; the box (before turning) stays on the page (its sheet
    and the markups round it, work_box)."""
    (x0, y0), (x1, y1) = points[:2]
    w0, h0 = abs(x1 - x0), abs(y1 - y0)
    fx, fy = aec.box_corners(points, angle)[(handle + 2) % 4]
    sx, sy = ((-1, -1), (1, -1), (1, 1), (-1, 1))[handle]
    a = angle * 3.14159265 / 180
    (ux, uy), (vx, vy) = (cos(a), sin(a)), (-sin(a), cos(a))
    du, dv = (cursor[0] - fx) * ux + (cursor[1] - fy) * uy, (cursor[0] - fx) * vx + (cursor[1] - fy) * vy
    s = max(sx * du / w0, sy * dv / h0, 4 / min(w0, h0))
    kx, ky = (sx * w0 * ux + sy * h0 * vx) / 2, (sx * w0 * uy + sy * h0 * vy) / 2   # centre = fixed corner + s * (kx, ky)
    low, high = 0.0, float("inf")
    bx0, by0, bx1, by1 = work_box(page)
    for const, coef in ((fx - bx0, kx - w0 / 2), (bx1 - fx, -(kx + w0 / 2)),
                        (fy - by0, ky - h0 / 2), (by1 - fy, -(ky + h0 / 2))):   # const + coef * s >= 0
        if coef < 0:
            high = min(high, const / -coef)
        elif coef > 0:
            low = max(low, -const / coef)
    s = min(max(s, low), high)   # s = 1 (the box as it is) always fits, so low <= 1 <= high
    cx, cy = fx + s * kx, fy + s * ky
    return [[round(cx - s * w0 / 2, 3), round(cy - s * h0 / 2, 3)], [round(cx + s * w0 / 2, 3), round(cy + s * h0 / 2, 3)]]


# ---- painting -------------------------------------------------------------------------------------------------
def text_path(text, size):
    font = QFont("Segoe UI")
    font.setPixelSize(100)
    font.setWeight(QFont.DemiBold)
    path = QPainterPath()
    for row, line in enumerate(text.split("\n")):
        path.addText(0, row * 120, font, line or " ")
    return QTransform.fromScale(size / 100, size / 100).map(path)


def draw_text(painter, text, x, y, size, colour, centre=True, halo=True):
    path = text_path(text, size)
    box = path.boundingRect()
    dx = x - (box.center().x() if centre else box.left())
    dy = y - (box.center().y() if centre else box.top())
    path.translate(dx, dy)
    if halo:
        painter.strokePath(path, QPen(QColor("white"), size * .28, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.fillPath(path, QColor(colour))
    return path.boundingRect()


def cloud_path(points, bump):
    pts = list(points)
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1])) < 0:
        pts.reverse()
    path = QPainterPath(QPointF(*pts[0]))
    for a, b in zip(pts, pts[1:] + pts[:1]):
        n = max(1, round(G.dist(a, b) / bump))
        for j in range(1, n + 1):
            start = (a[0] + (b[0] - a[0]) * (j - 1) / n, a[1] + (b[1] - a[1]) * (j - 1) / n)
            end = (a[0] + (b[0] - a[0]) * j / n, a[1] + (b[1] - a[1]) * j / n)
            mid = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
            dx, dy = end[0] - start[0], end[1] - start[1]
            # control point pushed outwards (left normal on a clockwise screen loop)
            path.quadTo(QPointF(mid[0] + dy * .65, mid[1] - dx * .65), QPointF(*end))
    path.closeSubpath()
    return path


def arrow_head(painter, start, tip, size, colour):
    angle = atan2(tip[1] - start[1], tip[0] - start[0])
    wing = lambda offset: QPointF(tip[0] - size * cos(angle + offset), tip[1] - size * sin(angle + offset))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawPolygon(QPolygonF([QPointF(*tip), wing(.42), wing(-.42)]))


def paint_text_box(painter, item, style, min_width):
    """22 Dec 2026: a text box or callout that came from another PDF program and was changed here: its frame and background,
    the text wrapped inside it, the line and the arrow head. The saved PDF draws the same (aec._text_box_look)."""
    points, own, size = [tuple(p) for p in item["points"]], item.get("style") or {}, style["font"]
    colour, width = QColor(style["color"]), max(style["width"], min_width)
    font = QFont("Arial")
    font.setPixelSize(100)
    measure = QFontMetricsF(font).horizontalAdvance
    x0, y0, x1, y1 = text_box(item)
    pad = aec.BOX_PAD
    lines = aec.wrap_text(item.get("name") or "", x1 - x0 - 2 * pad, lambda t: measure(t) * size / 100)
    y1 = max(y1, y0 + 2 * pad + len(lines) * size * 1.15)
    painter.setBrush(Qt.NoBrush)
    if len(points) > 1:
        painter.setPen(stroke(colour, width, "solid"))
        painter.drawPolyline(QPolygonF([QPointF(*p) for p in points]))
        arrow_head(painter, points[-2], points[-1], max(6, width * 5), colour)
    painter.setPen(stroke(colour, max(own["width"], min_width), "solid") if own.get("width") else Qt.NoPen)
    painter.setBrush(QColor(own["fill"]) if own.get("fill") else Qt.NoBrush)
    painter.drawRect(QRectF(x0, y0, x1 - x0, y1 - y0))
    text = QPainterPath()
    for row, line in enumerate(lines):
        text.addText(0, (row * 1.15 + .9) * 100, font, line)
    painter.fillPath(QTransform(size / 100, 0, 0, size / 100, x0 + pad, y0 + pad).map(text), colour)


def paint_item(painter, item, units, min_width, value_text=None, draft=False, picture=None):
    """`picture`: a snapshot's QImage (kind "snapshot"); without it a placeholder box is drawn while it loads."""
    if item.get("erasure"):   # 16 Dec 2026: an Erase Content record leaves no mark on the page (Markups list only)
        return
    style = style_of(item)
    colour = QColor(style["color"])
    points = [tuple(p) for p in item["points"]]
    kind = item["kind"]
    width = max(style["width"], min_width)
    text = value_text if value_text is not None else G.format_quantity(item.get("value"), item.get("unit", ""), units)
    painter.setBrush(Qt.NoBrush)
    if kind == "count":
        r = max(5, style["font"] * .75)
        for index, (x, y) in enumerate(points):
            painter.setPen(QPen(QColor("white"), r * .18))
            painter.setBrush(colour)
            painter.drawEllipse(QPointF(x, y), r, r)
            draw_text(painter, str(index + 1), x, y, r * 1.05, "white", halo=False)
        return
    if item.get("box"):
        paint_text_box(painter, item, style, min_width)
        return
    if kind == "label":
        if points:
            draw_text(painter, item.get("name") or "Text", points[0][0], points[0][1], style["font"], style["color"], centre=False)
        return
    if kind == "coordinate":
        x, y = points[0]
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        painter.drawEllipse(QPointF(x, y), 2.5, 2.5)
        draw_text(painter, f"X {x:.1f}  Y {y:.1f} pt", x + 5, y - style["font"], style["font"], style["color"], centre=False)
        return
    if kind in ("stamp", "symbol", "link", "snapshot") and len(points) == 2:
        (x0, y0), (x1, y1) = points
        rect = QRectF(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
        if kind == "symbol":
            fill = None
            if style["fill"] and style["opacity"]:
                fill = QColor(style["fill"])
                fill.setAlphaF(style["opacity"])
            paint_symbol(painter, item.get("symbol"), rect, colour, max(width, min_width), item.get("text"), item.get("turn") or 0,
                         item.get("mirror"), fill)
        elif kind == "snapshot":
            painter.save()
            if item.get("angle"):   # turned about the box centre, clockwise (7 December 2026)
                painter.translate(rect.center())
                painter.rotate(item["angle"])
                painter.translate(-rect.center())
            if picture is not None and not picture.isNull():
                zoom = painter.deviceTransform()
                pixels = rect.width() * (zoom.m11() ** 2 + zoom.m12() ** 2) ** .5 * painter.device().devicePixelRatioF()
                painter.fillRect(rect, QColor("white"))   # covers what is under it, as in the saved PDF
                painter.drawImage(rect, snapshot_level(picture, pixels))
            else:
                painter.setPen(QPen(colour, max(1.0, min_width), Qt.DashLine))
                painter.setBrush(QColor(255, 255, 255, 220))
                painter.drawRect(rect)
                draw_text(painter, "Snapshot", rect.center().x(), rect.center().y(), min(12, rect.height() * .3), style["color"], halo=False)
            painter.restore()
        elif kind == "stamp":
            fill = QColor("white")
            fill.setAlphaF(.85)
            painter.setPen(QPen(colour, max(2.0, min_width)))
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, rect.height() * .15, rect.height() * .15)
            size = min(rect.height() * .45, rect.width() / max(4, len(item.get("name") or "")) * 1.6)
            draw_text(painter, item.get("name") or "", rect.center().x(), rect.center().y(), size, style["color"], halo=False)
        else:
            fill = QColor(colour)
            fill.setAlphaF(.08)
            painter.setPen(QPen(colour, max(1.0, min_width), Qt.DashLine))
            painter.setBrush(fill)
            painter.drawRect(rect)
        return
    shape = outline(item)
    if len(shape) < 2:
        if points:
            painter.setPen(Qt.NoPen)
            painter.setBrush(colour)
            painter.drawEllipse(QPointF(*points[0]), 2, 2)
        return
    closed = is_closed(item) and len(shape) > 2
    pen = QPen(colour, width, Qt.DashLine, Qt.RoundCap, Qt.RoundJoin) if draft else stroke(colour, width, style["line"])
    if kind == "scale-region":
        pen = QPen(QColor("#9b5400"), max(1, min_width), Qt.DashLine)
    painter.setPen(Qt.NoPen if kind == "highlight" else pen)
    if closed and style["fill"] and kind != "scale-region":
        fill = QColor(style["fill"])
        fill.setAlphaF(style["opacity"])
        painter.setBrush(fill)
        if kind == "highlight":
            painter.setCompositionMode(QPainter.CompositionMode_Multiply)
    if kind == "cloud" and len(shape) > 2:
        painter.drawPath(cloud_path(shape, max(10, width * 8)))
    elif closed and item.get("holes"):   # Dynamic Fill (15 Dec 2026): islands such as desks are cut out of the area
        path = QPainterPath()
        path.setFillRule(Qt.OddEvenFill)
        for ring in [shape, *item["holes"]]:
            path.addPolygon(QPolygonF([QPointF(*p) for p in ring]))
            path.closeSubpath()
        painter.drawPath(path)
    elif closed:
        painter.drawPolygon(QPolygonF([QPointF(*p) for p in shape]))
    else:
        painter.drawPolyline(QPolygonF([QPointF(*p) for p in shape]))
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    head = max(6, width * 5)
    if kind in ("arrow", "leader") and len(points) > 1:
        arrow_head(painter, points[-2], points[-1], head, colour)
    if kind == "dimension" and len(points) == 2:
        arrow_head(painter, points[0], points[1], head, colour)
        arrow_head(painter, points[1], points[0], head, colour)
    if kind == "leader" and not draft:
        draw_text(painter, item.get("name") or "Callout", points[0][0], points[0][1] - style["font"] * 1.2, style["font"], style["color"], centre=False)
    if kind == "angular" and len(points) == 3:
        a, v, b = points
        r = min(G.dist(a, v), G.dist(b, v)) * .3
        start = atan2(-(a[1] - v[1]), a[0] - v[0]) * 180 / 3.14159265
        span = atan2(-(b[1] - v[1]), b[0] - v[0]) * 180 / 3.14159265 - start
        span = (span + 540) % 360 - 180
        painter.setPen(stroke(colour, width, style["line"]))
        painter.setBrush(Qt.NoBrush)
        painter.drawArc(QRectF(v[0] - r, v[1] - r, 2 * r, 2 * r), int(start * 16), int(span * 16))
    if text and KINDS.get(kind, (0, 0, 0, 0, False))[4]:
        if kind == "angular":
            anchor = points[1]
        elif closed:
            anchor = aec.label_point(points, item.get("holes")) if item.get("holes") else G.centroid(points)
            if item.get("stamped"):   # its number stamp is centred in the room (Dynamic Fill): the value goes just under it
                anchor = room_middle(points, item.get("holes"))
                anchor = (anchor[0], anchor[1] + STAMP_GAP + style["font"] * .6)
            anchor = aec.value_point(item, style["font"]) or anchor   # 18 Dec 2026: under the room's printed name, not on it
        else:
            best, anchor = -1, points[0]
            for a, b in zip(points, points[1:]):
                if G.dist(a, b) >= best:
                    best, anchor = G.dist(a, b), ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            anchor = (anchor[0], anchor[1] - style["font"] * .8)
        draw_text(painter, text, anchor[0], anchor[1], style["font"], style["color"])


class MarkupLayer(QGraphicsItem):
    """The markups of the current page; with `page`, those of that page, drawn on its picture (`parent`) while another
    page is the current one in a continuous or facing layout."""

    def __init__(self, tool, page=None, parent=None):
        super().__init__(parent)
        self.tool, self.page = tool, page
        # 18 Dec 2026: a page layer keeps its page's size from when it was made. Qt files every item by its bounding rect and
        # asks again when the item leaves the scene; after a page was deleted (or the set got shorter) the old number pointed
        # past the end of the new page list (IndexError, then a crash in Qt's index)
        self.size = None if page is None else dict(tool.job["pages"][page])

    def boundingRect(self):
        page = self.tool.page_info() if self.page is None else self.size
        if not page:
            return QRectF()
        x0, y0, x1, y1 = work_box(page)   # markups may sit round the sheet (21 Dec 2026)
        return QRectF(x0 - 200, y0 - 200, x1 - x0 + 400, y1 - y0 + 400)

    def paint(self, painter, option, widget=None):
        tool = self.tool
        if not tool.job:
            return
        scale = painter.worldTransform().m11() or 1
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        for scale_record in tool.page_scales(self.page):
            if scale_record.get("region"):
                paint_item(painter, {"kind": "scale-region", "points": scale_record["region"]}, tool.units, 1.2 / scale)
        in_pdf = tool.natives()[0]
        for item in tool.page_items(self.page):
            if tool.paint_ghost(painter, item):
                continue
            shown, value = item, None
            if tool.drag and tool.drag.get("id") == item["id"] and tool.drag.get("preview"):
                shown = {**item, "points": tool.drag["preview"], "angle": tool.drag.get("angle", item.get("angle"))}
                value = tool.preview_text(shown)
            if tool.live_style and tool.live_style[0] == item["id"]:   # Line width slider being dragged
                shown = {**shown, "style": {**(shown.get("style") or {}), **tool.live_style[1]}}
            if item["id"] in in_pdf and (shown is item or takeoff.native_offset(shown, tool.job["pages"][item["page"]]) is not None):
                continue   # 22 Dec 2026: a markup of another PDF program: the page picture shows it with its own look
            picture = tool.snapshot_image(item) if item["kind"] == "snapshot" else None
            paint_item(painter, shown, tool.units, 1.2 / scale, value, picture=picture)


class LiveLayer(QGraphicsItem):
    """Rubber band, draft vertices, selection handles and the snap glyph (screen-sized)."""

    def __init__(self, tool):
        super().__init__()
        self.tool = tool
        self.setZValue(10)

    def boundingRect(self):
        page = self.tool.page_info()
        if not page:
            return QRectF()
        x0, y0, x1, y1 = work_box(page)
        return QRectF(x0 - 500, y0 - 500, x1 - x0 + 1000, y1 - y0 + 1000)

    def paint(self, painter, option, widget=None):
        tool = self.tool
        scale = painter.worldTransform().m11() or 1
        px = 1 / scale
        painter.setRenderHint(QPainter.Antialiasing)
        draft = tool.draft_item()
        if draft:
            scale_record = tool.scale_for(draft["points"]) if draft["kind"] in SCALED else None
            value, unit = G.quantity(draft["kind"], draft["points"], scale_record, tool.depth_metres())
            paint_item(painter, draft, tool.units, 1.6 * px, G.format_quantity(value, unit, tool.units) if unit else "", draft=True)
            painter.setPen(QPen(QColor("#1c7ed6"), 1.2 * px))
            painter.setBrush(QColor("white"))
            for x, y in tool.draft:
                painter.drawRect(QRectF(x - 3 * px, y - 3 * px, 6 * px, 6 * px))
        if tool.tool == "edittext":   # the line of text under the pointer, ready to click
            line = tool.text_line_at(tool.cursor)
            if line:
                x0, y0, x1, y1 = line["rect"]
                painter.setPen(QPen(QColor("#1c7ed6"), 1.5 * px))
                hover = QColor("#1c7ed6")
                hover.setAlphaF(.12)
                painter.setBrush(hover)
                painter.drawRect(QRectF(x0 - 2 * px, y0 - 2 * px, x1 - x0 + 4 * px, y1 - y0 + 4 * px))
        selected = tool.item(tool.selected)
        if selected and selected["page"] == tool.page and tool.tool == "select" and not selected.get("erasure"):   # no box for an erase record
            dragging = tool.drag and tool.drag.get("id") == selected["id"] and tool.drag.get("preview")
            points = tool.drag["preview"] if dragging else selected["points"]
            angle = tool.drag.get("angle", selected.get("angle")) if dragging else selected.get("angle")
            shape = pick_outline({**selected, "points": points, "angle": angle})
            pen = QPen(QColor("#1c7ed6"), 1.5 * px, Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            if len(shape) > 1:
                polygon = QPolygonF([QPointF(*p) for p in shape])
                framed = is_closed(selected) or selected.get("box") or fixed_shape(selected)
                painter.drawPolygon(polygon) if framed and len(shape) > 2 else painter.drawPolyline(polygon)
            if selected.get("box") and len(points) > 1:   # a callout's line
                painter.drawPolyline(QPolygonF([QPointF(*p) for p in points]))
            if fixed_shape(selected):
                points = []   # moved as a whole: no corner handles
            painter.setPen(QPen(QColor("#1c7ed6"), 1.2 * px))
            if selected["kind"] == "snapshot":   # its outer box: 4 corner handles and a round rotate handle above it
                corners, top, knob = box_handles(points, angle, px)
                painter.drawLine(QPointF(*top), QPointF(*knob))
                painter.setBrush(QColor("white"))
                painter.drawEllipse(QPointF(*knob), 5 * px, 5 * px)
                points = corners
            painter.setBrush(QColor("white"))
            for x, y in points:
                painter.drawRect(QRectF(x - 4 * px, y - 4 * px, 8 * px, 8 * px))
        if tool.snap:
            (x, y), name = tool.snap
            r = 4 * px   # small and thin, so it does not hide the corner it marks; the dot is the exact point
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#00b84a"))
            painter.drawEllipse(QPointF(x, y), 1.2 * px, 1.2 * px)
            painter.setPen(QPen(QColor("#00b84a"), 1.2 * px))
            painter.setBrush(Qt.NoBrush)
            if name == "Midpoint":
                painter.drawPolygon(QPolygonF([QPointF(x, y - r), QPointF(x + r, y + r * .8), QPointF(x - r, y + r * .8)]))
            elif name == "Center":
                painter.drawEllipse(QPointF(x, y), r, r)
            elif name == "Intersection":
                painter.drawLine(QPointF(x - r, y - r), QPointF(x + r, y + r))
                painter.drawLine(QPointF(x + r, y - r), QPointF(x - r, y + r))
            else:
                painter.drawRect(QRectF(x - r, y - r, 2 * r, 2 * r))


# ---- scale dialog ---------------------------------------------------------------------------------------------
class ScaleDialog(QDialog):
    def __init__(self, parent, points=None, region=False, message=""):
        super().__init__(parent)
        self.setWindowTitle("Calibrate" if points else "Scale for this region" if region else "Set scale")
        self.points = points
        form = QFormLayout(self)
        if message:
            note = QLabel(message, objectName="Muted", wordWrap=True)
            form.addRow(note)
        if points:
            form.addRow(QLabel(f"Picked span: {G.dist(*points):.1f} pt on the sheet.", objectName="Muted"))
            row = QHBoxLayout()
            self.distance = QDoubleSpinBox(decimals=4, maximum=1_000_000, minimum=0)
            self.unit = QComboBox()
            self.unit.addItems(["m", "mm", "cm", "ft", "in"])
            row.addWidget(self.distance, 1)
            row.addWidget(self.unit)
            form.addRow("Real distance", row)
        else:
            self.preset = QComboBox()
            self.preset.addItem("Choose a drawing scale…", None)
            for group, items in G.PRESET_SCALES:
                self.preset.addItem(f"— {group} —", None)
                self.preset.model().item(self.preset.count() - 1).setEnabled(False)
                for label, ratio in items:
                    self.preset.addItem(label, ratio)
            self.custom = QLineEdit(placeholderText="Custom, e.g. 1:75 or 3/16\" = 1'-0\"")
            # 16 Dec 2026 (interface audit): the box was 165 px and cut the example off; it is now as wide as its own hint
            self.custom.setMinimumWidth(self.custom.fontMetrics().horizontalAdvance(self.custom.placeholderText()) + 28)
            self.custom.setToolTip("Any ratio (1:75) or architectural scale (3/16\" = 1'-0\"), if it is not in the list")
            form.addRow("Drawing scale", self.preset)
            form.addRow("or type", self.custom)
            self.preset.currentIndexChanged.connect(lambda: self.preset.currentData() and self.name.setText(self.preset.currentText()))
            self.custom.textChanged.connect(lambda text: self.name.setText(text.strip()))
        self.name = QLineEdit()
        form.addRow("Name", self.name)
        self.apply = QComboBox()
        self.apply.addItems(["This page", "All pages"])
        if not region:
            form.addRow("Apply to", self.apply)
        self.error = QLabel(objectName="Muted", wordWrap=True)
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Apply scale")
        buttons.accepted.connect(self.check)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def check(self):
        if self.result_value():
            self.accept()
        else:
            self.error.setText("Enter the real distance." if self.points else "Choose a drawing scale or type one such as 1:50.")

    def result_value(self):
        if self.points:
            return ("distance", self.distance.value(), self.unit.currentText()) if self.distance.value() > 0 else None
        ratio = self.preset.currentData() or G.parse_ratio(self.custom.text())
        return ("ratio", ratio) if ratio else None


SLIP_KEYS = ("path", "pages", "items", "scales", "slip_revision", "page_labels", "slip_log")   # what aec.slip_sheet changes on the drawing


class SlipOptionsDialog(QDialog):
    """Batch Slip Sheet: what happens to the old sheets being replaced (after their new sheet, at the end, removed) and
    whether kept ones are stamped SUPERSEDED. The last choice is remembered."""
    PLACES = (("after", "Keep each old sheet right after its new sheet"),
              ("end", "Keep the old sheets at the end of the set"),
              ("remove", "Remove the old sheets (the set keeps only the revised sheets)"))

    def __init__(self, parent, files):
        super().__init__(parent)
        self.setWindowTitle("Batch Slip Sheet")
        column = QVBoxLayout(self)
        column.addWidget(QLabel(f"<b>{files} revised PDF{'s' if files != 1 else ''} chosen.</b> Each revised sheet is compared with the "
                                "sheet of the same drawing number. Only sheets whose drawing really changed are replaced, and your "
                                "markups move onto them; unchanged sheets stay as they are, and sheets new to the set are added.",
                                wordWrap=True))
        column.addWidget(QLabel("What should happen to the old sheets being replaced?"))
        current = settings.value("slip_old_sheets", "end")
        self.buttons = {}
        for key, text in self.PLACES:
            button = QRadioButton(text, checked=key == current)
            button.toggled.connect(self.sync)
            column.addWidget(button)
            self.buttons[key] = button
        if not any(b.isChecked() for b in self.buttons.values()):
            self.buttons["end"].setChecked(True)
        self.stamp = QCheckBox("Stamp the kept old sheets SUPERSEDED (red box across the sheet)",
                               checked=settings.value("slip_stamp", True, type=bool))
        column.addWidget(self.stamp)
        column.addWidget(QLabel("Kept old sheets also keep a copy of your markups. Your original PDF file is never changed.",
                                objectName="Muted", wordWrap=True))
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Replace sheets")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        column.addWidget(box)
        self.sync()

    def sync(self):
        self.stamp.setEnabled(not self.buttons["remove"].isChecked())

    def choice(self):
        place = next(key for key, button in self.buttons.items() if button.isChecked())
        return place, self.stamp.isChecked() and place != "remove"


# ---- the tool -------------------------------------------------------------------------------------------------
class TextBox(QLineEdit):
    """Edit Text's box on the sheet: every key goes to the box (Backspace, Delete, Enter are Review shortcuts too)."""

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancel()
            return
        super().keyPressEvent(event)


class ReviewTool(QWidget):
    title = "Review & Takeoff"

    def __init__(self, shell):
        super().__init__()
        self.shell = shell
        self.job, self._natives, self.ghost = None, (None, {}, {}), None   # _natives, ghost: see natives(), lift_native()
        self.page = 0
        self.tool = "select"
        self.draft, self.cursor, self.snap, self.snap_targets = [], None, None, []
        self.selected, self.drag, self.box_drag, self.live_style = None, None, None, None
        self.undo_stack, self.redo_stack, self.clipboard = [], [], None
        self.units = settings.value("units", "metric")
        self.snap_on = settings.value("snap", True, type=bool)
        self.snap_mask = int(settings.value("snap_mask", 63))
        self.ortho_on = False
        self.active_scale = {}
        self.pending_region = None
        self.resume_tool = None
        # page layout (user, 18 Dec 2026): the pages on screen {page: PageLayer} and where the current one starts
        self.page_layout = settings.value("page_layout", "single")
        self.page_layout = self.page_layout if self.page_layout in LAYOUTS else "single"
        self.page_layers, self.origin = {}, QPointF()
        self._build()

    # ---- layout ----
    def _build(self):
        self.canvas = PdfCanvas()
        self.canvas.setFocusPolicy(Qt.StrongFocus)
        self.markups = MarkupLayer(self)
        self.live = LiveLayer(self)
        # the canvas gives scene points; markups use the current page's own points (it may not start at 0, 0: layouts)
        self.canvas.pressed.connect(lambda p, e: self.on_press(self.local(p, pick=True), e))
        self.canvas.moved.connect(lambda p, e: self.on_move(self.local(p), e))
        self.canvas.released.connect(lambda p, e: self.on_release(self.local(p), e))
        self.canvas.double_clicked.connect(lambda p: self.on_double(self.local(p, pick=True)))
        self.canvas.view_changed.connect(self.view_moved)
        self.canvas.page_turn.connect(self.wheel_page)
        self.page_timer = QTimer(self, singleShot=True, interval=150, timeout=self.page_from_view)
        self.canvas.viewport().setAcceptDrops(True)
        self.template = None
        self.canvas.context.connect(lambda _p: self.draft and self.finish())
        self.canvas.zoomed.connect(lambda s: self.zoom_label.setText(f"{s * 100:.0f}%"))
        self.canvas.installEventFilter(self)
        self.canvas.viewport().installEventFilter(self)

        self.hud = QLabel(self.canvas.viewport(), objectName="Hud")
        self.hud.hide()
        self.banner = QLabel(self.canvas, objectName="Banner", wordWrap=True)
        self.banner.hide()
        self.banner_path = None   # the saved file that "Show in folder" opens
        self.banner.linkActivated.connect(lambda _link: self.banner_path and self.show_saved(self.banner_path))
        self.banner_timer = QTimer(self, singleShot=True, interval=5000, timeout=self.banner.hide)

        self.empty = QWidget()
        box = QVBoxLayout(self.empty)
        box.addStretch(1)
        hero = QLabel("Open a PDF drawing", objectName="Hero", alignment=Qt.AlignCenter)
        tip = QLabel("Choose a PDF or drop one here (up to 500 pages). Markups, scales and quantities are saved on this computer.",
                     objectName="Muted", alignment=Qt.AlignCenter, wordWrap=True)
        button = QPushButton("Open PDF…", objectName="Primary")
        button.clicked.connect(self.open_file)
        box.addWidget(hero)
        box.addWidget(tip)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button)
        row.addStretch(1)
        box.addLayout(row)
        box.addStretch(1)
        self.center = QStackedWidget()
        self.center.addWidget(self.empty)
        self.center.addWidget(self.canvas)

        self.pages = PageStrip(self.choose_page)
        self.props = QScrollArea(widgetResizable=True, objectName="Panel")
        self.props.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.props.setMinimumWidth(260)
        self.props.setMaximumWidth(360)

        self.dock = self._build_dock()
        horizontal = QSplitter(Qt.Horizontal)
        horizontal.addWidget(self.pages)
        horizontal.addWidget(self.center)
        self.chest = ToolChest(self)
        self.search_panel = SearchPanel(self)
        self.side_tabs = QTabWidget()
        self.side_tabs.addTab(self.props, "Properties")
        self.side_tabs.addTab(self.chest, "Tool Chest")
        self.side_tabs.addTab(self.search_panel, "Search")
        self.side_tabs.setMinimumWidth(280)
        self.side_tabs.setMaximumWidth(380)
        horizontal.addWidget(self.side_tabs)
        horizontal.setStretchFactor(1, 1)
        horizontal.setSizes([160, 1000, 280])
        vertical = QSplitter(Qt.Vertical)
        vertical.addWidget(horizontal)
        vertical.addWidget(self.dock)
        vertical.setStretchFactor(0, 1)
        vertical.setSizes([700, 210])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_doc_tabs())
        layout.addWidget(vertical)

        # status bar widgets (the shell shows them while this tool is active)
        self.coords = QLabel("X —  Y —")
        self.scale_combo = QComboBox(minimumWidth=150)
        self.scale_combo.activated.connect(self.on_scale_combo)
        self.units_combo = QComboBox()
        for key, (label, _) in G.UNIT_SYSTEMS.items():
            self.units_combo.addItem(label, key)
        self.units_combo.setCurrentIndex(max(0, self.units_combo.findData(self.units)))
        self.units_combo.currentIndexChanged.connect(self.on_units)
        self.snap_button = QToolButton(text="SNAP", checkable=True, checked=self.snap_on, objectName="Toggle", toolTip="Object snap (F3)")
        self.snap_button.toggled.connect(self.set_snap)
        self.ortho_button = QToolButton(text="ORTHO", checkable=True, objectName="Toggle", toolTip="Ortho lock (F8, or hold Shift)")
        self.ortho_button.toggled.connect(lambda on: setattr(self, "ortho_on", on))
        self.snap_info = QLabel()
        self.hint = QLabel()
        self.zoom_label = QLabel()
        self.save_label = QLabel()
        self.status_widgets = [self.coords, QLabel("Scale"), self.scale_combo, QLabel("Units"), self.units_combo,
                               self.snap_button, self.ortho_button, self.snap_info]
        # Page bar (user, 21 Dec 2026, from a Bluebeam picture): First / Previous / "1 of 3" / Next / Last, next to the zoom %.
        # Type a page number in the box and press Enter to go there. Keys: Home / End, Page Up / Page Down (as before).
        self.page_nav = QWidget(objectName="PageNav")
        nav = QHBoxLayout(self.page_nav)
        nav.setContentsMargins(0, 0, 8, 0)
        nav.setSpacing(2)
        # Fixed size: the status bar must not stretch the bar and spread the buttons apart (user, 21 Dec 2026).
        self.page_nav.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.nav_buttons = {}
        for entry in (("first", "First page", "Home", lambda: self.go_page(0)),
                      ("prev", "Previous page", "Page Up", lambda: self.step_page(-1)), "box",
                      ("next", "Next page", "Page Down", lambda: self.step_page(1)),
                      ("last", "Last page", "End", lambda: self.go_page(-1))):
            if entry == "box":
                self.page_box = QLineEdit(objectName="PageBox", alignment=Qt.AlignCenter)
                self.page_box.setFixedSize(72, 24)
                self.page_box.setToolTip(tooltip("Page", "The page on screen and how many there are. Type a page number and press "
                                                          "Enter to go to it"))
                self.page_box.returnPressed.connect(self.page_typed)
                self.page_box.editingFinished.connect(self.show_page_nav)   # left without Enter: back to "1 of 3"
                nav.addWidget(self.page_box)
                continue
            name, text, key, go = entry
            button = QToolButton(objectName="Quick", autoRaise=True)
            button.setIcon(icon("page_" + name if name in ("first", "last") else name, None, 16))
            button.setIconSize(QSize(16, 16))
            button.setFixedSize(24, 24)
            button.setToolTip(tooltip(text, None, key))
            button.clicked.connect(go)
            nav.addWidget(button)
            self.nav_buttons[name] = button
        self.paper = PaperSize()   # the page's paper size, "210 × 297 mm (ISO A4)" (user, 21 Dec 2026)
        self.show_page_nav()
        self.status_right = [self.hint, self.paper, self.page_nav, self.zoom_label, self.save_label]

        # Enter finishes a drawing only on the drawing (text boxes need Enter themselves); the other keys work anywhere in this
        # tool (text boxes claim Delete/Backspace for editing before a shortcut sees them). PySide6 ignores a context passed to
        # the QShortcut constructor, which silently made all of these window-wide: Enter never reached the Search or reply
        # boxes, and Delete / PgDown acted on this hidden tool while Overlay or Comparison was on screen. setContext() works.
        for owner, keys in ((self.canvas, (("Return", self.finish), ("Enter", self.finish))),
                            (self, (("Backspace", self.remove_last_point), ("Delete", self.delete_selected),
                                    ("PgDown", lambda: self.step_page(1)), ("PgUp", lambda: self.step_page(-1)),
                                    ("Home", lambda: self.go_page(0)), ("End", lambda: self.go_page(-1)),   # page bar, 21 Dec 2026
                                    ("Escape", self.escape), ("F3", lambda: self.snap_button.toggle()),
                                    ("F8", lambda: self.ortho_button.toggle())))):
            for key, function in keys:
                shortcut = QShortcut(QKeySequence(key), owner)
                shortcut.setContext(Qt.WidgetWithChildrenShortcut)
                shortcut.activated.connect(function)
        for key, step in (("Ctrl+Tab", 1), ("Ctrl+Shift+Tab", -1)):   # next / previous drawing tab
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda step=step: self.step_session(step))
        self.render_props()

    # ---- drawing tabs (sessions, 9 December 2026) ----
    # Every opened PDF gets its own tab above the drawing, so several drawings stay open at once. Each tab keeps how its
    # drawing was left: page, zoom and place, selection, active scale, undo and redo. Markups are saved as they are made,
    # so switching tabs never loses work. One ReviewTool shows the tab in front; the others are just their saved state.
    def _build_doc_tabs(self):
        self.sessions = []        # one dict per tab, in tab order: {"job": ..., and the state saved when it was left}
        self.session = -1         # index of the tab on screen
        self._tabs_quiet = False  # True while tabs are added or removed by code (currentChanged must not switch then)
        self.doc_tabs = QTabBar(objectName="DocTabs", movable=True, documentMode=True, expanding=False, drawBase=False,
                                usesScrollButtons=True, elideMode=Qt.ElideMiddle)
        self.doc_tabs.setIconSize(QSize(16, 16))
        self.doc_tabs.currentChanged.connect(self._tab_chosen)
        self.doc_tabs.tabMoved.connect(self._tab_moved)
        plus = QToolButton(objectName="TabPlus", toolTip="Open another PDF in a new tab (Ctrl+O)", autoRaise=True)
        plus.setIcon(icon("new", size=18))
        plus.clicked.connect(self.open_file)
        bar = QWidget(objectName="DocBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(6, 4, 6, 0)
        row.setSpacing(4)
        row.addWidget(self.doc_tabs)
        row.addWidget(plus)
        row.addStretch(1)
        bar.hide()                # shown once a drawing is open
        self.doc_bar = bar
        return bar

    def _add_tab(self, job):
        self._tabs_quiet = True
        index = self.doc_tabs.addTab(icon("pdf", size=16), job["name"])
        close = QToolButton(objectName="TabClose", autoRaise=True, toolTip="Close this drawing (Ctrl+W)")
        close.setIcon(icon("dismiss", size=14))
        close.clicked.connect(lambda _=False, button=close: self.close_session(self._tab_of(button)))
        self.doc_tabs.setTabButton(index, QTabBar.RightSide, close)
        self._tabs_quiet = False
        self._label_tab(index, job)
        return index

    def _tab_of(self, button):
        return next(i for i in range(self.doc_tabs.count()) if self.doc_tabs.tabButton(i, QTabBar.RightSide) is button)

    def _label_tab(self, index, job):
        pages = len(job["pages"])
        self.doc_tabs.setTabText(index, job["name"])
        self.doc_tabs.setTabToolTip(index, f"{job['name']}\n{pages} page{'s' if pages != 1 else ''}"
                                           + (f"\n{job.get('source')}" if job.get("source") else ""))

    def _tab_moved(self, old, new):
        self.sessions.insert(new, self.sessions.pop(old))
        self.session = self.doc_tabs.currentIndex()

    def _remember(self):
        """Keep how the drawing on screen was left, in its tab."""
        if 0 <= self.session < len(self.sessions) and self.job:
            bars = (self.canvas.horizontalScrollBar().value(), self.canvas.verticalScrollBar().value())
            self.sessions[self.session].update(job=self.job, page=self.page, transform=self.canvas.transform(), scroll=bars,
                                               undo=self.undo_stack, redo=self.redo_stack, selected=self.selected,
                                               active_scale=self.active_scale, search=self.search_panel.state())

    def busy_with_drawing(self):
        """The text of a change still running on the drawing on screen (Erase, Slip Sheet, Sheet index...), else ''. Tabs
        wait for it: its result must land in the drawing it was started on."""
        return self.shell.status_message.text() if getattr(self.shell, "_wait_cursor", False) else ""

    def _refuse_switch(self):
        running = self.busy_with_drawing()
        if running:
            self.info(f"Please wait: “{running.rstrip('…')}” is still running on this drawing. Switch drawings when it has finished.")
        return bool(running)

    def _tab_chosen(self, index):
        if self._tabs_quiet or index == self.session or index < 0:
            return
        if self._refuse_switch():
            self._tabs_quiet = True
            self.doc_tabs.setCurrentIndex(self.session)
            self._tabs_quiet = False
            return
        self._remember()
        self._show_session(index)

    def step_session(self, step):
        if self.doc_tabs.count() > 1:
            self.doc_tabs.setCurrentIndex((self.session + step) % self.doc_tabs.count())

    def _show_session(self, index):
        """Put tab `index` on screen as it was left."""
        state = self.sessions[index]
        self.session = index
        if self.doc_tabs.currentIndex() != index:
            self._tabs_quiet = True
            self.doc_tabs.setCurrentIndex(index)
            self._tabs_quiet = False
        view = (state["transform"], state["scroll"]) if state.get("transform") is not None else None
        self._show(state["job"], state.get("page", 0), view)
        self.undo_stack, self.redo_stack = state.get("undo", []), state.get("redo", [])
        self.active_scale = state.get("active_scale", {})
        self.selected = state.get("selected") if self.item(state.get("selected")) else None
        self.search_panel.set_state(state.get("search"))
        self.refresh()
        self.shell.update_actions()

    def close_session(self, index=None):
        """Close one drawing tab (the one on screen by default). Its work is already saved and stays in Recent work."""
        index = self.session if index is None else index
        if not 0 <= index < len(self.sessions):
            return
        if index == self.session and self._refuse_switch():
            return
        self._remember()
        self.sessions.pop(index)
        self._tabs_quiet = True
        self.doc_tabs.removeTab(index)
        self._tabs_quiet = False
        if not self.sessions:
            self.session = -1
            self._clear()
        elif index == self.session:
            self._show_session(min(index, len(self.sessions) - 1))
        else:
            self.session -= index < self.session
            self._tabs_quiet = True
            self.doc_tabs.setCurrentIndex(self.session)
            self._tabs_quiet = False

    def _build_dock(self):
        dock = QWidget(objectName="Panel")
        layout = QVBoxLayout(dock)
        layout.setContentsMargins(6, 4, 6, 4)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("<b>Markups list</b>"))
        self.filter_text = QLineEdit(placeholderText="Filter subject, comment, author")
        self.filter_status = QComboBox()
        self.filter_status.addItems(["All status"] + STATUSES)
        self.filter_type = QComboBox()
        self.filter_type.addItems(["All types", "Measurements", "Markups"])
        self.filter_scope = QComboBox()
        self.filter_scope.addItems(["All pages", "Current page"])
        self.totals_box = QCheckBox("Totals")
        for widget in (self.filter_text, self.filter_status, self.filter_type, self.filter_scope, self.totals_box):
            bar.addWidget(widget)
            signal = getattr(widget, "textChanged", None) or getattr(widget, "currentIndexChanged", None) or widget.toggled
            signal.connect(self.refresh_dock)
        bar.addStretch(1)
        self.count_label = QLabel(objectName="Muted")
        bar.addWidget(self.count_label)
        for label, fmt in (("Export CSV…", "csv"), ("Export Excel…", "xlsx")):
            button = QPushButton(label)
            button.clicked.connect(lambda _=False, f=fmt: self.export(f))
            bar.addWidget(button)
        layout.addLayout(bar)
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(["#", "Page", "Type", "Subject", "Quantity", "Scale", "Status", "Author", "Date", "Comment"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(9, QHeaderView.Stretch)
        self.table.setSortingEnabled(True)
        self.table.cellClicked.connect(self.on_table_click)
        self.totals = QTableWidget(0, 4)
        self.totals.setHorizontalHeaderLabels(["Subject", "Type", "Total", "Items"])
        self.totals.verticalHeader().hide()
        self.totals.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.totals.hide()
        layout.addWidget(self.table)
        layout.addWidget(self.totals)
        return dock

    # ---- ribbon ----
    def build_ribbon(self, ribbon):
        self.tool_actions = {}

        def tool_action(name):
            spec = TOOLS[name]
            text = spec.get("label") or label_of(spec.get("kind", name))
            action = make_action(self, text, spec["icon"], spec.get("key"), checkable=True,
                                 triggered=lambda _=False, n=name: self.set_tool(n))
            action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            self.addAction(action)
            self.tool_actions[name] = action
            return action

        page = ribbon.page("Review & Takeoff")
        set_scale = make_action(self, "Set scale", "scale", tip="Set a drawing scale such as 1/4\" = 1'-0\" or 1:100",
                                triggered=lambda: self.job and self.scale_dialog())
        # 9 Dec 2026 by request: open another drawing from this ribbon too (the quick-bar folder and File › Start were easy to miss).
        # No shortcut on this copy: Ctrl+O belongs to the quick-bar action (two actions with one key = neither fires).
        # Width budget (user's choice, 9 Dec 2026): Content with Watermark must stay fully visible in a 1500 px window (hands-on
        # report of 7 Dec; client_points check 6). "Open PDF" (86 px group) broke it, so the label is "Open" (62 px), Line moved to
        # the end of Shapes (-20 px) and "pt" moved into the Fill gap box (-22 px): Content ends at 1482 px. Re-measure if you add here.
        page.group("File", [make_action(self, "Open", "open", triggered=self.open_file,
                                        tip="Open PDF: open another PDF drawing (Ctrl+O). Your markups on this one are already saved; "
                                            "reopen it any time from File › Recent work")])
        page.group("Annotate", [tool_action(n) for n in ("label", "leader", "cloud")], big=False)   # small: keeps the ribbon narrow (it scrolls sideways when the window is narrower)
        # Line last: the third column then holds a short word, not "Highlight" (see the width budget above)
        page.group("Shapes", [tool_action(n) for n in ("rectangle", "ellipse", "polygon", "polyline", "arrow", "highlight", "line")], big=False)
        page.group("Scale", [set_scale, tool_action("calibrate")], big=False)
        page.group("Takeoff", [tool_action(n) for n in ("length", "area", "count", "fill")])
        page.group("Measure", [tool_action(n) for n in ("polylength", "perimeter", "volume", "dimension", "angular", "radius",
                                                        "diameter", "coordinate")], big=False)
        # Two tidy rows: label | value | unit, fixed widths so the values are never clipped.
        depth = QWidget()
        grid = QGridLayout(depth)
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        self.depth = QDoubleSpinBox(decimals=1, maximum=1_000_000, value=float(settings.value("depth", 150)))
        self.depth_unit = QComboBox()
        self.depth_unit.addItems(["mm", "cm", "m", "in", "ft"])
        self.depth_unit.setCurrentText(settings.value("depth_unit", "mm"))
        self.depth.valueChanged.connect(lambda v: settings.setValue("depth", v))
        self.depth_unit.currentTextChanged.connect(lambda v: settings.setValue("depth_unit", v))
        self.gap = QDoubleSpinBox(decimals=1, minimum=0, maximum=50, value=float(settings.value("fill_gap", 2)))
        self.gap.setToolTip("Dynamic Fill closes openings up to this size, such as door gaps, so a room with an open doorway is "
                            "still found. Raise it if a fill runs into the next room")
        self.gap.valueChanged.connect(lambda v: settings.setValue("fill_gap", v))
        for widget, width in ((self.depth, 74), (self.depth_unit, 54), (self.gap, 74)):
            widget.setFixedWidth(width)
            widget.setFixedHeight(24)
        grid.addWidget(QLabel("Depth"), 0, 0)
        grid.addWidget(self.depth, 0, 1)
        grid.addWidget(self.depth_unit, 0, 2)
        self.gap.setSuffix(" pt")   # the unit sits in the box, so the label column is only as wide as "Fill gap" (saves 22 px; width budget above)
        grid.addWidget(QLabel("Fill gap"), 1, 0)
        grid.addWidget(self.gap, 1, 1)
        page.group("Volume / Fill", [depth])
        page.group("Content", [
            make_action(self, "Symbols", "symbol", triggered=self.show_symbols,
                        tip="Design and Construction symbols (Tool Chest): click one, then click the sheet. Drag a corner to scale "
                            "it; edit its text, turn and colour in Properties"),
            make_action(self, "Erase Content", "erase", triggered=self.erase_content,
                        tip="Remove everything inside a box you drag, or inside any shape whose corners you click (a tilted box, an L): "
                            "on this page, on all pages or on chosen pages"),
            make_action(self, "Snapshot", "snapshot", triggered=self.snapshot,
                        tip="Copy a box of this sheet and paste it at the same place on other pages"),
            make_action(self, "Watermark", "watermark", triggered=lambda _=False: self.add_watermark(),
                        tip="Text or image watermark (DRAFT, a logo) on all or chosen pages: font, size, colour, opacity, "
                            "rotation, behind or on top; drag it in the preview to place it anywhere"),
            tool_action("edittext")], big=False)   # in the second column under Watermark: the group gets no wider (width budget)
        page.group("Sheets", [
            make_action(self, "Page Labels", "label", tip="Page Labels (Name Builder): name every page from text in its title block",
                        triggered=self.open_page_labels),
            *([make_action(self, "Batch Link", "next", tip="Link sheet references (A-501, 3/A-501) to their sheets",
                           triggered=self.batch_link)] if BATCH_LINK else []),   # hidden for now, see desktop/__init__.py
            make_action(self, "Slip Sheet", "reset", tip="Replace sheets with revised ones and carry markups over", triggered=self.slip_sheet),
            make_action(self, "OCR all pages", "text", tip="Make scanned sheets searchable", triggered=lambda: self.run_ocr(None)),
            make_action(self, "Sheet index", "list", tip="Sheet number, title and revision per page (Default or Manual), Export to Excel", triggered=self.open_sheet_index),
            make_action(self, "Export PDF", "pdf", tip="PDF copy with markups as annotations, links, labels and OCR text", triggered=self.export_pdf)],
            big=False)
        if COLLABORATION:  # hidden for now, see desktop/__init__.py
            self.live_action = make_action(self, "Live sync", "layers", checkable=True, triggered=self.set_live_sync,
                                           tip="Publish your markups and merge colleagues' automatically while the shared folder changes")
            page.group("Collaborate", [
                make_action(self, "Export package", "export", tip="Your markups as a Skets Trace PDF package", triggered=self.export_package),
                make_action(self, "Import && merge", "merge", tip="Merge a colleague's package", triggered=self.import_package),
                make_action(self, "Export XFDF", "export", tip="Markups for Bluebeam / Acrobat", triggered=self.export_xfdf),
                make_action(self, "Import XFDF", "open", tip="Markups from Bluebeam / Acrobat", triggered=self.import_xfdf),
                make_action(self, "Sync folder…", "open", tip="Shared review folder on the network", triggered=self.choose_sync_folder),
                make_action(self, "Sync now", "reset", triggered=self.sync_now), self.live_action], big=False)
        return ["Review & Takeoff"]

    def ribbon_default(self):
        return "Measure" if self.job else "Home"

    def panels(self):
        return {"left": self.pages, "right": self.side_tabs, "bottom": self.dock}

    # ---- shell commands ----
    def command(self, name):
        handlers = {"open": self.open_file, "select": lambda: self.set_tool("select"), "pan": lambda: self.set_tool("pan"),
                    "undo": self.undo, "redo": self.redo, "copy": self.copy, "paste": self.paste,
                    "delete": self.delete_selected, "fit": self.canvas.fit, "zoomin": lambda: self.canvas.zoom_by(1.25),
                    **{"layout_" + mode: lambda m=mode: self.set_layout(m) for mode in LAYOUTS},
                    "zoomout": lambda: self.canvas.zoom_by(.8), "save": self.save_pdf, "saveas": lambda: self.save_pdf(ask=True),
                    "print": self.print_pages, "close": self.close_document}
        if name in handlers:
            handlers[name]()

    def enabled(self, name):
        if name == "open":
            return True
        if not self.job:
            return False
        return {"undo": bool(self.undo_stack), "redo": bool(self.redo_stack), "copy": bool(self.selected),
                "delete": bool(self.selected), "paste": bool(self.clipboard)}.get(name, True)

    def export_entries(self):
        return [("PDF with markups…", lambda: self.save_pdf(ask=True)), ("Markups list to Excel…", lambda: self.export("xlsx")),
                ("Markups list to CSV…", lambda: self.export("csv"))] if self.job else []

    # ---- File tab: Save, Print, Close, Crop ----
    def save_pdf(self, ask=False):
        """Ctrl+S / Save (16 Dec 2026): write the markups straight into the PDF the drawing was opened from, with no preview or
        file window (save_original). Save As and Export PDF (ask=True) are unchanged: preview, then choose a name and folder.
        A drawing that has no file of its own (new, merged) or whose file is gone saves as before: asked the first time."""
        if not self.job:
            return
        source = self.job.get("source")
        if not ask and source and Path(source).is_file():
            self.save_original(source)
            return
        key = f"saved_pdf/{self.job['id']}"
        known = "" if ask else settings.value(key, "")
        suggested = known or Path(settings.value("last_dir", "")) / (Path(self.job["name"]).stem + "-reviewed.pdf")
        job = self.job

        def saved(path):
            settings.setValue(key, path)
            settings.setValue("last_dir", str(Path(path).parent))
            self.saved(path)
        preview.save_file(self, lambda target: aec.export_pdf(job, target, True, self.save_looks(job)), suggested, "PDF (*.pdf)",
                          "Save PDF with markups", saved, target=known or None,
                          busy=lambda on: self.shell.busy("Saving PDF…" if on else ""), failed=self.error)

    def save_looks(self, job):
        """Each markup's look on screen, so the PDF matches it (14 Dec 2026: areas and highlights lost their fill and value)."""
        return {item["id"]: {**style_of(item), "text": G.format_quantity(item.get("value"), item.get("unit", ""), self.units)
                             if KINDS.get(item["kind"], (0, 0, 0, 0, False))[4] else ""} for item in job["items"]}

    def save_original(self, source, job=None, after=None):
        """The PDF with all markups is written to a new file next to the original, and only when that is complete does it
        take the original's place (os.replace, one step), so a failed save (file open in another program, read-only, disk
        full) leaves the original as it was. The markups stay in the app either way. `job`: another tab's drawing (closing
        the app saves every changed tab); `after(saved)` is called when it is over (17 Dec 2026)."""
        job, target = job or self.job, Path(source)
        after = after or (lambda _saved: None)
        try:
            stamp = engine.file_stamp(target)
        except OSError:
            stamp = None
        if job.get("source_stamp") and stamp and stamp != job["source_stamp"] and QMessageBox.question(
                self, "Save", f"{target.name} was changed by another program after you opened it here.\n\nReplace it with "
                "the drawing and markups open in Trace PDF?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            after(False)
            return
        temp = target.with_name(f"~{target.stem}.trace-saving-{uuid.uuid4().hex[:6]}.pdf")
        looks = self.save_looks(job)

        def write(_):
            try:
                aec.export_pdf(job, temp, True, looks)
                import os
                try:
                    os.replace(temp, target)
                except PermissionError:
                    raise RuntimeError("Windows did not let Trace PDF replace it: the file is open in another program, "
                                       "or it is read-only.") from None
            finally:
                temp.unlink(missing_ok=True)

        def done(_):
            self.shell.busy("")
            job["source_stamp"] = engine.file_stamp(target)   # the file is now this version (reopening it finds this tab)
            engine.mark_pdf_saved(job)                          # nothing unsaved any more (closing does not ask)
            self.saved(target)
            after(True)

        def failed(message):
            self.shell.busy("")
            self.error(f"Could not save to {target}.\n\n{message}\n\nThe original file was not changed, and your markups are "
                       "still here. Close the PDF if it is open in another program and press Ctrl+S again, or use Save As to "
                       "save a copy under another name.")
            after(False)
        self.shell.busy("Saving PDF…")
        run_async(write, None, done=done, failed=failed)

    def unsaved_drawings(self):
        """17 Dec 2026: the open tabs whose drawing has changes its own PDF does not have yet (closing the app asks about
        these). Only drawings opened from a PDF that is still on disk: Save writes back into that file."""
        self._remember()
        jobs = [state["job"] for state in self.sessions]
        return [job for job in jobs if job.get("source") and Path(job["source"]).is_file() and engine.pdf_unsaved(job)]

    def save_drawings(self, jobs, after):
        """Save each of `jobs` into its own PDF, one after another; after(True) when all are saved, after(False) at the
        first that could not be (its error is shown, the rest are not tried)."""
        if not jobs:
            after(True)
            return
        job = jobs[0]
        self.save_original(job["source"], job, lambda saved: self.save_drawings(jobs[1:], after) if saved else after(False))

    def print_pages(self):
        """Every chosen page with its markups, each fitted to the paper."""
        from PySide6.QtGui import QPageLayout
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        from .canvas import print_density, print_tiles
        from .widgets import image_from_png
        printer = QPrinter(QPrinter.HighResolution)
        printer.setDocName(self.job["name"])
        info = self.page_info()
        printer.setPageOrientation(QPageLayout.Landscape if info["width"] > info["height"] else QPageLayout.Portrait)
        dialog = QPrintDialog(printer, self)
        dialog.setOption(QPrintDialog.PrintDialogOption.PrintCurrentPage, True)
        dialog.setMinMax(1, len(self.job["pages"]))
        if not dialog.exec():
            return
        pages = {QPrinter.PrintRange.CurrentPage: [self.page],
                 QPrinter.PrintRange.PageRange: list(range(printer.fromPage() - 1, printer.toPage()))}.get(
            printer.printRange(), list(range(len(self.job["pages"]))))
        self.shell.busy(f"Printing {len(pages)} page(s)…")
        painter = QPainter(printer)
        try:
            for index, page in enumerate(pages):
                if index:
                    printer.newPage()
                info = self.job["pages"][page]
                area = painter.viewport()
                fit = min(area.width() / info["width"], area.height() / info["height"])
                painter.save()
                painter.translate((area.width() - info["width"] * fit) / 2, (area.height() - info["height"] * fit) / 2)
                painter.scale(fit, fit)
                painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
                density = print_density(printer, fit)  # the page in sharp tiles at the printer's resolution, not the screen preview
                for left, top, right, bottom in print_tiles(info["width"], info["height"], density):
                    box = (left, top, min(right, ceil(info["width"])), min(bottom, ceil(info["height"])))
                    painter.drawImage(QRectF(left, top, box[2] - left, box[3] - top),
                                      image_from_png(engine.detail(self.job["path"], info, box, density, thin=False,
                                                                   marks=self.natives()[1].get(page))))
                for item in self.job["items"]:
                    if item["page"] == page and item["id"] not in self.natives()[0]:
                        paint_item(painter, item, self.units, .6,
                                   picture=self.snapshot_image(item, wait=True) if item["kind"] == "snapshot" else None)
                painter.restore()
        finally:
            painter.end()
            self.shell.busy("")

    def close_document(self):
        """File › Close (Ctrl+W): closes the drawing tab on screen; the next tab comes forward."""
        self.close_session()

    def _clear(self):
        """No drawing open any more: the empty 'Open a PDF drawing' screen."""
        self.doc_bar.hide()
        self.cancel_draft()
        self.template, self.job, self.selected, self.drag = None, None, None, None
        self.undo_stack, self.redo_stack = [], []
        self.pages.set_pages([], None)
        self.canvas.set_layers([], QRectF())
        self.page_layers, self.origin = {}, QPointF()
        self.center.setCurrentWidget(self.empty)
        self.table.setRowCount(0)
        self.totals.setRowCount(0)
        self.count_label.setText("")
        self.search_panel.set_state()   # 18 Dec 2026: its results and sheet index belonged to the closed drawing
        self.show_page_nav()             # empty and greyed out (page bar, 21 Dec 2026)
        self.scale_combo.clear()
        self.set_tool("select")
        self.shell.set_document("")
        self.shell.update_actions()

    def crop_pages(self):
        if not self.job:
            self.error("Open the PDF you want to crop first (File › Open), then click Crop pages.")
            return
        self.pick_region(self._crop_picked, "Drag a box around the part of the page to keep. Esc cancels.")

    def _crop_picked(self, rect):
        if not rect:
            return
        rect = [min(rect[0], rect[2]), min(rect[1], rect[3]), max(rect[0], rect[2]), max(rect[1], rect[3])]
        size = f"{(rect[2] - rect[0]) * 25.4 / 72:.0f} × {(rect[3] - rect[1]) * 25.4 / 72:.0f} mm"
        choice, ok = QInputDialog.getItem(self, "Crop pages", f"Crop to the {size} box on:", ["This page", "All pages"], 0, False)
        if not ok:
            return
        pages = [self.page] if choice == "This page" else list(range(len(self.job["pages"])))
        suggested = Path(settings.value("last_dir", "")) / (Path(self.job["name"]).stem + "-cropped.pdf")
        source, marks = self.job["path"], self.natives()[1]
        preview.save_file(self, lambda target: aec.crop_pdf(source, target, pages, rect, marks), suggested, "PDF (*.pdf)", "Save cropped PDF",
                          self.open_path, busy=lambda on: self.shell.busy("Cropping…" if on else ""), failed=self.error)

    def checked_tool(self):
        return self.tool

    def open_paths(self, paths):
        """Dropped or forwarded files: every PDF among them opens, each in its own tab (only the first did before tabs)."""
        pdfs = [p for p in paths if p.lower().endswith(".pdf")]
        if pdfs:
            self.open_path(pdfs[0], pdfs[1:])

    # ---- opening ----
    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF drawing", settings.value("last_dir", ""), "PDF drawings (*.pdf)")
        if path:
            self.open_path(path)   # a new tab; the drawings already open stay in theirs

    def open_path(self, path, rest=()):
        """Open one PDF in a tab, then the `rest` one after another (the PDF worker reads one file at a time)."""
        if self._refuse_switch():
            return
        settings.setValue("last_dir", str(Path(path).parent))
        source = str(Path(path).resolve()).lower()
        try:
            stamp = engine.file_stamp(path)
        except OSError:
            stamp = None   # open_takeoff reports the missing file
        open_at = next((i for i, state in enumerate(self.sessions) if (state["job"].get("source") or "").lower() == source
                        and state["job"].get("source_stamp") == stamp), None)
        if open_at is not None:   # already open in a tab: bring it forward with its markups, not a second empty copy
            self.open_job(self.sessions[open_at]["job"] if open_at != self.session else self.job)
            self.info(f"{Path(path).name} is already open in its own tab.")
            if rest:
                self.open_path(rest[0], rest[1:])
            return
        self.shell.busy(f"Opening {path}…")

        def done(job):
            self.shell.busy("")
            self.open_job(job)
            if rest:
                self.open_path(rest[0], rest[1:])

        def failed(message):
            self.shell.busy("")
            self.error(message)
            if rest:
                self.open_path(rest[0], rest[1:])
        run_async(engine.open_takeoff, path, done=done, failed=failed)

    def open_job(self, job, page=None, refresh=False):
        """Show a drawing. A drawing already open in a tab comes forward as it was left (on `page` if one is given). A new
        one gets its own tab. refresh=True (page edits, Slip Sheet): `job` is a new state of the drawing on screen; it
        replaces it in its tab, with a fresh undo history, as before tabs."""
        if refresh and self.sessions:
            self.sessions[self.session] = {"job": job}
            self._label_tab(self.session, job)
            self._show(job, page or 0)
            return
        open_at = next((i for i, state in enumerate(self.sessions) if state["job"]["id"] == job["id"]), None)
        if open_at is not None:
            if open_at != self.session:
                if self._refuse_switch():
                    return
                self._remember()
                self._show_session(open_at)
            if page is not None and page != self.page:
                self.choose_page(page)
            return
        if self.session >= 0 and self._refuse_switch():
            return
        self._remember()
        self.sessions.append({"job": job})
        index = self._add_tab(job)
        self.session = index
        self._tabs_quiet = True
        self.doc_tabs.setCurrentIndex(index)
        self._tabs_quiet = False
        self.doc_bar.show()
        self._show(job, page or 0)

    def _show(self, job, page=0, view=None):
        """Draw `job` on screen. view: (transform, scroll bars) to restore a tab's zoom and place, else the page is fitted."""
        self.cancel_draft()
        if self.job is not None and self.job["id"] != job["id"]:
            if self.tool in ("labelpick", "erasepick"):   # a box being picked for the other drawing (Erase, Crop, Snapshot...) is dropped
                self.label_pick = None
                self.set_tool("select")
            self.search_panel.set_state()    # its results belonged to the other drawing
            if hasattr(self.shell, "find_bar"):
                self.shell.find_bar.tool_changed()   # so did the Find bar's count (10 Dec 2026)
        self.job, self.ghost = job, None
        self.undo_stack, self.redo_stack, self.selected = [], [], None
        self.active_scale = {}
        self.center.setCurrentWidget(self.canvas)
        self.shell.set_document(f"{job['name']} · {len(job['pages'])} page{'s' if len(job['pages']) != 1 else ''}")
        self.pages.set_pages(job["pages"], self.page_thumbnail, self.rail_label)
        self.pages.menu_actions = [("Page Labels (Name Builder)…", lambda _page: self.open_page_labels()),
                                   ("Rename page…", self.rename_page), None] + page_actions(self.edit_page)
        self.pages.enable_moving(self.move_page)   # drag a page to another place (14 Dec 2026)
        page = page if 0 <= page < len(job["pages"]) else 0
        if view:
            self.canvas.setTransform(view[0])
        self.choose_page(page, force=True, keep_view=bool(view))
        if view:
            self.canvas.horizontalScrollBar().setValue(view[1][0])
            self.canvas.verticalScrollBar().setValue(view[1][1])
            self.canvas._changed()
        self.canvas.setFocus()  # keys (Enter, PgDown, Esc, F3...) work at once, without clicking the drawing first
        engine.touch(job["id"])

    def page_info(self):
        return self.job["pages"][self.page] if self.job and 0 <= self.page < len(self.job["pages"]) else None

    def choose_page(self, page, force=False, keep_view=False, scroll=True):
        """Show `page` fitted in the window; keep_view: the same zoom and place (the stored PDF changed under it).
        Continuous layouts: a page already on screen only becomes the current one, and `scroll` brings its top into
        view at the same zoom (False when scrolling to it made it current)."""
        if not self.job or (page == self.page and not force):
            return
        self.cancel_draft()
        self.page = page
        self.show_page_nav()
        if (self.item(self.selected) or {}).get("page") != page:
            self.selected = None
        self.snap_targets = []
        self.pages.set_current(page)
        path = self.job["path"]
        places = layout_pages([work_box(p) for p in self.job["pages"]], self.page_layout, page,   # markups round a sheet get room
                              [(p["width"], p["height"]) for p in self.job["pages"]])
        rebuild = force or set(places) != set(self.page_layers)
        if rebuild:
            self.page_layers = {}
            for number, (x, y) in places.items():
                info = self.job["pages"][number]
                marks = lambda number=number: self.natives()[1].get(number)
                layer = PageLayer(info, lambda info=info, marks=marks: engine.preview(path, info, marks=marks()),
                                  lambda box, d, info=info, marks=marks: engine.detail(path, info, box, d, marks=marks()))
                layer.setPos(x, y)
                layer.markups = MarkupLayer(self, number, layer)
                self.page_layers[number] = layer
        layer = self.page_layers[page]
        self.origin = layer.pos()
        for number, other in self.page_layers.items():
            other.markups.setVisible(number != page)   # the current page's markups are drawn by self.markups
        if rebuild:
            extent = QRectF()
            for other in self.page_layers.values():
                extent = extent.united(other.sceneBoundingRect())
            self.canvas.set_layers(list(self.page_layers.values()), self.view_rect(), extent)
            continuous = self.page_layout in ("continuous", "cfacing")
            self.canvas.scroll_bounds = extent if continuous else None   # the wheel scrolls through every page
            self.canvas.turn_pages = not continuous                      # ... or turns the page at its edge
        self.canvas.page_rect = self.view_rect()
        self.canvas.work_rect = self.view_rect(whole=True)
        for item in (self.markups, self.live):
            if item.scene() is None:
                self.canvas.scene().addItem(item)
            item.prepareGeometryChange()
            item.setPos(self.origin)
        if rebuild:
            layer.load(on_ready=self.canvas.refresh_detail if keep_view else self.canvas.first_view, on_error=self.error)
            if not keep_view:
                self.canvas.fit_all()
        elif scroll and self.page_layout in ("continuous", "cfacing"):
            self.canvas.show_top(layer.sceneBoundingRect())
        self.load_visible()
        self.refresh()
        self.snap_info.setText("Reading snap points…" if self.snap_on else "")
        run_async(engine.snap_targets, path, page, done=lambda targets: self._snaps(page, targets, path),
                  failed=lambda _m: self.snap_info.setText("Snap points unavailable"))

    def _snaps(self, page, targets, path=None):
        if page == self.page and self.job and (path is None or path == self.job["path"]):   # the same page of the same drawing (tabs)
            self.snap_targets = targets
            self.snap_info.setText("" if targets else "No vector snap points on this page")

    def wheel_page(self, step):
        """The wheel went on past the bottom (+1) or top (-1) of the page in Single page / Facing (18 Dec 2026): the next or
        previous page (pair), at the same zoom, its top (or bottom) in view."""
        pair = 2 if self.page_layout == "facing" else 1
        target = (self.page // pair + step) * pair
        if not self.job or self.page_layout in ("continuous", "cfacing") or not 0 <= target < len(self.job["pages"]):
            return
        was = self.canvas.on_screen(self.view_rect())
        self.choose_page(target, keep_view=True)
        self.canvas.turn_to(self.view_rect(), was, step)

    def step_page(self, step):
        if self.job and self.page_layout in ("facing", "cfacing"):   # a pair at a time: its left page
            step = (self.page // 2 + step) * 2 - self.page
        if self.job and 0 <= self.page + step < len(self.job["pages"]):
            self.choose_page(self.page + step)

    # ---- page bar: First / Previous / "1 of 3" / Next / Last (status bar, user 21 Dec 2026) ----
    def go_page(self, number):
        """Go to page `number` (0 = first, -1 = last); in the facing layouts to the pair that holds it."""
        if not self.job:
            return
        count = len(self.job["pages"])
        number = min(max(count + number if number < 0 else number, 0), count - 1)
        if self.page_layout in ("facing", "cfacing"):
            number -= number % 2
        if number != self.page:
            self.choose_page(number)
        self.show_page_nav()

    def page_typed(self):
        """Enter in the page box: the first whole number typed is the page to go to (past the end = the last page)."""
        match = re.search(r"\d+", self.page_box.text())
        if self.job and match:
            self.go_page(max(int(match.group()), 1) - 1)
        self.show_page_nav()
        self.canvas.setFocus()

    def show_page_nav(self):
        """The page bar in step with the page on screen: "3 of 9"; First / Previous greyed on the first page (pair), Next / Last
        on the last."""
        count = len(self.job["pages"]) if self.job else 0
        pair = self.page_layout in ("facing", "cfacing")
        first = not count or self.page < (2 if pair else 1)
        last = not count or self.page + (2 if pair else 1) >= count
        self.page_box.setEnabled(bool(count))
        if not self.page_box.hasFocus() or not count:
            self.page_box.setText(f"{self.page + 1} of {count}" if count else "")
        for name, off in (("first", first), ("prev", first), ("next", last), ("last", last)):
            self.nav_buttons[name].setEnabled(not off)
        # the paper size follows the page too (every way of changing page, opening and closing comes through here)
        info = self.job["pages"][self.page] if count and 0 <= self.page < count else None
        self.paper.set_page((info["width"], info["height"]) if info else None)

    # ---- page layout: Single page, Continuous, Facing, Continuous facing (top bar, user 18 Dec 2026) ----
    def set_layout(self, mode):
        if mode not in LAYOUTS:
            return
        self.page_layout = mode
        settings.setValue("page_layout", mode)
        if self.job:
            self.choose_page(self.page, force=True)
        self.shell.update_actions()

    def view_rect(self, whole=False):
        """What Fit page and Fit width fit: the current page's sheet, or its pair in the facing layouts (scene points).
        whole: what Fit workspace fits, the sheets with the markups round them (21 Dec 2026)."""
        area = lambda layer: layer.sceneBoundingRect() if whole else layer.mapRectToScene(layer.sheet())
        if self.page_layout in ("facing", "cfacing"):
            rect = QRectF()
            for number in (self.page - self.page % 2, self.page - self.page % 2 + 1):
                if number in self.page_layers:
                    rect = rect.united(area(self.page_layers[number]))
            return rect
        layer = self.page_layers.get(self.page)
        return area(layer) if layer else QRectF()

    def local(self, point, pick=False):
        """A scene point in the current page's own points. pick: a click on another page on screen makes it current."""
        if pick and len(self.page_layers) > 1 and not self.draft and not self.drag:
            for number, layer in self.page_layers.items():
                if number != self.page and layer.sceneBoundingRect().contains(point):
                    self.choose_page(number, scroll=False)
                    break
        return point - self.origin

    def scene_points(self, points):
        return [(x + self.origin.x(), y + self.origin.y()) for x, y in points]

    def view_moved(self):
        if len(self.page_layers) > 1:
            self.load_visible()
            self.page_timer.start()

    def load_visible(self):
        """Continuous layouts: draw the pages in (or half a window from) view and let the others go, so a long set
        does not hold every page picture."""
        if len(self.page_layers) < 2:
            return
        view = self.canvas.mapToScene(self.canvas.viewport().rect()).boundingRect()
        near = view.adjusted(0, -view.height() / 2, 0, view.height() / 2)
        for layer in self.page_layers.values():
            if layer.sceneBoundingRect().intersects(near):
                if not layer.requested:
                    layer.load(on_ready=self.canvas.refresh_detail, on_error=self.error)
            elif layer.requested:
                layer.unload()

    def page_from_view(self):
        """Scrolling a continuous layout: the page at the window's middle becomes the current one (not mid-markup)."""
        if self.page_layout not in ("continuous", "cfacing") or not self.job or self.draft or self.drag or self.box_drag:
            return
        middle = self.canvas.mapToScene(self.canvas.viewport().rect().center())
        near = lambda item: QLineF(middle, item[1].sceneBoundingRect().center()).length()
        hit = [n for n, layer in self.page_layers.items() if layer.sceneBoundingRect().contains(middle)]
        number = hit[0] if hit else min(self.page_layers.items(), key=near)[0]
        if number != self.page:
            self.choose_page(number, scroll=False)

    # ---- markups that came with the PDF (22 Dec 2026) ----
    def natives(self):
        """takeoff.native_marks of the drawing on screen: ({markup id: offset} the PDF draws itself, {page: what changed on
        its own markups}). Worked out once for every change of the drawing."""
        job, known = self.job, self._natives
        if known[0] is not job:
            known = self._natives = (job, *(takeoff.native_marks(job) if job else ({}, {})))
        return known[1:]

    def page_thumbnail(self, page, px=190):
        return engine.thumbnail(self.job["path"], self.job["pages"][page], px=px, marks=self.natives()[1].get(page))

    def redraw_natives(self, before):
        """A markup the PDF draws was moved, deleted, changed or brought back: the pictures of its page are drawn again; the
        old ones stay on screen until then, so nothing flashes."""
        now = self.natives()[1]
        changed = {p for p in {*before, *now} if before.get(p) != now.get(p)}
        if self.ghost and self.ghost["page"] not in changed:
            self.ghost = None
        for page in changed:
            layer = self.page_layers.get(page)
            if layer and layer.requested:
                layer.load(on_ready=lambda p=page: self.natives_drawn(p), on_error=self.error, keep=True)
            self.pages.reload_page(page)

    def natives_drawn(self, page):
        if self.ghost and self.ghost["page"] == page and not self.drag:
            self.ghost = None
            self.markups.update()
        self.canvas.refresh_detail()

    def lift_native(self, item):
        """Dragging starts on a markup that the PDF draws: its picture alone, to go along with the pointer (the page picture
        cannot, and drawing it again from its data is what made it look different)."""
        move = self.natives()[0].get(item["id"])
        if move is None:
            return
        ghost = self.ghost = {"id": item["id"], "page": item["page"], "points": item["points"], "image": None}
        density = self.canvas.scale_factor() * min(self.canvas.devicePixelRatioF(), 2)

        def done(found):
            if found and self.ghost is ghost:
                ghost["rect"], ghost["image"] = found[0], image_from_png(found[1])
                self.markups.update()
        run_async(engine.mark_picture, self.job["path"], item["page"], item["native"]["ref"], move, density, done=done, failed=lambda _m: None)

    def paint_ghost(self, painter, item):
        """The lifted markup at the pointer, and where it was dropped until the page picture shows it there. True when drawn."""
        ghost = self.ghost
        if not ghost or ghost["id"] != item["id"] or ghost["page"] != item["page"] or not ghost["image"]:
            return False
        dragged = self.drag and self.drag.get("id") == item["id"] and self.drag.get("preview")
        points = self.drag["preview"] if dragged else item["points"]
        moves = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(ghost["points"], points)]
        dx, dy = moves[0]
        if len(points) != len(ghost["points"]) or any(abs(x - dx) + abs(y - dy) > .05 for x, y in moves):
            return False   # a handle is dragged: it is reshaped, so the app draws it
        if abs(dx) + abs(dy) > .01:
            x0, y0, x1, y1 = ghost["rect"]
            painter.drawImage(QRectF(x0 + dx, y0 + dy, x1 - x0, y1 - y0), ghost["image"])
        return True

    # ---- data helpers ----
    def item(self, item_id):
        return next((i for i in self.job["items"] if i["id"] == item_id), None) if self.job and item_id else None

    def page_items(self, page=None):
        page = self.page if page is None else page
        return [i for i in self.job["items"] if i["page"] == page] if self.job else []

    def page_scales(self, page=None):
        page = self.page if page is None else page
        return [s for s in self.job["scales"] if s["page"] == page] if self.job else []

    def author(self):
        return settings.value("author", "") or getpass.getuser()

    def depth_metres(self):
        return self.depth.value() * G.TO_METRES[self.depth_unit.currentText()]

    @staticmethod
    def inside(point, region):
        return all(min(region[0][i], region[1][i]) <= point[i] <= max(region[0][i], region[1][i]) for i in (0, 1))

    def scale_for(self, points):
        scales = self.page_scales()
        region = next((s for s in scales if s.get("region") and all(self.inside(p, s["region"]) for p in points)), None)
        if region:
            return region
        active = next((s for s in scales if s["id"] == self.active_scale.get(self.page) and not s.get("region")), None)
        return active or next((s for s in scales if not s.get("region")), None)

    def preview_text(self, item):
        scale = next((s for s in self.job["scales"] if s["id"] == item.get("scale_id")), None) or (
            self.scale_for(item["points"]) if item["kind"] in SCALED else None)
        depth = (item.get("depth") or 0) * G.TO_METRES.get(item.get("depth_unit") or "m", 1)
        value, unit = G.quantity(item["kind"], item["points"], scale, depth)
        return G.format_quantity(value, unit, self.units) if unit else ""

    # ---- saving, undo ----
    def same_drawing(self, job_id):
        """9 Dec 2026: a background change (Erase, Watermark, Edit page, Dynamic Fill, Snapshot, Batch Link, Slip Sheet,
        Sheet Index) that finishes after its drawing was closed or another one opened must not land in what is open now."""
        if self.job and self.job["id"] == job_id:
            return True
        self.info("A change that was still running was not applied: its drawing was closed before it finished.")
        return False

    def commit(self, scales, items, history=True, **changes):
        """Validate and store. `changes` replaces job fields too (Erase Content passes the new stored PDF). Undo keeps the
        stored PDF with the markups, so an erase is undone like any other change."""
        previous = (self.job["scales"], self.job["items"], self.job["path"])
        try:
            saved = engine.save_takeoff(self.job, scales, items, **changes)
        except Exception as error:
            errors = getattr(error, "errors", None)
            self.error(errors()[0]["msg"] if callable(errors) else str(error))
            self.save_label.setText("Not saved")
            self.refresh()
            return False
        if history:
            self.undo_stack = (self.undo_stack + [previous])[-200:]
            self.redo_stack = []
        redraw, drawn = saved["path"] != self.job["path"], self.natives()[1]
        self.job = saved
        if self.selected and not self.item(self.selected):
            self.selected = None
        self.save_label.setText("Saved")
        self.reload_drawing() if redraw else self.refresh()
        if not redraw:
            self.redraw_natives(drawn)
        if getattr(self, "live_sync", False) and not getattr(self, "_merging", False):
            self.publish_timer.start()
        return True

    def undo(self):
        if self.undo_stack:
            scales, items, path = self.undo_stack.pop()
            current = (self.job["scales"], self.job["items"], self.job["path"])
            if self.commit(scales, items, history=False, path=path):
                self.redo_stack.append(current)

    def redo(self):
        if self.redo_stack:
            scales, items, path = self.redo_stack.pop()
            current = (self.job["scales"], self.job["items"], self.job["path"])
            if self.commit(scales, items, history=False, path=path):
                self.undo_stack.append(current)

    def reload_drawing(self):
        """The stored PDF changed (Erase Content, or its Undo / Redo): new page pictures, thumbnails and snap points."""
        self.pages.set_pages(self.job["pages"], self.page_thumbnail, self.rail_label)
        self.choose_page(self.page, force=True, keep_view=True)

    # ---- tools ----
    def set_tool(self, name):
        if not self.job and name not in ("select", "pan"):
            return
        spec = TOOLS.get(name, {})
        if spec.get("scaled") and not self.page_scales():
            self.resume_tool = name
            self.scale_dialog(message="This page has no scale yet. Choose the printed drawing scale, or cancel and use Calibrate.")
            return
        self.cancel_draft()
        self.tool = name
        self.canvas.pan_tool = name == "pan"
        self.canvas.update_cursor(Qt.ArrowCursor if name == "select" else Qt.IBeamCursor if name == "edittext" else Qt.CrossCursor)
        for key, action in getattr(self, "tool_actions", {}).items():
            action.setChecked(key == name)
        self.hint.setText(spec.get("hint", "Click a markup to select it; drag it or its handles to edit." if name == "select" else "Drag to pan."))
        self.shell.update_actions()
        self.render_props()
        self.live.update()

    def escape(self):
        if getattr(self, "text_editor", None):   # Edit Text box open: Esc leaves the words as they were
            self.close_text_editor()
            return
        if self.tool in ("labelpick", "erasepick"):
            callback, self.label_pick = getattr(self, "label_pick", None), None
            self.cancel_draft()
            self.set_tool("select")
            callback and callback(None)
            return
        if self.template:
            self.template = None
            self.canvas.update_cursor(Qt.ArrowCursor)
            self.hint.setText("")
        elif self.draft:
            self.cancel_draft()
        elif self.tool != "select":
            self.set_tool("select")
        else:
            self.selected = None
            self.refresh()

    def cancel_draft(self):
        self.draft, self.box_drag = [], None
        self.hud.hide()
        self.live.update()

    def remove_last_point(self):
        if self.draft:
            self.draft.pop()
            self.live.update()

    def resolve(self, raw, start=None):
        start = start if start is not None else (self.draft[-1] if self.draft else None)
        point, snap = (raw.x(), raw.y()), None
        if self.snap_on and self.tool != "pan":
            hit = G.nearest_snap(point, self.snap_targets, self.snap_mask, 10 / self.canvas.scale_factor())
            if hit:
                point, snap = hit
        shift = bool(QApplication.keyboardModifiers() & Qt.ShiftModifier)
        if not snap and start and (self.ortho_on or shift):
            point = G.ortho(start, point)
        x0, y0, x1, y1 = work_box(self.page_info())   # the sheet, or the sheet and the markups round it (21 Dec 2026)
        point = (round(min(x1, max(x0, point[0])), 3), round(min(y1, max(y0, point[1])), 3))
        return point, snap

    def on_press(self, raw, event):
        self.canvas.setFocus()
        if not self.job:
            return
        if self.tool == "select":
            self.start_drag(raw)
            return
        spec = TOOLS.get(self.tool, {})
        if (spec.get("box") or self.tool in ("erasepick", "fill")) and not self.draft:
            self.draft = [self.resolve(raw, ())[0]]
            self.box_drag = event.position()

    def on_move(self, raw, event):
        if not self.job:
            return
        if self.drag:
            self.move_drag(raw)
            return
        point, snap = self.resolve(raw, ()) if self.tool == "edittext" else self.resolve(raw)   # Edit Text: the pointer itself
        self.cursor = point
        self.snap = (point, snap) if snap else None
        self.coords.setText(f"X {point[0]:.1f}  Y {point[1]:.1f} pt")
        self.snap_info.setText(snap or "")
        if self.tool == "select":
            self.canvas.viewport().setCursor(Qt.SizeAllCursor if self.hit_test((raw.x(), raw.y())) else Qt.ArrowCursor)
        self.live.update()
        self.update_hud(event.position())

    def on_release(self, raw, event):
        if not self.job:
            return
        if self.drag:
            self.end_drag()
            return
        if self.template:
            self.place(self.template, self.resolve(raw)[0])
            return
        if self.tool in ("select", "pan"):
            return
        if self.tool == "edittext":
            self.edit_text_at(self.resolve(raw, ())[0])
            return
        spec = TOOLS[self.tool]
        if self.box_drag is not None:
            moved = (event.position() - self.box_drag).manhattanLength() > 5
            self.box_drag = None
            if moved and self.tool == "erasepick":   # a dragged box: erase it as before
                self.pick_done([*self.draft[0], *self.resolve(raw, ())[0]])
            elif self.tool == "fill":   # Dynamic Fill: a dragged box fills every closed area in it, a click the one clicked
                start, self.draft = self.draft[0], []
                self.fill_box([*start, *self.resolve(raw, ())[0]]) if moved else self.fill_at(self.resolve(raw)[0])
                self.live.update()
                return
            elif moved:
                self.add_point(self.resolve(raw)[0])
            return   # Erase area: a click without a drag was the shape's first corner
        point = self.resolve(raw)[0]
        if self.tool == "fill":
            self.fill_at(point)
            return
        kind = spec.get("kind")
        if (kind and KINDS[kind][5] and not spec.get("box") or self.tool == "erasepick") and len(self.draft) >= 3 and \
                G.dist(point, self.draft[0]) < 8 / self.canvas.scale_factor():
            self.finish()
            return
        self.add_point(point)

    def add_point(self, point):
        spec = TOOLS[self.tool]
        if self.draft and G.dist(self.draft[-1], point) < 3 / self.canvas.scale_factor():
            return
        self.draft.append(point)
        if spec.get("max") and len(self.draft) >= spec["max"]:
            self.finish()
        else:
            self.live.update()

    def draft_item(self):
        spec = TOOLS.get(self.tool)
        if not spec or self.tool == "edittext":   # Edit Text draws no markup (its outline is drawn by the overlay)
            return None
        points = list(self.draft)
        if self.cursor and not (spec.get("max") and len(points) >= spec["max"]) and self.tool != "count" and (points or not spec.get("box")):
            points.append(self.cursor)
        if not points:
            return None
        if self.tool in ("erasepick", "fill"):   # a box while dragging, else the shape so far
            if self.tool == "fill" and self.box_drag is None:
                return None
            if self.tool == "fill" and self.cursor:   # 15 Dec 2026: Dynamic Fill takes one point, so the box was a dot
                points = [self.draft[0], self.cursor]
            kind = "scale-region" if self.box_drag is not None else "polygon"
            return {"id": "draft", "kind": kind, "points": points, "style": {"color": "#e03131"}, "name": ""}
        kind = "dimension" if self.tool == "calibrate" else "scale-region" if self.tool == "labelpick" else spec["kind"]
        style = {"color": "#9b5400"} if self.tool == "calibrate" else self.tool_style(kind)
        return {"id": "draft", "kind": kind, "points": points[::-1] if kind == "leader" else points, "style": style, "name": ""}

    def tool_style(self, kind):
        value = settings.value(f"style/{kind}")
        return dict(value) if value else None

    def finish(self):
        spec = TOOLS.get(self.tool)
        points = list(self.draft)
        if not spec or not points:
            return
        if len(points) < spec["min"]:
            self.info(f"{spec.get('label') or label_of(spec.get('kind', ''))} needs at least {spec['min']} points.")
            return
        if self.tool == "labelpick":
            self.pick_done([points[0][0], points[0][1], points[1][0], points[1][1]])
            return
        if self.tool == "erasepick":
            if G.self_intersects(points):
                self.error("The shape crosses itself. Click the corners in order around the outside.")
                return
            self.pick_done(points)
            return
        if self.tool == "calibrate":
            self.scale_dialog(points=points, region=self.pending_region)
            return
        kind = spec["kind"]
        if KINDS[kind][5] and not spec.get("box") and G.self_intersects(points):
            self.error("The boundary crosses itself. Pick the corners in order around the outside.")
            return
        if kind == "leader":
            points.reverse()
        scale = self.scale_for(points) if kind in SCALED else None
        if kind in SCALED and not scale:
            self.resume_tool = self.tool
            self.scale_dialog(message="These points are outside every scale on this page. Set a scale first.")
            return
        key = "line" if self.tool == "line" else kind   # a Line's subject is "Line" and remembered apart from Polyline's
        name = settings.value(f"subject/{key}", "") or spec.get("label") or label_of(kind)
        if spec.get("text"):
            text, ok = QInputDialog.getMultiLineText(self, label_of(kind), "Text:")
            if not ok or not text.strip():
                self.cancel_draft()
                return
            name = text.strip()[:100]
        now = time.time()
        item = {"id": str(uuid.uuid4()), "page": self.page, "kind": kind, "name": name, "points": [list(p) for p in points],
                "scale_id": scale["id"] if scale else None, "status": "Open", "author": self.author(), "comment": "",
                "created": now, "modified": now}
        style = self.tool_style(kind)
        if style:
            item["style"] = style
        if kind == "volume":
            if self.depth.value() <= 0:
                self.error("Enter the volume depth in the Review & Takeoff ribbon (Volume / Fill) first.")
                return
            item.update(depth=self.depth.value(), depth_unit=self.depth_unit.currentText())
        self.draft = []
        self.hud.hide()
        self.selected = item["id"]
        self.commit(self.job["scales"], self.job["items"] + [item])

    # ---- HUD ----
    def update_hud(self, position):
        draft = self.draft_item()
        if not draft or not self.cursor or self.tool == "select":
            self.hud.hide()
            return
        kind = draft["kind"]
        scale = self.scale_for(draft["points"]) if kind in SCALED or self.tool == "calibrate" else None
        length = lambda d: G.format_quantity(d * G.metres_per_point(scale), "m", self.units) if scale else f"{d:.1f} pt"
        rows = []
        last = self.draft[-1] if self.draft else None
        if last and self.tool != "count":
            rows += [("Segment", length(G.dist(last, self.cursor))), ("Angle", f"{G.heading(last, self.cursor):.1f}°")]
        if kind in ("polylength", "polyline") and len(draft["points"]) > 2:
            rows.append(("Total", length(G.path_length(draft["points"]))))
        if kind in ("area", "volume", "perimeter", "polygon") and len(draft["points"]) > 2 and scale:
            rows.append(("Area", G.format_quantity(G.quantity("area", draft["points"], scale)[0], "m²", self.units)))
            rows.append(("Perimeter", length(G.path_length(draft["points"], True))))
            if kind == "volume":
                value, unit = G.quantity("volume", draft["points"], scale, self.depth_metres())
                if unit:
                    rows.append(("Volume", G.format_quantity(value, unit, self.units)))
        if kind == "angular" and len(draft["points"]) == 3:
            rows.append(("Angle", f"{G.angle_at(*draft['points']):.2f}°"))
        if kind == "count":
            rows.append(("Count", str(len(self.draft))))
        if self.tool == "calibrate" and last:
            rows = [("Span", f"{G.dist(last, self.cursor):.1f} pt")]
        if self.tool == "fill" and self.box_drag is not None and last:   # 15 Dec 2026: the box's size, not a segment
            box = self.scale_for([last, self.cursor])
            side = lambda d: G.format_quantity(d * G.metres_per_point(box), "m", self.units) if box else f"{d:.0f} pt"
            w, h = abs(self.cursor[0] - last[0]), abs(self.cursor[1] - last[1])
            rows = [("Box", f"{side(w)} × {side(h)}")]
            if box:
                rows.append(("Area", G.format_quantity(w * h * G.metres_per_point(box) ** 2, "m²", self.units)))
            rows.append(("Fills", "every closed area wholly inside"))
        if scale and kind in SCALED:
            rows.append(("Scale", scale["name"]))
        if self.snap:
            rows.append(("Snap", self.snap[1]))
        if not rows:
            self.hud.hide()
            return
        self.hud.setText("<table>" + "".join(f"<tr><td style='color:#9fb0c0;padding-right:10px'>{k}</td><td><b>{v}</b></td></tr>" for k, v in rows) + "</table>")
        self.hud.adjustSize()
        x = min(int(position.x()) + 18, self.canvas.viewport().width() - self.hud.width() - 6)
        y = min(int(position.y()) + 18, self.canvas.viewport().height() - self.hud.height() - 6)
        self.hud.move(x, y)
        self.hud.show()
        self.hud.raise_()

    # ---- selection editing ----
    def hit_test(self, point):
        tolerance = 7 / self.canvas.scale_factor()
        for item in reversed(self.page_items()):
            if item.get("erasure"):   # invisible on the page: picked from the Markups list only
                continue
            style = style_of(item)
            if item["kind"] == "count":
                if any(G.dist(p, point) < max(5, style["font"] * .75) + tolerance for p in item["points"]):
                    return item["id"]
                continue
            if item.get("box") or fixed_shape(item):
                ring = pick_outline(item)
                if item["kind"] == "cloud" and not style["fill"]:   # like any cloud: along its edge
                    hit = any(G.segment_distance(point, a, b) < tolerance for a, b in zip(ring, ring[1:] + ring[:1]))
                else:
                    hit = G.inside_polygon(point, ring) or any(G.segment_distance(point, a, b) < tolerance for a, b in zip(ring, ring[1:] + ring[:1])) \
                        or any(G.segment_distance(point, a, b) < tolerance for a, b in zip(item["points"], item["points"][1:]))
                if hit:
                    return item["id"]
                continue
            if item["kind"] in TEXT_KINDS:
                lines = (item.get("name") or "").split("\n")
                x, y = item["points"][0]
                top = y - (style["font"] * 1.2 if item["kind"] == "leader" else 0)
                width = max(len(line) for line in lines) * style["font"] * .6
                if x - tolerance <= point[0] <= x + width + tolerance and top - tolerance <= point[1] <= top + len(lines) * style["font"] * 1.25:
                    return item["id"]
                if item["kind"] == "label":
                    continue
            shape = outline(item)
            if item["kind"] in RECT_HIT and G.inside_polygon(point, shape):
                return item["id"]
            closed = is_closed(item) and len(shape) > 2
            if closed and style["fill"] and G.inside_polygon(point, shape):
                return item["id"]
            ring = shape + [shape[0]] if closed else shape
            if len(ring) == 1 and G.dist(ring[0], point) < tolerance:
                return item["id"]
            if any(G.segment_distance(point, a, b) < tolerance for a, b in zip(ring, ring[1:])):
                return item["id"]
        return None

    def start_drag(self, raw):
        point = (raw.x(), raw.y())
        selected = self.item(self.selected)
        if selected and selected["page"] == self.page and selected["kind"] == "snapshot":
            corners, _top, knob = box_handles(selected["points"], selected.get("angle"), 1 / self.canvas.scale_factor())
            handle = next((i for i, p in enumerate(corners + [knob]) if G.dist(p, point) < 7 / self.canvas.scale_factor()), -1)
            if handle >= 0:   # 0-3 a corner (resize), 4 the round knob (rotate)
                self.drag = {"id": selected["id"], "handle": handle, "box": True, "angle": selected.get("angle") or 0,
                             "origin": point, "points": selected["points"], "moved": False}
                return
        elif selected and selected["page"] == self.page and not selected.get("erasure"):
            handle = next((i for i, p in enumerate(selected["points"]) if G.dist(p, point) < 7 / self.canvas.scale_factor()), -1)
            if handle >= 0 and not fixed_shape(selected):
                self.drag = {"id": selected["id"], "handle": handle, "origin": point, "points": selected["points"], "moved": False}
                self.lift_native(selected)
                return
        self.selected = self.hit_test(point)
        self.refresh()
        if self.selected:
            self.drag = {"id": self.selected, "handle": -1, "origin": point, "points": self.item(self.selected)["points"], "moved": False}
            self.lift_native(self.item(self.selected))

    def move_drag(self, raw):
        drag = self.drag
        point = (raw.x(), raw.y())
        if not drag["moved"] and G.dist(point, drag["origin"]) < 3 / self.canvas.scale_factor():
            return
        drag["moved"] = True
        if drag.get("box") and drag["handle"] == 4:
            drag["angle"] = turned_angle(drag["points"], point)
            drag["preview"] = [list(p) for p in drag["points"]]
        elif drag.get("box"):
            drag["preview"] = turned_box(drag["points"], drag["angle"], drag["handle"], point, self.page_info())
        elif drag["handle"] >= 0 and (self.item(drag["id"]) or {}).get("kind") in KEEP_SHAPE:
            drag["preview"] = self.scaled_box(drag["points"], drag["handle"], self.resolve(raw, ())[0])
        elif drag["handle"] >= 0:
            neighbour = drag["points"][drag["handle"] - 1] if drag["handle"] else (drag["points"][1] if len(drag["points"]) > 1 else None)
            resolved, snap = self.resolve(raw, neighbour)
            self.snap = (resolved, snap) if snap else None
            drag["preview"] = [list(resolved) if i == drag["handle"] else p for i, p in enumerate(drag["points"])]
        else:
            x0, y0, x1, y1 = work_box(self.page_info())
            dx, dy = point[0] - drag["origin"][0], point[1] - drag["origin"][1]
            xs, ys = [p[0] for p in drag["points"]], [p[1] for p in drag["points"]]
            dx = max(x0 - min(xs), min(x1 - max(xs), dx))
            dy = max(y0 - min(ys), min(y1 - max(ys), dy))
            drag["preview"] = [[round(x + dx, 3), round(y + dy, 3)] for x, y in drag["points"]]
        self.markups.update()
        self.live.update()

    def scaled_box(self, points, handle, cursor):
        """A symbol or snapshot box scaled evenly from its other corner towards the cursor (at least 4 pt, on the page)."""
        fixed = points[1 - handle]
        w0, h0 = abs(points[1][0] - points[0][0]), abs(points[1][1] - points[0][1])
        dx, dy = cursor[0] - fixed[0], cursor[1] - fixed[1]
        sx, sy = (1 if dx >= 0 else -1), (1 if dy >= 0 else -1)
        x0, y0, x1, y1 = work_box(self.page_info())
        room_x = x1 - fixed[0] if sx > 0 else fixed[0] - x0
        room_y = y1 - fixed[1] if sy > 0 else fixed[1] - y0
        scale = min(max(abs(dx) / w0, abs(dy) / h0, 4 / min(w0, h0)), room_x / w0, room_y / h0)
        corner = [round(fixed[0] + sx * scale * w0, 3), round(fixed[1] + sy * scale * h0, 3)]
        return [corner if i == handle else list(p) for i, p in enumerate(points)]

    def end_drag(self):
        drag, self.drag, self.snap = self.drag, None, None
        if not drag["moved"] or not drag.get("preview"):
            self.ghost = None   # a click: the page picture goes on showing it
            self.markups.update()
            self.live.update()
            return
        item = self.item(drag["id"])
        if is_closed(item) and item["kind"] not in BOX_KINDS and G.self_intersects([tuple(p) for p in drag["preview"]]):
            self.error("That edit would make the boundary cross itself.")
            self.ghost = None
            self.markups.update()
            return
        if not self.update_item(drag["id"], points=drag["preview"], **({"angle": drag["angle"]} if drag.get("box") else {})):
            self.ghost = None

    def update_item(self, item_id, **patch):
        items = []
        for item in self.job["items"]:
            if item["id"] == item_id:
                if item.get("holes") and "points" in patch and len(patch["points"]) == len(item["points"]):
                    shift = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(item["points"], patch["points"])]
                    if max(abs(d[0] - shift[0][0]) + abs(d[1] - shift[0][1]) for d in shift) < 1e-6:   # moved: its cut-outs go along
                        patch["holes"] = [[[round(x + shift[0][0], 3), round(y + shift[0][1], 3)] for x, y in hole] for hole in item["holes"]]
                item = {**item, **patch, "modified": time.time()}
                if "points" in patch and item["kind"] in SCALED:
                    region = next((s.get("region") for s in self.job["scales"] if s["id"] == item.get("scale_id")), None)
                    if region and not all(self.inside(p, region) for p in item["points"]):
                        item["scale_id"] = (self.scale_for(item["points"]) or {}).get("id", item["scale_id"])
            items.append(item)
        return self.commit(self.job["scales"], items)

    def delete_selected(self):
        if self.selected:
            item_id, self.selected = self.selected, None
            self.commit(self.job["scales"], [i for i in self.job["items"] if i["id"] != item_id])

    def copy(self):
        item = self.item(self.selected)
        if item:
            self.clipboard = copy.deepcopy(item)
            self.info(f"Copied {item['name']}")
            self.shell.update_actions()

    def paste(self):
        source = self.clipboard
        if not source or not self.job:
            return
        x0, y0, x1, y1 = work_box(self.page_info())
        xs, ys = [p[0] for p in source["points"]], [p[1] for p in source["points"]]
        dx, dy = (self.cursor[0] - min(xs), self.cursor[1] - min(ys)) if self.cursor else (12, 12)
        dx = max(x0 - min(xs), min(x1 - max(xs), dx))
        dy = max(y0 - min(ys), min(y1 - max(ys), dy))
        points = [[round(x + dx, 3), round(y + dy, 3)] for x, y in source["points"]]
        scale = self.scale_for(points) if source["kind"] in SCALED else None
        if source["kind"] in SCALED and not scale:
            self.error("Set a scale on this page before pasting a measurement.")
            return
        if source["kind"] == "snapshot" and not aec.snapshot_file(self.job["path"], source["snapshot"]).exists():
            self.error("That snapshot was taken from another PDF. Take a new Snapshot on this one.")
            return
        now = time.time()
        if source.get("holes"):
            source = {**source, "holes": [[[round(x + dx, 3), round(y + dy, 3)] for x, y in hole] for hole in source["holes"]]}
        item = {**copy.deepcopy(source), "id": str(uuid.uuid4()), "page": self.page, "points": points,
                "scale_id": scale["id"] if scale else None, "author": self.author(), "created": now, "modified": now}
        self.selected = item["id"]
        self.commit(self.job["scales"], self.job["items"] + [item])

    # ---- scales ----
    def populate_scales(self):
        self.scale_combo.blockSignals(True)
        self.scale_combo.clear()
        scales = self.page_scales()
        for scale in scales:
            self.scale_combo.addItem(scale["name"] + (" (region)" if scale.get("region") else ""), scale["id"])
        if not scales:
            self.scale_combo.addItem("No scale", "")
        self.scale_combo.addItem("Set scale…", "@set")
        self.scale_combo.addItem("Calibrate…", "@calibrate")
        active = self.active_scale.get(self.page)
        if not any(s["id"] == active for s in scales):
            active = next((s["id"] for s in scales if not s.get("region")), scales[0]["id"] if scales else "")
        self.scale_combo.setCurrentIndex(max(0, self.scale_combo.findData(active)))
        self.scale_combo.blockSignals(False)

    def on_scale_combo(self, index):
        value = self.scale_combo.itemData(index)
        if value == "@set":
            self.populate_scales()
            self.job and self.scale_dialog()
        elif value == "@calibrate":
            self.populate_scales()
            self.set_tool("calibrate")
        elif value:
            self.active_scale[self.page] = value
            self.live.update()

    def scale_dialog(self, points=None, region=None, message=""):
        dialog = ScaleDialog(self, points=points, region=bool(region), message=message)
        if dialog.exec() != QDialog.Accepted:
            if self.tool == "calibrate":
                self.cancel_draft()
            self.pending_region = self.resume_tool = None
            return
        result = dialog.result_value()
        name = dialog.name.text().strip()
        all_pages = dialog.apply.currentIndex() == 1 and not region
        records = []
        if result[0] == "distance":
            _, distance, unit = result
            base = {"name": name or f"Calibrated {distance:g} {unit}", "page": self.page, "points": [list(p) for p in points],
                    "distance": distance, "unit": unit}
            if region:
                base["region"] = [list(p) for p in region]
            records.append(base)
            if all_pages:
                ratio = distance * G.TO_METRES[unit] / G.dist(*points) / G.METRES_PER_PAPER_POINT
                records += [{"name": base["name"], "page": p["page"], "ratio": ratio} for p in self.job["pages"] if p["page"] != self.page]
        else:
            ratio = result[1]
            pages = [p["page"] for p in self.job["pages"]] if all_pages else [self.page]
            for page in pages:
                record = {"name": name or f"1:{ratio:g}", "page": page, "ratio": ratio}
                if region:
                    record["region"] = [list(p) for p in region]
                records.append(record)
        scales = [{"id": str(uuid.uuid4()), **record} for record in records]
        replacing = {s["page"] for s in scales if not s.get("region")}
        used = {item.get("scale_id") for item in self.job["items"]}
        kept = [s for s in self.job["scales"] if s.get("region") or s["page"] not in replacing or s["id"] in used]
        self.pending_region = None
        self.cancel_draft()
        if self.commit(kept + scales, self.job["items"]):
            for scale in scales:
                self.active_scale[scale["page"]] = scale["id"]
            self.populate_scales()
            self.info(f"Scale {scales[0]['name']} applied" + (f" to {len(scales)} pages" if len(scales) > 1 else ""))
            if self.resume_tool:
                tool, self.resume_tool = self.resume_tool, None
                self.set_tool(tool)

    # ---- settings toggles ----
    def set_snap(self, on):
        self.snap_on = on
        settings.setValue("snap", on)
        if not on:
            self.snap = None
            self.live.update()

    def on_units(self):
        self.units = self.units_combo.currentData()
        settings.setValue("units", self.units)
        self.refresh()

    # ---- refresh ----
    def refresh(self):
        if not self.job:
            return
        self.populate_scales()
        self.markups.update()
        self.live.update()
        self.render_props()
        self.refresh_dock()
        self.shell.update_actions()

    def theme_changed(self):
        """Called by MainWindow.toggle_theme: the Markups list's colours depend on the theme (list_colour), and the page bar's
        arrows are drawn in the theme's ink (they stayed dark and vanished on the dark theme, found 21 Dec 2026)."""
        for name, button in self.nav_buttons.items():
            button.setIcon(icon("page_" + name if name in ("first", "last") else name, None, 16))
        self.refresh_dock()

    def refresh_dock(self):
        if not self.job:
            return
        text = self.filter_text.text().strip().lower()
        status = self.filter_status.currentText()
        kind_filter = self.filter_type.currentIndex()
        page_only = self.filter_scope.currentIndex() == 1
        scales = {s["id"]: s["name"] for s in self.job["scales"]}
        rows = []
        for index, item in enumerate(self.job["items"], 1):
            measure = KINDS.get(item["kind"], (0, 0, 0, 0, False))[4]
            haystack = " ".join([item["name"], item.get("comment", ""), item.get("author", ""), type_of(item)]).lower()
            if (page_only and item["page"] != self.page) or (status != "All status" and item.get("status", "Open") != status) \
                    or (kind_filter == 1 and not measure) or (kind_filter == 2 and measure) or (text and text not in haystack):
                continue
            rows.append((index, item))
        show_totals = self.totals_box.isChecked()
        self.table.setVisible(not show_totals)
        self.totals.setVisible(show_totals)
        self.count_label.setText(f"{len(rows)} of {len(self.job['items'])}")
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        selected_cell = None
        for row, (index, item) in enumerate(rows):
            date = time.strftime("%Y-%m-%d", time.localtime(item["created"])) if item.get("created") else ""
            shown = G.format_quantity(item.get("value"), item.get("unit", ""), self.units)
            if item["kind"] == "coordinate" and item.get("points"):   # 18 Dec 2026: was "0.00 pt"
                shown = "X {:.1f}  Y {:.1f} pt".format(*item["points"][0][:2])
            if item.get("perimeter") is not None and item["kind"] in ("area", "volume"):
                shown += "   ·   P " + G.format_quantity(item["perimeter"], "m", self.units)
            values = [index, item["page"] + 1, type_of(item), item["name"], shown, scales.get(item.get("scale_id"), ""),
                      item.get("status", "Open"), item.get("author", ""), date, item.get("comment", "")]
            for column, value in enumerate(values):
                cell = QTableWidgetItem()
                cell.setData(Qt.DisplayRole, value)
                cell.setData(Qt.UserRole, item["id"])
                if column == 4:
                    cell.setData(Qt.UserRole + 1, item.get("value") or 0)
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if column == 2:
                    cell.setForeground(list_colour(KINDS.get(item["kind"], ("", "#888"))[1]))
                if column == 6:
                    cell.setForeground(QColor(STATUS_COLOURS.get(value, "#888")))
                self.table.setItem(row, column, cell)
            if item["id"] == self.selected:
                selected_cell = self.table.item(row, 0)
        self.table.setSortingEnabled(True)   # sorts the rows again (# newest first by default), so a row number from above is stale
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(9, QHeaderView.Stretch)
        # Highlight the selected markup's row where the sort put it (9 Dec 2026: the row number from before the sort picked the
        # mirror-image row, e.g. Rectangle for an Area); nothing selected or filtered out = no row.
        if selected_cell is not None:
            self.table.selectRow(self.table.row(selected_cell))
            self.table.scrollToItem(selected_cell)
        else:
            self.table.clearSelection()
        if show_totals:
            groups = {}
            for _, item in rows:
                if item["kind"] in ADDITIVE and item.get("unit"):
                    key = (item["name"].lower(), item["kind"])
                    group = groups.setdefault(key, {"name": item["name"], "kind": item["kind"], "unit": item["unit"], "value": 0, "count": 0})
                    group["value"] += item.get("value") or 0
                    group["count"] += 1
            self.totals.setRowCount(len(groups))
            for row, group in enumerate(groups.values()):
                for column, value in enumerate([group["name"], label_of(group["kind"]),
                                                G.format_quantity(group["value"], group["unit"], self.units), group["count"]]):
                    cell = QTableWidgetItem(str(value))
                    if column == 2:
                        cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    self.totals.setItem(row, column, cell)

    def on_table_click(self, row, _column):
        item = self.item(self.table.item(row, 0).data(Qt.UserRole))
        if not item:
            return
        self.selected = item["id"]
        if item["page"] != self.page:
            self.choose_page(item["page"])
        self.canvas.focus(self.scene_points(item["points"]))
        if self.tool != "select":
            self.set_tool("select")
        self.refresh()

    def export(self, fmt):
        if not self.job:
            return
        from app.core import aec, takeoff
        default = str(Path(settings.value("last_dir", "")) / (
            Path(self.job["name"]).stem + f"-markups.{fmt}"))
        build, job, units = (takeoff.export_xlsx if fmt == "xlsx" else takeoff.export_csv), self.job, self.units
        preview.save_file(self, lambda target: Path(target).write_bytes(build(job, units)), default,
                          "Excel workbook (*.xlsx)" if fmt == "xlsx" else "CSV file (*.csv)", "Export Markups list",
                          lambda path: self.saved(path), failed=self.error)

    # ---- properties panel ----
    def render_props(self):
        body = QWidget()
        form = QVBoxLayout(body)
        form.setContentsMargins(10, 8, 10, 8)
        title = QLabel("PROPERTIES", objectName="PanelTitle")
        form.addWidget(title)
        item = self.item(self.selected)
        if not self.job:
            form.addWidget(QLabel("Open a PDF to see properties.", objectName="Muted", wordWrap=True))
        elif item:
            self._item_props(form, item)
        else:
            self._tool_props(form)
        form.addStretch(1)
        swap_scroll_widget(self.props, body)  # rebuilt from fields inside it (Status, reply, Comment)

    def _item_props(self, form, item):
        style = style_of(item)
        head = QLabel(f"<b>{type_of(item)}</b>  <span style='color:gray'>Page {item['page'] + 1}</span>")
        form.addWidget(head)
        quantity = G.format_quantity(item.get("value"), item.get("unit", ""), self.units)
        if quantity:
            form.addWidget(QLabel(quantity, objectName="Quantity"))
        if item.get("perimeter") is not None and item["kind"] in ("area", "volume"):
            form.addWidget(QLabel(f"Perimeter  {G.format_quantity(item['perimeter'], 'm', self.units)}", objectName="Muted"))
        fields = QFormLayout()
        if item["kind"] in TEXT_KINDS:
            name = QPlainTextEdit(item["name"])
            name.setFixedHeight(64)
            name.focusOutEvent = lambda e, w=name: (QPlainTextEdit.focusOutEvent(w, e), self._set_name(item, w.toPlainText()))
            fields.addRow("Text", name)
        else:
            name = QLineEdit(item["name"])
            name.editingFinished.connect(lambda w=name: self._set_name(item, w.text()))
            fields.addRow("Subject", name)
        if item["kind"] in SCALED:
            combo = QComboBox()
            for scale in self.job["scales"]:
                if scale["page"] == item["page"]:
                    combo.addItem(scale["name"], scale["id"])
            combo.setCurrentIndex(max(0, combo.findData(item.get("scale_id"))))
            combo.activated.connect(lambda _i, c=combo: self.update_item(item["id"], scale_id=c.currentData()))
            fields.addRow("Scale", combo)
        if item["kind"] == "volume":
            row = QHBoxLayout()
            depth = QDoubleSpinBox(decimals=3, maximum=1_000_000, value=item.get("depth") or 0)
            unit = QComboBox()
            unit.addItems(["mm", "cm", "m", "in", "ft"])
            unit.setCurrentText(item.get("depth_unit") or "mm")
            depth.editingFinished.connect(lambda d=depth: d.value() > 0 and self.update_item(item["id"], depth=d.value()))
            unit.activated.connect(lambda _i, u=unit: self.update_item(item["id"], depth_unit=u.currentText()))
            row.addWidget(depth)
            row.addWidget(unit)
            fields.addRow("Depth", row)
        status = QComboBox()
        status.addItems(STATUSES)
        status.setCurrentText(item.get("status", "Open"))
        status.activated.connect(lambda _i, s=status: self.update_item(item["id"], status=s.currentText()))
        fields.addRow("Status", status)
        comment = QPlainTextEdit(item.get("comment", ""))
        comment.setFixedHeight(64)
        comment.focusOutEvent = lambda e, w=comment: (QPlainTextEdit.focusOutEvent(w, e),
                                                      w.toPlainText() != item.get("comment", "") and self.update_item(item["id"], comment=w.toPlainText()))
        fields.addRow("Reason for erasure" if item.get("erasure") else "Comment", comment)
        if item.get("erasure"):   # 15 Dec 2026: track which PDF erasures are done in the model
            done_box = QCheckBox("Updated in Model", checked=bool(item.get("model_updated")), objectName="ModelUpdated")
            done_box.toggled.connect(lambda on: self.update_item(item["id"], model_updated=on))
            fields.addRow("", done_box)
        form.addLayout(fields)
        if item["kind"] == "symbol":
            self._symbol_props(form, item)
        if item["kind"] == "snapshot":
            self._snapshot_props(form, item)
        if item["kind"] == "link":
            go = QPushButton(f"Go to page {item.get('link_page', 0) + 1}")
            go.clicked.connect(lambda: self.follow(item))
            form.addWidget(go)
        if COLLABORATION:
            replies = QGroupBox(f"Replies ({len(item.get('replies') or [])})")
            rbox = QVBoxLayout(replies)
            for reply in item.get("replies") or []:
                when = time.strftime("%d %b %H:%M", time.localtime(reply.get("created") or 0))
                rbox.addWidget(QLabel(f"<b>{reply.get('author') or '—'}</b> <span style='color:gray'>{when}</span><br>{reply['text']}", wordWrap=True))
            reply_edit = QLineEdit(placeholderText="Write a reply and press Enter")
            reply_edit.returnPressed.connect(lambda: reply_edit.text().strip() and self.update_item(item["id"], replies=(item.get("replies") or []) + [
                {"id": new_id(), "author": self.author(), "text": reply_edit.text().strip()[:4000], "created": time.time()}]))
            rbox.addWidget(reply_edit)
            form.addWidget(replies)

        appearance = QGroupBox("Appearance")
        grid = QFormLayout(appearance)

        def colour_button(key, value):
            button = QPushButton()
            button.setStyleSheet(f"background:{value}; min-height:20px; border:1px solid #888; border-radius:3px")
            button.clicked.connect(lambda: self._pick_colour(item, key, value))
            return button
        if item["kind"] != "highlight":
            grid.addRow("Colour", colour_button("color", style["color"]))
        if is_closed(item):
            grid.addRow("Fill", colour_button("fill", style["fill"] or style["color"]))
            opacity = QDoubleSpinBox(decimals=2, minimum=0, maximum=1, singleStep=.05, value=style["opacity"])
            opacity.editingFinished.connect(lambda o=opacity: self._set_style(item, opacity=o.value()))
            grid.addRow("Opacity", opacity)
            no_fill = QCheckBox("No fill", checked=not style["fill"] or style["opacity"] == 0)
            no_fill.toggled.connect(lambda on: self._set_style(item, opacity=0 if on else KINDS[item["kind"]][3] or .2,
                                                               fill=style["fill"] or style["color"]))
            grid.addRow(no_fill)
        if item["kind"] not in ("label", "count", "highlight"):
            def live_width(value):   # the markup redraws while the slider is dragged; saved once on release
                self.live_style = (item["id"], {"width": value})
                self.markups.update()

            def save_width(value):
                self.live_style = None
                self._set_style(item, width=value) if value != style["width"] else self.markups.update()
            grid.addRow("Line width (pt)", slider_row(style["width"], .25, 20, .25, live_width, save_width, typed=True))
        if item["kind"] not in NO_LINE_STYLE:
            grid.addRow("Line style", line_style_box(style["line"], lambda line: self._set_style(item, line=line)))
        if item["kind"] not in KEEP_SHAPE:   # symbol text sizes itself to its places
            font = QDoubleSpinBox(decimals=0, minimum=4, maximum=96, value=style["font"])
            font.editingFinished.connect(lambda f=font: self._set_style(item, font=f.value()))
            grid.addRow("Text size (pt)", font)
        # a snapshot is the drawing itself; an erase record is not drawn; a note icon, pen strokes... of another program keep their look
        appearance.setVisible(item["kind"] != "snapshot" and not item.get("erasure") and not fixed_shape(item))
        form.addWidget(appearance)
        stamp = lambda v: time.strftime("%Y-%m-%d %H:%M", time.localtime(v)) if v else "—"
        form.addWidget(QLabel(f"Author: {item.get('author') or '—'}<br>Created: {stamp(item.get('created'))}<br>Modified: {stamp(item.get('modified'))}",
                              objectName="Muted"))
        row = QGridLayout()
        for index, (text, function) in enumerate((("Zoom to", lambda: self.canvas.focus(self.scene_points(item["points"]))),
                               ("Use as tool default", lambda: (settings.setValue(f"style/{item['kind']}", item.get("style") or {}),
                                                                self.info("New markups of this type will use this style."))),
                               ("Delete", self.delete_selected))):
            if item.get("erasure") and text == "Use as tool default":   # nothing drawn, no style to reuse
                continue
            button = QPushButton(text)
            button.clicked.connect(function)
            row.addWidget(button, index // 2, index % 2)
        form.addLayout(row)

    def _symbol_props(self, form, item):
        """Symbol text (one line per text place, each sized to fit) and quarter turns / mirror."""
        count = symbols.place_count(item.get("symbol"))
        if count:
            form.addWidget(QLabel(f"Symbol text: {count} places, one line each (in the order of the default text)"
                                  if count > 1 else "Symbol text", objectName="Muted", wordWrap=True))
            text = QPlainTextEdit(item.get("text") or "")
            text.setObjectName("SymbolText")
            text.setFixedHeight(min(112, 28 + 18 * count))
            text.focusOutEvent = lambda e, w=text: (QPlainTextEdit.focusOutEvent(w, e), self._set_symbol_text(item, w.toPlainText()))
            form.addWidget(text)
        row = QHBoxLayout()
        for label, function in (("Turn 90°", lambda: self.turn_symbol(item)),
                                ("Mirror", lambda: self.update_item(item["id"], mirror=not item.get("mirror")))):
            button = QPushButton(label)
            button.clicked.connect(function)
            row.addWidget(button)
        form.addLayout(row)
        form.addWidget(QLabel("Drag a corner handle to scale it; it keeps its shape.", objectName="Muted", wordWrap=True))

    def _snapshot_props(self, form, item):
        """Snapshot position, size and rotation by value (7 December 2026). X and Y are the top-left corner of the box
        before it is turned; it turns about its centre."""
        (x0, y0), (x1, y1) = item["points"]
        left, top, w0, h0 = min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)
        page = self.job["pages"][item["page"]]
        box = QGroupBox("Position, size and rotation")
        grid = QFormLayout(box)
        number = lambda value, low, high, decimals=2: QDoubleSpinBox(decimals=decimals, minimum=low, maximum=high, value=value,
                                                                     keyboardTracking=False)
        x, y = number(left, 0, page["width"]), number(top, 0, page["height"])
        width, height = number(w0, 4, page["width"]), number(h0, 4, page["height"])
        angle = number(item.get("angle") or 0, -360, 360, 1)
        angle.setSuffix("°")
        keep = QCheckBox("Keep proportions", checked=True)

        def apply(changed):
            w, h = width.value(), height.value()
            if keep.isChecked():
                if changed == "w":
                    h = w * h0 / w0
                elif changed == "h":
                    w = h * w0 / h0
                fit = min(1, page["width"] / w, page["height"] / h)   # never bigger than the sheet
                w, h = w * fit, h * fit
            w, h = min(max(4, w), page["width"]), min(max(4, h), page["height"])
            l = min(max(0, x.value()), page["width"] - w)
            t = min(max(0, y.value()), page["height"] - h)
            points = [[round(l, 3), round(t, 3)], [round(l + w, 3), round(t + h, 3)]]
            turn = round(angle.value() % 360, 1) % 360
            if points != [[round(left, 3), round(top, 3)], [round(left + w0, 3), round(top + h0, 3)]] or turn != (item.get("angle") or 0):
                self.update_item(item["id"], points=points, angle=turn)
        for field, key, label in ((x, "x", "X (pt)"), (y, "y", "Y (pt)"), (width, "w", "Width (pt)"), (height, "h", "Height (pt)"),
                                  (angle, "a", "Rotation")):
            field.setObjectName(f"Snapshot_{key}")
            field.editingFinished.connect(lambda k=key: apply(k))
            grid.addRow(label, field)
        grid.addRow(keep)
        form.addWidget(box)
        form.addWidget(QLabel("Drag a corner to resize it (it keeps its shape), the round handle above it to rotate it, or the "
                              "inside to move it. X and Y are its top-left corner before rotating; it turns about its centre.",
                              objectName="Muted", wordWrap=True))

    def _set_symbol_text(self, item, value):
        value = "\n".join(line.rstrip() for line in value.split("\n")).strip("\n")[:200]
        if value != (item.get("text") or ""):
            self.update_item(item["id"], text=value)

    def turn_symbol(self, item):
        """A quarter turn clockwise about the box centre; the box swaps width and height and stays on the page."""
        (x0, y0), (x1, y1) = item["points"]
        w, h = abs(x1 - x0), abs(y1 - y0)
        info = self.job["pages"][item["page"]]
        if h > info["width"] or w > info["height"]:
            self.error("There is no room to turn it on this sheet. Make it smaller first.")
            return
        left = min(max(0.0, (x0 + x1) / 2 - h / 2), info["width"] - h)
        top = min(max(0.0, (y0 + y1) / 2 - w / 2), info["height"] - w)
        self.update_item(item["id"], points=[[round(left, 3), round(top, 3)], [round(left + h, 3), round(top + w, 3)]],
                         turn=((item.get("turn") or 0) + 90) % 360)

    def _set_name(self, item, value):
        # a text box keeps all its words (22 Dec 2026: leaving the Text box of a long one from another program cut it to 100)
        value = value.strip()[:2000 if item["kind"] in TEXT_KINDS else 100]
        if value and value != item["name"].strip():
            if item["kind"] not in TEXT_KINDS:
                settings.setValue(f"subject/{'line' if is_line(item) else item['kind']}", value)
            self.update_item(item["id"], name=value)

    def _pick_colour(self, item, key, value):
        colour = QColorDialog.getColor(QColor(value), self, "Choose colour")
        if colour.isValid():
            self._set_style(item, **{key: colour.name()})

    def _set_style(self, item, **changes):
        style = {**(item.get("style") or {}), **changes}
        self.update_item(item["id"], style={k: v for k, v in style.items() if v is not None})

    def _tool_props(self, form):
        spec = TOOLS.get(self.tool)
        if spec and spec.get("kind"):
            kind = spec["kind"]
            style = style_of({"kind": kind, "style": self.tool_style(kind) or {}})
            form.addWidget(QLabel(f"<b>{spec.get('label') or label_of(kind)} tool</b>"))
            form.addWidget(QLabel(spec["hint"], objectName="Muted", wordWrap=True))
            grid = QFormLayout()
            button = QPushButton()
            button.setStyleSheet(f"background:{style['color']}; min-height:20px; border:1px solid #888; border-radius:3px")

            def pick():
                colour = QColorDialog.getColor(QColor(style["color"]), self, "Default colour")
                if colour.isValid():
                    settings.setValue(f"style/{kind}", {**(self.tool_style(kind) or {}), "color": colour.name()})
                    self.render_props()
            button.clicked.connect(pick)
            grid.addRow("Colour", button)
            if kind not in ("label", "count", "highlight"):
                grid.addRow("Line width (pt)", slider_row(style["width"], .25, 20, .25, lambda value: None, lambda value: settings.setValue(
                    f"style/{kind}", {**(self.tool_style(kind) or {}), "width": value}), typed=True))
            if kind not in NO_LINE_STYLE:
                grid.addRow("Line style", line_style_box(style["line"], lambda line: settings.setValue(
                    f"style/{kind}", {**(self.tool_style(kind) or {}), "line": line})))
            form.addLayout(grid)
        else:
            form.addWidget(QLabel("Select a markup to edit it, or pick a tool from the ribbon.", objectName="Muted", wordWrap=True))
        # 7 December 2026: the drawing / measuring pointer's size, by slider only (no typing), with a preview
        form.addWidget(QLabel("<b>Pointer size</b>"))
        sample = QLabel(alignment=Qt.AlignCenter, objectName="PointerPreview")
        sample.setPixmap(pointer_preview(pointer_size()))

        def resize_pointer(size):
            settings.setValue("pointer_size", int(size))
            sample.setPixmap(pointer_preview(int(size)))
            self.canvas.update_cursor(Qt.ArrowCursor if self.tool == "select" else Qt.CrossCursor)
        form.addWidget(slider_row(pointer_size(), *POINTER_SIZES, 1, resize_pointer, lambda size: None, decimals=0, suffix=" px"))
        form.addWidget(sample)
        form.addWidget(QLabel(f"<b>Scales on page {self.page + 1}</b>"))
        used = {item.get("scale_id") for item in self.job["items"]}
        scales = self.page_scales()
        if not scales:
            form.addWidget(QLabel("No scale yet. Use Review & Takeoff › Set scale or Calibrate.", objectName="Muted", wordWrap=True))
        for scale in scales:
            row = QHBoxLayout()
            row.addWidget(QLabel(scale["name"] + (" · region" if scale.get("region") else "")), 1)
            remove = QPushButton("Remove", enabled=scale["id"] not in used)
            remove.setToolTip("Measurements use this scale" if scale["id"] in used else "")
            remove.clicked.connect(lambda _=False, sid=scale["id"]: self.commit([s for s in self.job["scales"] if s["id"] != sid], self.job["items"]))
            row.addWidget(remove)
            form.addLayout(row)
        form.addWidget(QLabel("<b>Reviewer</b>"))
        author = QLineEdit(self.author())
        author.editingFinished.connect(lambda: settings.setValue("author", author.text().strip()))
        form.addWidget(QLabel("Your name on new markups", objectName="Muted"))
        form.addWidget(author)

    # ---- Page Labels (Name Builder) ----
    def rail_label(self, info):
        labels = (self.job or {}).get("page_labels")
        return labels[info["page"]] if labels and info["page"] < len(labels) else f"Page {info['page'] + 1}"

    def page_label(self, page):
        return self.rail_label({"page": page})

    def open_page_labels(self):
        if not self.job:
            self.error("Open a PDF first.")
            return
        if not hasattr(self, "label_dialog"):
            self.label_dialog = PageLabelDialog(self)
        self.label_dialog.load()
        self.label_dialog.show()
        self.label_dialog.raise_()

    def pick_region(self, callback, message="Drag a box around the text for the page label (Esc to cancel).", tool="labelpick"):
        """tool "erasepick": a box or any shape (the callback gets [x0, y0, x1, y1] or the corners [(x, y), ...])."""
        self.label_pick = callback
        self.set_tool(tool)
        self.hint.setText(message)
        self.info(message)

    def pick_done(self, picked):
        callback, self.label_pick = getattr(self, "label_pick", None), None
        self.cancel_draft()
        self.set_tool("select")
        callback and callback(picked)

    def apply_page_labels(self, labels, template):
        from app.core import aec as _aec
        try:
            labels = _aec.clean_labels(labels, len(self.job["pages"]))
            saved = engine.save_takeoff(self.job, self.job["scales"], self.job["items"], page_labels=labels, label_template=template)
        except Exception as error:
            self.error(str(error))
            return False
        self.job = saved
        self.pages.set_pages(saved["pages"], self.page_thumbnail, self.rail_label)
        self.pages.set_current(self.page)
        self.refresh()
        self.info(f"{len(labels)} pages labelled." if labels else "Page labels reset to page numbers.")
        return True

    def rename_page(self, page):
        labels = list(self.job.get("page_labels") or [f"Page {i + 1}" for i in range(len(self.job["pages"]))])
        text, ok = QInputDialog.getText(self, "Rename page", f"Label for page {page + 1}:", text=labels[page])
        if ok and text.strip():
            labels[page] = text.strip()
            self.apply_page_labels(labels, self.job.get("label_template"))

    def edit_page(self, action, page):
        """Page panel right-click: Add New Page (blank, after this one), Copy Page (duplicate after it, with its markups)
        or Delete Page. The drawing gets a new stored PDF; Save / Export writes the new page order."""
        if action == "delete" and not confirm_delete(self, page, self.page_label(page),
                                                     sum(1 for item in self.job["items"] if item["page"] == page)):
            return
        self.shell.busy({"add": "Adding a page…", "copy": "Copying the page…", "delete": "Deleting the page…"}[action])
        job_id = self.job["id"]

        def done(result):
            self.shell.busy("")
            if not self.same_drawing(job_id):
                return
            try:
                saved = engine.save_takeoff(self.job, result["scales"], result["items"], path=result["path"], pages=result["pages"],
                                            page_labels=result["page_labels"], page_edits=result["page_edits"])
            except Exception as error:
                self.error(str(error))
                return
            self.undo_stack, self.redo_stack = [], []
            show = page + 1 if action != "delete" else min(page, len(saved["pages"]) - 1)
            self.open_job(saved, show, refresh=True)
            self.info({"add": f"Blank page added as page {page + 2}.", "copy": f"Page {page + 1} copied to page {page + 2}.",
                       "delete": f"Page {page + 1} deleted."}[action] + " Save (Ctrl+S) writes it to your PDF.")
        run_async(aec.edit_pages, self.job, action, page, done=done, failed=lambda message: (self.shell.busy(""), self.error(message)))

    def move_page(self, page, to):
        """Page panel drag (14 Dec 2026): page `page` goes before the page now at place `to`. The drawing gets a new stored
        PDF with its markups, scales, links and page labels moved along (aec.move_page); Save / Export writes the new order."""
        if not self.job or self.tool in ("labelpick", "erasepick"):
            return
        self.shell.busy("Moving the page…")
        job_id = self.job["id"]

        def done(result):
            self.shell.busy("")
            if not self.same_drawing(job_id):
                return
            try:
                saved = engine.save_takeoff(self.job, result["scales"], result["items"], path=result["path"], pages=result["pages"],
                                            page_labels=result["page_labels"], page_edits=result["page_edits"])
            except Exception as error:
                self.error(str(error))
                return
            self.undo_stack, self.redo_stack = [], []
            place = result["order"].index(page)
            self.open_job(saved, place, refresh=True)
            self.info(f"Page {page + 1} moved to place {place + 1}; its markups moved with it. Save (Ctrl+S) writes it to your PDF.")
        run_async(aec.move_page, self.job, page, to, done=done, failed=lambda message: (self.shell.busy(""), self.error(message)))

    # ---- Content › Edit Text (14 Dec 2026) ----
    def page_text_lines(self):
        """This page's text lines (aec.text_lines), read once per stored PDF and page; [] while they load."""
        cache = self.__dict__.setdefault("text_cache", {})
        key = (self.job["path"], self.page)
        if key not in cache:
            cache[key] = None
            run_async(aec.text_lines, self.job, self.page, done=lambda lines: (cache.__setitem__(key, lines), self.live.update()),
                      failed=lambda _message: cache.__setitem__(key, []))
        return cache[key] or []

    def text_line_at(self, point):
        """The smallest text line under `point` (visible page coordinates), or None."""
        if not self.job or not point:
            return None
        hits = [line for line in self.page_text_lines()
                if line["rect"][0] - 1 <= point[0] <= line["rect"][2] + 1 and line["rect"][1] - 1 <= point[1] <= line["rect"][3] + 1]
        return min(hits, key=lambda l: (l["rect"][2] - l["rect"][0]) * (l["rect"][3] - l["rect"][1])) if hits else None

    def edit_text_at(self, point):
        """Edit Text (14 Dec 2026, like Bluebeam): a text box opens right on the line, with its words selected. Enter or
        clicking elsewhere replaces the words in place; Esc leaves them as they were."""
        if getattr(self, "text_changing", False):   # the last change is still being written: it must land first
            self.info("One moment: the last text change is still being written.")
            return
        line = self.text_line_at(point)
        if not line:
            self.info("Point at a line of the sheet's text: it is outlined when you can click it. Scanned sheets have no text (run OCR).")
            return
        self.close_text_editor()
        editor = TextBox(line["text"], self.canvas.viewport())
        editor.cancel = self.close_text_editor
        editor.setObjectName("EditTextBox")
        editor.line, editor.done = line, False
        colour = line["color"] if line["color"] not in ("#ffffff", "#fff") else "#000000"
        editor.setStyleSheet(f"QLineEdit#EditTextBox {{ background: #ffffff; color: {colour}; border: 1px solid #1c7ed6; padding: 0 1px; }}")
        editor.setToolTip("Type the new words. Enter applies, Esc cancels. Empty removes the words.")
        editor.returnPressed.connect(lambda: self.apply_text_editor(editor))
        editor.editingFinished.connect(lambda: self.apply_text_editor(editor))   # clicked elsewhere
        for bar in (self.canvas.horizontalScrollBar(), self.canvas.verticalScrollBar()):
            bar.valueChanged.connect(self.place_text_editor)
        self.text_editor = editor
        self.place_text_editor()
        editor.show()
        editor.selectAll()
        editor.setFocus()
        self.hint.setText("Type the new words. Enter applies, Esc cancels.")

    def place_text_editor(self, *_):
        editor = getattr(self, "text_editor", None)
        if not editor:
            return
        x0, y0, x1, y1 = editor.line["rect"]
        view = self.canvas.mapFromScene(QRectF(x0, y0, x1 - x0, y1 - y0).translated(self.origin)).boundingRect()
        font = QFont("Arial")
        font.setBold("bold" in editor.line["font"].lower())
        font.setPixelSize(max(9, round(view.height() * .85)))
        editor.setFont(font)
        width = max(view.width(), editor.fontMetrics().horizontalAdvance(editor.text() + "MM"), 80)
        editor.setGeometry(view.x() - 3, view.y() - 3, width + 6, max(view.height(), editor.fontMetrics().height()) + 6)

    def close_text_editor(self):
        editor, self.text_editor = getattr(self, "text_editor", None), None
        if editor:
            editor.done = True
            for bar in (self.canvas.horizontalScrollBar(), self.canvas.verticalScrollBar()):
                bar.valueChanged.disconnect(self.place_text_editor)
            editor.hide()
            editor.deleteLater()
            self.canvas.setFocus()

    def apply_text_editor(self, editor):
        if editor.done:
            return
        line, text = editor.line, editor.text()
        self.close_text_editor()
        if text == line["text"]:
            return
        self.shell.busy("Changing the text…")
        job_id, self.text_changing = self.job["id"], True

        def done(result):
            self.shell.busy("")
            self.text_changing = False
            if self.same_drawing(job_id) and self.commit(self.job["scales"], self.job["items"], path=result["path"],
                                                         page_edits=result["page_edits"]):
                self.info("Text changed. Undo (Ctrl+Z) brings the old words back; Save (Ctrl+S) writes it to your PDF.")
        run_async(aec.replace_text, self.job, self.page, line["rect"], text, done=done,
                  failed=lambda message: (self.shell.busy(""), setattr(self, "text_changing", False), self.error(message)))

    # ---- Dynamic Fill, Tool Chest placement, links ----
    # 14 Dec 2026: a click fills the room clicked, a dragged box every closed room wholly inside it. Each area is named after
    # the room name printed inside it; rooms with no name get numbers (the user picks the first) and a numbered stamp.
    def fill_at(self, point):
        self._fill(point=point)

    def fill_box(self, rect):
        self._fill(rect=rect)

    def _fill(self, point=None, rect=None):
        probe = [point] if point else [(rect[0], rect[1]), (rect[2], rect[3])]
        scale = self.scale_for(probe) or (rect and self.scale_for([((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)]))
        if not scale:
            self.error("Set a scale on this page first.")
            return
        self.shell.busy("Finding the boundary…" if point else "Finding the closed areas in the box…")
        job, page, info, gap = self.job, self.page, self.page_info(), self.gap.value()

        least = .5 / G.metres_per_point(scale) ** 2   # 15 Dec 2026: nothing under 0.5 m² (grid bubbles, tags), however big the box

        def find():
            words = aec.page_text(job, page)   # 15 Dec 2026: label letters are not walls, even when they are pixels (OCR, scans)
            shapes = [aec.dynamic_fill(job["path"], info, point, gap, holes=True, words=words)] if point else \
                aec.dynamic_fill_area(job["path"], info, rect, gap, least, words=words)
            return [(shape["points"], shape["holes"], *aec.room_label(job, page, shape["points"], shape["holes"])) for shape in shapes]

        def done(found):
            self.shell.busy("")
            if not self.same_drawing(job["id"]):
                return
            if scale.get("region"):
                found = [f for f in found if all(self.inside(p, scale["region"]) for p in f[0])]
            # 15 Dec 2026: a second box over the same rooms does not fill them twice
            old = [i for i in self.job["items"] if i["page"] == page and i["kind"] == "area" and i.get("comment") == "Dynamic Fill"]
            bounds = lambda pts: (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
            known = [bounds(i["points"]) for i in old]
            fresh = [f for f in found if not any(max(abs(a - b) for a, b in zip(bounds(f[0]), k)) < 2 for k in known)]
            again = len(found) - len(fresh)
            found = fresh
            if not found:
                self.error("The detected boundary leaves the scale region." if point and not again else
                           "Already filled: every closed area here has a Dynamic Fill area." if again else
                           "No closed area lies wholly inside the box. Drag a bigger box, or raise Fill gap to close door openings.")
                return
            unnamed = sum(1 for f in found if not f[2])
            # 15 Dec 2026: the next number not used in THIS PDF (it was one app-wide counter, so a new PDF began at 8)
            used = [int(i["name"][5:]) for i in self.job["items"] if i["kind"] == "area" and re.fullmatch(r"Room \d+", i.get("name") or "")]
            used += [int(i["name"]) for i in self.job["items"] if i["kind"] == "stamp" and i.get("comment") == "Dynamic Fill room number"
                     and (i.get("name") or "").isdigit()]
            number = max(used, default=0) + 1
            if unnamed:
                number, ok = QInputDialog.getInt(self, "Number the rooms",
                                                 f"{unnamed} of {len(found)} area(s) have no room name on the drawing.\n"
                                                 "They get numbered stamps. First number:", number, 0, 99999)
                if not ok:
                    return
            now, items, first = time.time(), [], None
            for points, holes, name, box in found:
                area_id = new_id()
                first = first or area_id
                stamped = not name
                if stamped:
                    name = f"Room {number}"
                    items.append(self.number_stamp(page, points, str(number), now, holes))
                    number += 1
                items.append({"id": area_id, "page": page, "kind": "area", "name": name, "points": points, **({"holes": holes} if holes else {}),
                              **({"stamped": True} if stamped else {"name_box": box} if box else {}),
                              "scale_id": (self.scale_for(points) or scale)["id"], "status": "Open", "author": self.author(),
                              "comment": "Dynamic Fill", "created": now, "modified": now})
            self.selected = first
            if self.commit(self.job["scales"], self.job["items"] + items):
                areas = [self.item(i["id"]) for i in items if i["kind"] == "area"]
                if len(areas) == 1:
                    saved = areas[0]
                    self.info(f"Dynamic Fill: {saved['name']}, area {G.format_quantity(saved['value'], saved['unit'], self.units)}, "
                              f"perimeter {G.format_quantity(saved.get('perimeter'), 'm', self.units)}.")
                else:
                    self.info(f"Dynamic Fill: {len(areas)} areas ({len(areas) - unnamed} named from the drawing, {unnamed} numbered). "
                              "They are listed in Markups." + (f" {again} already filled, left as they were." if again else ""))
        run_async(find, done=done, failed=lambda message: (self.shell.busy(""), self.error(message)))

    def number_stamp(self, page, polygon, text, now, holes=()):
        """A small stamp with the room's number, centred in the room (room_middle); the area's value goes under it."""
        x, y = room_middle(polygon, holes)
        w, h = 22 + 10 * len(text), 22
        # 15 Dec 2026: centred on the room (it sat a stamp height above the middle, so in a desk it covered the top edge);
        # the area's value is drawn just under it (the area's "stamped", see paint_item)
        return {"id": new_id(), "page": page, "kind": "stamp", "name": text, "points": [(x - w / 2, y - h / 2), (x + w / 2, y + h / 2)],
                "scale_id": None, "status": "Open", "author": self.author(), "comment": "Dynamic Fill room number",
                "created": now, "modified": now}


    def arm_template(self, template):
        if not self.job:
            return
        self.set_tool("select")
        self.template = template
        self.canvas.update_cursor(Qt.CrossCursor)
        self.hint.setText(f"Click the drawing to place {template['name']}. Esc cancels.")

    def place(self, template, at):
        self.template = None
        self.canvas.update_cursor(Qt.ArrowCursor)
        points = place_template(template, at)
        x0, y0, x1, y1 = work_box(self.page_info())
        if any(not (x0 <= x <= x1 and y0 <= y <= y1) for x, y in points):
            self.error("Place it fully on the sheet.")
            return
        kind = template["kind"]
        scale = self.scale_for(points) if kind in SCALED else None
        if kind in SCALED and not scale:
            self.error("Set a scale on this page before placing a measurement.")
            return
        now = time.time()
        item = {"id": new_id(), "page": self.page, "kind": kind, "name": template["name"][:100], "points": points,
                "scale_id": scale["id"] if scale else None, "status": "Open", "author": self.author(), "comment": "",
                "created": now, "modified": now, "style": template.get("style") or None, "symbol": template.get("symbol")}
        for key in ("text", "turn", "mirror", "snapshot", "angle"):   # symbols and snapshots
            if template.get(key) is not None:
                item[key] = template[key]
        if kind == "symbol" and "text" not in item:
            item["text"] = symbols.default_text(template.get("symbol"))
        self.selected = item["id"]
        if self.commit(self.job["scales"], self.job["items"] + [item]) and kind == "symbol":
            self.info("Symbol placed. Double-click it to edit its text; Properties also turn and mirror it. Drag a corner to scale it.")

    def on_double(self, raw):
        if self.draft:
            self.finish()
            return
        item = self.item(self.hit_test((raw.x(), raw.y())))
        if item and item["kind"] == "link":
            self.follow(item)
        elif item and item["kind"] == "symbol":   # edit its text, as in Bluebeam
            self.selected = item["id"]
            self.refresh()
            self.side_tabs.setCurrentWidget(self.props)
            text = self.props.widget().findChild(QPlainTextEdit, "SymbolText")
            if text:
                text.setFocus()
                text.selectAll()

    def follow(self, item):
        target = item.get("link_page")
        if target is not None and 0 <= target < len(self.job["pages"]):
            self.choose_page(target)
            self.info(f"Page {target + 1}")

    # ---- Content: Symbols, Erase Content, Snapshot ----
    def show_symbols(self):
        """Ribbon › Content › Symbols: the Tool Chest on the Design symbols set."""
        self.side_tabs.setCurrentWidget(self.chest)
        if self.chest.current_set() is None or self.chest.current_set()["name"] not in ("Design symbols", "Construction symbols"):
            self.chest.reload("Design symbols")
        self.info("Click a symbol, then click the sheet (or drag it there). Switch the set to Construction symbols for more.")

    def region_picture(self, rect, markups=False):
        """A small picture of the box `rect` on this page (with the PDF's own markups: both tools take them), for the
        Erase Content and Snapshot dialogs. `markups`: also this tool's markups as on screen (Erase Content takes pasted
        snapshots, so the picture must show them: before 7 December 2026 a box over a snapshot showed a white picture)."""
        info = self.page_info()
        box = (max(0, floor(rect[0])), max(0, floor(rect[1])), min(ceil(info["width"]), ceil(rect[2])), min(ceil(info["height"]), ceil(rect[3])))
        try:
            density = min(4.0, 440 / max(box[2] - box[0], box[3] - box[1], 1))
            image = image_from_png(engine.detail(self.job["path"], info, box, density, annots=True, gray=False, thin=False,
                                                 marks=self.natives()[1].get(self.page)))
        except Exception:
            return None
        if markups:
            painter = QPainter(image)
            try:   # 9 Dec 2026: a painter left open by an error outlives its picture and crashes Qt later (Qt6Gui)
                painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
                painter.scale(image.width() / max(box[2] - box[0], 1), image.height() / max(box[3] - box[1], 1))
                painter.translate(-box[0], -box[1])
                for item in self.job["items"]:
                    if item["page"] == self.page and item["id"] not in self.natives()[0]:
                        paint_item(painter, item, self.units, .6,
                                   picture=self.snapshot_image(item, wait=True) if item["kind"] == "snapshot" else None)
            finally:
                painter.end()
        return QPixmap.fromImage(image)

    def erase_content(self):
        if not self.job:
            self.error("Open a PDF first.")
            return
        self.pick_region(self._erase_picked, TOOLS["erasepick"]["hint"], tool="erasepick")

    def _erase_picked(self, picked):
        if not picked:
            return
        shape = [tuple(p) for p in picked] if isinstance(picked[0], (list, tuple)) else None
        if shape:
            xs, ys = [x for x, _ in shape], [y for _, y in shape]
            rect = [min(xs), min(ys), max(xs), max(ys)]
        else:
            rect = [min(picked[0], picked[2]), min(picked[1], picked[3]), max(picked[0], picked[2]), max(picked[1], picked[3])]
        size = f"{(rect[2] - rect[0]) * 25.4 / 72:.0f} × {(rect[3] - rect[1]) * 25.4 / 72:.0f} mm"
        picture = self.region_picture(rect, markups=True)
        if shape and picture is not None:   # outline the shape on the picture; the part outside it stays
            painter = QPainter(picture)
            try:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(QPen(QColor("#e03131"), 2))
                kx, ky = picture.width() / max(rect[2] - rect[0], 1), picture.height() / max(rect[3] - rect[1], 1)
                painter.drawPolygon(QPolygonF([QPointF((x - rect[0]) * kx, (y - rect[1]) * ky) for x, y in shape]))
            finally:
                painter.end()
        what = f"this {len(shape)}-corner shape ({size} across)" if shape else f"this {size} box"
        dialog = PagesDialog(self, "Erase Content", f"Erase everything inside {what} (text, lines, images and pasted "
                             "snapshots) at the same place on:", picture,
                             [("this", "This page"), ("all", "All pages"), ("range", "Pages:")], len(self.job["pages"]), self.page,
                             "Erase", reason=True)
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            pages, reason = dialog.pages(), dialog.reason.text().strip()
        finally:
            dialog.deleteLater()   # it holds a picture of the box; it used to stay in memory all session (9 Dec 2026)
        self.shell.busy(f"Erasing on {len(pages)} page{'s' if len(pages) != 1 else ''}…")
        job_id = self.job["id"]

        # 15 Dec 2026: each erased page gets an entry in the Markups list with the reason (its comment, editable in Properties)
        # and Updated in Model (to track what is done in the model). 16 Dec 2026: it keeps the erased shape (for Zoom to) but
        # draws nothing on the page and is saved as an invisible PDF comment (aec._export_pdf)
        outline = shape or [(rect[0], rect[1]), (rect[2], rect[1]), (rect[2], rect[3]), (rect[0], rect[3])]
        now = time.time()
        records = [{"id": new_id(), "page": page, "kind": "polygon", "name": "Erased content", "points": outline, "erasure": True,
                    "model_updated": False, "comment": reason, "status": "Open", "author": self.author(), "created": now, "modified": now}
                   for page in pages]

        def done(result):
            self.shell.busy("")
            if self.same_drawing(job_id) and self.commit(self.job["scales"], result["items"] + records, path=result["path"],
                                                         page_edits=result["page_edits"]):
                count, snaps = result["erased"], result["snapshots"]
                self.info(f"Erased on {count} page{'s' if count != 1 else ''}"
                          + (f", including {snaps} pasted snapshot{'s' if snaps != 1 else ''}" if snaps else "")
                          + ". Each page has an Erased content entry in the Markups list (reason and Updated in Model in Properties). "
                          "Undo (Ctrl+Z) brings it back; Save (Ctrl+S) writes it to your PDF.")
        run_async(aec.erase_region, self.job, pages, rect, self.page, shape, done=done,
                  failed=lambda message: (self.shell.busy(""), self.error(message)))

    def add_watermark(self, found=None):
        """Content › Watermark: the font this PDF uses is found first (17 Dec 2026, in the PDF worker, once per stored copy),
        then the dialog, then the watermark drawn into a new stored copy (Undo goes back)."""
        if not self.job:
            self.error("Open a PDF first.")
            return
        fonts = self.__dict__.setdefault("found_fonts", {})
        if found is None and self.job["path"] not in fonts:
            path, job_id = self.job["path"], self.job["id"]

            def done(result):
                self.shell.busy("")
                fonts[path] = result
                if self.same_drawing(job_id):
                    self.add_watermark(result)

            def failed(message):   # unreadable text layer: the dialog still opens, with no font chosen
                self.shell.busy("")
                fonts[path] = {"chars": 0, "total": 0, "error": message}
                if self.same_drawing(job_id):
                    self.add_watermark(fonts[path])
            self.shell.busy("Reading the fonts in this PDF…")
            run_async(aec.dominant_font, path, done=done, failed=failed)
            return
        try:
            last = json.loads(settings.value("watermark", "") or "null")
        except ValueError:
            last = None
        dialog = WatermarkDialog(self, last, found if found is not None else fonts.get(self.job["path"]))
        if dialog.exec() != QDialog.Accepted:
            return
        spec, pages = dialog.spec(), dialog.pages()
        settings.setValue("watermark", json.dumps(spec))
        self.shell.busy(f"Adding the watermark to {len(pages)} page{'s' if len(pages) != 1 else ''}…")
        job_id = self.job["id"]

        def done(result):
            self.shell.busy("")
            if self.same_drawing(job_id) and self.commit(self.job["scales"], self.job["items"], path=result["path"], page_edits=result["page_edits"]):
                count = result["marked"]
                self.info(f"Watermark added to {count} page{'s' if count != 1 else ''}. Undo (Ctrl+Z) removes it; Save (Ctrl+S) "
                          "writes it to your PDF.")
        run_async(aec.add_watermark, self.job, pages, spec, done=done,
                  failed=lambda message: (self.shell.busy(""), self.error(message)))

    def snapshot(self):
        if not self.job:
            self.error("Open a PDF first.")
            return
        self.pick_region(self._snapshot_picked, "Drag a box around the part of the sheet to copy. Esc cancels.")

    def _snapshot_picked(self, rect):
        if not rect:
            return
        rect = [min(rect[0], rect[2]), min(rect[1], rect[3]), max(rect[0], rect[2]), max(rect[1], rect[3])]
        source = self.page
        dialog = PagesDialog(self, "Snapshot", "Paste this part of the sheet:", self.region_picture(rect),
                             [("others", "At the same place on all other pages"), ("range", "At the same place on pages:"),
                              ("place", "Where I click (on any page)")], len(self.job["pages"]), source, "Paste")
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            pages = dialog.pages()
        finally:
            dialog.deleteLater()   # it holds a picture of the part; it used to stay in memory all session (9 Dec 2026)
        self.shell.busy("Copying the snapshot…")
        job_id = self.job["id"]

        def done(snap_id):
            self.shell.busy("")
            if not self.same_drawing(job_id):
                return
            template ={"name": f"Snapshot of {self.page_label(source)}"[:100], "kind": "snapshot", "snapshot": snap_id,
                        "size": [rect[2] - rect[0], rect[3] - rect[1]]}
            if pages is None:
                self.arm_template(template)
                return
            now, items, other_size = time.time(), [], 0
            home = self.job["pages"][source]
            for page in pages:
                info = self.job["pages"][page]
                size = (info["width"], info["height"])
                box = aec.corresponding_box(rect, (home["width"], home["height"]), size)
                if aec.box_fits(box, size):
                    other_size += box != rect
                    items.append({"id": new_id(), "page": page, "kind": "snapshot", "name": template["name"], "snapshot": snap_id,
                                  "points": [[box[0], box[1]], [box[2], box[3]]], "status": "Open", "author": self.author(),
                                  "comment": "", "created": now, "modified": now})
            if not items:
                self.error("The box does not fit on any of those pages.")
                return
            if self.commit(self.job["scales"], self.job["items"] + items):
                skipped = len(pages) - len(items)
                self.info(f"Snapshot pasted on {len(items)} page{'s' if len(items) != 1 else ''} at the same place"
                          + (f" ({other_size} page{'s' if other_size != 1 else ''} of another size: the same distance from the "
                             "nearest corner)" if other_size else "")
                          + (f" ({skipped} smaller page{'s' if skipped != 1 else ''} skipped)" if skipped else "")
                          + ". Each is a markup: drag it, or Delete it. Save (Ctrl+S) writes them into the PDF.")
        run_async(aec.make_snapshot, self.job, source, rect, done=done,
                  failed=lambda message: (self.shell.busy(""), self.error(message)))

    def snapshot_image(self, item, wait=False):
        """A snapshot's picture, rendered once from its PDF and shared by every pasted copy. Without `wait` it loads in
        the background (None until then, when the drawing repaints)."""
        snap_id = item.get("snapshot")
        if snap_id in SNAPSHOT_IMAGES or not self.job:
            return SNAPSHOT_IMAGES.get(snap_id)
        loading = self.__dict__.setdefault("snapshots_loading", set())
        if snap_id in loading and not wait:
            return None
        (x0, y0), (x1, y1) = item["points"]
        scale = min(6.0, 3000 / max(abs(x1 - x0), abs(y1 - y0), 1))   # sharp when zoomed in, at most 3000 px
        path = aec.snapshot_file(self.job["path"], snap_id)
        render = lambda: rendering.render_png(str(path), 0, scale, annots=False) if path.exists() else b""

        def done(png):
            loading.discard(snap_id)
            SNAPSHOT_IMAGES[snap_id] = image_from_png(png) if png else None
            self.markups.update()
        if wait:
            try:
                done(render())
            except Exception:
                done(b"")
            return SNAPSHOT_IMAGES[snap_id]
        loading.add(snap_id)
        run_async(render, done=done, failed=lambda _message: done(b""))
        return None

    # ---- text, OCR, sheet index, batch tools ----
    def search_text(self, query):
        if not self.job or not query.strip():
            return
        self.shell.busy("Searching…")
        run_async(aec.search, self.job, query, done=lambda hits: (self.shell.busy(""), self.search_panel.show_results(hits)),
                  failed=lambda message: (self.shell.busy(""), self.error(message)))

    def show_hit(self, hit):
        if hit["page"] != self.page:
            self.choose_page(hit["page"])
        if not hit.get("rect"):
            return
        x0, y0, x1, y1 = hit["rect"]
        # marked like a Find bar match (10 Dec 2026); the view also stays on it once a newly opened page has loaded
        self.canvas.show_marks(self.page_layers[self.page], [hit["rect"]], hit["rect"])
        self.snap = (((x0 + x1) / 2, (y0 + y1) / 2), "Center")
        self.live.update()

    # ---- Find bar (Ctrl+F, find.FindBar, 10 December 2026): the drawing in the tab in front, OCR text included ----
    def find_documents(self):
        return [{"label": "", "job": self.job}] if self.job else []

    def show_find(self, _index, hit, page_hits):
        if hit["page"] != self.page:
            self.choose_page(hit["page"])
        if self.page in self.page_layers:
            self.canvas.show_marks(self.page_layers[self.page], [h["rect"] for h in page_hits if h.get("rect")], hit.get("rect"))

    def clear_find(self):
        self.canvas.clear_marks()

    def run_ocr(self, pages):
        if not self.job:
            return
        if not aec.ocr_available():
            self.error("OCR is not installed in this copy of Skets Trace PDF.")
            return
        pages = pages if pages is not None else list(range(len(self.job["pages"])))
        self.shell.busy(f"Reading text on {len(pages)} page(s)…")
        job = self.job
        run_async(lambda: sum(len(aec.page_text(job, page, force_ocr=page in pages and len(pages) == 1)) for page in pages),
                  done=lambda count: (self.shell.busy(""), self.info(f"{count} words are now searchable.")),
                  failed=lambda message: (self.shell.busy(""), self.error(message)))

    def open_sheet_index(self):
        """Sheet index (14 Dec 2026): Default or Manual, Build index, Export to Excel (SheetIndexDialog)."""
        if not self.job:
            self.error("Open a PDF first.")
            return
        if not hasattr(self, "sheet_dialog"):
            self.sheet_dialog = SheetIndexDialog(self)
        self.sheet_dialog.load()
        self.sheet_dialog.show()
        self.sheet_dialog.raise_()

    def build_sheet_index(self, template=None, done=None):
        """template: the Sheet index dialog's choice (kept with the drawing, so bookmarks and Batch Link use it too)."""
        if not self.job:
            return
        if template is not None and template != self.job.get("sheet_index_template"):
            try:
                self.job = engine.save_takeoff(self.job, self.job["scales"], self.job["items"], sheet_index_template=template)
            except Exception as error:
                self.error(str(error))
                return
        self.shell.busy("Reading sheet numbers…")
        job, then = self.job, done

        def done(index):
            self.shell.busy("")
            if not self.same_drawing(job["id"]):
                return
            then and then(index)
            numbers ={entry["page"]: entry["number"] + (f" · {entry['revision']}" if entry["revision"] else "") for entry in index}
            self.pages.set_pages(job["pages"], self.page_thumbnail,
                                 lambda info: self.rail_label(info) if job.get("page_labels") else
                                 f"Page {info['page'] + 1}" + (f"\n{numbers[info['page']]}" if numbers.get(info["page"]) else ""))
            self.search_panel.show_index(index, (job.get("sheet_index_template") or {}).get("separator", "   "))
            self.side_tabs.setCurrentWidget(self.search_panel)
            self.pages.set_current(self.page)
            found = sum(1 for n in numbers.values() if n)
            self.info(f"Sheet numbers found on {found} of {len(numbers)} pages.")
        run_async(aec.sheet_index, job, done=done, failed=lambda message: (self.shell.busy(""), self.error(message)))

    def batch_link(self):
        if not self.job:
            return
        self.shell.busy("Linking sheet references…")
        run_async(aec.batch_link, self.job, done=lambda items, job_id=self.job["id"]: self._linked(items, job_id),
                  failed=lambda message: (self.shell.busy(""), self.error(message)))

    def _linked(self, items, job_id):
        self.shell.busy("")
        if not self.same_drawing(job_id):
            return
        added =sum(1 for i in items if i["kind"] == "link") - sum(1 for i in self.job["items"] if i["kind"] == "link" and i.get("author") != "Batch Link")
        if self.commit(self.job["scales"], items):
            self.info(f"{added} sheet references linked. Double-click a blue box to jump to its sheet.")

    def slip_sheet(self):
        if not self.job:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Revised sheets to slip in (one or more PDFs)", settings.value("last_dir", ""), "PDF drawings (*.pdf)")
        if not paths:
            return
        options = SlipOptionsDialog(self, len(paths))
        if options.exec() != QDialog.Accepted:
            return
        old_sheets, stamp = options.choice()
        settings.setValue("slip_old_sheets", old_sheets)
        settings.setValue("slip_stamp", stamp)
        self.shell.busy("Comparing the sheets and replacing the revised ones…")
        job = self.job
        listed = lambda names: ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")

        def done(result):
            self.shell.busy("")
            if not self.same_drawing(job["id"]):
                return
            unchanged = [n for r in result["reports"] for n in r.get("unchanged", [])]
            skipped = result.get("skipped") or []
            lost = "; ".join(f"{r['file']} page{'s' if len(r['unmatched_pages']) > 1 else ''} {', '.join(map(str, r['unmatched_pages']))}"
                             for r in result["reports"] if r.get("unmatched_pages"))
            lost = f" Not matched to any sheet, left out: {lost}." if lost else ""
            if result.get("nothing"):   # 16 Dec 2026: every matched sheet is unchanged: nothing replaced, the drawing stays as it was
                self.info("No sheet changed: " + (f"{listed(unchanged)} {'is' if len(unchanged) == 1 else 'are'} the same as in this set, "
                          "so nothing was replaced." if unchanged else "nothing was replaced.")
                          + (f" No match in: {', '.join(skipped)}." if skipped else "") + lost)
                return
            try:
                saved = engine.save_takeoff(self.job, result["scales"], result["items"], path=result["path"], pages=result["pages"],
                                            slip_revision=result["slip_revision"], slip_log=result["slip_log"],
                                            page_labels=result.get("page_labels"))
            except Exception as error:
                self.error(str(error))
                return
            self.undo_stack, self.redo_stack = [], []
            self.open_job(saved, self.page, refresh=True)
            done_now = result["slip_log"][len(job.get("slip_log", [])):]
            replaced = [n for entry in done_now for n in entry.get("replaced", [])]
            added = [n for entry in done_now for n in entry.get("added", [])]
            kept = {"after": "kept after each new sheet", "end": "kept at the end", "remove": "removed"}[old_sheets]
            stamped = ", stamped SUPERSEDED" if stamp and old_sheets != "remove" else ""
            # 18 Dec 2026: short (it listed every sheet and file and ran to five lines over the drawing); the sheets are in the log
            parts = [f"Replaced {len(replaced)} sheet{'s' if len(replaced) != 1 else ''} ({listed(replaced)}), markups moved; "
                     f"old sheets {kept}{stamped}." if replaced else "",
                     f"Added {len(added)} ({listed(added)})." if added else "",
                     f"{len(unchanged)} unchanged." if unchanged else "",
                     f"No match in: {', '.join(skipped)}." if skipped else ""]
            self.info(" ".join(p for p in parts if p) + lost)

        def run_all():
            current, skipped, reports, changed = dict(job), [], [], False
            for path in paths:
                try:
                    result = aec.slip_sheet(current, path, old_sheets, stamp)
                except ValueError:
                    skipped.append(Path(path).name)
                    continue
                reports.append(result)
                if not result.get("nothing"):
                    current, changed = {**current, **{k: v for k, v in result.items() if k in SLIP_KEYS}}, True
            if len(skipped) == len(paths):
                raise ValueError("No revised sheet matched a sheet number or file name in this set.")
            return {**current, "skipped": skipped, "reports": reports, "nothing": not changed}
        run_async(run_all, done=done, failed=lambda message: (self.shell.busy(""), self.error(message)))

    def export_pdf(self):
        self.save_pdf(ask=True)

    # ---- collaboration ----
    def export_package(self, path=None):
        if not self.job:
            return
        data = json.dumps(aec.package(self.job, self.author()))
        if path:   # the shared review folder: written straight away
            Path(path).write_text(data, encoding="utf8")
            return path
        preview.save_file(self, lambda target: Path(target).write_text(data, encoding="utf8"),
                          Path(settings.value("last_dir", "")) / (Path(self.job["name"]).stem + f"__{self.author()}.tracepdf.json"),
                          "Skets Trace PDF markups (*.json)", "Export markup package", self.saved,
                          failed=self.error)

    def merge_data(self, data, label, quiet=False):
        try:
            scales, items, summary = aec.merge(self.job, data)
        except ValueError as error:
            self.error(f"{label}: {error}")
            return False
        if not summary["added"] and not summary["updated"]:
            return True
        self._merging = True
        try:
            if self.commit(scales, items):
                self.info(f"{label}: {summary['added']} new and {summary['updated']} updated markups merged.")
        finally:
            self._merging = False
        return True

    # Live sync: a folder watcher merges colleagues' packages within seconds; your changes are published after each save.
    def set_live_sync(self, on):
        folder = settings.value("sync_folder", "")
        if on and not folder:
            self.live_action.setChecked(False)
            self.error("Choose a shared review folder first (Review & Takeoff › Collaborate › Sync folder).")
            return
        self.live_sync = bool(on)
        if not hasattr(self, "watcher"):
            from PySide6.QtCore import QFileSystemWatcher
            self.watcher = QFileSystemWatcher(self)
            self.merge_timer = QTimer(self, singleShot=True, interval=1200, timeout=lambda: self.sync_folder(publish=False))
            self.publish_timer = QTimer(self, singleShot=True, interval=1500, timeout=self.publish_mine)
            self.poll_timer = QTimer(self, interval=30000, timeout=lambda: self.sync_folder(publish=False))  # network shares can miss events
            self.watcher.directoryChanged.connect(lambda _p: self.merge_timer.start())
            self.watcher.fileChanged.connect(lambda _p: self.merge_timer.start())
        for path in self.watcher.directories() + self.watcher.files():
            self.watcher.removePath(path)
        if on:
            self.watcher.addPath(folder)
            self.poll_timer.start()
            self.sync_now()
        else:
            self.poll_timer.stop()
        self.info("Live sync on: changes in the shared folder are merged automatically." if on else "Live sync off.")

    def publish_mine(self):
        folder = settings.value("sync_folder", "")
        if self.job and folder:
            try:
                self.export_package(str(Path(folder) / f"{Path(self.job['name']).stem}__{self.author()}.tracepdf.json"))
            except OSError as error:
                self.error(f"Could not publish to the shared folder: {error}")

    def sync_folder(self, publish=True):
        folder = settings.value("sync_folder", "")
        if not self.job or not folder:
            return 0
        stem = Path(self.job["name"]).stem
        merged = 0
        for path in sorted(Path(folder).glob(f"{stem}__*.tracepdf.json")):
            if path.name == f"{stem}__{self.author()}.tracepdf.json":
                continue
            try:
                merged += self.merge_data(json.loads(path.read_text(encoding="utf8")), path.name, quiet=True)
            except (OSError, ValueError):
                continue  # a colleague's file may be half-written; the next change event retries
        if publish:
            self.publish_mine()
        return merged

    def import_package(self):
        if not self.job:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import markup package", settings.value("last_dir", ""), "Skets Trace PDF markups (*.json)")
        if path:
            try:
                self.merge_data(json.loads(Path(path).read_text(encoding="utf8")), Path(path).name)
            except ValueError as error:
                self.error(f"Not a markup package: {error}")

    def export_xfdf(self):
        if not self.job:
            return
        job = self.job
        preview.save_file(self, lambda target: Path(target).write_bytes(aec.export_xfdf(job)),
                          Path(settings.value("last_dir", "")) / (Path(job["name"]).stem + ".xfdf"), "XFDF (*.xfdf)", "Export XFDF",
                          self.saved, failed=self.error)

    def import_xfdf(self):
        if not self.job:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import XFDF", settings.value("last_dir", ""), "XFDF (*.xfdf *.xml)")
        if not path:
            return
        try:
            incoming = aec.import_xfdf(self.job, Path(path).read_bytes(), self.author())
        except Exception as error:
            self.error(f"Could not read {Path(path).name}: {error}")
            return
        known = {i["id"] for i in self.job["items"]}
        new = [{k: v for k, v in i.items() if v is not None} for i in incoming if i["id"] not in known]
        if self.commit(self.job["scales"], self.job["items"] + new):
            self.info(f"{len(new)} XFDF markups imported.")

    def choose_sync_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Shared review folder (for example on the project network drive)", settings.value("sync_folder", ""))
        if folder:
            settings.setValue("sync_folder", folder)
            self.sync_now()

    def sync_now(self):
        folder = settings.value("sync_folder", "")
        if not self.job or not folder:
            self.error("Choose a shared review folder first (Review & Takeoff › Collaborate › Sync folder).")
            return
        stem = Path(self.job["name"]).stem
        merged = 0
        for path in sorted(Path(folder).glob(f"{stem}__*.tracepdf.json")):
            if path.name == f"{stem}__{self.author()}.tracepdf.json":
                continue
            try:
                merged += self.merge_data(json.loads(path.read_text(encoding="utf8")), path.name)
            except (OSError, ValueError) as error:
                self.error(f"Skipped {path.name}: {error}")
        try:
            mine = self.export_package(str(Path(folder) / f"{stem}__{self.author()}.tracepdf.json"))
        except OSError as error:
            self.error(f"Could not write to the shared folder: {error}")
            return
        self.info(f"Synced with {folder}: merged {merged} reviewer package(s) and published yours.")

    # ---- messages ----
    def error(self, message, kind="error", saved=None):
        """A message over the drawing. 18 Dec 2026: in the top-right corner (bottom right covered the title block); saved: a
        file that was written, named without its folder and with a Show in folder link, shown a little longer."""
        self.banner_path = saved
        if saved:
            message = f"{html.escape(message)} &nbsp;<a href='folder' style='color:white'>Show in folder</a>"
        self.banner.setTextFormat(Qt.RichText if saved else Qt.PlainText)
        self.banner.setProperty("kind", kind)
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)
        self.banner.setText(message)
        self.banner.setMaximumWidth(460)
        # as wide as the text needs, up to 460 px (a word-wrapped label chose a narrow box and broke short messages in two)
        plain = re.sub(r"<[^>]+>", "", message).replace("&nbsp;", " ")
        self.banner.setMinimumWidth(min(460, self.banner.fontMetrics().horizontalAdvance(html.unescape(plain)) + 34))
        self.banner.adjustSize()
        self.banner.move(self.canvas.width() - self.banner.width() - 14, 14)
        self.banner.show()
        self.banner.raise_()
        self.banner_timer.start(9000 if saved else 5000)

    def info(self, message):
        self.error(message, "info")

    def saved(self, path):
        self.error(f"Saved {Path(path).name}.", "info", saved=str(path))

    def show_saved(self, path):
        from .pdf_tools import show_in_folder
        show_in_folder(path)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self.canvas.space = True
            self.canvas.update_cursor()
            return True
        if event.type() == QEvent.KeyRelease and event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self.canvas.space = False
            self.canvas.update_cursor(Qt.ArrowCursor if self.tool == "select" else Qt.CrossCursor)
            return True
        if event.type() in (QEvent.KeyPress, QEvent.KeyRelease) and event.key() == Qt.Key_Shift:
            self.live.update()
        if watched is self.canvas.viewport() and event.type() in (QEvent.DragEnter, QEvent.DragMove):
            if event.mimeData().hasFormat(MIME) and self.job:
                event.acceptProposedAction()
                return True
        if watched is self.canvas.viewport() and event.type() == QEvent.Drop and event.mimeData().hasFormat(MIME):
            template = json.loads(bytes(event.mimeData().data(MIME)).decode())
            scene = self.local(self.canvas.mapToScene(event.position().toPoint()), pick=True)
            self.place(template, (scene.x(), scene.y()))
            event.acceptProposedAction()
            return True
        if event.type() == QEvent.Leave and watched is self.canvas.viewport():
            self.cursor, self.snap = None, None
            self.hud.hide()
            self.live.update()
        return False
