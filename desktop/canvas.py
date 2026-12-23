"""Native PDF canvas: QGraphicsView in PDF-point scene coordinates.

Each sheet is a PageLayer holding a whole-page preview plus a sharp crop of the visible area that is re-rendered
shortly after zooming or panning stops, at exactly the screen's pixels per point, and copied 1:1 onto the screen.
Overlay Pages stacks two layers with colour + multiply compositing. Tools add their own QGraphicsItems on top in
the same coordinates.
"""
from math import ceil, floor

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView

from app.core.overlay import MAX_DETAIL_EDGE, MAX_DETAIL_PIXELS, MAX_DETAIL_SCALE
from .widgets import colours, image_from_png, run_async

PRINT_DPI = 300    # ponytail: prints stop at 300 dpi (sharp for drawings); raise it for plotters, at the cost of print time
PRINT_TILE = 2800  # px per print tile side: under the engine's 4096 px edge and 12 Mpx limits


_precision = {}
POINTER_SIZES = (15, 81)      # smallest and largest pointer in pixels; Properties > Pointer size slides between them
POINTER_DEFAULT = 31


def pointer_size():
    from PySide6.QtCore import QSettings
    try:
        size = int(QSettings("SKETS Studio", "Trace PDF").value("pointer_size", POINTER_DEFAULT))
    except (TypeError, ValueError):
        size = POINTER_DEFAULT
    return max(POINTER_SIZES[0], min(POINTER_SIZES[1], size))


def pointer_pixmap(size, ratio=1.0):
    """The drawing and measuring pointer (7 December 2026): see-through arms and ring, each with a clear dark border, so
    the line or corner under it stays visible, and a solid red centre dot with a white ring on the exact point."""
    n = round(size * ratio) | 1               # odd size in screen pixels, so one pixel is the centre (the hot spot)
    c, half = n // 2 + .5, n // 2
    gap = max(4, round(5 * ratio))
    pixmap = QPixmap(n, n)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    radius = half - 1.5 * ratio
    painter.setBrush(QColor(255, 255, 255, 40))                        # a faint see-through disc
    painter.setPen(QPen(QColor(0, 0, 0, 170), 1.2 * ratio))            # the border of the whole pointer
    painter.drawEllipse(QPointF(c, c), radius, radius)
    painter.setBrush(Qt.NoBrush)
    for colour, width in ((QColor(255, 255, 255, 120), 3 * ratio), (QColor(0, 0, 0, 130), 1 * ratio)):   # edge, then arm
        painter.setPen(QPen(colour, width, Qt.SolidLine, Qt.FlatCap))
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            painter.drawLine(QPointF(c + dx * gap, c + dy * gap), QPointF(c + dx * (half - 1), c + dy * (half - 1)))
    dot = 2.4 * ratio                                                   # about 6 px across with its white ring
    painter.setPen(QPen(QColor(255, 255, 255), 1 * ratio))
    painter.setBrush(QColor("#e03131"))
    painter.drawEllipse(QPointF(c, c), dot, dot)                        # the centre point, always fully visible
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def precision_cursor(size=None):
    """The app draws its own pointer, so it looks the same whatever pointer size or colour Windows is set to.
    The size comes from Properties > Pointer size (QSettings pointer_size)."""
    size = size or pointer_size()
    if size not in _precision:
        from PySide6.QtWidgets import QApplication
        screen = QApplication.primaryScreen()
        ratio = screen.devicePixelRatio() if screen else 1.0
        pixmap = pointer_pixmap(size, ratio)
        n = pixmap.width()
        _precision[size] = QCursor(pixmap, n // 2, n // 2) if ratio == 1 else QCursor(pixmap)   # hot spot = the centre pixel
    return _precision[size]


def print_density(device, fit):
    """Picture px per PDF point for a page drawn at `fit` device px per point: the printer's own, at most PRINT_DPI."""
    return min(fit * min(1.0, PRINT_DPI / device.resolution()), MAX_DETAIL_SCALE)


def print_tiles(width, height, density):
    """(left, top, right, bottom) point boxes covering a width x height page, each at most PRINT_TILE px at `density`.
    Edges sit on whole pixels, so neighbouring tiles meet exactly. The last row/column may reach 1 px past the page."""
    cols, rows = ceil(width * density), ceil(height * density)
    return [(x / density, y / density, min(x + PRINT_TILE, cols) / density, min(y + PRINT_TILE, rows) / density)
            for y in range(0, rows, PRINT_TILE) for x in range(0, cols, PRINT_TILE)]


def tint(image, rgb):
    """Grey drawing -> coloured ink with alpha = darkness, for multiply overlays."""
    grey = image.convertToFormat(QImage.Format_Grayscale8)
    w, h = grey.width(), grey.height()
    data = np.frombuffer(grey.constBits(), np.uint8, grey.bytesPerLine() * h).reshape(h, grey.bytesPerLine())[:, :w]
    out = np.empty((h, w, 4), np.uint8)
    alpha = 255 - data
    out[..., 0], out[..., 1], out[..., 2] = (np.uint8(c) for c in (rgb[2], rgb[1], rgb[0]))  # BGRA memory order
    out[..., 3] = alpha
    # premultiply for Format_ARGB32_Premultiplied
    for channel in range(3):
        out[..., channel] = (out[..., channel].astype(np.uint16) * alpha // 255).astype(np.uint8)
    result = QImage(out.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied)
    return result.copy()


def work_box(info):
    """(x0, y0, x1, y1) of a page in its own points: the sheet, or with markups outside it (info "workspace", 21 Dec 2026:
    Bluebeam reference pictures, callouts and arrows on the grey round the sheet) the sheet and all of them."""
    return tuple(info.get("workspace") or (0, 0, info["width"], info["height"]))


class PageLayer(QGraphicsItem):
    """One PDF page drawn in its own point coordinates (0..width, 0..height: the sheet). A page with markups outside its
    sheet reaches past that (work_box): its pictures cover the whole area, see-through round the sheet."""

    def __init__(self, info, preview_fn, detail_fn, colour=None):
        super().__init__()
        self.info, self.preview_fn, self.detail_fn, self.colour = info, preview_fn, detail_fn, colour
        self.area = work_box(info)
        self.preview = self.detail = None
        self.detail_box = None
        self.detail_density = 0
        self.opacity_value = 1.0
        self.white = colour is None
        self.request = self.loads = 0
        self.clip_x = None    # Split line view: draw only the part left of this scene x
        self.grey, self._greys = False, {}   # Markup Comparison "Highlight selected tag only": the page drawn in grey
        self.requested = False   # load() asked for the picture; unload() lets it go (page layouts, 18 Dec 2026)

    def set_grey(self, on):
        """Draw the page in grey (15 Dec 2026). Each picture is turned grey once and kept, so a repaint costs the same as
        in colour; a QGraphicsColorizeEffect redid it on every repaint (90 ms zoomed in, panning stuttered)."""
        if self.grey != bool(on):
            self.grey, self._greys = bool(on), {}
            self.update()

    def _shade(self, pixmap):
        if not self.grey or pixmap is None:
            return pixmap
        key = pixmap.cacheKey()
        if key not in self._greys:
            if len(self._greys) > 3:   # the preview and the current detail tile; older tiles are dropped
                self._greys.clear()
            image = pixmap.toImage()
            grey = image.convertToFormat(QImage.Format_Grayscale8)
            if image.hasAlphaChannel():   # round the sheet of a page with outside markups: stay see-through, not black
                grey = grey.convertToFormat(QImage.Format_ARGB32)
                grey.setAlphaChannel(image.convertToFormat(QImage.Format_Alpha8))
            self._greys[key] = QPixmap.fromImage(grey)
        return self._greys[key]

    def set_clip(self, x):
        self.clip_x = x
        self.update()

    def boundingRect(self):
        x0, y0, x1, y1 = self.area
        return QRectF(x0, y0, x1 - x0, y1 - y0)

    def sheet(self):
        return QRectF(0, 0, self.info["width"], self.info["height"])

    def paint(self, painter, option, widget=None):
        rect = self.boundingRect()
        if self.clip_x is not None:
            keep = QPainterPath()
            keep.addRect(QRectF(self.clip_x - 1e5, -1e5, 1e5, 2e5))
            painter.setClipPath(self.mapFromScene(keep), Qt.IntersectClip)
        if self.white:
            painter.fillRect(self.sheet(), Qt.white)   # the paper; round it the canvas grey shows
        if self.colour:
            painter.setCompositionMode(QPainter.CompositionMode_Multiply)
        painter.setOpacity(self.opacity_value)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        tile = None
        if self.detail and self.detail_box:
            left, top, right, bottom = self.detail_box
            tile = QRectF(left, top, right - left, bottom - top)
        if self.preview:
            painter.save()
            if tile:  # the blurry preview only around the sharp tile: under it, multiplied inks would show its blur as a halo
                around = QPainterPath()
                around.addRect(rect)
                around.addRect(tile)  # odd-even fill: the page minus the tile
                painter.setClipPath(around, Qt.IntersectClip)
            painter.drawPixmap(rect, self._shade(self.preview), QRectF(self.preview.rect()))
            painter.restore()
        if tile:
            world = painter.worldTransform()
            shown = world.mapRect(tile)
            dpr = painter.device().devicePixelRatioF()
            w, h = self.detail.width(), self.detail.height()
            if not world.isRotating() and abs(shown.width() * dpr - w) < 1.5 and abs(shown.height() * dpr - h) < 1.5:
                # one tile pixel per screen pixel: put it on whole screen pixels and copy it unfiltered (no resampling blur)
                snapped = QRectF(round(shown.left() * dpr) / dpr, round(shown.top() * dpr) / dpr, w / dpr, h / dpr)
                tile = world.inverted()[0].mapRect(snapped)
                painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
            painter.drawPixmap(tile, self._shade(self.detail), QRectF(self.detail.rect()))

    def _decode(self, data):
        """Pixels -> QImage, inked for Overlay. Runs on the pool thread (9 December 2026): unpacking and inking on the
        window's thread made each zoom stutter."""
        image = image_from_png(data)
        return tint(image, self.colour) if self.colour else image

    def _image(self, data):
        return QPixmap.fromImage(self._decode(data))

    def load(self, on_ready=None, on_error=None, keep=False):
        """keep (Line weights switched, 22 Dec 2026): the pictures on screen stay until the new page picture is in; then
        the sharp tile is dropped and on_ready (refresh_detail) asks for a new one. Otherwise the page is white meanwhile."""
        self.requested = True
        self.request += 1
        self.loads += 1   # its own number (22 Dec 2026): panning meanwhile asks for a tile, which threw the new page picture away
        token = self.loads
        if not keep:
            self.preview = self.detail = None
            self.detail_box = None

        def done(image):
            if token == self.loads:
                self.preview = QPixmap.fromImage(image)
                if keep:
                    self.detail = self.detail_box = None
                    self._greys = {}
                self.update()
                on_ready and on_ready()
        run_async(lambda: self._decode(self.preview_fn()), done=done, failed=on_error)

    def unload(self):
        """Let the pictures go (a page scrolled far off screen in a continuous layout); paint() shows white until load()."""
        self.requested = False
        self.request += 1   # a picture still being drawn for it is dropped when it arrives
        self.loads += 1
        self.preview = self.detail = self.detail_box = None
        self._greys = {}
        self.update()

    def want_detail(self, visible_local, desired):
        """visible_local: QRectF of this layer that is on screen; desired: screen px per PDF point.
        Renders the visible area (plus a margin) at exactly `desired`, at every zoom, so paint() can copy it 1:1."""
        if not self.preview:
            return
        min_x, min_y, max_x, max_y = self._limits()
        visible = (max(min_x, visible_local.left()), max(min_y, visible_local.top()),
                   min(max_x, visible_local.right()), min(max_y, visible_local.bottom()))
        if visible[0] >= visible[2] or visible[1] >= visible[3]:
            return
        pad = 64 / desired
        density, box = self._fit(max(min_x, visible[0] - pad), max(min_y, visible[1] - pad),
                                 min(max_x, visible[2] + pad), min(max_y, visible[3] + pad), desired)
        slack = 1.5 / density
        if self.detail_box and abs(self.detail_density - density) <= density * .01 and all(
                (v <= visible[i] + slack) if i < 2 else (v >= visible[i] - slack) for i, v in enumerate(self.detail_box)):
            return
        self.request += 1
        token = self.request

        def done(image):
            if token == self.request and image is not None:
                self.detail, self.detail_box, self.detail_density = QPixmap.fromImage(image), box, density
                self.update()

        def work():
            # a request that a newer zoom or pan replaced before its turn is skipped: it used to be drawn anyway, so after
            # quick zooming the picture you wanted waited behind pictures nobody would see (7 December 2026)
            if token != self.request:
                return None
            data = self.detail_fn(box, density)
            return self._decode(data) if token == self.request else None
        run_async(work, done=done)

    def _limits(self):
        """Whole points round the area the pictures may cover (the sheet, or the sheet and the markups round it)."""
        x0, y0, x1, y1 = self.area
        return floor(x0), floor(y0), ceil(x1), ceil(y1)

    def _fit(self, left, top, right, bottom, desired):
        """Render density for this area and the area snapped to whole pixels of it (the picture then covers exactly
        the box). A large area at a high zoom gets the most the engine allows, 2 px under its edge limit for the snap."""
        min_x, min_y, max_x, max_y = self._limits()
        a, b = right - left, bottom - top
        density = min(desired, MAX_DETAIL_SCALE, (MAX_DETAIL_EDGE - 2) / max(a, b), (MAX_DETAIL_PIXELS * .99 / (a * b)) ** .5)
        # left / top kept inside the area too: round a workspace starting at x < 0, the pixel snap could reach past it
        return density, (max(ceil(min_x * density), floor(left * density)) / density,
                         max(ceil(min_y * density), floor(top * density)) / density,
                         min(floor(max_x * density), ceil(right * density)) / density,
                         min(floor(max_y * density), ceil(bottom * density)) / density)

    def sharpen(self, scene_rect, desired):
        """File › Print: render scene_rect sharp at `desired` px per scene point now (blocking) and make it the
        detail picture. The caller saves and restores the screen's detail picture around the print."""
        if not self.preview:
            return
        t = self.sceneTransform()
        desired *= (t.m11() ** 2 + t.m12() ** 2) ** .5
        local = self.mapFromScene(scene_rect).boundingRect()
        pad = 2 / desired  # reach past the tile, so no blurry preview shows along its edges
        min_x, min_y, max_x, max_y = self._limits()
        left, top = max(min_x, local.left() - pad), max(min_y, local.top() - pad)
        right, bottom = min(max_x, local.right() + pad), min(max_y, local.bottom() + pad)
        if left < right and top < bottom:
            density, box = self._fit(left, top, right, bottom, desired)
            self.detail, self.detail_box, self.detail_density = self._image(self.detail_fn(box, density)), box, density


class PdfCanvas(QGraphicsView):
    pressed = Signal(QPointF, object)
    moved = Signal(QPointF, object)
    released = Signal(QPointF, object)
    double_clicked = Signal(QPointF)
    context = Signal(QPointF)
    zoomed = Signal(float)
    view_changed = Signal()
    page_turn = Signal(int)   # the wheel went on past the page's bottom (+1) or top (-1); only when turn_pages is on

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.NoAnchor)
        self.setViewportUpdateMode(QGraphicsView.BoundingRectViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.layers = []
        self.marks, self.find_focus = [], None   # Find bar marks and the match the view waits for (show_marks)
        self.pan_tool = False
        self.space = False
        self._drag = None
        self._right_moved = False
        self.page_rect = QRectF()
        self.work_rect = QRectF()   # page_rect and the markups outside its sheet (Fit workspace, 21 Dec 2026)
        # 100 ms after the last wheel step or pan movement the sharp picture is asked for (160 ms until 9 December 2026)
        self.detail_timer = QTimer(self, singleShot=True, interval=100, timeout=self.refresh_detail)
        self.setBackgroundBrush(QColor(colours()["canvas"]))

    # ---- content ----
    def set_layers(self, layers, page_rect, extent=None):
        """page_rect: what Fit page shows (scene coordinates); extent: every page laid out (page layouts), else page_rect."""
        self.touched, self._turned = False, 0.0
        for layer in self.layers:
            self.scene().removeItem(layer)
        self.layers = layers
        for z, layer in enumerate(layers):
            layer.setZValue(z - 10)
            self.scene().addItem(layer)
        self.page_rect = page_rect
        self.work_rect = QRectF(page_rect)
        for layer in layers:
            if isinstance(layer, PageLayer) and layer.area != (0, 0, layer.info["width"], layer.info["height"]):
                self.work_rect = self.work_rect.united(layer.sceneBoundingRect())
        margin = max(self.work_rect.width(), self.work_rect.height()) * 3
        self.scene().setSceneRect((extent or page_rect).united(self.work_rect).adjusted(-margin, -margin, margin, margin))
        self.marks, self.find_focus = [], None   # Find marks belong to the old page's layers and left with them

    # ---- Find bar marks (10 December 2026) ----
    def show_marks(self, layer, rects, current=None):
        """Every Find match on the page in yellow and `current` in orange, as children of `layer` (page coordinates), so
        they follow its alignment (Overlay, Split line) and go when the page goes. The view moves to `current`, now and
        again once the page picture has loaded (first_view)."""
        self.clear_marks()
        for rect in rects:
            on = rect == current
            item = QGraphicsRectItem(QRectF(rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]).adjusted(-1.5, -1.5, 1.5, 1.5), layer)
            item.setBrush(QColor(255, 140, 0, 110) if on else QColor(255, 214, 0, 90))
            pen = QPen(QColor(230, 110, 0) if on else QColor(220, 170, 0), 2 if on else 1)
            pen.setCosmetic(True)
            item.setPen(pen)
            item.setZValue(1 if on else 0)
            self.marks.append(item)
        self.find_focus = (layer, current) if current else None
        if current:
            self._focus_mark()

    def clear_marks(self):
        for item in self.marks:
            if item.scene():
                item.scene().removeItem(item)
        self.marks, self.find_focus = [], None

    def _focus_mark(self):
        layer, rect = self.find_focus
        box = layer.mapRectToScene(QRectF(rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]))
        self.focus([(box.left(), box.top()), (box.right(), box.bottom())])

    def first_view(self):
        """A newly shown page's view once its picture has loaded: the Find match waiting for it, else the whole sheet.
        (Fitting here used to undo a jump to a search match made while the page was still loading.)"""
        if self.find_focus and self.find_focus[0].scene() is self.scene():
            self._focus_mark()
        elif self.touched:   # 22 Dec 2026: scrolled or zoomed while it was loading: the page jumped back to Fit page
            self.refresh_detail()
        else:
            self.fit_all()   # the sheet, and the markups round it when it has some (21 Dec 2026)

    def reload(self):
        """Top bar Refresh (8 December 2026): render the page pictures again, keeping the zoom and the scroll position."""
        for layer in self.layers:
            if isinstance(layer, PageLayer) and layer.requested:   # pages scrolled away in a continuous layout stay unloaded
                layer.load(on_ready=self.refresh_detail)

    def redraw(self):
        """View › Line weights (Ctrl+5, 22 Dec 2026): every loaded page picture is rendered again, the zoom and the old
        pictures staying until the new ones are in (no white flash)."""
        for layer in self.layers:
            if isinstance(layer, PageLayer) and layer.requested:
                layer.load(on_ready=self.refresh_detail, keep=True)

    def scale_factor(self):
        return self.transform().m11()

    def fit(self):
        if self.page_rect.isEmpty():
            return
        self.resetTransform()
        self.fitInView(self.page_rect.adjusted(-20, -20, 20, 20), Qt.KeepAspectRatio)
        self._changed()

    def outside(self):
        """True when the page on screen has markups outside its sheet (the workspace is larger than the sheet)."""
        return not self.work_rect.isEmpty() and not self.page_rect.isEmpty() and \
            (self.work_rect.width() > self.page_rect.width() + 1 or self.work_rect.height() > self.page_rect.height() + 1)

    def fit_all(self):
        """Fit workspace (21 Dec 2026): the sheet and every markup round it, as Bluebeam shows such a page; Fit page on a
        page with nothing outside its sheet."""
        if not self.outside():
            self.fit()
            return
        self.resetTransform()
        self.fitInView(self.work_rect.adjusted(-20, -20, 20, 20), Qt.KeepAspectRatio)
        self._changed()

    def fit_width(self):
        """Fit width (18 Dec 2026): the page's width fills the window; the part of the page at the window's middle stays."""
        if self.page_rect.isEmpty():
            return
        middle = self.mapToScene(self.viewport().rect().center()).y()
        width = self.page_rect.width() + 40
        height = width * max(1, self.viewport().height()) / max(1, self.viewport().width())
        self.resetTransform()
        self.fitInView(QRectF(self.page_rect.left() - 20, middle - height / 2, width, height), Qt.KeepAspectRatio)
        self._changed()

    def zoom_to(self, scale):
        """An exact zoom (1.0 = 100 %: one PDF point to one screen pixel), about the window's middle; zoom_by keeps it
        within its limits (a fifth of Fit page up to 2400 %)."""
        if scale > 0 and self.scale_factor() > 0:
            self.zoom_by(scale / self.scale_factor())

    # 22 Dec 2026 (user: "scrolling to move up or down the pages ... is moving"): every scroll and page turn goes through
    # shift(), exact to the pixel. centerOn / mapToScene work in whole pixels, so each page turn pushed the sheet 1 px to the
    # right, and turning pages that fit the window made them bounce up and down by a few pixels.
    def on_screen(self, rect):
        """Where a scene rect is in the window, in exact (not whole) pixels."""
        return self.viewportTransform().mapRect(rect)

    def shift(self, dx, dy):
        """Move what is on screen by (dx, dy) window pixels."""
        scale = self.scale_factor() or 1
        if dx or dy:
            self.translate(dx / scale, dy / scale)

    def settle(self):
        """The page's corner on a whole screen pixel, so the sharp picture lands exactly on the one it replaces."""
        if not self.page_rect.isEmpty() and not self.transform().isRotating():
            corner, dpr = self.on_screen(self.page_rect).topLeft(), self.devicePixelRatioF()
            self.shift(round(corner.x() * dpr) / dpr - corner.x(), round(corner.y() * dpr) / dpr - corner.y())

    def show_top(self, rect, bottom=False):
        """Scroll (same zoom) so `rect` (scene) starts at the top of the window, keeping the left-right place."""
        at = self.on_screen(rect)
        self.shift(0, self.viewport().height() - self.WHEEL_MARGIN - at.bottom() if bottom else self.WHEEL_MARGIN - at.top())
        self._changed()

    def show_bottom(self, rect):
        """Scroll (same zoom) so `rect` (scene) ends at the bottom of the window, keeping the left-right place."""
        self.show_top(rect, bottom=True)

    def turn_to(self, rect, was, step):
        """The page `rect` (scene) takes the place of the one that was at `was` (window pixels), at the same zoom: the same
        middle left to right; a page that fits in the window the same middle up and down too, so turning pages of one size
        moves nothing; a larger one shows its top (step > 0) or bottom."""
        at, tall = self.on_screen(rect), self.viewport().height()
        down = was.center().y() if was.top() >= -1 and was.bottom() <= tall + 1 else tall / 2   # the old one was all in view
        self.shift(was.center().x() - at.center().x(), down - at.center().y() if at.height() <= tall else 0)
        if at.height() > tall:
            self.show_top(rect, bottom=step < 0)
        else:
            self._changed()

    def focus(self, points):
        if not points:
            return
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        rect = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)).adjusted(-60, -60, 60, 60)
        self.resetTransform()
        self.fitInView(rect, Qt.KeepAspectRatio)
        if self.scale_factor() > 6:
            self.zoom_by(6 / self.scale_factor())
        self._changed()

    def zoom_by(self, factor, anchor=None):
        anchor = anchor if anchor is not None else self.viewport().rect().center()
        current = self.scale_factor()
        whole = self.work_rect if self.outside() else self.page_rect   # Fit workspace must stay within reach
        fit = min(self.viewport().width() / max(1, whole.width()), self.viewport().height() / max(1, whole.height()))
        target = max(fit * .2, min(24.0, current * factor))
        factor, self.touched = target / current, True
        before = self.mapToScene(anchor)
        self.scale(factor, factor)
        after = self.mapToScene(anchor)
        delta = after - before
        self.translate(delta.x(), delta.y())
        self._changed()

    def _changed(self, settle=True):
        if settle:
            self.settle()
        self.zoomed.emit(self.scale_factor())
        self.view_changed.emit()
        self.detail_timer.start()

    def refresh_detail(self):
        visible = self.mapToScene(self.viewport().rect()).boundingRect()
        desired = self.scale_factor() * min(self.devicePixelRatioF(), 2)
        for layer in self.layers:
            local = layer.mapFromScene(visible).boundingRect()
            scale = desired * (layer.sceneTransform().m11() ** 2 + layer.sceneTransform().m12() ** 2) ** .5
            layer.want_detail(local, scale)

    # ---- input ----
    turn_pages = False      # Review & Takeoff's Single page / Facing layouts: the wheel goes on to the next page
    touched = False         # the user scrolled or zoomed since the page was put on screen (first_view)
    _turned = 0.0           # wheel notches collected at the page's edge towards the next page turn
    scroll_bounds = None    # scene rect the wheel scrolls within (Continuous: every page); None = page_rect
    WHEEL_MARGIN = 12       # px of grey left round the page when the wheel stops at its edge (as show_top / show_bottom)

    def wheelEvent(self, event):
        """18 Dec 2026 (user): the wheel scrolls up and down (Shift+wheel sideways), Ctrl+wheel zooms (it zoomed on its own
        before). Scrolling stops at the page's edge with a small margin; with turn_pages a further turn of the wheel there
        shows the next or previous page. Zooming and scrolling both go through _changed, so the zoom box stays in step."""
        delta = event.angleDelta()
        if event.modifiers() & Qt.ControlModifier:
            steps = (delta.y() or delta.x()) / 120
            if steps:
                self.zoom_by(1.16 ** steps, event.position().toPoint())
            return
        dx, dy = delta.x(), delta.y()
        if event.modifiers() & Qt.ShiftModifier and not dx:
            dx, dy = dy, 0
        if dx or dy:
            self.scroll_by(dx / 120, dy / 120)

    def scroll_by(self, notches_x, notches_y):
        """Wheel notches to screen pixels (+ = towards the top / left of the page), kept inside the page (scroll_bounds)."""
        view = self.viewport().rect()
        step, dpr = max(40.0, view.height() * .12), self.devicePixelRatioF()
        move_x, move_y = asked = [round(v * step * dpr) / dpr for v in (notches_x, notches_y)]   # whole screen pixels
        self.touched = True
        bounds = self.scroll_bounds if self.scroll_bounds is not None else self.work_rect if self.outside() else self.page_rect
        if bounds is not None and not bounds.isEmpty():
            page, margin = self.on_screen(bounds), self.WHEEL_MARGIN
            if move_y:
                room = page.bottom() - (view.height() - margin) if move_y < 0 else margin - page.top()
                if room <= 1 or page.height() <= view.height():   # a page that is all in view has nothing to scroll (22 Dec 2026)
                    move_y = 0
                    if self.turn_pages:
                        # one whole notch turns one page: a touchpad or fine wheel sends many small steps, each turned a page
                        self._turned = notches_y + (self._turned if self._turned * notches_y > 0 else 0)
                        if abs(self._turned) >= .999:
                            self._turned = 0.0
                            self.page_turn.emit(1 if notches_y < 0 else -1)
                        return
                else:
                    self._turned = 0.0
                move_y = max(move_y, -room) if move_y < 0 else min(move_y, room)
            if move_x:
                room = page.right() - (view.width() - margin) if move_x < 0 else margin - page.left()
                move_x = 0 if room <= 1 else max(move_x, -room) if move_x < 0 else min(move_x, room)
        if move_x or move_y:
            self.shift(move_x, move_y)
            self._changed(settle=[move_x, move_y] != asked)   # stopped at the page's edge: not a whole pixel

    def _pan_button(self, event):
        return event.button() in (Qt.MiddleButton, Qt.RightButton) or (
            event.button() == Qt.LeftButton and (self.pan_tool or self.space))

    def mousePressEvent(self, event):
        if self._pan_button(event):
            self._drag = (event.position(), event.button(), event.position())
            self.viewport().setCursor(Qt.ClosedHandCursor)
            return
        if event.button() == Qt.LeftButton:
            self.pressed.emit(self.mapToScene(event.position().toPoint()), event)

    def mouseMoveEvent(self, event):
        if self._drag:
            last, button, start = self._drag
            delta = event.position() - last
            self.shift(delta.x(), delta.y())
            self._drag, self.touched = (event.position(), button, start), True
            self.view_changed.emit()
            self.detail_timer.start()   # sharpen whenever the hand pauses, not only after letting go (9 December 2026)
            return
        self.moved.emit(self.mapToScene(event.position().toPoint()), event)

    def mouseReleaseEvent(self, event):
        if self._drag:
            _, button, start = self._drag
            self._drag = None
            self.viewport().unsetCursor()
            self.update_cursor()
            moved = (event.position() - start).manhattanLength() > 4
            if button == Qt.RightButton and not moved:
                self.context.emit(self.mapToScene(event.position().toPoint()))
            self.detail_timer.start()
            return
        if event.button() == Qt.LeftButton:
            self.released.emit(self.mapToScene(event.position().toPoint()), event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.double_clicked.emit(self.mapToScene(event.position().toPoint()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.detail_timer.start()

    def update_cursor(self, cursor=Qt.CrossCursor):
        if cursor == Qt.CrossCursor:   # drawing and measuring: the app's own fine cross, not the Windows one
            cursor = precision_cursor()
        self.viewport().setCursor(Qt.OpenHandCursor if self.pan_tool or self.space else cursor)

    def print_page(self, parent, title):
        """File › Print for Overlay / Comparison: the sheet on screen (every layer and box drawn on it), fitted to the paper."""
        from PySide6.QtGui import QPageLayout
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        from PySide6.QtWidgets import QApplication
        if self.page_rect.isEmpty():
            return
        printer = QPrinter(QPrinter.HighResolution)
        printer.setDocName(title)
        printer.setPageOrientation(QPageLayout.Landscape if self.page_rect.width() > self.page_rect.height() else QPageLayout.Portrait)
        if QPrintDialog(printer, parent).exec():
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                self.print_to(printer)
            finally:
                QApplication.restoreOverrideCursor()

    def print_to(self, device):
        """Draw the sheet fitted to `device` (a printer or QPdfWriter) at full PDF quality. The sheet goes in tiles:
        for each, every layer is rendered sharp for the paper (up to PRINT_DPI) and the scene is composited exactly as
        on screen (multiply inks included) into a picture, which is placed on the page."""
        page = self.page_rect
        fit = min(device.width() / page.width(), device.height() / page.height())  # device px per point
        x0, y0 = (device.width() - page.width() * fit) / 2, (device.height() - page.height() * fit) / 2
        density = print_density(device, fit)
        saved = [(layer, layer.detail, layer.detail_box, layer.detail_density) for layer in self.layers]
        from . import engine
        # paper always gets the PDF's own line widths, whatever View › Line weights shows (22 Dec 2026). ponytail: a flag for
        # the whole app while this blocking call runs; a screen tile drawn meanwhile in the background may come out thick
        screen_weights, engine.line_weights = engine.line_weights, True
        painter = QPainter(device)
        try:
            for left, top, right, bottom in print_tiles(page.width(), page.height(), density):
                source = QRectF(page.left() + left, page.top() + top, right - left, bottom - top)
                for layer in self.layers:
                    layer.sharpen(source, density)
                picture = QImage(round((right - left) * density), round((bottom - top) * density), QImage.Format_ARGB32_Premultiplied)
                picture.fill(Qt.white)
                tile = QPainter(picture)
                try:   # 9 Dec 2026: a painter left open by an error outlives its picture and crashes Qt later (Qt6Gui)
                    tile.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
                    self.scene().render(tile, QRectF(picture.rect()), source, Qt.IgnoreAspectRatio)
                finally:
                    tile.end()
                painter.drawImage(QRectF(x0 + left * fit, y0 + top * fit, (right - left) * fit, (bottom - top) * fit), picture)
        finally:
            painter.end()
            engine.line_weights = screen_weights
            for layer, *screen in saved:
                layer.detail, layer.detail_box, layer.detail_density = screen
                layer.update()


def page_rect(info):
    return QRectF(0, 0, info["width"], info["height"])


# Page layouts of Review & Takeoff (user, 18 Dec 2026), as in PDF viewers. Facing pairs are pages 1-2, 3-4, ...
LAYOUTS = {"single": "Single page", "continuous": "Continuous", "facing": "Facing", "cfacing": "Continuous facing"}
PAGE_GAP = 24   # points between pages


def layout_pages(sizes, mode, current, sheets=None):
    """Where the pages that `mode` shows around page `current` sit in the scene: {page: (x, y)} for sizes [(w, h), ...].
    single: the page alone at (0, 0); facing: its pair side by side; continuous: every page in one column; cfacing:
    every pair, a pair to a row. Columns are centred on x = 0 and a pair meets there; a row's pages are centred on it.
    A size may also be a page's work_box (x0, y0, x1, y1): the whole area is laid out (markups round the sheet get their
    room, 21 Dec 2026) and (x, y) is still where the sheet's top left corner goes. `sheets` [(w, h), ...]: a column is then
    centred on the sheets themselves (22 Dec 2026: on the whole areas, so the sheets stepped left and right)."""
    if not sizes:
        return {}
    if mode == "single":
        return {current: (0.0, 0.0)}
    boxes = [tuple(s) if len(s) == 4 else (0.0, 0.0, s[0], s[1]) for s in sizes]
    sizes = [(x1 - x0, y1 - y0) for x0, y0, x1, y1 in boxes]
    pairs = mode in ("facing", "cfacing")
    rows = [list(range(i, min(i + 2, len(sizes)))) for i in range(0, len(sizes), 2)] if pairs else [[i] for i in range(len(sizes))]
    if mode == "facing":
        rows = [rows[current // 2]]
    places, top = {}, 0.0
    for row in rows:
        height = max(sizes[p][1] for p in row)
        for side, p in enumerate(row):
            w, h = sizes[p]
            x = -w / 2 if not pairs else (-PAGE_GAP / 2 - w if side == 0 else PAGE_GAP / 2)
            places[p] = (-sheets[p][0] / 2 if sheets and not pairs else x - boxes[p][0], top + (height - h) / 2 - boxes[p][1])
        top += height + PAGE_GAP
    return places


def affine(matrix):
    """2x3 [[a, b, tx], [c, d, ty]] (x' = a x + b y + tx) -> QTransform."""
    (a, b, tx), (c, d, ty) = matrix
    return QTransform(a, c, b, d, tx, ty)
