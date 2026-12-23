"""AEC review features on takeoff jobs: Dynamic Fill, OCR/text search, sheet index, Batch Link, Batch Slip Sheet,
markup packages (merge), XFDF exchange, PDF export with real annotations and links, Erase Content and Snapshot.

All coordinates are visible PDF points from the sheet's top-left, as everywhere else in Trace PDF. Native PDF work
runs in the isolated worker (see isolated.py)."""
import json
import os
import re
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

from ..config import GENERATED
from . import extraction, isolated, symbols, takeoff

SHORT_SHEET_RE = re.compile(r"^[A-Z]{1,3}-?\d{1,3}(?:\.\d{1,2})?[A-Z]?$")
SUPERSEDED_MARK = "TRACEPDF-OLDSHEET"   # hidden word on old sheets kept by Slip Sheet (10 Dec 2026)
REF_SPLIT_RE = re.compile(r"[/\\|]")


# ---- Dynamic Fill -----------------------------------------------------------------------------------------------
def dynamic_fill(path, info, point, gap=2.0, holes=False, words=None):
    """Boundary of the enclosed region around `point` (visible PDF points). `gap` closes openings up to that size (pt).
    holes=True: {"points": boundary, "holes": [island boundaries]} (see _outline). `words`: the page's word boxes
    (page_text), whose letters are not walls (see _clear_text)."""
    return isolated.invoke("app.core.aec:_dynamic_fill", str(path), info["page"], info["width"], info["height"],
                           list(point), float(gap), bool(holes), _boxes(words))


def _boxes(words):
    return [[float(v) for v in w[:4]] for w in words or ()]


def _clear_text(gray, scale, words):
    """15 Dec 2026: room labels whose letters are pixels of a picture (a sheet made searchable with OCR, a scan) or are
    drawn as lines are not removed with the text, so each letter became a wall: "OPEN OFFICE" cut holes in the office, its
    area was too small and its words were left out of its name. Every ink blob lying wholly inside a word's box (padded
    1.5 pt) is cleared; a wall passing through a word's box goes on past it, so it stays."""
    import cv2
    import numpy as np
    if not words:
        return gray
    h, w = gray.shape
    boxes = np.zeros((h, w), np.uint8)
    for x0, y0, x1, y1 in words:
        boxes[max(0, int((y0 - 1.5) * scale)):max(0, int((y1 + 1.5) * scale) + 1),
              max(0, int((x0 - 1.5) * scale)):max(0, int((x1 + 1.5) * scale) + 1)] = 1
    ink = (gray < 185).astype(np.uint8)
    count, labels = cv2.connectedComponents(ink, connectivity=8)
    outside = np.bincount(labels[(ink > 0) & (boxes == 0)], minlength=count)
    inside = np.bincount(labels[(ink > 0) & (boxes > 0)], minlength=count)
    text = (outside == 0) & (inside > 0)
    text[0] = False
    if not text.any():
        return gray
    gray = gray.copy()
    gray[text[labels]] = 255
    return gray


def _walls(path, page, width, height, gap, words=None):
    """(scale, kernel, walls, gray): the linework at `scale` px/pt, thickened so openings up to `gap` pt are closed, and the
    grey render it came from (label letters cleared, _clear_text)."""
    import cv2
    import numpy as np
    scale = min(3.0, 4000 / max(width, height))
    gray = _clear_text(_linework_gray(path, page, scale), scale, words)
    # 15 Dec 2026: drawn crisp, a line keeps its own grey, so the limit is the pen's grey: 0.67 grey walls (the JHC area
    # plans) count; 0.75 grey stone and wood-grain texture in elevations does not (it cut panels into odd pieces)
    ink = (gray < 185).astype(np.uint8)
    radius = max(1, round(gap * scale / 2))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))
    return scale, kernel, cv2.dilate(ink, kernel), gray


def _outline(region, kernel, scale, dx=0, dy=0, holes=False):
    """The boundary of a filled pixel region as page points (dx, dy: where the region's pixels start), or None. With
    holes=True: (points, holes), where holes are the closed islands inside the region (desks, columns, a stair core) as
    their own boundaries, so the area leaves them out (15 Dec 2026: an office's desks were counted in its area)."""
    import cv2
    region = cv2.dilate(region, kernel)  # give back the wall offset so the boundary sits on the linework
    contours, tree = cv2.findContours(region, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    outer = max((i for i in range(len(contours)) if tree[0][i][3] < 0), key=lambda i: cv2.contourArea(contours[i]))

    def solid(c):   # an island, not a stray line: at least 6 x 6 pt, 4 pt across, and mostly filled
        (_, _), (w, h), _ = cv2.minAreaRect(c)
        area = cv2.contourArea(c)
        return area >= (6 * scale) ** 2 and min(w, h) >= 4 * scale and area >= .5 * w * h

    islands = [contours[i] for i in range(len(contours)) if tree[0][i][3] == outer and solid(contours[i])]
    for epsilon in (.6, 1.2, 2.5, 5):
        page_points = lambda c: [[round(float(px + dx) / scale, 3), round(float(py + dy) / scale, 3)]
                                 for px, py in cv2.approxPolyDP(c, epsilon * scale, True)[:, 0, :]]
        points = page_points(contours[outer])
        if 3 <= len(points) <= 500 and not _crosses(points):
            if not holes:
                return points
            cut = sorted((h for h in map(page_points, islands) if len(h) >= 3 and not _crosses(h)), key=len)
            return points, cut[:100]   # ponytail: 100 islands per room; more is a furniture plan, not a room
    return None


def _dynamic_fill(path, page, width, height, point, gap, holes=False, words=None):
    import cv2
    import numpy as np
    scale, kernel, walls, gray = _walls(path, page, width, height, gap, words)
    x, y = int(point[0] * scale), int(point[1] * scale)
    h, w = walls.shape
    if not (0 <= x < w and 0 <= y < h) or walls[y, x]:
        raise ValueError("Click inside an enclosed area, not on a line.")
    count, labels = cv2.connectedComponents((walls == 0).astype(np.uint8), connectivity=4)
    region = (labels == labels[y, x]).astype(np.uint8)
    ys, xs = np.nonzero(region)
    if xs.min() == 0 or ys.min() == 0 or xs.max() == w - 1 or ys.max() == h - 1:
        raise ValueError("That area is not enclosed. Increase the gap tolerance or close the boundary with a polygon.")
    if region.sum() > .6 * w * h:
        raise ValueError("That area is not enclosed: it leaks into most of the sheet. Increase the gap tolerance.")
    found = _outline(region, kernel, scale, holes=holes)
    if found:
        return {"points": found[0], "holes": found[1]} if holes else found
    raise ValueError("The detected boundary is too complex. Trace it with the Area tool.")


def dynamic_fill_area(path, info, rect, gap=2.0, least=None, words=None):
    """Every closed area lying wholly inside `rect` (visible PDF points), largest first (14 Dec 2026): a list of
    {"points": boundary, "holes": [island boundaries]}; the islands are areas of their own too (desks inside an office)."""
    return isolated.invoke("app.core.aec:_fill_area", str(path), info["page"], info["width"], info["height"],
                           [float(v) for v in rect], float(gap), least and float(least), _boxes(words))


def _fill_area(path, page, width, height, rect, gap, least=None, words=None):
    """`least`: the smallest area to fill, in pt² (the app passes 0.5 m² at the drawing's scale, 15 Dec 2026). Before, the
    smallest was 0.2 % of the box, so a box over a whole A0 sheet skipped every room under about 13,000 pt² (closets,
    toilets, shafts). Small round areas (grid bubbles, tags) up to 8 x `least` are not rooms."""
    import cv2
    import numpy as np
    scale, kernel, walls, gray = _walls(path, page, width, height, gap, words)
    h, w = walls.shape
    x0, x1 = sorted(int(v * scale) for v in (rect[0], rect[2]))
    y0, y1 = sorted(int(v * scale) for v in (rect[1], rect[3]))
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 - x0 < 10 or y1 - y0 < 10:
        raise ValueError("Drag a bigger box around the rooms to fill.")
    free = (walls[y0:y1, x0:x1] == 0).astype(np.uint8)
    # a closed area is free space that does not reach the box edge (an area cut by the box is not wholly inside it)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(free, connectivity=4)
    depth = cv2.distanceTransform(free, cv2.DIST_L2, 3)
    least = max(100.0, least or 0) * scale ** 2   # pt² -> px²: hatching cells, tiny gaps
    found = []
    for label in range(1, count):
        bx, by, bw, bh, area = stats[label]
        if bx == 0 or by == 0 or bx + bw >= x1 - x0 or by + bh >= y1 - y0 or area < least:
            continue
        region = (labels[by:by + bh, bx:bx + bw] == label).astype(np.uint8)
        if depth[by:by + bh, bx:bx + bw][region > 0].max() < 3 * scale:   # under ~6 pt across: a wall cavity, not a room
            continue
        if min(bw, bh) < 20 * scale and max(bw, bh) > 15 * min(bw, bh):   # a long thin strip (between a dimension line and the wall)
            continue
        if min(bw, bh) < 16 * scale and max(bw, bh) > 5 * min(bw, bh):   # a table row or a door frame, not a room (15 Dec 2026)
            continue
        if gray[y0 + by:y0 + by + bh, x0 + bx:x0 + bx + bw][region > 0].mean() < 215:   # grey toned: a wall poché or a column
            continue
        if area < 8 * least and .6 < bw / bh < 1.7:   # small and squarish: a grid bubble or a tag if it is round
            ring = cv2.findContours(region, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0][0]
            if area > .8 * 3.14159 * cv2.minEnclosingCircle(ring)[1] ** 2:   # fills its circle (a square fills 64 %: a closet)
                continue
        pad = kernel.shape[0]
        padded = cv2.copyMakeBorder(region, pad, pad, pad, pad, cv2.BORDER_CONSTANT, 0)
        shape = _outline(padded, kernel, scale, x0 + bx - pad, y0 + by - pad, holes=True)
        if shape:
            found.append((area, {"points": shape[0], "holes": shape[1]}))
    found.sort(key=lambda f: -f[0])
    return [shape for _, shape in found[:300]]   # ponytail: 300 areas per box; a bigger cap if whole-sheet fills need it


UNIT_ONLY_RE = re.compile(r"^(m²|m2|sf|sq\.?\s*ft\.?|ft²|ft2|sq\.?\s*m\.?|mm|m)$", re.I)   # 15 Dec 2026: "m2" named a room
AREA_TEXT_RE = re.compile(r"^[\d.,'\"\-\s]+(m²|m2|sf|sq\.?\s*ft\.?|ft²|ft2|sq\.?\s*m\.?)?$", re.I)


def _inside(point, polygon):
    x, y, inside = point[0], point[1], False
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


LABEL_BLOCK = (60, 40)   # pt: a Dynamic Fill number stamp with the area's value under it (see label_point)


def label_point(points, holes=(), block=LABEL_BLOCK):
    """Where an area's value and number go: the middle of its box, as before; for an area with holes (desks) the free
    spot nearest the middle of the room where a `block` (w, h pt) fits clear of every edge and desk, else the roomiest
    free spot (15 Dec 2026: it was always the roomiest spot, so a room's number could land in a far corner, against a
    desk)."""
    return _label_point(tuple(map(tuple, points)), tuple(tuple(map(tuple, h)) for h in holes or ()), tuple(block))


@lru_cache(maxsize=4096)
def _label_point(points, holes, block=LABEL_BLOCK):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    middle = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    free = lambda q: _inside(q, list(points)) and not any(_inside(q, list(h)) for h in holes)
    if not holes:
        return middle

    def clearance(q):
        best = float("inf")
        for ring in (points, *holes):
            for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
                dx, dy = bx - ax, by - ay
                t = max(0, min(1, ((q[0] - ax) * dx + (q[1] - ay) * dy) / (dx * dx + dy * dy or 1)))
                best = min(best, (q[0] - ax - t * dx) ** 2 + (q[1] - ay - t * dy) ** 2)
        return best
    grid = [q for q in ((min(xs) + (max(xs) - min(xs)) * (i + .5) / 32, min(ys) + (max(ys) - min(ys)) * (j + .5) / 32)
                        for i in range(32) for j in range(32)) if free(q)]
    if not grid:
        return middle
    room = [(q, clearance(q)) for q in grid]
    centre = (sum(q[0] for q in grid) / len(grid), sum(q[1] for q in grid) / len(grid))   # the middle of the free floor
    need = (block[0] ** 2 + block[1] ** 2) / 4   # the block's half diagonal, squared: it fits whichever way it lies
    fits = [q for q, c in room if c >= need]
    if fits:
        return min(fits, key=lambda q: (q[0] - centre[0]) ** 2 + (q[1] - centre[1]) ** 2)
    return max(room, key=lambda r: r[1])[0]


def room_name(job, page, polygon, holes=()):
    """The room's name from the drawing's own words inside `polygon` (not in its `holes`): the first line that has letters
    (an area such as "24.5 m²" or a bare dimension is skipped); a room number alone when there is nothing else; '' when the
    room has no text."""
    return room_label(job, page, polygon, holes)[0]


def room_label(job, page, polygon, holes=()):
    """(name, box): the room's name (room_name) and the box [x0, y0, x1, y1] round the room's own text block, its name line
    and the lines just under it (such as its printed area), or None when the room has no text. 18 Dec 2026: the measured
    value was drawn on top of the room name; value_point puts it under this box."""
    middle = lambda w: ((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)
    words = [w for w in page_text(job, page) if _inside(middle(w), polygon) and not any(_inside(middle(w), h) for h in holes)]
    lines = _lines(words)
    texts = [(" ".join(w[4] for w in line).strip(), line) for line in lines]
    texts = [(t, line) for t, line in texts if t and not AREA_TEXT_RE.match(t) and not UNIT_ONLY_RE.match(t)]
    named = [pair for pair in texts if re.search(r"[A-Za-z]", pair[0])]
    if not texts:
        return "", None
    name, line = (named or texts)[0]
    bounds = lambda ws: [min(w[0] for w in ws), min(w[1] for w in ws), max(w[2] for w in ws), max(w[3] for w in ws)]
    box = bounds(line)
    for other in sorted(lines, key=lambda ws: bounds(ws)[1]):
        b = bounds(other)
        if b[1] >= box[1] and b[1] - box[3] < (box[3] - box[1]) * 1.2 + 2 and b[0] < box[2] and b[2] > box[0]:
            box = [min(box[0], b[0]), box[1], max(box[2], b[2]), max(box[3], b[3])]
    return name[:100], [round(v, 2) for v in box]


def value_point(item, size):
    """Where an area's value is drawn when the room's own name is printed inside it (Dynamic Fill keeps that text's box as
    "name_box"): centred just under the text, or just above it; when desks are there too, the free spot nearest the middle
    of the room that is clear of the text; None when the room has no such spot (the value then goes in the middle, as
    before). Screen and saved PDF use the same point."""
    box = item.get("name_box")
    if not box or item.get("stamped") or len(item.get("points") or ()) < 3:
        return None
    ring, holes = [tuple(p) for p in item["points"]], [[tuple(p) for p in h] for h in item.get("holes") or ()]
    x = (box[0] + box[2]) / 2
    for y in (box[3] + size * .9, box[1] - size * .9):
        if _inside((x, y), ring) and not any(_inside((x, y), h) for h in holes):
            return x, y
    pad = size * .5
    text = [(box[0] - pad, box[1] - pad), (box[2] + pad, box[1] - pad), (box[2] + pad, box[3] + pad), (box[0] - pad, box[3] + pad)]
    x, y = label_point(ring, holes + [text], (size * 6, size * 1.6))
    on_text = box[0] - pad <= x <= box[2] + pad and box[1] - pad <= y <= box[3] + pad
    return None if on_text or not _inside((x, y), ring) else (x, y)


def _linework_gray(path, page, scale):
    """The page rendered grey WITHOUT its text: room names and areas sit in the middle of rooms, and as ink they refused a
    click on the label ("on a line") and cut notches into the boundary. Text is removed from an in-memory copy with a
    text-only redaction; lines, fills and images stay exactly as drawn (text drawn as lines, as in some CAD PDFs, stays)."""
    import numpy as np
    import pymupdf
    with pymupdf.open(path) as doc:
        sheet = doc[page]
        sheet.add_redact_annot(sheet.rect * sheet.derotation_matrix, fill=False)
        sheet.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                               text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        # no smoothing (15 Dec 2026): smoothed, a thin line came out lighter the bigger the sheet (big sheets render at fewer
        # px/pt), so 0.67 grey walls on an A0 / ARCH E sheet were no walls at all and no room was found
        level = pymupdf.TOOLS.show_aa_level()["graphics"]
        pymupdf.TOOLS.set_aa_level(0)
        try:
            pix = sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False, annots=False)
        finally:
            pymupdf.TOOLS.set_aa_level(level)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()


def _crosses(points):
    n = len(points)
    cross = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            a, b, c, d = points[i], points[(i + 1) % n], points[j], points[(j + 1) % n]
            if cross(a, b, c) * cross(a, b, d) < 0 and cross(c, d, a) * cross(c, d, b) < 0:
                return True
    return False


# ---- text layer: native words, else OCR -------------------------------------------------------------------------
def ocr_available():
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def page_text(job, page, force_ocr=False):
    """Words [x0, y0, x1, y1, text, source] for one page, cached per job. Scanned pages fall back to OCR."""
    cache = GENERATED / job["id"] / "text" / f"{Path(job['path']).stem}-{page}.json"
    if cache.exists() and not force_ocr:
        try:
            return json.loads(cache.read_text(encoding="utf8"))
        except ValueError:
            pass   # cut short when the app was closed while writing it: read the page again (9 Dec 2026)
    words = [[*w[:4], w[4], "pdf"] for w in extraction.page_words(job["path"], page)]
    if job.get("no_ocr") and len(words) < 5:
        return words  # labels only (Overlay sheet list): never start a slow OCR, and do not cache the empty reading
    if (force_ocr or len(words) < 5) and ocr_available():
        info = job["pages"][page]
        words = isolated.invoke("app.core.aec:_ocr_page", job["path"], page, info["width"], info["height"])
    cache.parent.mkdir(parents=True, exist_ok=True)
    part = cache.with_name(f"{cache.name}.{os.getpid()}-{threading.get_ident()}.part")
    try:   # written whole, then put in place: a reader never sees half a file
        part.write_text(json.dumps(words), encoding="utf8")
        os.replace(part, cache)
    except OSError:
        part.unlink(missing_ok=True)   # only a cache: the words are still returned
    return words


_engine = None


def _ocr_page(path, page, width, height):
    global _engine
    import cv2
    from rapidocr_onnxruntime import RapidOCR
    from .rendering import render_bgr
    scale = min(2.0, 5000 / max(width, height))
    image = render_bgr(path, page, scale, annots=False)
    _engine = _engine or RapidOCR()
    result, _ = _engine(image)
    words = []
    for box, text, score in result or []:
        xs, ys = [p[0] / scale for p in box], [p[1] / scale for p in box]
        if float(score) >= .5 and text.strip():
            rect = [min(xs), min(ys), max(xs), max(ys)]
            words.append([*rect, _respaced(path, page, rect, text.strip()), "ocr"])
    return words


def _respaced(path, page, rect, text):
    """RapidOCR drops the spaces between words when it reads small text from a large render ("GROUNDFLOORPLAN"), but keeps
    them at 1:1 (measured on the sample scans). A long run of letters without a space is re-read from a 1:1 crop of the same
    box; the spaced reading is used only when it has exactly the same characters."""
    if " " in text or len(text) < 6 or sum(ch.isalpha() for ch in text) < 4:
        return text
    from .rendering import render_bgr
    height = rect[3] - rect[1]
    for pad, scale in ((2, .8), (2, 1.0), (height * .3, .8)):  # small crops read differently; the first spaced match wins
        try:
            crop = render_bgr(path, page, scale, annots=False, clip=(rect[0] - pad, rect[1] - pad, rect[2] + pad, rect[3] + pad))
            result, _ = _engine(crop, use_det=False, use_cls=False, use_rec=True)
        except Exception:  # noqa: BLE001 - the unspaced reading is still correct text
            return text
        spaced = (result[0][0] if result else "").strip()
        if " " in spaced and spaced.replace(" ", "").upper() == text.replace(" ", "").upper():
            return spaced
    return text


def search(job, query, pages=None):
    """Case-insensitive search that ignores spacing: a phrase ("SECTION A-A") matches across the words of one text line, and
    "OPEN OFFICE" still finds OCR text read as "OPENOFFICE" (or "A-101" written "A - 101")."""
    query = "".join(query.lower().split())
    hits = []
    if not query:
        return hits
    for page in pages if pages is not None else range(len(job["pages"])):
        for line in _lines(page_text(job, page)):
            text, spans = "", []
            for word in line:
                start = len(text)
                text += "".join(word[4].lower().split())
                spans.append((start, len(text), word))
            at = 0
            while (at := text.find(query, at)) >= 0:
                words = [w for s, e, w in spans if s < at + len(query) and e > at]
                hits.append({"page": page, "rect": [min(w[0] for w in words), min(w[1] for w in words), max(w[2] for w in words),
                                                    max(w[3] for w in words)], "text": " ".join(w[4] for w in words)})
                at += len(query)
    return hits


def sheet_number(job, page):
    """Drawing number from the title block: long project codes first, then short sheet codes (A-101) bottom-right."""
    words = page_text(job, page)
    long_codes = [w[4] for w in words if extraction.DN_RE.match(w[4])]
    if long_codes:
        return max(long_codes, key=lambda s: (long_codes.count(s), len(s)))
    info = job["pages"][page]
    corner = [w for w in words if SHORT_SHEET_RE.match(w[4]) and w[0] > info["width"] * .6 and w[1] > info["height"] * .6]
    return max(corner, key=lambda w: (w[3] - w[1], w[1]))[4] if corner else ""


REV_LABEL_RE = re.compile(r"^REV(ISION)?\.?:?$", re.I)
REV_VALUE_RE = re.compile(r"^(?:[A-Z]{0,2}\d{1,3}|[A-Z])$")
TITLE_LABEL_RE = re.compile(r"^(DRAWING|SHEET)?\s*TITLE:?$", re.I)


def _lines(words):
    """Words grouped into reading lines (same baseline band), left to right."""
    lines = []
    for word in sorted(words, key=lambda w: (round(w[3] / 4), w[0])):
        if lines and abs(lines[-1][-1][3] - word[3]) < max(2.0, (word[3] - word[1]) * .4):
            lines[-1].append(word)
        else:
            lines.append([word])
    return lines


def sheet_title(job, page, number=""):
    """Sheet title from the title block: the words under a TITLE label, else the tallest line in the bottom-right block."""
    words = page_text(job, page)
    info = job["pages"][page]
    block = [w for w in words if w[0] > info["width"] * .55 and w[1] > info["height"] * .55]
    label = next((w for w in block if TITLE_LABEL_RE.match(w[4]) or (w[4].upper() == "TITLE:")), None)
    if label:
        height = label[3] - label[1]
        # the label may be "DRAWING TITLE:" (two words): start from the left end of the label's own line
        left = min(w[0] for w in block if abs(w[3] - label[3]) < height * .5 and label[0] - 150 < w[0] <= label[0])
        below = [w for w in block if w[1] > label[3] - 1 and w[1] < label[3] + height * 8 and w[0] >= left - 5]
        title, bottom = [], None
        for line in _lines(below):
            texts = [w[4] for w in line]
            if any(t.endswith(":") or REV_LABEL_RE.match(t) for t in texts):
                break  # the next labelled field (REV, SCALE:, DATE:) ends the title
            line_height = max(w[3] - w[1] for w in line)
            if bottom is not None and min(w[1] for w in line) - bottom > line_height * .8:
                break
            title += texts
            bottom = max(w[3] for w in line)
        return " ".join(title)[:120]
    candidates = [line for line in _lines([w for w in block if w[4] != number and not REV_LABEL_RE.match(w[4])])
                  if len(line) >= 2 and sum(ch.isalpha() for w in line for ch in w[4]) >= 6]
    if not candidates:
        return ""
    best = max(candidates, key=lambda line: (max(w[3] - w[1] for w in line), len(line)))
    return " ".join(w[4] for w in best)[:120]


def sheet_revision(job, page):
    """Revision mark next to a REV / REVISION label in the title block (P01, C2, B, ...)."""
    words = page_text(job, page)
    info = job["pages"][page]
    block = [w for w in words if w[0] > info["width"] * .55 and w[1] > info["height"] * .55]
    for label in (w for w in block if REV_LABEL_RE.match(w[4])):
        height = label[3] - label[1]
        near = [w for w in block if w is not label and REV_VALUE_RE.match(w[4]) and (
            (abs(w[1] - label[1]) < height and 0 < w[0] - label[2] < height * 12) or (0 < w[1] - label[3] < height * 3 and abs(w[0] - label[0]) < height * 6))]
        if near:
            return min(near, key=lambda w: (w[1] - label[1]) ** 2 + (w[0] - label[0]) ** 2)[4]
    return ""


def sheet_index(job):
    """Per page: sheet number, title and revision. Default: read from the title block. Manual (14 Dec 2026, job
    "sheet_index_template" = {"mode": "manual", "regions": [box 1, box 2, ...], "separator": " - ", "ocr": bool}): the
    text in the boxes the user picked, read from the same place on every page, like Page Labels. Box 1 is the number, the
    others (as many as the user adds, 15 Dec 2026) make the title, joined with the separator; "parts" keeps each one."""
    template = job.get("sheet_index_template") or {}
    boxes = template.get("regions") or [] if template.get("mode") == "manual" else []
    separator = template.get("separator") or " - "
    index = []
    for page in range(len(job["pages"])):
        entry = {"page": page}
        if boxes:
            entry["parts"] = [region_text(job, page, box, template.get("ocr", False)) for box in boxes]
            number, title = entry["parts"][0], separator.join(p for p in entry["parts"][1:] if p)
        else:
            number = sheet_number(job, page)
            title = sheet_title(job, page, number)
        index.append({**entry, "number": number, "title": title, "revision": sheet_revision(job, page)})
    return index


def sheet_index_xlsx(index, target, labels=None, separator=" - "):
    """The sheet index as an Excel sheet: Page, Page label, Sheet number, Title, Revision, and the joined entry. A
    manual index has one column per picked part instead of number and title (Part 1, Part 2, ...)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    book = Workbook()
    sheet = book.active
    sheet.title = "Sheet index"
    count = max((len(e.get("parts") or ()) for e in index), default=0)
    middle = [f"Part {i + 1}" for i in range(count)] if count else ["Sheet number", "Title"]
    sheet.append(["Page", "Page label", *middle, "Revision", "Entry"])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for entry in index:
        label = labels[entry["page"]] if labels and entry["page"] < len(labels) else f"Page {entry['page'] + 1}"
        parts = list(entry.get("parts") or ())[:count] + [""] * (count - len(entry.get("parts") or ())) if count \
            else [entry["number"], entry["title"]]
        sheet.append([entry["page"] + 1, label, *parts, entry["revision"], separator.join(p for p in parts if p)])
    for column, width in enumerate((7, 24, *(18 if i == 0 else 40 for i in range(len(middle))), 10, 60), 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = "A2"
    book.save(target)
    return target


def sheet_labels(key, path, pages):
    """"A-101  GROUND FLOOR PLAN" per page from the PDF's own text (no OCR), for sheet lists outside Review & Takeoff.
    `key` names the text cache (one per PDF)."""
    job = {"id": key, "path": str(path), "pages": pages, "no_ocr": True}
    labels = {}
    for page in range(len(pages)):
        number = sheet_number(job, page)
        labels[page] = "  ".join(part for part in (number, sheet_title(job, page, number)) if part)
    return labels


# ---- Page Labels (Name Builder) ---------------------------------------------------------------------------------
TOKEN_RE = re.compile(r"\{(?:Box|OCR) ?(\d+)\}", re.I)   # {Box 1} since 18 Dec 2026; {OCR1} in older patterns still works
MAX_LABEL = 120


def region_text(job, page, rect, ocr=False):
    """Text inside `rect` (visible PDF points) on `page`, in reading order. PDF text first; OCR of just that box when the
    box has no text and `ocr` is on (scanned sheets)."""
    x0, y0, x1, y1 = min(rect[0], rect[2]), min(rect[1], rect[3]), max(rect[0], rect[2]), max(rect[1], rect[3])
    words = [w for w in page_text(job, page) if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1]
    text = " ".join(w[4] for line in _lines(words) for w in line)
    if not text and ocr and ocr_available():
        text = isolated.invoke("app.core.aec:_ocr_region", job["path"], page, [x0, y0, x1, y1])
    return re.sub(r"\s+", " ", text).strip()


def _ocr_region(path, page, rect):
    global _engine
    from rapidocr_onnxruntime import RapidOCR
    from .rendering import render_bgr
    scale = min(4.0, 2000 / max(1.0, rect[2] - rect[0]))
    image = render_bgr(path, page, scale, annots=False, clip=tuple(rect))
    _engine = _engine or RapidOCR()
    result, _ = _engine(image)
    texts = []
    for box, text, score in sorted(result or [], key=lambda r: (round(min(p[1] for p in r[0]) / 12), min(p[0] for p in r[0]))):
        if float(score) >= .5 and text.strip():
            xs, ys = [rect[0] + p[0] / scale for p in box], [rect[1] + p[1] / scale for p in box]
            texts.append(_respaced(path, page, [min(xs), min(ys), max(xs), max(ys)], text.strip()))
    return " ".join(texts)


def label_for(pattern, values, page):
    """Fill {Box 1}, {Box 2}... (or the older {OCR1}, {OCR2}...) in `pattern`; an empty result falls back to the page number."""
    label = TOKEN_RE.sub(lambda m: values.get(int(m.group(1)), ""), pattern)
    label = re.sub(r"\s+", " ", label).strip(" -_·|,;:") if label.strip() else ""
    return (label or f"Page {page + 1}")[:MAX_LABEL]


def build_labels(job, pattern, regions, ocr=False, pages=None):
    """Labels for `pages` (default all). `regions` is [{"token": 1, "rect": [x0, y0, x1, y1]}, ...]; each box is read from the
    same place on every page, so sheet numbers and titles in a fixed title block name every sheet."""
    labels = []
    for page in pages if pages is not None else range(len(job["pages"])):
        values = {int(r["token"]): region_text(job, page, r["rect"], ocr) for r in regions}
        labels.append(label_for(pattern, values, page))
    return labels


def clean_labels(labels, count):
    if labels is None:
        return None
    if len(labels) != count:
        raise ValueError("There must be one label per page.")
    return [(str(label).strip() or f"Page {i + 1}")[:MAX_LABEL] for i, label in enumerate(labels)]


# ---- Batch Link -------------------------------------------------------------------------------------------------
def batch_link(job, author="Batch Link"):
    """Link items for every word that names another sheet (A-501, 3/A-501, JNU-...-203012). Replaces earlier batch links."""
    index = {entry["number"]: entry["page"] for entry in sheet_index(job) if entry["number"]}
    links = []
    now = time.time()
    for page in range(len(job["pages"])):
        for x0, y0, x1, y1, text, _ in page_text(job, page):
            for part in REF_SPLIT_RE.split(text.strip(" ,;:()[]")):
                target = index.get(part.strip(" ,;:()[]."))
                if target is not None and target != page:
                    links.append({"id": str(uuid.uuid4()), "page": page, "kind": "link", "name": f"Go to {part}",
                                  "points": [[x0, y0], [x1, y1]], "link_page": target, "status": "Open", "author": author,
                                  "comment": "", "created": now, "modified": now})
                    break
    kept = [item for item in job["items"] if not (item["kind"] == "link" and item.get("author") == author)]
    return kept + links


# ---- Batch Slip Sheet -------------------------------------------------------------------------------------------
SLIP_OLD_SHEETS = ("after", "end", "remove")


def slip_sheet(job, revised_path, old_sheets="end", stamp=True):
    """Replace the sheets that were really revised. 16 Dec 2026: every revised page is first paired with its sheet in the set
    (drawing number, unique on both sides; else look, words and size, as the Overlay tool pairs pages; else the file name of
    a single sheet) and then COMPARED with it (_sheet_changes: drawing, text and annotations, with the re-plot's shift taken
    out). Only changed sheets are replaced; an unchanged one stays as it is (with its markups). A revised page with a sheet
    number the set does not have is added, in number order. Before, every matched sheet was replaced, changed or not, and
    pages that matched nothing were dropped.
    Markups, scales and links move onto a new sheet through automatic alignment. The replaced sheets are kept right after their
    new sheet (old_sheets="after"), at the end of the set ("end") or left out ("remove"); kept ones carry a copy of their
    markups and, with `stamp`, a red SUPERSEDED box. Returns {"nothing": True, ...} when no sheet changed and none is new."""
    if old_sheets not in SLIP_OLD_SHEETS:
        raise ValueError(f"old_sheets must be one of {SLIP_OLD_SHEETS}.")
    revised_path = str(revised_path)
    revised = [extraction.page_info(revised_path, i) for i in range(extraction.page_count(revised_path))]
    # 10 Dec 2026: old sheets kept by an earlier slip carry SUPERSEDED_MARK and are never replaced again; before, a second
    # slip of A-102 also "replaced" the superseded A-102, leaving two current A-102s
    texts = {page: page_text(job, page) for page in range(len(job["pages"]))}
    superseded = {page for page, words in texts.items() if any(w[4] == SUPERSEDED_MARK for w in words)}
    numbers = {page: "" if page in superseded else sheet_number(job, page) for page in range(len(job["pages"]))}
    # read the revised sheets' numbers the same way as the set's (short codes such as A-102 too, OCR for scans); the text
    # cache key includes size and time so a different file with the same name is never served stale text
    stat = Path(revised_path).stat()
    revised_job = {"id": f"{job['id']}/revised-{stat.st_size}-{int(stat.st_mtime)}", "path": revised_path,
                   "pages": [{"width": info["width"], "height": info["height"]} for info in revised]}
    rev_numbers = {info["page"]: info["drawing_number"] or sheet_number(revised_job, info["page"]) for info in revised}
    pairs = _slip_pairs(job, revised_path, revised_job, revised, numbers, rev_numbers, superseded, texts)
    if not pairs and len(revised) == 1:
        stem = Path(revised_path).stem.upper()
        page = next((p for p, n in numbers.items() if n and n.upper() in stem), None)
        if page is not None:
            pairs[page] = 0
    known = {n for n in numbers.values() if n}
    added = [r for r in range(len(revised)) if r not in pairs.values() and rev_numbers[r] and rev_numbers[r] not in known]
    if not pairs and not added:
        raise ValueError("No revised sheet matched a sheet number in this set.")
    checks = {page: isolated.invoke("app.core.aec:_sheet_changes", job["path"], revised_path, page, new) for page, new in pairs.items()}
    unchanged = sorted(p for p in pairs if not checks[p]["changed"])
    matched = set(pairs.values())
    pairs = {p: n for p, n in pairs.items() if checks[p]["changed"]}
    unmatched = [r for r in range(len(revised)) if r not in matched and r not in added]
    report = {"file": Path(revised_path).name, "unchanged": [numbers[p] or f"page {p + 1}" for p in unchanged],
              "replaced_numbers": [numbers[p] or f"page {p + 1}" for p in sorted(pairs)],
              "added_numbers": [rev_numbers[r] for r in added], "unmatched_pages": [r + 1 for r in unmatched],
              "changes": {numbers[p] or f"page {p + 1}": checks[p]["what"] for p in sorted(pairs)}}
    if not pairs and not added:
        return {"nothing": True, **report}
    revision = int(job.get("slip_revision", 0)) + 1
    target = Path(job["path"]).with_name(f"{Path(job['path']).stem.split('-r')[0]}-r{revision}.pdf")
    transforms = {page: _alignment(job["path"], revised_path, page, new, job["pages"][page]) for page, new in pairs.items()}
    # the new page order: ("set", p) unchanged sheet, ("new", r) revised sheet, ("old", p) replaced sheet kept
    order, origin, current, kept = [], [], {}, {}   # origin[i]: the set page that new page i comes from (None: an added sheet)
    after = _slip_places(added, rev_numbers, numbers, len(job["pages"]))
    for r in after.get(-1, []):
        order.append(("new", r))
        origin.append(None)
    for page in range(len(job["pages"])):
        current[page] = len(order)
        order.append(("new", pairs[page]) if page in pairs else ("set", page))
        origin.append(page)
        if page in pairs and old_sheets == "after":
            kept[page] = len(order)
            order.append(("old", page))
            origin.append(page)
        for r in after.get(page, []):
            order.append(("new", r))
            origin.append(None)
    if old_sheets == "end":
        for page in sorted(pairs):
            kept[page] = len(order)
            order.append(("old", page))
            origin.append(page)
    if len(order) > max(takeoff.MAX_PAGES, len(job["pages"])):   # "remove" never grows the set, so it always works
        # not a ValueError: ReviewTool.slip_sheet reads those as "no match" and skips the file; this stops the whole batch
        raise RuntimeError(f"Keeping the old sheets would make {len(order)} pages; Review & Takeoff takes up to {takeoff.MAX_PAGES}. "
                         "Choose to remove the old sheets, or replace fewer sheets.")
    pages = isolated.invoke("app.core.aec:_write_slip", job["path"], revised_path, str(target), order, stamp)
    relink = lambda item: {**item, "link_page": current[item["link_page"]]} if item.get("link_page") in current else item
    scales, copied = [], {}
    for scale in job["scales"]:
        page = scale["page"]
        if page not in pairs:
            scales.append({**scale, "page": current[page]})
            continue
        moved = {**scale, "page": current[page]}
        for key in ("points", "region"):
            if scale.get(key):
                moved[key] = [_apply(transforms[page], p) for p in scale[key]]
        scales.append(moved)
        if page in kept:
            copy = {**scale, "id": str(uuid.uuid4()), "page": kept[page]}
            copied[scale["id"]] = copy["id"]
            scales.append(copy)
    items = []
    for item in job["items"]:
        page = item["page"]
        if page not in pairs:
            items.append(relink({**item, "page": current[page]}))
            continue
        items.append(relink({**item, "page": current[page], "points": [_apply(transforms[page], p) for p in item["points"]],
                             "modified": time.time()}))
        if page in kept:
            items.append(relink({**item, "id": str(uuid.uuid4()), "page": kept[page],
                                 "scale_id": copied.get(item.get("scale_id"), item.get("scale_id"))}))
    labels = job.get("page_labels")
    if labels:
        prefix = "SUPERSEDED - " if stamp else "OLD - "
        labels = [rev_numbers[r][:MAX_LABEL] if page is None else f"{prefix}{labels[page]}"[:MAX_LABEL] if kind == "old" else labels[page]
                  for (kind, r), page in zip(order, origin)]
    return {"path": str(target), "pages": pages, "items": items, "scales": scales, "slip_revision": revision, "page_labels": labels,
            **report,
            "slip_log": job.get("slip_log", []) + [{"revision": revision, "file": Path(revised_path).name,
                                                    "pages": sorted([current[p] + 1 for p in pairs] + [i + 1 for i, (kind, r) in enumerate(order)
                                                                                                         if kind == "new" and origin[i] is None]),
                                                    "replaced": report["replaced_numbers"], "added": report["added_numbers"],
                                                    "unchanged": report["unchanged"], "old_sheets": old_sheets,
                                                    "stamp": stamp, "at": time.time()}]}


def _natural(number):
    """A sheet number as a sort key: A-2 before A-10."""
    return [int(part) if i % 2 else part.upper() for i, part in enumerate(re.split(r"(\d+)", number))]


def _slip_places(added, rev_numbers, numbers, count):
    """Where each added sheet goes: {set page it follows: [revised pages]}, -1 = before the first sheet; after the set's
    sheet with the nearest lower number, else at the end of the set."""
    places = {}
    for r in sorted(added, key=lambda r: _natural(rev_numbers[r])):
        key = _natural(rev_numbers[r])
        lower = [p for p, n in numbers.items() if n and _natural(n) < key]
        higher = [p for p, n in numbers.items() if n and _natural(n) > key]
        place = max(lower, key=lambda p: _natural(numbers[p])) if lower else (-1 if higher else count - 1)
        places.setdefault(place, []).append(r)
    return places


SLIP_LOOK_MATCH = 0.45   # page_matching score a pairing by look and words needs (0.35 in the Overlay tool): sheets of one set share
                         # a title block, so without a drawing number only a close look-alike counts as the same sheet


def _slip_pairs(job, revised_path, revised_job, revised, numbers, rev_numbers, superseded, texts):
    """{set page: revised page}. Drawing numbers unique on both sides first; the rest by look, words and page size
    (page_matching.match_pages, as the Overlay tool), never pairing two different readable numbers."""
    from collections import Counter
    from .page_matching import match_pages
    set_counts, rev_counts = Counter(n for n in numbers.values() if n), Counter(n for n in rev_numbers.values() if n)
    by_number = {n: r for r, n in rev_numbers.items() if n}
    pairs = {p: by_number[n] for p, n in numbers.items() if n and set_counts[n] == 1 and rev_counts[n] == 1}
    left = [p for p in numbers if p not in pairs and p not in superseded and not (numbers[p] and numbers[p] in rev_counts)]
    right = [r for r in rev_numbers if r not in pairs.values() and not (rev_numbers[r] and rev_numbers[r] in set_counts)]
    if left and right:
        words = lambda ws: {w[4].upper() for w in ws if len(w[4]) > 2}
        info = lambda pages, p, n, ws: {"page": p, "width": pages[p]["width"], "height": pages[p]["height"], "drawing_number": n,
                                        "title": "", "words": words(ws)}
        mine = [info(job["pages"], p, numbers[p], texts[p]) for p in left]
        theirs = [info(revised_job["pages"], r, rev_numbers[r], page_text(revised_job, r)) for r in right]
        found, _, _ = match_pages(job["path"], revised_path, mine, theirs, SLIP_LOOK_MATCH, reject_conflicting_numbers=True, batch_visual=True)
        pairs.update({f["marked_page"]: f["updated_page"] for f in found})
    return pairs


def _sheet_changes(old_path, new_path, old_page, new_page):
    """Has the sheet changed? Both pages are drawn at 1 px per pt without annotations and the revised one is aligned onto the
    old one (differences.old_in_new_frame, as the Markup Comparison does), so a sheet re-plotted a few points off is not a
    change. Then every added, removed or changed line, shape, symbol, fill, text or dimension is (differences.changed_ink,
    with font-smoothing specks on unchanged words and the page edges left out, and specks under MIN_BLOB dropped by group).
    Unlike the comparison's clouds, ink that only MOVED on the sheet counts: a wall or a view moved is a revision.
    The PDF annotations (markups) are compared by type, place (aligned) and text. Returns {"changed", "what": [lines]}."""
    import pymupdf
    from ..comparison.base import PairContext
    from . import differences as d
    import numpy as np
    ctx = PairContext(old_path, new_path, old_page, new_page, None)
    # the page alignment may take a feature fit with a small scale error for a sheet that was only shifted (a re-plot), and
    # then every line far from the middle looks changed; the plain shift is tried too and the one leaving less ink kept
    found = ctx.aln.M[:, :2].tolist() != [[1, 0], [0, 1]]
    tries = [ctx.aln.M] + ([np.array([[1, 0, ctx.aln.M[0, 2]], [0, 1, ctx.aln.M[1, 2]]], np.float64)] if found else [])
    best = None
    for M in tries:
        ctx.aln.M = M
        old, M = d.old_in_new_frame(ctx)
        added, removed = d.changed_ink(old, ctx.u_gray)
        if best is None or added.sum() + removed.sum() < best[2].sum() + best[3].sum():
            best = (old, M, added, removed)
    old, M, added, removed = best
    ctx.aln.M = M
    keep = ~(d.edge_mask(ctx.u_gray.shape, M, ctx.m_gray.shape) | d.unchanged_words(ctx.m_words, ctx.u_words, M, ctx.u_gray.shape))
    regions = d.group(added & keep, removed & keep)
    words_added, words_removed = d.text_changes(ctx.m_words, ctx.u_words, M)
    what = [f"{'Added' if rem <= .1 * add else 'Removed' if add <= .1 * rem else 'Changed'} drawing at x {x0}, y {y0} pt"
            for x0, y0, x1, y1, add, rem in regions[:5]]
    what += [f"Text {label}: " + " ".join(dict.fromkeys(t for t, _ in words))[:80] for label, words in
             (("added", words_added), ("removed", words_removed)) if words]
    with pymupdf.open(old_path) as before, pymupdf.open(new_path) as after:
        notes = lambda page: [(a.type[1], list(a.rect), (a.info.get("content") or "").strip(), a.xref) for a in page.annots()
                              if a.type[1] not in ("Popup", "Link", "Widget")]
        # a markup in the app (MARK_REF) goes along to the new sheet by itself: that it is not on it is no change of the sheet
        marked = set(isolated.mark_refs(before, before[old_page]).values())
        mine, theirs = notes(before[old_page]), notes(after[new_page])
    for kind, rect, text, xref in mine:
        x0, y0, x1, y1 = ctx.aln.rect(rect)
        hit = next((t for t in theirs if t[0] == kind and t[2] == text and all(abs(u - v) < 3 for u, v in zip(t[1], (x0, y0, x1, y1)))), None)
        if hit:
            theirs.remove(hit)
        elif xref not in marked:
            what.append(f"Annotation removed: {kind} {text[:40]}".strip())
    what += [f"Annotation added: {kind} {text[:40]}".strip() for kind, _, text, _ in theirs]
    return {"changed": bool(what), "what": what[:8], "regions": len(regions)}

def _alignment(old_path, new_path, old_page, new_page, info):
    scale = min(1.0, 2600 / max(info["width"], info["height"]))
    result = isolated.invoke("app.core.overlay:_align_revisions", old_path, new_path, old_page, new_page, scale)
    return result["matrix"] if result.get("ok") else [[1, 0, 0], [0, 1, 0]]


def _apply(matrix, point):
    (a, b, tx), (c, d, ty) = matrix
    x, y = point
    return [round(a * x + b * y + tx, 3), round(c * x + d * y + ty, 3)]


def _write_slip(old_path, new_path, target, order, stamp):
    """Write the slipped set in `order` (see slip_sheet). Kept old sheets get the SUPERSEDED box when `stamp` is on."""
    import pymupdf
    with pymupdf.open(old_path) as old, pymupdf.open(new_path) as new, pymupdf.open() as out:
        isolated.group_links(old, True)
        isolated.group_links(new, True)
        for kind, page in order:
            out.insert_pdf(new if kind == "new" else old, from_page=page, to_page=page)
            if kind == "old":   # hidden word (render mode 3 = invisible), stamped or not; it moves with the page
                out[-1].insert_text((2, 3), SUPERSEDED_MARK, fontsize=1, render_mode=3, overlay=True)
            if kind == "old" and stamp:
                sheet = out[-1]
                rect = sheet.rect
                box = pymupdf.Rect(rect.width * .25, rect.height * .4, rect.width * .75, rect.height * .6)
                sheet.draw_rect(box, color=(.8, .1, .1), width=6, overlay=True)
                # insert_textbox draws nothing if the text does not fit, so size it from the measured width
                size = min(box.height * .5, box.width * .9 / pymupdf.get_text_length("SUPERSEDED", "helv", 1))
                sheet.insert_textbox(box + (0, (box.height - size * 1.2) / 2, 0, 0), "SUPERSEDED", fontsize=size,
                                     color=(.8, .1, .1), align=1, fontname="helv", overlay=True)
        isolated.group_links(out, False)
        out.save(target, garbage=3, deflate=True)
        return [isolated.page_info(p, i) for i, p in enumerate(out)]


# ---- markup packages (collaboration) ----------------------------------------------------------------------------
def package(job, user):
    return {"format": "tracepdf-markups/1", "document": job["name"], "pages": len(job["pages"]), "exported_by": user,
            "exported_at": time.time(), "scales": job["scales"], "items": job["items"]}


def merge(job, incoming):
    """Combine another reviewer's package: unknown items are added, the newer edit of a shared item wins and replies are
    pooled. Returns (scales, items, summary)."""
    if incoming.get("format") != "tracepdf-markups/1":
        raise ValueError("This is not a Trace PDF markup package.")
    pages = len(job["pages"])
    items = {item["id"]: item for item in job["items"]}
    added = updated = 0
    for item in incoming.get("items", []):
        if not 0 <= item.get("page", -1) < pages:
            continue
        mine = items.get(item["id"])
        if not mine:
            items[item["id"]] = item
            added += 1
            continue
        replies = {r["id"]: r for r in (mine.get("replies") or []) + (item.get("replies") or [])}
        winner = item if (item.get("modified") or 0) > (mine.get("modified") or 0) else mine
        if winner is item or len(replies) != len(mine.get("replies") or []):
            updated += 1
        items[item["id"]] = {**winner, "replies": sorted(replies.values(), key=lambda r: r.get("created") or 0)}
    scales = {scale["id"]: scale for scale in job["scales"]}
    for scale in incoming.get("scales", []):
        if 0 <= scale.get("page", -1) < pages:
            scales.setdefault(scale["id"], scale)
    return list(scales.values()), list(items.values()), {"added": added, "updated": updated}


# ---- XFDF and PDF export ----------------------------------------------------------------------------------------
XFDF_NS = "http://ns.adobe.com/xfdf/"
_XFDF = {"rectangle": "square", "cloud": "square", "highlight": "square", "ellipse": "circle", "area": "polygon",
         "perimeter": "polygon", "volume": "polygon", "polygon": "polygon", "length": "polyline", "polylength": "polyline",
         "polyline": "polyline", "dimension": "line", "arrow": "line", "radius": "line", "diameter": "line",
         "label": "freetext", "leader": "freetext", "stamp": "freetext", "count": "polyline", "angular": "polyline"}


def page_geometry(path):
    return isolated.invoke("app.core.aec:_page_geometry", str(path))


def _page_geometry(path):
    import pymupdf
    with pymupdf.open(path) as doc:
        return [{"derotate": list(page.derotation_matrix), "rotate": list(page.rotation_matrix),
                 "height": page.mediabox.height} for page in doc]


def _to_pdf(geometry, point):
    a, b, c, d, e, f = geometry["derotate"]
    x, y = point
    ux, uy = a * x + c * y + e, b * x + d * y + f
    return ux, geometry["height"] - uy


def _from_pdf(geometry, point):
    a, b, c, d, e, f = geometry["rotate"]
    ux, uy = point[0], geometry["height"] - point[1]
    return [round(a * ux + c * uy + e, 3), round(b * ux + d * uy + f, 3)]


def export_xfdf(job):
    geometry = page_geometry(job["path"])
    root = ET.Element("xfdf", xmlns=XFDF_NS)
    annots = ET.SubElement(root, "annots")
    for item in job["items"]:
        tag = _XFDF.get(item["kind"])
        if not tag:
            continue
        g = geometry[item["page"]]
        points = [_to_pdf(g, p) for p in item["points"]]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        style = item.get("style") or {}
        node = ET.SubElement(annots, tag, page=str(item["page"]), name=item["id"], title=item.get("author", ""),
                             subject=item["name"], color=style.get("color") or "#E03131",
                             rect=",".join(f"{v:.3f}" for v in (min(xs), min(ys), max(xs), max(ys))),
                             date=time.strftime("D:%Y%m%d%H%M%S", time.localtime(item.get("modified") or time.time())))
        node.set("{http://tracepdf.local/}kind", item["kind"])
        if style.get("width"):
            node.set("width", f"{style['width']:g}")
        if PDF_DASH.get(style.get("line")):
            node.set("style", "dash")
            node.set("dashes", ",".join(f"{v * (style.get('width') or 1.5):g}" for v in PDF_DASH[style["line"]]))
        if tag in ("polygon", "polyline"):
            ET.SubElement(node, "vertices").text = ";".join(f"{x:.3f},{y:.3f}" for x, y in points)
        if tag == "line":
            node.set("start", f"{points[0][0]:.3f},{points[0][1]:.3f}")
            node.set("end", f"{points[-1][0]:.3f},{points[-1][1]:.3f}")
        ET.SubElement(node, "contents").text = (item["name"] + ("\n" + item["comment"] if item.get("comment") else ""))
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def import_xfdf(job, data, author=""):
    """Bluebeam/Acrobat XFDF → markups (square, circle, polygon, polyline, line, freetext, text)."""
    geometry = page_geometry(job["path"])
    root = ET.fromstring(data)
    strip = lambda tag: tag.split("}")[-1].lower()
    items, now = [], time.time()
    kinds = {"square": "rectangle", "circle": "ellipse", "polygon": "polygon", "polyline": "polyline", "line": "arrow",
             "freetext": "label", "text": "label", "ink": "polyline"}
    for node in root.iter():
        tag = strip(node.tag)
        if tag not in kinds:
            continue
        page = int(node.get("page", 0))
        if not 0 <= page < len(geometry):
            continue
        g = geometry[page]
        kind = node.get("{http://tracepdf.local/}kind") or kinds[tag]
        rect = [float(v) for v in (node.get("rect") or "0,0,0,0").split(",")]
        if tag in ("polygon", "polyline"):
            vertices = next((child.text for child in node if strip(child.tag) == "vertices"), "") or ""
            raw = [float(v) for v in re.split(r"[;,\s]+", vertices.strip()) if v]
            points = [_from_pdf(g, raw[i:i + 2]) for i in range(0, len(raw) - 1, 2)]
        elif tag == "line":
            points = [_from_pdf(g, [float(v) for v in node.get(key, "0,0").split(",")]) for key in ("start", "end")]
        elif tag in ("freetext", "text"):
            points = [_from_pdf(g, [rect[0], rect[3]])]
        else:
            points = [_from_pdf(g, [rect[0], rect[3]]), _from_pdf(g, [rect[2], rect[1]])]
        contents = next((child.text for child in node if strip(child.tag) == "contents"), "") or ""
        if kind not in ("label", "leader") and kind in ("length", "polylength", "area", "perimeter", "volume", "dimension",
                                                        "radius", "diameter", "count", "angular"):
            kind = {"polygon": "polygon", "polyline": "polyline", "line": "arrow"}.get(tag, "polygon")  # quantities need a scale
        style = {"color": node.get("color")} if re.fullmatch(r"#[0-9a-fA-F]{6}", node.get("color") or "") else {}
        try:
            width = float(node.get("width") or 0)
            dashes = [float(v) for v in re.split(r"[,\s]+", node.get("dashes") or "3") if v]
        except ValueError:
            width, dashes = 0, [3]
        if .25 <= width <= 20:
            style["width"] = width
        if (node.get("style") or "").lower() == "dash":   # a short first dash (about the line's width) is a dotted line
            style["line"] = "dotted" if dashes and dashes[0] <= (width or 1) * 1.5 else "dashed"
        items.append({"id": node.get("name") or str(uuid.uuid4()), "page": page, "kind": kind,
                      "name": (node.get("subject") or contents.split("\n")[0] or kind.title())[:100],
                      "points": points, "status": "Open", "author": (node.get("title") or author)[:80],
                      "comment": contents[:4000], "created": now, "modified": now, "style": style or None})
    return items


def bookmarks(job):
    """PDF outline entries from the sheet index: "A-101  Ground floor plan  (Rev P02)", one per page with a number."""
    toc = []
    labels = job.get("page_labels")
    if labels:
        return [[1, label, page + 1] for page, label in enumerate(labels)]
    for entry in sheet_index(job):
        if entry["number"] or entry["title"]:
            label = "  ".join(filter(None, (entry["number"], entry["title"])))
            toc.append([1, label + (f"  (Rev {entry['revision']})" if entry["revision"] else ""), entry["page"] + 1])
    return toc


def export_pdf(job, target, ocr_layer=True, looks=None):
    """Copy of the PDF with markups as real PDF annotations, Batch Link items as clickable links, bookmarks from the
    sheet index and (for scanned pages that were OCR'd) an invisible searchable text layer. The original is untouched.
    `looks` (14 December 2026): {markup id: its look on screen} = color, fill, opacity, width, line, font and text (the
    measured value shown on the sheet, "4,382.20 m²"), from the app, so the PDF shows each markup as the app does."""
    text = {}
    if ocr_layer:
        for page in range(len(job["pages"])):
            cache = GENERATED / job["id"] / "text" / f"{Path(job['path']).stem}-{page}.json"
            if cache.exists():
                words = json.loads(cache.read_text(encoding="utf8"))
                text[page] = [w for w in words if w[5] == "ocr"]
    return isolated.invoke("app.core.aec:_export_pdf", job["path"], str(target), job["items"], text, bookmarks(job),
                           job.get("page_labels"), looks or {}, job.get("scales") or [], *takeoff.native_marks(job))


# ---- saved markups stay markups (14 December 2026) ------------------------------------------------------------------------
# 22 Dec 2026: markups made in other PDF programs are no longer taken out of the PDF and drawn again from their basic data
# (callouts lost their box, text landed on the leader): they stay in the PDF, which shows them with their own look, and
# their item here only points at them (item["native"], see isolated.MARK_REF and takeoff.native_offset). The text below
# holds for the markups this app wrote itself.
# Before, a PDF saved with markups and opened again showed them as part of the drawing: not selectable, not in the list.
# Now every markup the app writes carries its own record (/SketsItem: the item as JSON, plus the annotation's /Rect and text
# when written), and opening a PDF turns its annotations back into markups: the app's own exactly as they were (unless a
# PDF reviewer moved or retyped them since: then they are read like any reviewer's markup), and markups from Bluebeam,
# Acrobat and other reviewers by their type. The annotations taken in are removed from the app's working copy, so the
# next save writes each one once. What cannot be shown as an app markup (stamps from other programs, links, form fields,
# sound...) stays in the PDF as it was.
ITEM_KEY = "SketsItem"
SCALES_KEY = "SketsScales"


def import_annots(path, pages):
    """(items, scales) read from the PDF's annotations. `path` is the app's WORKING COPY, never the user's file: the app's own
    markups are removed from it, those of other programs stay and get their MARK_REF."""
    return isolated.invoke("app.core.aec:_import_annots", str(path), pages)


def _hex(text):
    return "<" + text.encode("utf8").hex() + ">"


def _pdf_date(text):
    hit = re.match(r"D:(\d{4})(\d\d)(\d\d)(\d\d)?(\d\d)?(\d\d)?", text or "")
    if not hit:
        return None
    try:
        return time.mktime(tuple(int(v or 0) for v in hit.groups()) + (0, 0, -1))
    except (OverflowError, ValueError):
        return None


def _draws_picture(doc, annot):
    """True when the annotation's appearance draws a picture (21 Dec 2026): Bluebeam's Image markups are Squares (or Stamps)
    whose appearance is a photo or a drawing snip. As an app rectangle the picture was lost, so they stay in the PDF and are
    drawn as they are. Follows the appearance's XObjects a few levels deep."""
    seen, todo = set(), re.findall(r"(\d+) 0 R", doc.xref_get_key(annot.xref, "AP/N")[1] or "")
    while todo and len(seen) < 40:
        xref = int(todo.pop())
        if xref in seen or not 0 < xref < doc.xref_length():
            continue
        seen.add(xref)
        if doc.xref_get_key(xref, "Subtype")[1] == "/Image":
            return True
        kind, value = doc.xref_get_key(xref, "Resources/XObject")
        if kind == "xref":
            value = doc.xref_object(int(value.split()[0]))
        todo += re.findall(r"(\d+) 0 R", value or "")
    return False


def _foreign_item(doc, page, annot):
    """An app markup for a reviewer's annotation (Bluebeam, Acrobat...), or None when it has no app equivalent."""
    import pymupdf
    kind, rm = annot.type[1], page.rotation_matrix
    rect = annot.rect * rm
    vis = lambda pts: [tuple(pymupdf.Point(p) * rm) for p in pts]
    border = annot.border or {}
    info = annot.info
    text = (info.get("content") or "").replace("\r", "\n").strip()
    hexcol = lambda c: "#%02x%02x%02x" % tuple(round(v * 255) for v in c[:3]) if c and len(c) >= 3 else None
    style = {"color": hexcol(annot.colors.get("stroke")), "width": max(.25, min(20, border.get("width") or 1)) if border.get("width") else None}
    if border.get("dashes"):
        style["line"] = "dashed"
    corners = [(rect.x0, rect.y0), (rect.x1, rect.y1)]
    cloudy = (border.get("clouds") or 0) > 0   # PyMuPDF gives -1 for "no cloudy border"
    points, name, box = None, text.split("\n")[0][:100] if text else (info.get("subject") or annot.type[1]), None
    if kind in ("Square", "Circle"):
        points, kind = corners, "cloud" if cloudy else ("rectangle" if kind == "Square" else "ellipse")
        if annot.colors.get("fill"):   # a solid reviewer fill (Bluebeam draws it multiplied) is shown see-through, so the drawing stays readable
            style.update(fill=hexcol(annot.colors["fill"]), opacity=annot.opacity if 0 < annot.opacity < 1 else .35)
    elif kind == "Polygon":
        points, kind = vis(annot.vertices or []), "polygon"
        if cloudy and points:   # the box round its corner points (22 Dec 2026: round the bumps too, so an edited cloud grew)
            xs, ys = [x for x, _ in points], [y for _, y in points]
            points, kind = [(min(xs), min(ys)), (max(xs), max(ys))], "cloud"
    elif kind == "PolyLine":
        points, kind = vis(annot.vertices or []), "polyline"
    elif kind == "Line":
        points, kind = vis(annot.vertices or []), "polyline"
        heads = annot.line_ends or (0, 0)
        if any(heads):
            kind = "arrow"
            if heads[0] and not heads[1]:
                points = points[::-1]
    elif kind == "Ink":
        strokes = [s for s in annot.vertices or [] if s]   # a pen markup can hold an empty stroke (22 Dec 2026)
        points, kind = vis(strokes[0] if strokes and isinstance(strokes[0][0], (list, tuple)) else strokes), "polyline"
    elif kind == "Highlight":
        points, kind = corners, "highlight"
        style["fill"] = style["color"]
    elif kind in ("FreeText", "Text"):
        if not text:
            return None
        written = doc.xref_get_key(annot.xref, "DA")[1] or ""   # e.g. "1 0 0 rg /Helv 12 Tf"
        size = re.search(r"([\d.]+)\s+Tf", written)
        colour = re.search(r"((?:[\d.]+\s+){3})rg\b|((?:[\d.]+\s+){4})k\b|([\d.]+\s+)g\b", written)
        colour = [float(v) for v in next(filter(None, colour.groups())).split()] if colour else None
        if colour and len(colour) != 3:   # grey, or cyan magenta yellow black (22 Dec 2026: "0 g", black, came in as red)
            colour = colour * 3 if len(colour) == 1 else [(1 - min(1, v)) * (1 - min(1, colour[3])) for v in colour[:3]]
        frame = style["width"] if annot.type[1] == "FreeText" else None
        ground = style["color"] if annot.type[1] == "FreeText" else None   # a text box's /C is its background, not its text
        style = {"color": hexcol(colour) if colour else "#000000" if ground else style["color"],
                 "font": max(4, min(96, float(size.group(1)))) if size and float(size.group(1)) else None}
        name, kind, points = text[:2000], "label", [(rect.x0, rect.y0)]
        if annot.type[1] == "FreeText":
            # 22 Dec 2026: its text box, for when it becomes an app markup: /Rect less /RD, as /Rect holds a callout's line too
            # (before, the text started at the far end of that larger area and lay on the line)
            m = page.transformation_matrix * rm
            numbers = lambda key: [float(v) for v in re.findall(r"-?[\d.]+", doc.xref_get_key(annot.xref, key)[1] or "")]
            outer, inset = pymupdf.Rect(numbers("Rect")[:4]).normalize(), (numbers("RD") + [0] * 4)[:4]
            inner = (pymupdf.Rect(outer.x0 + inset[0], outer.y0 + inset[1], outer.x1 - inset[2], outer.y1 - inset[3]) * m).normalize()
            points = [(inner.x0, inner.y0)]
            nums = numbers("CL")
            # only a callout has a line (PDF 32000-1, table 174): PyMuPDF writes one to the page's corner into every text box
            if len(nums) in (4, 6) and doc.xref_get_key(annot.xref, "IT")[1] == "/FreeTextCallout":   # arrow tip (and knee), then the text
                # 15 Dec 2026: an app callout runs text -> bend -> tip (this was tip first, so the arrow pointed at the text)
                kind, points = "leader", [tuple(pymupdf.Point(nums[i], nums[i + 1]) * m) for i in range(0, len(nums), 2)][::-1]
            box = [round(v, 3) for v in (inner.x0 - points[0][0], inner.y0 - points[0][1], inner.x1 - points[0][0], inner.y1 - points[0][1])]
            style.update(width=frame, fill=ground, opacity=1.0 if ground else None)
    # 16 Dec 2026: a pen stroke or line that repeats a point (TCY interior elevations) stopped the whole PDF from opening
    points = list(dict.fromkeys(tuple(p) for p in points or []))
    if len(points) < takeoff.ANNOTATION_POINTS.get(kind, (1,))[0] or (kind in takeoff.BOX_KINDS and any(a == b for a, b in zip(*points))):
        return None
    return {"kind": kind, "points": points, "name": name or kind, "box": box,
            "comment": text if kind not in ("label", "leader") and text != name else "",
            "style": {k: v for k, v in style.items() if v is not None}, "author": (info.get("title") or "")[:80],
            "created": _pdf_date(info.get("creationDate")), "modified": _pdf_date(info.get("modDate"))}


def _import_annots(path, pages):
    import pymupdf
    from pydantic import ValidationError
    items, scales = [], []
    with pymupdf.open(path) as doc:
        raw = doc.xref_get_key(doc.pdf_catalog(), SCALES_KEY)
        if raw[0] == "string":
            try:
                scales = [takeoff.Calibration(**s).model_dump() for s in json.loads(raw[1])]
            except (ValueError, TypeError, ValidationError):
                scales = []
        changed = False
        for number, page in enumerate(doc):
            info, found, own = pages[number], {}, set()
            annots = list(page.annots() or [])
            parent = {a.xref: (doc.xref_get_key(a.xref, "IRT")[1].split(" ")[0], doc.xref_get_key(a.xref, "RT")[1]) for a in annots}
            for a in annots:
                kind = a.type[1]
                if kind in ("Popup", "Link", "Widget"):
                    continue
                if doc.xref_get_key(a.xref, isolated.MARK_REF)[0] != "null":   # left by an earlier copy of this drawing
                    isolated.drop_key(doc, a.xref, isolated.MARK_REF)
                    changed = True
                stored = doc.xref_get_key(a.xref, ITEM_KEY)
                item, kept = None, {}   # kept: what this app knows of a markup that another program drew (status, comment...)
                if stored[0] == "string":
                    try:
                        item = json.loads(stored[1])
                        written = item.pop("_written", None)
                        now = [round(float(v), 1) for v in re.findall(r"-?[\d.]+", doc.xref_get_key(a.xref, "Rect")[1])]
                        if item.pop("native", None):
                            same = written and written[1] == (a.info.get("content") or "")   # else its text was changed since
                            kept, item = {k: v for k, v in item.items() if same or k in ("id", "status", "replies")}, None
                        elif item.get("erasure"):   # moving it changes nothing; its text edited in a PDF program wins over its status
                            if written and written[1] != (a.info.get("content") or ""):
                                item.update(_erasure_from_text(a.info.get("content") or "", item))
                                item["_edited"] = True
                        elif written and (written[0] != now or written[1] != (a.info.get("content") or "")):
                            kept, item = {k: item.get(k) for k in ("id", "status", "replies")}, None   # moved or retyped in a PDF reviewer since
                    except (ValueError, TypeError, AttributeError):
                        item = None
                native = item is None
                if item is None:
                    irt, rt = parent[a.xref]
                    if kind == "Text" and irt.isdigit() and rt != "/Group":
                        continue   # a reply: it goes into its comment's replies below
                    if _draws_picture(doc, a):
                        continue   # a reference picture (Bluebeam Image markup): kept and drawn as it is
                    item = _foreign_item(doc, page, a)
                    if item:
                        item.update({k: v for k, v in kept.items() if v is not None and not (k == "name" and item["kind"] in ("label", "leader"))})
                if not item:
                    continue
                item["page"], item["id"] = number, item.get("id") or uuid.uuid4().hex[:12]
                # on the sheet, or in the area round it that the PDF's markups use (21 Dec 2026: callouts outside the sheet
                # were pushed onto its edge)
                x0, y0, x1, y1 = takeoff.bounds(info)
                clamp = lambda p: (min(max(float(p[0]), x0), x1), min(max(float(p[1]), y0), y1))
                item["points"] = [clamp(p) for p in item["points"]]
                item.setdefault("replies", [])
                states = [doc.xref_get_key(r.xref, "State")[1] for r in annots if parent[r.xref][0] == str(a.xref)
                          and doc.xref_get_key(r.xref, "StateModel")[0] != "null"]
                if item.get("erasure") and states and not item.pop("_edited", False):   # its review status (also set in Acrobat / Bluebeam)
                    item["model_updated"] = states[-1].strip("()") in ("Completed", "Accepted")
                item.pop("_edited", None)
                for r in annots:
                    irt, rt = parent[r.xref]
                    if doc.xref_get_key(r.xref, "StateModel")[0] != "null":
                        continue   # a review status, not a reply
                    if irt == str(a.xref) and r.type[1] == "Text" and rt != "/Group" and (r.info.get("content") or "").strip() \
                            and not any(x.get("text") == r.info["content"].strip() for x in item["replies"]):
                        item["replies"].append({"id": uuid.uuid4().hex[:12], "author": (r.info.get("title") or "")[:80],
                                                "text": r.info["content"].strip()[:4000], "created": _pdf_date(r.info.get("creationDate"))})
                item["name"] = item["name"].strip() or item["kind"]
                try:
                    checked = takeoff.Measurement(**item).model_dump()
                except (ValidationError, TypeError):
                    continue
                if native:   # it stays in the PDF, which shows it; the item points at it
                    item = checked
                    item["native"] = {"ref": f"{number}-{a.xref}", "points": [list(p) for p in item["points"]], "meta": _native_meta(item)}
                    r, ring = (a.rect * page.rotation_matrix).normalize(), None
                    if kind == "Text" or kind == "Ink" and len([s for s in a.vertices or [] if s]) > 1:   # picked by its area: a
                        ring = [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]   # note's icon, all strokes of a pen markup
                    elif kind == "Polygon" and item["kind"] == "cloud":   # picked along its own edge, unless it is a plain box
                        ring = [tuple(pymupdf.Point(p) * page.rotation_matrix) for p in a.vertices]
                        xs, ys = zip(*item["points"])
                        if all(min(abs(x - v) for v in xs) < 1 and min(abs(y - v) for v in ys) < 1 for x, y in ring):
                            ring = None
                    if ring:
                        item["native"]["hit"] = [[round(x, 2), round(y, 2)] for x, y in ring]
                    item["native"]["look"] = takeoff.native_look(item)
                    doc.xref_set_key(a.xref, isolated.MARK_REF, f"({item['native']['ref']})")
                else:
                    own.add(a.xref)
                changed = True
                found[a.xref] = item
            items += found.values()
            isolated.drop_annots(doc, page, own)   # the app's own markups: drawn by the app, written again on save
        quick = changed and doc.can_save_incrementally()
        if quick:   # only what changed goes to the end of the file: at once for a 200 MB set
            doc.save(path, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
        elif changed:
            doc.save(path + ".new", garbage=1, deflate=True)
    if changed and not quick:
        os.replace(path + ".new", path)
    seen = set()
    for item in items:   # ids must be unique (a PDF copied together from two saves can repeat them)
        if item["id"] in seen:
            item["id"] = uuid.uuid4().hex[:12]
        seen.add(item["id"])
    ids = {s["id"] for s in scales}
    for item in items:
        if item.get("scale_id") not in ids:
            item["scale_id"] = None
    return items, scales


def _native_meta(item):
    """What the app may add to another program's markup without drawing it: written to the PDF only when it was changed."""
    return [item["name"], item.get("comment") or "", item.get("author") or "", item.get("status") or "Open",
            [r["id"] for r in item.get("replies") or []]]


def _write_native(doc, xref, item, moved):
    """Save for a markup that another program drew: untouched when nothing was changed here. A new comment or note text goes
    into its /Contents (every PDF program shows it), the status and replies into this app's record on it."""
    import pymupdf
    changed = _native_meta(item) != item["native"].get("meta")
    if changed or moved:
        doc.xref_set_key(xref, "M", f"({pymupdf.get_pdf_now()})")
    if not changed:
        return
    was, now = item["native"].get("meta") or ["", ""], _native_meta(item)
    words = item["name"] if item["kind"] in ("label", "leader") else item.get("comment") or item["name"]
    if was[1] != now[1] or item["kind"] in ("label", "leader") and was[0] != now[0]:
        doc.xref_set_key(xref, "Contents", pymupdf.get_pdf_str(words))
    content = doc.xref_get_key(xref, "Contents")
    record = {"native": True, **{k: item.get(k) for k in ("id", "name", "comment", "author", "status", "replies")},
              "_written": [[], content[1] if content[0] == "string" else ""]}
    doc.xref_set_key(xref, ITEM_KEY, _hex(json.dumps(record)))


def wrap_text(text, width, measure):
    """The lines of a text box `width` wide; measure(line) -> its width. A word wider than the box keeps a line of its own."""
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split(" "):
            longer = f"{line} {word}" if line else word
            if line and measure(longer) > width:
                lines.append(line)
                line = word
            else:
                line = longer
        lines.append(line)
    return lines


BOX_PAD = 3   # points between a text box's frame and its text (Bluebeam's margin)
PDF_DASH = {"dashed": (4, 2.5), "dotted": (1, 2)}   # dash / gap in line widths (Line style in Properties)
LOOK_KINDS = {"area", "perimeter", "volume", "polygon", "rectangle", "highlight", "ellipse", "cloud"}   # drawn by _shape_look


def _cloud_ops(ring, bump, local):
    """PDF path operators for a cloud around `ring`, the same scallops as the screen (review.cloud_path): one arc per
    `bump` of edge, bulging outwards; the screen's quadratic curves written as the cubic curves PDF has."""
    from math import dist
    pts = list(ring)
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1])) < 0:
        pts.reverse()
    ops = [local(pts[0]) + " m"]
    for a, b in zip(pts, pts[1:] + pts[:1]):
        n = max(1, round(dist(a, b) / bump))
        for j in range(1, n + 1):
            s0 = (a[0] + (b[0] - a[0]) * (j - 1) / n, a[1] + (b[1] - a[1]) * (j - 1) / n)
            s1 = (a[0] + (b[0] - a[0]) * j / n, a[1] + (b[1] - a[1]) * j / n)
            dx, dy = s1[0] - s0[0], s1[1] - s0[1]
            c = ((s0[0] + s1[0]) / 2 + dy * .65, (s0[1] + s1[1]) / 2 - dx * .65)
            c1 = (s0[0] + 2 / 3 * (c[0] - s0[0]), s0[1] + 2 / 3 * (c[1] - s0[1]))
            c2 = (s1[0] + 2 / 3 * (c[0] - s1[0]), s1[1] + 2 / 3 * (c[1] - s1[1]))
            ops.append(f"{local(c1)} {local(c2)} {local(s1)} c")
    return ops + ["h"]


def _appearance(doc, page, box, content, opacity=0.0, blend=""):
    """A form XObject for an annotation appearance drawn in visible page points inside `box` (x0, y0, x1, y1; content
    coordinates are (x - x0, y1 - y)). Returns (appearance xref, PDF /Rect string)."""
    import pymupdf
    x0, y0, x1, y1 = box
    m = pymupdf.Matrix(1, 0, 0, -1, x0, y1) * page.derotation_matrix * ~page.transformation_matrix
    xref = doc.get_new_xref()
    doc.update_object(xref, f"<</Type/XObject/Subtype/Form/BBox[0 0 {x1 - x0:.3f} {y1 - y0:.3f}]"
                            f"/Matrix[{m.a:.6f} {m.b:.6f} {m.c:.6f} {m.d:.6f} 0 0]"
                            f"/Resources<</Font<</Helv<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>>>"
                            f"/ExtGState<</F<</ca {float(opacity):.3f}{blend}>>>>>>>>")
    doc.update_stream(xref, content, new=True)
    rect = pymupdf.Rect(*(pymupdf.Point(q) * page.derotation_matrix for q in ((x0, y0), (x1, y1)))).normalize()
    pdf_rect = (rect * ~page.transformation_matrix).normalize()
    return xref, f"[{pdf_rect.x0:.3f} {pdf_rect.y0:.3f} {pdf_rect.x1:.3f} {pdf_rect.y1:.3f}]"


def _callout_look(doc, page, annot, item, look):
    """15 Dec 2026: a Callout as on screen: the line from the text through the bend to the tip, a filled arrow head at
    the tip, and the text with a white halo, its first line just above the line's start. (MuPDF's own callout drawing
    was a faint hairline with a hollow head, and before that the export wrote the text alone.) Returns (annot xref,
    appearance xref, /Rect) like _shape_look."""
    import pymupdf
    from math import atan2, cos, sin
    p = [tuple(q) for q in item["points"]]
    colour = look.get("color") or "#e03131"
    width, size = float(look.get("width") or 1.5), float(look.get("font") or 12)
    if item.get("box"):
        return _text_box_look(doc, page, annot, item, look)
    lines = item["name"].split("\n") if item.get("name") else []   # an arrow: no text
    top = p[0][1] - size * 1.2
    tw = max((pymupdf.get_text_length(line, "helv", size) for line in lines), default=0)
    head = max(6, width * 5)
    tip, start = p[-1], p[-2]
    angle = atan2(tip[1] - start[1], tip[0] - start[0])
    wings = [(tip[0] - head * cos(angle + o), tip[1] - head * sin(angle + o)) for o in (.42, -.42)]
    xs = [x for x, _ in p + wings] + [p[0][0] + tw]
    ys = [y for _, y in p + wings] + ([top, top + len(lines) * size * 1.2] if lines else [])
    pad = width + size * .3
    x0, y0, x1, y1 = min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad
    local = lambda q: f"{q[0] - x0:.3f} {y1 - q[1]:.3f}"
    rgb = "%.4f %.4f %.4f" % tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    dash = PDF_DASH.get(look.get("line"))
    ops = ["q", f"{rgb} RG {rgb} rg {width:.3f} w 1 J 1 j",
           "[%s] 0 d" % " ".join(str(max(1, round(v * width))) for v in dash) if dash else "[] 0 d",
           local(p[0]) + " m", *(local(q) + " l" for q in p[1:]), "S",
           "[] 0 d", local(tip) + " m", local(wings[0]) + " l", local(wings[1]) + " l", "h f"]
    content = "\n".join(ops).encode() + b"\n"
    for row, line in enumerate(lines):
        at = local((p[0][0], top + row * size * 1.2 + size * .82))   # baseline under the line's top, like the screen
        content += (f"BT /Helv {size:.3f} Tf 2 Tr 1 1 1 rg 1 1 1 RG {size * .28:.3f} w 1 j {at} Td ").encode() + _pdf_text(line) + b" Tj ET\n"
        content += (f"BT /Helv {size:.3f} Tf 0 Tr {rgb} rg {at} Td ").encode() + _pdf_text(line) + b" Tj ET\n"
    content += b"Q\n"
    xref, rect = _appearance(doc, page, (x0, y0, x1, y1), content)
    return annot.xref, xref, rect


def _text_box_look(doc, page, annot, item, look):
    """22 Dec 2026: a text box or callout that came from another PDF program and was changed here: its frame and background,
    the text wrapped inside it and, for a callout, the line and arrow head. The same picture as review.paint_text_box."""
    import pymupdf
    from math import atan2, cos, sin
    p, own = [tuple(q) for q in item["points"]], item.get("style") or {}
    width, size, frame = float(look.get("width") or 1.5), float(look.get("font") or 12), float(own.get("width") or 0)
    bx = [p[0][i % 2] + v for i, v in enumerate(item["box"])]
    head = max(6, width * 5) if len(p) > 1 else 0
    lines = wrap_text(item["name"], bx[2] - bx[0] - 2 * BOX_PAD, lambda t: pymupdf.get_text_length(t, "helv", size))
    tall = BOX_PAD + len(lines) * size * 1.15
    bx[3] = max(bx[3], bx[1] + tall + BOX_PAD)   # more text than the box held: the box grows down, as on screen
    pad = head + width + 1
    x0, y0 = min([bx[0]] + [x for x, _ in p]) - pad, min([bx[1]] + [y for _, y in p]) - pad
    x1, y1 = max([bx[2]] + [x for x, _ in p]) + pad, max([bx[3]] + [y for _, y in p]) + pad
    local = lambda q: f"{q[0] - x0:.3f} {y1 - q[1]:.3f}"
    rgb = lambda value: "%.4f %.4f %.4f" % tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))
    colour = rgb(look.get("color") or "#e03131")
    corner = f"{bx[0] - x0:.3f} {y1 - bx[3]:.3f} {bx[2] - bx[0]:.3f} {bx[3] - bx[1]:.3f} re"
    ops = ["q", f"{colour} RG {width:.3f} w 1 J 1 j"]
    if len(p) > 1:
        tip, start = p[-1], p[-2]
        angle = atan2(tip[1] - start[1], tip[0] - start[0])
        wings = [(tip[0] - head * cos(angle + o), tip[1] - head * sin(angle + o)) for o in (.42, -.42)]
        ops += [local(p[0]) + " m", *(local(q) + " l" for q in p[1:]), "S",
                f"{colour} rg", local(tip) + " m", local(wings[0]) + " l", local(wings[1]) + " l", "h f"]
    if own.get("fill"):
        ops += [rgb(own["fill"]) + " rg", corner, "f"]
    if frame:
        ops += [f"{frame:.3f} w", corner, "S"]
    content = "\n".join(ops).encode() + b"\n"
    for row, line in enumerate(lines):
        at = local((bx[0] + BOX_PAD, bx[1] + BOX_PAD + row * size * 1.15 + size * .9))
        content += f"BT /Helv {size:.3f} Tf {colour} rg {at} Td ".encode() + _pdf_text(line) + b" Tj ET\n"
    xref, rect = _appearance(doc, page, (x0, y0, x1, y1), content + b"Q\n")
    return annot.xref, xref, rect


def _shape_look(doc, page, annot, item, look):
    """14 December 2026: before, an exported area, highlight or filled shape was a bare outline (no fill, no measured
    value) and a markup in its default colour came out red. This gives the annotation an appearance drawn as on screen:
    the fill at its opacity (a highlight multiplies, like a highlighter), the outline in its colour, width and line
    style, and the measured value at the centre with a white halo. Returns (annot xref, appearance xref, /Rect) to put
    in place after the page's last annotation (see the stamps in _export_pdf), or None when the plain annotation
    already looks right (no fill and no value)."""
    import pymupdf
    from math import cos, pi, sin
    kind, p = item["kind"], [tuple(q) for q in item["points"]]
    fill = look.get("fill") if (look.get("opacity") or 0) > 0 else None
    text = look.get("text") or ""
    if not fill and not text and kind != "cloud" or len(p) < 2:
        return None
    if kind in ("rectangle", "highlight", "ellipse", "cloud"):
        (ax, ay), (bx, by) = p[:2]
        l, r, t, b = min(ax, bx), max(ax, bx), min(ay, by), max(ay, by)
        shape = [((l + r) / 2 + (r - l) * cos(i * pi / 24) / 2, (t + b) / 2 + (b - t) * sin(i * pi / 24) / 2) for i in range(48)] \
            if kind == "ellipse" else [(l, t), (r, t), (r, b), (l, b)]
    else:
        shape = p
    width = 0 if kind == "highlight" else float(look.get("width") or 1.5)
    size = float(look.get("font") or 10)
    bump = max(10, width * 8)
    out = width + (bump * .4 if kind == "cloud" else 0)   # a cloud's scallops stand out past its box
    xs, ys = [x for x, _ in shape], [y for _, y in shape]
    cx, cy = label_point(shape, item.get("holes")) if item.get("holes") else ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    if item.get("stamped"):   # under its Dynamic Fill number stamp, as on screen (15 Dec 2026)
        cy += 13 + float(look.get("font") or 10) * .6
    cx, cy = value_point(item, size) or (cx, cy)   # under the room's printed name, as on screen (18 Dec 2026)
    tw = pymupdf.get_text_length(text, "helv", size) if text else 0
    x0, x1 = min(min(xs) - out, cx - tw / 2 - size * .3), max(max(xs) + out, cx + tw / 2 + size * .3)
    y0, y1 = min(min(ys) - out, cy - size), max(max(ys) + out, cy + size)
    local = lambda q: f"{q[0] - x0:.3f} {y1 - q[1]:.3f}"   # visible page point -> appearance point (y up)
    rgb = lambda value: "%.4f %.4f %.4f" % tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))
    ring = lambda r: [local(r[0]) + " m"] + [local(q) + " l" for q in r[1:]] + ["h"]
    # 15 Dec 2026: a cloud drawn with its scallops; an area's cut-outs (Dynamic Fill islands) as holes (even-odd fill)
    path = _cloud_ops(shape, bump, local) if kind == "cloud" else ring(shape)
    for hole in item.get("holes") or ():
        path += ring([tuple(q) for q in hole])
    colour = look.get("color") or "#e03131"
    ops = ["q"]
    if fill:
        ops += ["q /F gs", rgb(fill) + " rg"] + path + ["f*", "Q"]
    if width:
        dash = PDF_DASH.get(look.get("line"))
        ops += [rgb(colour) + " RG", f"{width:.3f} w 1 J 1 j",
                "[%s] 0 d" % " ".join(str(max(1, round(v * width))) for v in dash) if dash else "[] 0 d"] + path + ["S"]
    content = "\n".join(ops).encode() + b"\n"
    if text:
        at = local((cx - tw / 2, cy + size * .36))   # baseline: the text is centred on the shape's middle
        content += (f"BT /Helv {size:.3f} Tf 2 Tr 1 1 1 rg 1 1 1 RG {size * .28:.3f} w 1 j {at} Td ").encode() + _pdf_text(text) + b" Tj ET\n"
        content += (f"BT /Helv {size:.3f} Tf 0 Tr {rgb(colour)} rg {at} Td ").encode() + _pdf_text(text) + b" Tj ET\n"
    content += b"Q\n"
    xref, rect = _appearance(doc, page, (x0, y0, x1, y1), content, look.get("opacity") or 0,
                             "/BM/Multiply" if kind == "highlight" else "")
    return annot.xref, xref, rect


def _export_pdf(path, target, items, text, toc=(), labels=None, looks=None, scales=None, shown=None, marks=None):
    """`shown` {markup id: offset}, `marks` {page: ...}: takeoff.native_marks, the markups of other PDF programs that the PDF
    still draws itself. They are saved as they are."""
    import pymupdf
    hexrgb = lambda value: tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))
    snapshots, stamps, shaped, records, text_boxes, blank = {}, [], [], [], [], []
    with pymupdf.open(path) as doc:
        for number, todo in (marks or {}).items():   # those moved or deleted here
            isolated.place_marks(doc, doc[number], todo)
        refs, before = {}, {}
        for number in {item["page"] for item in items}:
            refs[number] = isolated.mark_refs(doc, doc[number])
            before.update(_annot_objects(doc, doc[number]))
        for item in items:
            page = doc[item["page"]]
            if item.get("id") in (shown or {}):
                _write_native(doc, refs[item["page"]][item["native"]["ref"]], item, any(shown[item["id"]]))
                before.update(_annot_objects(doc, page, [refs[item["page"]][item["native"]["ref"]]]))
                continue
            m = page.derotation_matrix
            pts = [pymupdf.Point(p) * m for p in item["points"]]
            look = (looks or {}).get(item.get("id")) or {}
            colour = hexrgb(look.get("color") or (item.get("style") or {}).get("color") or "#e03131")
            kind = item["kind"]
            if item.get("erasure"):
                xref = _erasure_annot(doc, page, item, pts)
                blank.append(xref)
                records.append((xref, item))
                continue
            if kind == "link":
                page.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(pts[0], pts[1]).normalize(),
                                  "page": item["link_page"], "to": pymupdf.Point(0, 0)})
                continue
            if kind == "snapshot":
                # pasted sheet content: a white box (it covers what is under it, as on screen) and the copied drawing as
                # vectors. One opened copy per snapshot, so every page shares one embedded drawing.
                if item["snapshot"] not in snapshots:
                    file = snapshot_file(path, item["snapshot"])
                    snapshots[item["snapshot"]] = pymupdf.open(file) if file.exists() else None
                if snapshots[item["snapshot"]]:
                    # a turned snapshot (7 December 2026): white quad at its corners, and the drawing turned the same way
                    # (PDF space has y up, so a clockwise turn on the sheet is a negative PDF angle)
                    angle = item.get("angle") or 0
                    corners = [pymupdf.Point(p) * m for p in box_corners(item["points"], angle)]
                    rect = pymupdf.Rect(min(p.x for p in corners), min(p.y for p in corners),
                                        max(p.x for p in corners), max(p.y for p in corners))
                    page.draw_quad(pymupdf.Quad(*corners[:2], corners[3], corners[2]), color=None, fill=(1, 1, 1), width=0)
                    page.show_pdf_page(rect, snapshots[item["snapshot"]], 0, keep_proportion=bool(angle),
                                       rotate=page.rotation - angle)
                continue
            if kind == "symbol" and item.get("symbol") in symbols.SYMBOLS:
                stamps.append(_symbol_stamp(doc, page, item, colour))
                records.append((stamps[-1][0], item))
                continue
            if kind == "stamp" and len(item["points"]) == 2:
                stamps.append(_text_stamp(doc, page, item, colour))
                records.append((stamps[-1][0], item))
                continue
            if kind in ("rectangle", "cloud", "highlight", "stamp", "symbol"):
                annot = page.add_rect_annot(pymupdf.Rect(pts[0], pts[1]).normalize())
            elif kind == "ellipse":
                annot = page.add_circle_annot(pymupdf.Rect(pts[0], pts[1]).normalize())
            elif kind in ("area", "perimeter", "volume", "polygon") and len(pts) > 2:
                annot = page.add_polygon_annot(pts)
            elif kind in ("label", "leader", "coordinate"):
                # 15 Dec 2026: the box fits the text at its size on screen (it was 220 x 40 pt at 10 pt, cutting long text); a
                # Callout keeps its line (/CL, so other programs know it is a callout) and gets its own look (_callout_look)
                size = float(look.get("font") or (item.get("style") or {}).get("font") or 12)
                rows = item["name"].split("\n")
                tw = max(pymupdf.get_text_length(row, "helv", size) for row in rows) + size
                x, y = item["points"][0]
                anchor = pymupdf.Point(x, y - size * 1.2) * m if kind == "leader" else pts[0]   # a callout's text sits above its line
                box = pymupdf.Rect(anchor.x, anchor.y, anchor.x + tw, anchor.y + len(rows) * size * 1.25 + size * .5)
                if item.get("box"):   # a text box from another PDF program: its own frame
                    b = item["box"]
                    box = (pymupdf.Rect(x + b[0], y + b[1], x + b[2], y + b[3]) * m).normalize()
                callout = pts[::-1] if kind == "leader" and len(pts) >= 2 else None   # /CL runs from the arrow tip to the text
                annot = page.add_freetext_annot(box, item["name"], fontsize=size, text_color=colour, callout=callout,
                                                line_end=pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
            elif kind in ("arrow", "dimension") and len(pts) == 2:
                # a Line annotation, as Bluebeam writes arrows: MuPDF draws the head once (on a PolyLine, PyMuPDF's
                # update() draws a second, hollow head of its own)
                annot = page.add_line_annot(pts[0], pts[1])
            elif len(pts) >= 2:
                annot = page.add_polyline_annot(pts)
            else:
                continue
            if kind == "cloud":
                annot.set_border(width=(item.get("style") or {}).get("width") or 1.5, clouds=1)   # /BE: a cloud to any PDF program
            if kind not in ("label", "leader", "coordinate"):
                style = item.get("style") or {}
                ends = {"arrow": (pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW),
                        "dimension": (pymupdf.PDF_ANNOT_LE_CLOSED_ARROW,) * 2}.get(kind)
                fill = look.get("fill") if kind in LOOK_KINDS and (look.get("opacity") or 0) > 0 else None
                annot.set_colors(stroke=colour, fill=colour) if ends else \
                    annot.set_colors(stroke=colour, fill=hexrgb(fill)) if fill else annot.set_colors(stroke=colour)
                if kind == "highlight":
                    annot.set_border(width=0)
                else:
                    width = style.get("width") or 1.5
                    dash = PDF_DASH.get(style.get("line"))
                    annot.set_border(width=width, dashes=[max(1, round(v * width)) for v in dash] if dash else None)
                if ends:
                    annot.set_line_ends(*ends)   # the arrow heads, as drawn on screen
            quantity = f" = {item['value']:.4g} {item['unit']}" if item.get("unit") else ""
            # a text box's text is what it shows: its comment would print as an extra line in other programs (16 Dec 2026),
            # so it stays in the /SketsItem record only
            note = "" if kind in ("label", "leader", "coordinate") else "\n" + item.get("comment", "")
            annot.set_info(title=item.get("author", ""), subject=item["name"], content=(item["name"] + quantity + note).strip())
            annot.update()
            records.append((annot.xref, item))
            if kind in LOOK_KINDS and look:
                drawn = _shape_look(doc, page, annot, item, look)
                if drawn:
                    shaped.append(drawn)
            elif kind == "arrow" and len(item["points"]) == 2:   # its head as big as on screen (MuPDF's grew with the width)
                shaped.append(_callout_look(doc, page, annot, {**item, "name": ""}, {**(item.get("style") or {}), **look, "color": "#%02x%02x%02x" % tuple(round(c * 255) for c in colour)}))
            elif kind == "leader" and len(item["points"]) >= 2 or item.get("box"):
                shaped.append(_callout_look(doc, page, annot, item, {**(item.get("style") or {}), **look, "color": "#%02x%02x%02x" % tuple(round(c * 255) for c in colour)}))
                text_boxes.append((annot.xref, box * ~page.transformation_matrix))   # its text box in PDF space, for /RD
        for page_number, words in text.items():
            page = doc[int(page_number)]
            m = page.derotation_matrix
            for x0, y0, x1, y1, word, _ in words:
                size = max(4, (y1 - y0) * .8)
                page.insert_text(pymupdf.Point(x0, y1) * m, word, fontsize=size, render_mode=3, rotate=page.rotation)
        if toc:
            doc.set_toc(list(toc))
        if labels and len(labels) == len(doc):
            # one rule per page: the label is the prefix and there is no number style, so the page shows exactly the label
            # PyMuPDF writes the prefix unescaped, so "(" and ")" would corrupt the label: use brackets in the PDF only
            safe = [label.replace("(", "[").replace(")", "]").replace("\\", "/") for label in labels]
            doc.set_page_labels([{"startpage": i, "prefix": label, "style": "", "firstpagenum": 1} for i, label in enumerate(safe)])
        # Symbol pictures go in last: MuPDF redraws a page's earlier stamps (as "APPROVED") whenever another annotation
        # is added to that page, so a picture set any earlier would be lost.
        for annot_xref, appearance, rect in stamps:
            doc.xref_set_key(annot_xref, "AP", f"<</N {appearance} 0 R>>")
            doc.xref_set_key(annot_xref, "Rect", rect)
            doc.xref_set_key(annot_xref, "Name", "/SketsSymbol")   # not a standard stamp name, so no viewer redraws it
        for annot_xref, appearance, rect in shaped:   # areas, highlights, clouds, callouts as on screen (_shape_look, _callout_look)
            doc.xref_set_key(annot_xref, "AP", f"<</N {appearance} 0 R>>")
            doc.xref_set_key(annot_xref, "Rect", rect)
        if blank:   # erase records: an empty look, so no PDF program draws them (they stay in its comments list)
            empty = doc.get_new_xref()
            doc.update_object(empty, "<</Type/XObject/Subtype/Form/BBox[0 0 1 1]/Resources<<>>>>")
            doc.update_stream(empty, b" ")
            for annot_xref in blank:
                doc.xref_set_key(annot_xref, "AP", f"<</N {empty} 0 R>>")
        for annot_xref, box in text_boxes:   # a callout's /RD: where its text box sits inside the larger /Rect (for programs that redraw it)
            r = [float(v) for v in re.findall(r"-?[\d.]+", doc.xref_get_key(annot_xref, "Rect")[1])]
            box = pymupdf.Rect(box).normalize()
            doc.xref_set_key(annot_xref, "RD", "[%.3f %.3f %.3f %.3f]" % (max(0, box.x0 - r[0]), max(0, box.y0 - r[1]),
                                                                           max(0, r[2] - box.x1), max(0, r[3] - box.y1)))
        # each markup's own record, so opening this PDF again gives the same markups back (import_annots); its /Rect and text
        # as written tell whether a PDF reviewer changed it since
        for annot_xref, item in records:
            rect = [round(float(v), 1) for v in re.findall(r"-?[\d.]+", doc.xref_get_key(annot_xref, "Rect")[1])]
            keep = {k: v for k, v in item.items() if k not in ("value", "perimeter", "native")}
            content = doc.xref_get_key(annot_xref, "Contents")
            keep["_written"] = [rect, content[1] if content[0] == "string" else ""]
            doc.xref_set_key(annot_xref, ITEM_KEY, _hex(json.dumps(keep)))
        if scales:
            doc.xref_set_key(doc.pdf_catalog(), SCALES_KEY, _hex(json.dumps([{k: v for k, v in s.items() if k != "metres_per_point"} for s in scales])))
        _restore_annots(doc, before)
        isolated.clear_refs(doc)
        doc.save(target, garbage=3, deflate=True)
    for snapshot in snapshots.values():
        if snapshot:
            snapshot.close()
    return target


def _annot_objects(doc, page, only=None):
    """{xref: (annotation, its look's xref, the look, its drawing)} of the annotations on the page now, for _restore_annots."""
    found = {}
    for xref in only or [xref for xref, *_ in page.annot_xrefs()]:
        kind, value = doc.xref_get_key(xref, "AP/N")
        look = int(value.split()[0]) if kind == "xref" else 0
        look = look if look < doc.xref_length() else 0   # a damaged PDF: the look it names is not there
        stream = look and doc.xref_is_stream(look)
        found[xref] = (doc.xref_object(xref, ascii=True), look, doc.xref_object(look, ascii=True) if look else "",   # ascii: a text
                       doc.xref_stream_raw(look) if stream else None)                                             # in UTF-16 survives
    return found


def _restore_annots(doc, before):
    """MuPDF draws a page's standard stamps anew whenever an annotation is added to it: put every annotation that came with
    the PDF back exactly as it was."""
    for xref, (body, look, look_body, drawing) in before.items():
        if doc.xref_object(xref, ascii=True) != body:
            doc.update_object(xref, body)
        if look and drawing is not None and (doc.xref_stream_raw(look) != drawing or doc.xref_object(look, ascii=True) != look_body):
            doc.update_stream(look, drawing, compress=False)
            doc.update_object(look, look_body)


ERASURE_SUBJECT = "Erasure"


def erasure_text(item):
    """The comment text of an Erase Content record, as other PDF programs list it."""
    return (f"Erased content\nReason for erasure: {item.get('comment') or '-'}\n"
            f"Updated in Model: {'Yes' if item.get('model_updated') else 'No'}")


def _erasure_from_text(text, item):
    """The reason and Updated in Model from an erase record's comment text edited in another PDF program."""
    reason = re.search(r"Reason for erasure:\s*(.*)", text)
    done = re.search(r"Updated in Model:\s*(\w+)", text, re.I)
    found = {}
    if reason:
        found["comment"] = "" if reason.group(1).strip() == "-" else reason.group(1).strip()[:4000]
    elif text.strip():
        found["comment"] = text.strip()[:4000]
    if done:
        found["model_updated"] = done.group(1).lower() in ("yes", "true", "done")
    return found


def _erasure_annot(doc, page, item, pts):
    """16 Dec 2026: an Erase Content record as a standard PDF comment that draws nothing: a Square annotation over the erased
    area (so a PDF program's comments list goes there when it is clicked) with no colour, no border and an empty look (set at
    the end of _export_pdf), subject "Erasure", the reason and Updated in Model in its text. Updated in Model also becomes the
    comment's review status (a hidden /StateModel Review reply: Completed or None), which Acrobat and Bluebeam show as Status."""
    import pymupdf
    rect = pymupdf.Rect(min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))
    if rect.width < 1 or rect.height < 1:
        rect = pymupdf.Rect(rect.x0, rect.y0, rect.x0 + max(1, rect.width), rect.y0 + max(1, rect.height))
    annot = page.add_rect_annot(rect)
    annot.set_border(width=0)
    annot.set_info(title=item.get("author", ""), subject=ERASURE_SUBJECT, content=erasure_text(item))
    annot.update()
    doc.xref_set_key(annot.xref, "C", "[]")
    doc.xref_set_key(annot.xref, "IC", "null")
    state = page.add_text_annot(rect.tl, "Updated in Model" if item.get("model_updated") else "Not yet updated in Model")
    state.set_info(title=item.get("author", ""))
    state.update()
    for key, value in (("IRT", f"{annot.xref} 0 R"), ("StateModel", "(Review)"),
                       ("State", "(Completed)" if item.get("model_updated") else "(None)"), ("F", "30")):
        doc.xref_set_key(state.xref, key, value)
    return annot.xref


def _pdf_text(text):
    """A PDF string literal for Helvetica (WinAnsi): characters it cannot show become '?'."""
    raw = text.encode("cp1252", "replace")
    return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def _symbol_stamp(doc, page, item, colour):
    """A Tool Chest symbol as ONE stamp annotation whose appearance is the symbol itself (vector lines, fills and text),
    drawn from the same shapes as the screen (core/symbols.py). Bluebeam and Acrobat show stamps by their appearance and
    scale it when the stamp is resized. Returns (annotation xref, appearance xref, PDF /Rect) for the caller to put in
    place after the page's last annotation (see _export_pdf)."""
    import pymupdf
    (ax, ay), (bx, by) = item["points"]
    x0, y0, x1, y1 = min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)
    w, h = x1 - x0, y1 - y0
    key, turn, mirror = item["symbol"], item.get("turn") or 0, bool(item.get("mirror"))
    style = item.get("style") or {}
    local = lambda p: f"{p[0] - x0:.3f} {h - (p[1] - y0):.3f}"   # visible page point -> appearance point (y up)
    rgb = "%.4f %.4f %.4f" % colour
    ops = ["q", f"{rgb} RG {rgb} rg", f"{style.get('width') or 1.5:.3f} w 1 J 1 j"]
    shapes = symbols.shapes(key, (x0, y0, x1, y1), turn, mirror)
    opacity = style.get("opacity") if style.get("opacity") is not None else .2
    if style.get("fill") and opacity > 0:   # Properties › Fill: every closed shape, as one path so overlaps are not darker
        fill = "%.4f %.4f %.4f" % tuple(int(style["fill"][i:i + 2], 16) / 255 for i in (1, 3, 5))
        ops += ["q /G0 gs", f"{fill} rg"]
        for points, closed, solid in shapes:
            if closed and not solid:
                ops += [local(points[0]) + " m"] + [local(p) + " l" for p in points[1:]] + ["h"]
        ops += ["f", "Q"]
    for points, closed, solid in shapes:   # b = close, fill and stroke; s = close and stroke; S = stroke
        ops += [local(points[0]) + " m"] + [local(p) + " l" for p in points[1:]] + ["b" if solid else "s" if closed else "S"]
    content = "\n".join(ops).encode() + b"\n"
    for box, line in zip(symbols.places(key, (x0, y0, x1, y1), turn, mirror), symbols.texts(item.get("text"), symbols.place_count(key))):
        size = symbols.fit(box, line, pymupdf.get_text_length(line, "helv", 1))
        if size:
            left = (box[0] + box[2]) / 2 - pymupdf.get_text_length(line, "helv", size) / 2
            baseline = (box[1] + box[3]) / 2 + symbols.CAP_HEIGHT * size / 2
            content += f"BT /Helv {size:.3f} Tf {local((left, baseline))} Td ".encode() + _pdf_text(line) + b" Tj ET\n"
    content += b"Q\n"
    return _appearance_stamp(doc, page, item, content, opacity)


def _text_stamp(doc, page, item, colour):
    """A Tool Chest stamp (APPROVED, SUPERSEDED...) as a stamp annotation that looks as on screen: a rounded box, white at
    85 %, the stamp colour's border and its words in bold, centred (9 December 2026: it was a bare rectangle, no words)."""
    import pymupdf
    (ax, ay), (bx, by) = item["points"]
    x0, y0, x1, y1 = min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)
    w, h = x1 - x0, y1 - y0
    line = (item.get("name") or "").replace("\n", " ")
    r, k = min(h * .15, w / 2), .5523 * min(h * .15, w / 2)   # corner radius, and its Bezier handle
    rgb = "%.4f %.4f %.4f" % colour
    box = (f"{r:.3f} 0 m {w - r:.3f} 0 l {w - r + k:.3f} 0 {w:.3f} {r - k:.3f} {w:.3f} {r:.3f} c {w:.3f} {h - r:.3f} l "
           f"{w:.3f} {h - r + k:.3f} {w - r + k:.3f} {h:.3f} {w - r:.3f} {h:.3f} c {r:.3f} {h:.3f} l {r - k:.3f} {h:.3f} 0 {h - r + k:.3f} "
           f"0 {h - r:.3f} c 0 {r:.3f} l 0 {r - k:.3f} {r - k:.3f} 0 {r:.3f} 0 c h")
    content = f"q /G0 gs 1 1 1 rg {box} f Q\nq {rgb} RG 2 w {box} S Q\n".encode()
    if line:
        size = min(h * .45, w / max(4, len(line)) * 1.6, w * .9 / max(pymupdf.get_text_length(line, "hebo", 1), 1e-6))
        left = w / 2 - pymupdf.get_text_length(line, "hebo", size) / 2
        base = h / 2 - symbols.CAP_HEIGHT * size / 2   # appearance y runs up
        content += f"q {rgb} rg BT /Helv {size:.3f} Tf {left:.3f} {base:.3f} Td ".encode() + _pdf_text(line) + b" Tj ET Q\n"
    return _appearance_stamp(doc, page, item, content, .85, "Helvetica-Bold")


def _appearance_stamp(doc, page, item, content, opacity, font="Helvetica"):
    """One stamp annotation whose appearance is `content` (drawn upright in a w x h box, y up). Shared by symbols and stamps."""
    import pymupdf
    (ax, ay), (bx, by) = item["points"]
    x0, y1 = min(ax, bx), max(ay, by)
    w, h = abs(bx - ax), abs(by - ay)
    rect = pymupdf.Rect(*(pymupdf.Point(p) * page.derotation_matrix for p in item["points"])).normalize()
    annot = page.add_stamp_annot(rect)
    annot.set_info(title=item.get("author", ""), subject=item["name"], content=(item["name"] + "\n" + item.get("comment", "")).strip())
    annot.update()
    # the appearance is drawn upright as seen on screen; /Matrix turns it into the unrotated page, whatever the sheet's /Rotate
    m = pymupdf.Matrix(1, 0, 0, -1, x0, y1) * page.derotation_matrix * ~page.transformation_matrix
    xref = doc.get_new_xref()
    doc.update_object(xref, f"<</Type/XObject/Subtype/Form/BBox[0 0 {w:.3f} {h:.3f}]/Matrix[{m.a:.6f} {m.b:.6f} {m.c:.6f} {m.d:.6f} 0 0]"
                            f"/Resources<</Font<</Helv<</Type/Font/Subtype/Type1/BaseFont/{font}/Encoding/WinAnsiEncoding>>>>"
                            f"/ExtGState<</G0<</ca {opacity:.3f}>>>>>>>>")
    doc.update_stream(xref, content, new=True)
    pdf_rect = (rect * ~page.transformation_matrix).normalize()   # PyMuPDF sizes a new stamp to its own text
    return annot.xref, xref, f"[{pdf_rect.x0:.3f} {pdf_rect.y0:.3f} {pdf_rect.x1:.3f} {pdf_rect.y1:.3f}]"


# ---- File tab: Crop pages and Merge PDFs (new files; the source PDFs are never changed) ------------------------------
def crop_pdf(path, target, pages, rect, marks=None):
    """Copy of `path` with the CropBox of `pages` set to `rect` (visible page coordinates, as drawn on screen). `marks`: what
    the open drawing changed on the PDF's own markups (takeoff.native_marks)."""
    return isolated.invoke("app.core.aec:_crop_pdf", str(path), str(target), list(pages), [float(v) for v in rect], marks)


def _crop_pdf(path, target, pages, rect, marks=None):
    import pymupdf
    with pymupdf.open(path) as doc:
        for number, todo in (marks or {}).items():
            isolated.place_marks(doc, doc[number], todo)
        isolated.clear_refs(doc)
        if not sum(_set_crop(doc[number], rect) for number in pages):
            raise ValueError("The box does not cover any part of the chosen pages.")
        doc.save(target, garbage=3, deflate=True)
    return target


def _set_crop(page, rect):
    """Sets the page's CropBox to `rect` (visible page coordinates, as drawn on screen). False if the box misses the page.
    Shared by Crop PDF and Organize Pages."""
    import pymupdf
    # visible -> unrotated page space -> mediabox space (page space is measured from the current CropBox corner)
    box = (pymupdf.Rect(rect) * page.derotation_matrix).normalize() + (page.cropbox.x0, page.cropbox.y0) * 2
    box &= page.mediabox
    if box.width >= 1 and box.height >= 1:
        page.set_cropbox(box)
        return True
    return False


def merge_pdfs(paths, target):
    """One PDF made of `paths` in order (every page of each); bookmarks name the file each part came from."""
    return isolated.invoke("app.core.aec:_merge_pdfs", [str(p) for p in paths], str(target))


def _merge_pdfs(paths, target):
    import pymupdf
    with pymupdf.open() as out:
        toc = []
        for path in paths:
            with pymupdf.open(path) as part:
                if part.needs_pass:
                    raise ValueError(f"{Path(path).name} is password-protected; open it in its own program and save an unprotected copy first.")
                toc.append([1, Path(path).stem, len(out) + 1])
                isolated.group_links(part, True)   # grouped Bluebeam markups were left out (22 Dec 2026)
                out.insert_pdf(part)
        isolated.group_links(out, False)
        out.set_toc(toc)
        out.save(target, garbage=3, deflate=True)
    return target


# ---- Page panel: Add New Page, Copy Page, Delete Page ---------------------------------------------------------------
PAGE_ACTIONS = ("add", "copy", "delete")


def edit_pdf_pages(path, target, action, page):
    """Write `target`: `path` with a blank page added after `page` (same size), `page` duplicated right after itself, or
    `page` deleted. Everything else in the PDF (other pages, bookmarks, links) is kept. Returns the new page list."""
    if action not in PAGE_ACTIONS:
        raise ValueError(f"action must be one of {PAGE_ACTIONS}.")
    return isolated.invoke("app.core.aec:_edit_pdf_pages", str(path), str(target), action, int(page))


def _edit_pdf_pages(path, target, action, page):
    import pymupdf
    with pymupdf.open(path) as doc:
        if not 0 <= page < len(doc):
            raise ValueError("That page is not in the PDF.")
        if action == "delete" and len(doc) == 1:
            raise ValueError("This is the only page. A PDF needs at least one page, so it cannot be deleted.")
        after = page + 1 if page + 1 < len(doc) else -1          # PyMuPDF inserts before `after`; -1 appends
        if action == "delete":
            doc.delete_page(page)
        elif action == "copy":
            isolated.copy_page(doc, page, after)                   # an independent copy (its own content and annotations)
        else:
            size = doc[page].rect                                  # visible size, so a rotated sheet gets a same-looking blank
            doc.new_page(after, width=size.width, height=size.height)
        doc.save(target, garbage=3, deflate=True)
        return [isolated.page_info(p, i) for i, p in enumerate(doc)]


def edit_pages(job, action, page):
    """Add / Copy / Delete a page of a Review & Takeoff drawing. Writes a new stored PDF (the opened file is untouched) and
    moves markups, scales, sheet links and page labels with their pages: later pages shift by one, a copied page gets
    copies of its markups and scales, a deleted page loses its own. Returns the job fields to save."""
    count = len(job["pages"])
    if not 0 <= page < count:
        raise ValueError("That page is not in the PDF.")
    if action != "delete" and count >= takeoff.MAX_PAGES:
        raise ValueError(f"Review & Takeoff takes up to {takeoff.MAX_PAGES} pages, and this drawing has {count}. Delete a page first.")
    edits = int(job.get("page_edits", 0)) + 1
    target = Path(job["path"]).with_name(f"{Path(job['path']).stem.split('~')[0]}~{edits}.pdf")
    pages = edit_pdf_pages(job["path"], target, action, page)
    added = page + 1 if action != "delete" else None
    # where each old page is now (the deleted page has no place)
    moved = {p: (p if p < page else p - 1) if action == "delete" else (p if p <= page else p + 1) for p in range(count)}
    if action == "delete":
        del moved[page]
    scales, copied = [], {}
    for scale in job["scales"]:
        if scale["page"] in moved:
            scales.append({**scale, "page": moved[scale["page"]]})
        if action == "copy" and scale["page"] == page:
            copy = {**scale, "id": str(uuid.uuid4()), "page": added}
            copied[scale["id"]] = copy["id"]
            scales.append(copy)
    items = []
    for item in job["items"]:
        link = item.get("link_page")
        if item["kind"] == "link" and link is not None and link not in moved:
            continue                                               # a link to the deleted page has nowhere to go
        relink = {"link_page": moved[link]} if link is not None and link in moved else {}
        if item["page"] in moved:
            items.append({**item, "page": moved[item["page"]], **relink})
        if action == "copy" and item["page"] == page:
            items.append({**item, **relink, "id": str(uuid.uuid4()), "page": added, "modified": time.time(),
                          "scale_id": copied.get(item.get("scale_id"), item.get("scale_id"))})
    labels = list(job.get("page_labels") or [])
    if labels:
        if action == "delete":
            del labels[page]
        else:
            labels.insert(added, f"{labels[page]} (copy)"[:MAX_LABEL] if action == "copy" else "New page")
    return {"path": str(target), "pages": pages, "items": items, "scales": scales, "page_labels": labels or None, "page_edits": edits}


def move_page(job, page, to):
    """14 December 2026: drag a page in Review & Takeoff's page panel. Page `page` goes before the page now at place `to`
    (0 .. page count; the count = after the last page). A new stored PDF is written (the opened file is untouched) and the
    markups, scales, sheet links and page labels move with their pages. Returns the job fields to save."""
    count = len(job["pages"])
    if not (0 <= page < count and 0 <= to <= count):
        raise ValueError("That page is not in the PDF.")
    order = [p for p in range(count) if p != page]
    order.insert(to if to <= page else to - 1, page)
    if order == list(range(count)):
        raise ValueError("The page is already there.")
    target, edits = _next_copy(job)
    pages = isolated.invoke("app.core.aec:_reorder_pdf", job["path"], str(target), order)
    new = {old: place for place, old in enumerate(order)}
    scales = [{**scale, "page": new[scale["page"]]} for scale in job["scales"]]
    items = [{**item, "page": new[item["page"]],
              **({"link_page": new[item["link_page"]]} if item.get("link_page") in new else {})} for item in job["items"]]
    labels = job.get("page_labels")
    return {"path": str(target), "pages": pages, "items": items, "scales": scales,
            "page_labels": [labels[old] for old in order] if labels else None, "page_edits": edits, "order": order}


def _reorder_pdf(path, target, order):
    import pymupdf
    with pymupdf.open(path) as doc:
        doc.select(order)
        doc.save(target, garbage=3, deflate=True)
        return [isolated.page_info(p, i) for i, p in enumerate(doc)]


# ---- Review & Takeoff › Content: Erase Content and Snapshot ------------------------------------------------------------
def _next_copy(job):
    """The next stored copy of the drawing (takeoff~N.pdf) and its number. Old copies stay for Undo."""
    edits = int(job.get("page_edits", 0)) + 1
    return Path(job["path"]).with_name(f"{Path(job['path']).stem.split('~')[0]}~{edits}.pdf"), edits


def _visible_box(page, rect):
    """Visible page box (as drawn on screen) -> unrotated page box, cut to the page; None if it misses the page."""
    import pymupdf
    box = (pymupdf.Rect(rect) * page.derotation_matrix).normalize() & pymupdf.Rect(0, 0, page.cropbox.width, page.cropbox.height)
    return box if box.width > .5 and box.height > .5 else None


def corresponding_box(rect, source, target):
    """The box `rect` (visible x0, y0, x1, y1 on a page of size `source` = (width, height)) at the corresponding place on
    a page of size `target`: the same place on a page of the same size; on a page of another size the same distance
    from the nearest corner, so a note near the bottom left stays near the bottom left and a title block part stays in
    the title block."""
    x0, y0, x1, y1 = rect
    (sw, sh), (tw, th) = source, target
    if abs(sw - tw) > .5 or abs(sh - th) > .5:
        if x0 + x1 > sw:   # nearer the right edge
            x0, x1 = tw - (sw - x0), tw - (sw - x1)
        if y0 + y1 > sh:   # nearer the bottom edge
            y0, y1 = th - (sh - y0), th - (sh - y1)
    return [x0, y0, x1, y1]


def box_fits(box, size):
    return box[0] >= -.01 and box[1] >= -.01 and box[2] <= size[0] + .01 and box[3] <= size[1] + .01


ANNOTS_KEPT = {"Link", "Popup", "Widget", "Redact"}   # never flattened: no picture of their own, form fields, redactions


def _flatten_annots(doc, number, box=None, marks=None):
    """Turn the PDF's own annotations on page `number` (comments and markups made in Bluebeam, Acrobat ...) that touch
    `box` (unrotated page coordinates; all of them if None) into page content, so Erase and Snapshot treat them as the
    user sees them. Without it a redaction deletes every annotation it touches as a whole (a two-line text box lost
    both lines when only one was boxed) and a snapshot leaves them out. Document.bake flattens every annotation of the
    document, so the others are hidden from it for that moment and put back. `marks` (22 Dec 2026): those the user moved in the
    app are taken at their new place, those they deleted or changed there are left alone (the app hides them). Returns the
    MARK_REF of each one flattened (None for one that is not a markup in the app)."""
    import pymupdf
    page = doc[number]
    refs, marks = {xref: ref for ref, xref in isolated.mark_refs(doc, page).items()}, marks or {}
    moved = {xref: marks[ref] for xref, ref in refs.items() if marks.get(ref)}
    for xref, move in moved.items():
        isolated.shift_annot(doc, page, xref, *move)
    page = doc.reload_page(page) if moved else page
    picked = [a.xref for a in page.annots() if a.type[1] not in ANNOTS_KEPT and not a.flags & pymupdf.PDF_ANNOT_IS_HIDDEN
              and not isolated.is_reply(doc, a.xref)
              and (box is None or a.rect.intersects(box)) and marks.get(refs.get(a.xref), True) is not None]
    for xref, (dx, dy) in moved.items():
        if xref not in picked:
            isolated.shift_annot(doc, page, xref, -dx, -dy)
    if not picked:
        return []
    for xref in picked:
        if isolated.look_is_broken(doc, xref):
            isolated.drop_key(doc, xref, "AP")   # drawn from its own points, as on screen
    numbers = lambda value: [int(x) for x in re.findall(r"(\d+)\s+\d+\s+R", value)]
    kind, value = doc.xref_get_key(page.xref, "Annots")
    listed = numbers(doc.xref_object(int(value.split()[0])) if kind == "xref" else value)
    popups = {x for x in listed if doc.xref_get_key(x, "Subtype")[1] == "/Popup"
              and doc.xref_get_key(x, "Parent")[0] == "xref" and numbers(doc.xref_get_key(x, "Parent")[1])[0] in picked}
    popups.update(x for p in picked for x in isolated.with_replies(doc, page, p)[1:])   # a comment on what is now drawing
    saved = {}
    for i in range(doc.page_count):
        xref = doc.page_xref(i)
        kind, value = doc.xref_get_key(xref, "Annots")
        if kind != "null":
            saved[xref] = value
            doc.xref_set_key(xref, "Annots", "null")
    doc.xref_set_key(page.xref, "Annots", "[" + " ".join(f"{x} 0 R" for x in picked) + "]")
    try:
        doc.bake(annots=True, widgets=False)
    finally:
        for xref, value in saved.items():
            doc.xref_set_key(xref, "Annots", value)
        rest = [x for x in listed if x not in picked and x not in popups]
        doc.xref_set_key(page.xref, "Annots", "[" + " ".join(f"{x} 0 R" for x in rest) + "]" if rest else "null")
    return [refs.get(x) for x in picked]


# ---- Review & Takeoff › Content › Edit Text (14 December 2026) ---------------------------------------------------------
# Point at a line of the sheet's own text (it is outlined), click, type the new words: the old letters are removed and the
# new ones written at the same place, size and colour, in the nearest standard PDF font (Helvetica, Times or Courier).
BASE14 = {(False, False, False): "helv", (False, True, False): "hebo", (False, False, True): "heit", (False, True, True): "hebi",
          (True, False, False): "tiro", (True, True, False): "tibo", (True, False, True): "tiit", (True, True, True): "tibi"}
MONO14 = {(False, False): "cour", (True, False): "cobo", (False, True): "coit", (True, True): "cobi"}


def text_lines(job, page):
    """The text lines of `page` as seen on screen: {rect (visible x0, y0, x1, y1), text, size, color "#rrggbb", font}."""
    return isolated.invoke("app.core.aec:_text_lines", job["path"], int(page))


def _text_lines(path, number):
    import pymupdf
    with pymupdf.open(path) as doc:
        page = doc[number]
        doc.xref_set_key(page.xref, "Annots", "null")   # this in-memory copy: PyMuPDF reads the words of text boxes too, and
        page = doc.reload_page(page)                    # those are not the sheet's own text (22 Dec 2026)
        out = []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [span for span in line["spans"] if span["text"].strip()]
                if not spans:
                    continue
                r = (pymupdf.Rect(line["bbox"]) * page.rotation_matrix).normalize()
                out.append({"rect": [r.x0, r.y0, r.x1, r.y1], "text": "".join(span["text"] for span in line["spans"]).strip(),
                            "size": spans[0]["size"], "color": "#%06x" % spans[0]["color"], "font": spans[0]["font"]})
        return out


def replace_text(job, page, rect, text):
    """Edit Text: the line of text under `rect` (visible coordinates, as text_lines gave it) on `page` becomes `text`
    (empty = the words are removed). Writes a new stored copy; the opened PDF and the markups are not changed. Returns
    the job fields to save."""
    target, edits = _next_copy(job)
    isolated.invoke("app.core.aec:_replace_text", job["path"], str(target), int(page), [float(v) for v in rect], str(text))
    return {"path": str(target), "page_edits": edits}


def _replace_text(path, target, number, rect, text):
    """14 Dec 2026, like Bluebeam's Edit Text: the words are replaced where they are printed, once. A scanned sheet made
    searchable by OCR carries an invisible copy of its words, slightly off the printed ones; before, only that invisible
    copy was removed and the new words were written at its place, so the old printed words stayed with the new ones under
    them. Now every copy of the line at that place is removed (visible text, invisible OCR text), and when the words are
    only printed as a picture, the picture is cleared where the words are printed and the new words go exactly there,
    at the printed height, weight and colour."""
    import pymupdf
    from math import atan2, degrees
    with pymupdf.open(path) as doc:
        page = doc[number]
        # the page's own annotations are taken off for the moment: a redaction deletes every annotation it touches, and the
        # words of a reviewer's text box are not the sheet's text
        kind, annots = doc.xref_get_key(page.xref, "Annots")
        if kind != "null":
            doc.xref_set_key(page.xref, "Annots", "null")
            page = doc.reload_page(page)
        box = (pymupdf.Rect(rect) * page.derotation_matrix).normalize()
        lines = [line for block in page.get_text("rawdict")["blocks"] for line in block.get("lines", [])
                 if any(c["c"].strip() for span in line["spans"] for c in span["chars"])]
        best, line = 0, None
        for candidate in lines:
            shared = (pymupdf.Rect(candidate["bbox"]) & box).get_area()
            if shared > best:
                best, line = shared, candidate
        if line is None or best < .5 * box.get_area():
            raise ValueError("That text is no longer there. Point at it again.")
        here = pymupdf.Rect(line["bbox"])
        twins = [l for l in lines if (pymupdf.Rect(l["bbox"]) & here).get_area() >= .5 * min(here.get_area(), pymupdf.Rect(l["bbox"]).get_area())]
        seen = lambda l: any(span.get("alpha", 255) and span["chars"] for span in l["spans"])
        shown = [l for l in twins if seen(l)]
        style_line = max(shown, key=lambda l: pymupdf.Rect(l["bbox"]).get_area()) if shown else line
        old = "".join(c["c"] for span in line["spans"] for c in span["chars"]).strip()
        first = next(span for span in style_line["spans"] if span["chars"])
        dx, dy = style_line["dir"]
        turn = degrees(atan2(-dy, dx)) % 360
        if min(abs(turn - a) for a in (0, 90, 180, 270, 360)) > 2:
            raise ValueError("This text runs at an angle; Edit Text changes level or upright text only.")
        origin, size = pymupdf.Point(first["chars"][0]["origin"]), first["size"]
        flags = first["flags"]
        bold, italic = bool(flags & 16) or "bold" in first["font"].lower(), bool(flags & 2) or "italic" in first["font"].lower()
        font = MONO14[(bold, italic)] if flags & 8 else BASE14[(bool(flags & 4), bold, italic)]
        colour = tuple(((first["color"] >> s) & 255) / 255 for s in (16, 8, 0))
        printed = None if shown or round(turn) % 180 else _printed_words(page, here, old)
        try:
            for c in (c for l in twins for span in l["spans"] for c in span["chars"]):   # a small box in each letter, so
                r = pymupdf.Rect(c["bbox"])                                               # no neighbour goes with it
                if r.width > 0 and r.height > 0:
                    page.add_redact_annot(pymupdf.Rect(r.x0 + .3 * r.width, r.y0 + .3 * r.height, r.x1 - .3 * r.width,
                                                       r.y1 - .3 * r.height), fill=False, cross_out=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)
            if printed:   # words printed only as a picture (a scan): clear the picture where they are
                page.add_redact_annot(printed["rect"] + (-.5, -.5, .5, .5), fill=(1, 1, 1), cross_out=False)
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                      text=pymupdf.PDF_REDACT_TEXT_NONE)
                origin, size, colour = printed["origin"], printed["size"], printed["colour"]
                font = "hebo" if printed["bold"] else "helv"
        finally:
            if kind != "null":
                doc.xref_set_key(page.xref, "Annots", annots)
                page = doc[number]
        if text.strip():
            page.insert_text(origin, text, fontsize=size, fontname=font, color=colour, rotate=round(turn / 90) * 90 % 360)
        doc.save(target, garbage=3, deflate=True)
    return target


def _printed_words(page, hidden, old):
    """Where a line whose text is invisible (an OCR layer) is really printed in the page picture: the band of dark pixels
    nearest the invisible words, with the size, weight and colour to write new words in the same place. None if no ink."""
    import numpy as np
    import pymupdf
    h = hidden.height
    clip = (hidden + (-.4 * h, -1.2 * h, .4 * h, 1.2 * h)) & page.rect
    zoom = max(2.0, min(8.0, 40 / max(h, 1)))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, annots=False, alpha=False, colorspace=pymupdf.csRGB)
    rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    dark = rgb.mean(axis=2) < 140
    x0, x1 = int((hidden.x0 - clip.x0) * zoom), int((hidden.x1 - clip.x0) * zoom)
    rows = dark[:, max(0, x0):max(x0 + 1, x1)].sum(axis=1) > 0
    bands, start, gap = [], None, max(1, int(.12 * h * zoom))
    for y, ink in enumerate(list(rows) + [False] * (gap + 1)):
        if ink and start is None:
            start, last = y, y
        elif ink:
            last = y
        elif start is not None and y - last > gap:
            bands.append((start, last + 1))
            start = None
    if not bands:
        return None
    mid = ((hidden.y0 + hidden.y1) / 2 - clip.y0) * zoom
    y0, y1 = min(bands, key=lambda b: (0 if b[0] <= mid <= b[1] else 1, abs((b[0] + b[1]) / 2 - mid)))
    if (y1 - y0) / zoom > 2.5 * h:   # a block of ink far taller than the words (a filled box, a hatch): not the words
        return None
    cols = np.nonzero(dark[y0:y1].any(axis=0))[0]
    cols = cols[(cols >= x0 - .3 * h * zoom) & (cols <= x1 + .3 * h * zoom)]
    if not len(cols):
        return None
    band = dark[y0:y1, cols.min():cols.max() + 1]
    runs = [len(run) for row in band[int(.2 * len(band)):max(int(.2 * len(band)) + 1, int(.8 * len(band)))]
            for run in "".join("1" if v else "0" for v in row).split("0") if run]
    tall = (y1 - y0) / zoom
    stem = (sorted(runs)[len(runs) // 2] / zoom) if runs else 0
    low = any(c in "gjpqy" for c in old)
    size = tall / (.925 if low else .718)
    ink = rgb[y0:y1, cols.min():cols.max() + 1][band]
    ink = ink[ink.mean(axis=1) <= np.percentile(ink.mean(axis=1), 25)] if len(ink) else ink   # the letters' cores, not their soft edges
    return {"rect": pymupdf.Rect(clip.x0 + cols.min() / zoom, clip.y0 + y0 / zoom, clip.x0 + (cols.max() + 1) / zoom, clip.y0 + y1 / zoom),
            "origin": pymupdf.Point(clip.x0 + cols.min() / zoom, clip.y0 + y1 / zoom - (.207 * size if low else 0)),
            "size": size, "bold": stem / tall > .155, "colour": tuple(float(v) / 255 for v in ink.mean(axis=0)) if len(ink) else (0, 0, 0)}


def erase_region(job, pages, rect, source=None, shape=None):
    """Erase Content: remove everything drawn in the box `rect` (visible coordinates on page `source`) on each of
    `pages`, at the corresponding place (corresponding_box). The PDF's own annotations that touch the box are
    flattened first. Only the letters fully inside are removed (a letter cut by the edge stays and the white box cuts
    it exactly at the edge), images lose their pixels inside, lines fully inside are deleted and a white box covers
    what is left inside. `shape` (14 December 2026): the corners [(x, y), ...] of any shape (a tilted box, an L, a
    triangle) instead of the box; `rect` is then its bounding box and only what lies inside the shape is erased.
    Writes a new stored copy; the opened PDF and the markups are not changed. Returns the job fields to save."""
    shape = [(float(x), float(y)) for x, y in shape] if shape else None
    if shape:
        rect = [min(x for x, _ in shape), min(y for _, y in shape), max(x for x, _ in shape), max(y for _, y in shape)]
    target, edits = _next_copy(job)
    shown, marks = takeoff.native_marks(job)
    count, flat = isolated.invoke("app.core.aec:_erase_region", job["path"], str(target), [int(p) for p in pages], [float(v) for v in rect],
                                  None if source is None else int(source), shape, marks)
    items, snapshots = erase_snapshots(job, pages, rect, source, shape)
    # a markup of another PDF program that the box touched is part of the drawing now: no longer a markup (22 Dec 2026)
    items = [i for i in items if not (i["id"] in shown and i["native"]["ref"] in flat.get(i["page"], ()))]
    return {"path": str(target), "page_edits": edits, "erased": count, "items": items, "snapshots": snapshots}


def inside_shape(point, shape):
    """True if `point` (x, y) lies inside the polygon `shape` [(x, y), ...] (even-odd rule)."""
    inside, j = False, len(shape) - 1
    for i in range(len(shape)):
        (xi, yi), (xj, yj) = shape[i], shape[j]
        if (yi > point[1]) != (yj > point[1]) and point[0] < (xj - xi) * (point[1] - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def shape_strips(shape, step=1.0):
    """Boxes (x0, y0, x1, y1) inside the polygon `shape`, in horizontal strips `step` high: the shape as boxes for MuPDF
    redactions, which only take boxes. A strip keeps only what is inside the shape at its top, middle and bottom."""
    def spans(y):
        xs = sorted(xi + (xj - xi) * (y - yi) / (yj - yi) for (xi, yi), (xj, yj) in zip(shape, shape[1:] + shape[:1])
                    if (yi > y) != (yj > y))
        return list(zip(xs[::2], xs[1::2]))

    def cut(a, b):
        return [(max(a0, b0), min(a1, b1)) for a0, a1 in a for b0, b1 in b if min(a1, b1) > max(a0, b0)]

    top, bottom = min(y for _, y in shape), max(y for _, y in shape)
    out, y = [], top
    while y < bottom:
        y1 = min(bottom, y + step)
        out += [(x0, y, x1, y1) for x0, x1 in cut(cut(spans(y + 1e-6), spans((y + y1) / 2)), spans(y1 - 1e-6)) if x1 - x0 > .1]
        y = y1
    return out


def snapshot_local(item, points):
    """Page points [(x, y), ...] -> fractions (u, v) of the pasted snapshot `item` (0..1 across it; a turned snapshot gets
    the points turned back). None if the snapshot has no size."""
    from math import cos, radians, sin
    (x0, y0), (x1, y1) = item["points"][:2]
    left, top, w, h = min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)
    if w <= 0 or h <= 0:
        return None
    cx, cy, a = left + w / 2, top + h / 2, radians(item.get("angle") or 0)
    c, s = cos(a), sin(a)
    return [((cx + (x - cx) * c + (y - cy) * s - left) / w, (cy - (x - cx) * s + (y - cy) * c - top) / h) for x, y in points]


def snapshot_part(item, box):
    """The part of the pasted snapshot `item` under the page box `box` (x0, y0, x1, y1), as fractions (u0, v0, u1, v1)
    of the snapshot (0..1 each way); None when the box misses it. A turned snapshot gets the box turned back, so the
    part is the box's bounding box in the snapshot."""
    # ponytail: a turned snapshot loses the bounding box of the turned-back box, a little more than the box itself
    local = snapshot_local(item, [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])])
    if local is None:
        return None
    u0, u1 = max(0.0, min(u for u, _ in local)), min(1.0, max(u for u, _ in local))
    v0, v1 = max(0.0, min(v for _, v in local)), min(1.0, max(v for _, v in local))
    return (u0, v0, u1, v1) if u1 - u0 > 1e-4 and v1 - v0 > 1e-4 else None


def erase_snapshots(job, pages, rect, source=None, shape=None):
    """Erase Content on pasted snapshots (markups on top of the sheet, 7 December 2026): a snapshot wholly under the box
    (or `shape`) is deleted; one partly under it gets a new copy of its PDF with that part erased (the old file stays
    for Undo and for other copies). Returns (all items, number of snapshots changed)."""
    items = list(job.get("items") or [])
    if not any(item.get("kind") == "snapshot" for item in items):
        return items, 0
    home = job["pages"][source if source is not None else 0]
    now, out, changed = time.time(), [], 0
    for item in items:
        if item.get("kind") != "snapshot" or item["page"] not in pages:
            out.append(item)
            continue
        info = job["pages"][item["page"]]
        box = corresponding_box(rect, (home["width"], home["height"]), (info["width"], info["height"]))
        part = snapshot_part(item, box)
        if part is None:
            out.append(item)
            continue
        local = None
        if shape:
            dx, dy = box[0] - rect[0], box[1] - rect[1]
            local = snapshot_local(item, [(x + dx, y + dy) for x, y in shape])
            if not any(inside_shape(p, local) for p in ((u, v) for u in (0, .25, .5, .75, 1) for v in (0, .25, .5, .75, 1))) \
                    and not any(0 <= u <= 1 and 0 <= v <= 1 for u, v in local):
                out.append(item)   # the shape's bounding box touches the snapshot, the shape itself does not
                continue
            whole = all(inside_shape(corner, local) for corner in ((0, 0), (1, 0), (1, 1), (0, 1)))
        else:
            whole = part[0] <= 1e-3 and part[1] <= 1e-3 and part[2] >= 1 - 1e-3 and part[3] >= 1 - 1e-3
        changed += 1
        if whole:
            continue   # all of it was inside the box
        source_file = snapshot_file(job["path"], item["snapshot"])
        if not source_file.exists():
            out.append(item)
            continue
        new_id = uuid.uuid4().hex
        isolated.invoke("app.core.aec:_erase_snapshot_part", str(source_file), str(snapshot_file(job["path"], new_id)),
                        [float(v) for v in part], local)
        out.append(dict(item, snapshot=new_id, modified=now))
    return out, changed


def _erase_snapshot_part(path, target, part, local=None):
    import pymupdf
    with pymupdf.open(path) as doc:
        w, h = doc[0].rect.width, doc[0].rect.height
    shape = [(u * w, v * h) for u, v in local] if local else None
    _erase_region(path, target, [0], [part[0] * w, part[1] * h, part[2] * w, part[3] * h], None, shape)


# ---- Review & Takeoff › Content › Watermark (7 December 2026) -----------------------------------------------------------
# A watermark spec (the dialog's settings): kind "text" or "image"; text, font (WATERMARK_FONTS), size (pt), autofit,
# color "#rrggbb"; image (a file path), scale (% of the page width); for both opacity (0-1), rotation (degrees,
# counter-clockwise like Acrobat), position (WATERMARK_POSITIONS or "custom" with at = [x, y], the centre as fractions of
# the page) and layer ("behind" the drawing or "front").
WATERMARK_FONTS = {"Helvetica": "helv", "Helvetica Bold": "hebo", "Times": "tiro", "Times Bold": "tibo",
                   "Courier": "cour", "Courier Bold": "cobo"}
# 17 Dec 2026: common fonts besides the six PDF built-ins. Each is offered only when its file is in the Windows font folder
# (or the user's own font folder), so the list on another PC may be shorter. name: (file, bold, PDF family names that mean it)
WATERMARK_FILE_FONTS = {
    "Arial": ("arial.ttf", False, ("arial", "arialmt")), "Arial Bold": ("arialbd.ttf", True, ("arial", "arialmt")),
    "Arial Narrow": ("arialn.ttf", False, ("arialnarrow",)), "Arial Narrow Bold": ("arialnb.ttf", True, ("arialnarrow",)),
    "Calibri": ("calibri.ttf", False, ("calibri",)), "Calibri Bold": ("calibrib.ttf", True, ("calibri",)),
    "Century Gothic": ("gothic.ttf", False, ("centurygothic",)), "Century Gothic Bold": ("gothicb.ttf", True, ("centurygothic",)),
    "Consolas": ("consola.ttf", False, ("consolas",)), "Consolas Bold": ("consolab.ttf", True, ("consolas",)),
    "Courier New": ("cour.ttf", False, ("couriernew", "couriernewps")), "Courier New Bold": ("courbd.ttf", True, ("couriernew", "couriernewps")),
    "Franklin Gothic Medium": ("framd.ttf", False, ("franklingothic", "franklingothicmedium")),
    "Garamond": ("gara.ttf", False, ("garamond",)), "Garamond Bold": ("garabd.ttf", True, ("garamond",)),
    "Georgia": ("georgia.ttf", False, ("georgia",)), "Georgia Bold": ("georgiab.ttf", True, ("georgia",)),
    "ISOCPEUR": ("isocpeur.ttf", False, ("isocpeur",)),
    "Segoe UI": ("segoeui.ttf", False, ("segoeui",)), "Segoe UI Bold": ("segoeuib.ttf", True, ("segoeui",)),
    "Swis721 BT": ("swiss.ttf", False, ("swis721bt", "swiss721bt", "swis721")),
    "Tahoma": ("tahoma.ttf", False, ("tahoma",)), "Tahoma Bold": ("tahomabd.ttf", True, ("tahoma",)),
    "Times New Roman": ("times.ttf", False, ("timesnewroman", "timesnewromanps")),
    "Times New Roman Bold": ("timesbd.ttf", True, ("timesnewroman", "timesnewromanps")),
    "Trebuchet MS": ("trebuc.ttf", False, ("trebuchetms", "trebuchet")), "Trebuchet MS Bold": ("trebucbd.ttf", True, ("trebuchetms", "trebuchet")),
    "Verdana": ("verdana.ttf", False, ("verdana",)), "Verdana Bold": ("verdanab.ttf", True, ("verdana",)),
}
# the PDF family names of the six built-ins
WATERMARK_BUILTIN_NAMES = {"Helvetica": (False, ("helvetica", "helv")), "Helvetica Bold": (True, ("helvetica", "helv")),
                           "Times": (False, ("times", "timesroman", "tiro")), "Times Bold": (True, ("times", "timesroman", "tiro")),
                           "Courier": (False, ("courier",)), "Courier Bold": (True, ("courier",))}
WATERMARK_FALLBACK = "Helvetica"   # drawn when no font is chosen, or the chosen one is not on this PC
FONT_SCAN_PAGES = 50               # pages read to find the main font of a PDF


def font_folders():
    folders = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"]
    if os.environ.get("LOCALAPPDATA"):
        folders.append(Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Windows" / "Fonts")
    return folders


def watermark_fonts():
    """Every watermark font usable on this PC, A to Z: name -> ("base", PyMuPDF built-in code) or ("file", font file)."""
    found = {name: ("base", code) for name, code in WATERMARK_FONTS.items()}
    for name, (file, _bold, _families) in WATERMARK_FILE_FONTS.items():
        path = next((folder / file for folder in font_folders() if (folder / file).is_file()), None)
        if path:
            found[name] = ("file", str(path))
    return dict(sorted(found.items(), key=lambda kv: kv[0].lower()))


def font_key(name, bold_flag=False):
    """A PDF font name as (family, bold): "ABCDEF+Arial-BoldMT" -> ("arial", True), "TimesNewRomanPSMT" ->
    ("timesnewromanps", False), "Calibri,Bold" -> ("calibri", True). The subset tag (six capitals and +) and the
    PostScript endings MT / PS are dropped; bold comes from the style part or the span's bold flag. Any other weight
    (Light, Medium, Semibold, Black...) is kept in the family ("segoeuisemibold"), so it only matches that exact face."""
    name = re.sub(r"^[A-Z]{6}\+", "", name or "")
    family, style = (re.split(r"[-,]", name, maxsplit=1) + [""])[:2]
    words = re.findall(r"[A-Za-z]+", style)
    for weight in ("Bold", "Semibold", "SemiBold", "Demibold", "Light", "Medium", "Black", "Heavy", "Thin"):
        if family.lower().replace(" ", "").endswith(weight.lower()) and len(family) > len(weight) + 2:   # "ArialBold"
            family, words = family[:-len(weight)].rstrip(" _"), words + [weight]
            break
    style = "".join(words).lower().replace("mt", "").replace("ps", "")
    bold = bool(bold_flag) or style.startswith("bold") or style in ("bolditalic", "boldoblique")
    other = re.sub(r"^(bold)?(italic|oblique)?$", "", style.replace("roman", "").replace("regular", "").replace("normal", ""))
    key = re.sub(r"[^a-z0-9]", "", family.lower())
    key = re.sub(r"(psmt|mt)$", "", key) if len(key) > 4 else key
    if other:   # semibold, light, medium...: a face of its own
        key += re.sub(r"(bold|italic|oblique)", "", other)
        bold = bool(bold_flag) and "semi" not in other and "demi" not in other
    return key, bold


def match_watermark_font(family, bold, available):
    """The watermark font that is the PDF's own font: same family and the same weight, among `available` names. None when
    that font is not on this PC (no near match is chosen: the user picks one)."""
    if not family:
        return None
    for name in available:
        spec = WATERMARK_FILE_FONTS.get(name)
        same_bold, families = (spec[1], spec[2]) if spec else WATERMARK_BUILTIN_NAMES.get(name, (None, ()))
        if family in families and same_bold == bool(bold):
            return name
    return None


def dominant_font(path):
    """The font most of a PDF's text is set in (read in the PDF worker), and the watermark font that matches it."""
    found = isolated.invoke("app.core.aec:_dominant_font", str(path), FONT_SCAN_PAGES)
    found["match"] = match_watermark_font(found.get("family"), found.get("bold"), list(watermark_fonts())) if found.get("chars") else None
    return found


def _dominant_font(path, max_pages):
    """Counts the characters of every text span on the first `max_pages` pages by (family, bold) with PyMuPDF
    (page.get_text("dict")); the most characters wins. Spaces do not count, so a few big titles do not outweigh the notes."""
    import pymupdf
    counts, names = {}, {}
    with pymupdf.open(path) as doc:
        pages = min(len(doc), max_pages)
        for number in range(pages):
            doc.xref_set_key(doc[number].xref, "Annots", "null")   # this in-memory copy: the drawing's font, not a reviewer's
            for block in doc[number].get_text("dict")["blocks"]:
                for line in block.get("lines", ()):
                    for span in line.get("spans", ()):
                        chars = len("".join(span.get("text", "").split()))
                        if not chars:
                            continue
                        key = font_key(span.get("font"), span.get("flags", 0) & 16)
                        counts[key] = counts.get(key, 0) + chars
                        names.setdefault(key, re.sub(r"^[A-Z]{6}\+", "", span.get("font") or ""))
    total = sum(counts.values())
    if not total:
        return {"chars": 0, "total": 0, "pages": pages}
    key = max(counts, key=counts.get)
    return {"font": names[key], "family": key[0], "bold": key[1], "chars": counts[key], "total": total, "pages": pages}


WATERMARK_POSITIONS = {"Center": (.5, .5), "Top left": (0, 0), "Top center": (.5, 0), "Top right": (1, 0),
                       "Middle left": (0, .5), "Middle right": (1, .5), "Bottom left": (0, 1), "Bottom center": (.5, 1),
                       "Bottom right": (1, 1)}


def watermark_box(spec, stamp, page):
    """Where the watermark goes on a page of visible size `page` = (width, height): (centre x, centre y, width, height)
    of the stamp before turning, in points. `stamp` = the stamp's own (width, height) in points (text at its font size,
    an image at any size: it is scaled to `scale` % of the page width). Edge positions keep 4 % of the short page side
    free; a custom centre is kept on the page."""
    from math import cos, radians, sin
    (sw, sh), (pw, ph) = stamp, page
    if spec.get("kind") == "image":
        k = pw * float(spec.get("scale", 50)) / 100 / max(sw, 1e-6)
    else:
        k = 1.0
    w, h = sw * k, sh * k
    a = radians(float(spec.get("rotation", 0)))
    bw, bh = abs(w * cos(a)) + abs(h * sin(a)), abs(w * sin(a)) + abs(h * cos(a))   # the turned stamp's bounding box
    if spec.get("kind") != "image" and spec.get("autofit"):
        fit = min(.9 * pw / max(bw, 1e-6), .9 * ph / max(bh, 1e-6))
        w, h, bw, bh = w * fit, h * fit, bw * fit, bh * fit
    if spec.get("position") == "custom" and spec.get("at"):
        fx, fy = (min(1.0, max(0.0, float(v))) for v in spec["at"][:2])
        return fx * pw, fy * ph, w, h
    fx, fy = WATERMARK_POSITIONS.get(spec.get("position"), (.5, .5))
    m = .04 * min(pw, ph)
    cx = {0: m + bw / 2, .5: pw / 2, 1: pw - m - bw / 2}[fx]
    cy = {0: m + bh / 2, .5: ph / 2, 1: ph - m - bh / 2}[fy]
    return cx, cy, w, h


def watermark_stamp(spec):
    """The watermark alone as a PNG with a transparent background, for the dialog's preview: (png bytes, width pt,
    height pt). Opacity and colour are in it; the preview turns, scales and places it with watermark_box."""
    return tuple(isolated.invoke("app.core.aec:_watermark_stamp_png", spec))


def _watermark_stamp_doc(spec):
    """The watermark as a one-page PDF of its own size (text at its font size; an image at 1 pt per pixel)."""
    import pymupdf
    doc = pymupdf.open()
    opacity = min(1.0, max(0.0, float(spec.get("opacity", .3))))
    if spec.get("kind") == "image":
        pix = pymupdf.Pixmap(spec["image"])
        if pix.colorspace and pix.colorspace.n != 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        if not pix.alpha:
            pix = pymupdf.Pixmap(pix, 1)
        import numpy
        alpha = numpy.frombuffer(pix.samples, dtype=numpy.uint8)[pix.n - 1::pix.n]
        pix.set_alpha((alpha * opacity).astype(numpy.uint8).tobytes())
        page = doc.new_page(width=pix.width, height=pix.height)
        page.insert_image(page.rect, pixmap=pix)
        return doc
    text = (spec.get("text") or "").strip() or "DRAFT"
    size = min(2000.0, max(4.0, float(spec.get("size", 72))))
    colour = spec.get("color") or "#ff0000"
    rgb = tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    # 17 Dec 2026: no font chosen, or a font that is not on this PC -> the fallback (Helvetica), as before
    kind, source = watermark_fonts().get(spec.get("font") or "", ("base", WATERMARK_FONTS[WATERMARK_FALLBACK]))
    if kind == "file":   # a Windows TrueType font: embedded, then cut down to the letters used (PyMuPDF / MuPDF subsetting)
        face = pymupdf.Font(fontfile=source)
        page = doc.new_page(width=face.text_length(text, fontsize=size) + size * .1, height=size * (face.ascender - face.descender))
        page.insert_text((size * .05, size * face.ascender), text, fontname="WMFont", fontfile=source, fontsize=size, color=rgb,
                         fill_opacity=opacity)
        try:
            doc.subset_fonts()
        except Exception:  # noqa: BLE001  the full font is kept: only bigger
            pass
        return doc
    page = doc.new_page(width=pymupdf.get_text_length(text, fontname=source, fontsize=size) + size * .1, height=size * 1.0)
    page.insert_text((size * .05, size * .78), text, fontname=source, fontsize=size, color=rgb, fill_opacity=opacity)
    return doc


def _watermark_stamp_png(spec):
    with _watermark_stamp_doc(spec) as doc:
        page = doc[0]
        scale = min(4.0, 1200 / max(page.rect.width, page.rect.height, 1))
        return page.get_pixmap(matrix=__import__("pymupdf").Matrix(scale, scale), alpha=True).tobytes("png"), page.rect.width, page.rect.height


def add_watermark(job, pages, spec):
    """Watermark: draw the watermark into each of `pages` (0-based) of a new stored copy, as PDF content (text stays
    text, an image keeps its pixels). Undo goes back to the copy before; Save / Export writes it to the PDF."""
    if spec.get("kind") == "image" and not Path(spec.get("image") or "").is_file():
        raise ValueError("Choose an image for the watermark first.")
    target, edits = _next_copy(job)
    count = isolated.invoke("app.core.aec:_add_watermark", job["path"], str(target), [int(p) for p in pages], dict(spec))
    return {"path": str(target), "page_edits": edits, "marked": count}


def _stamp_page(page, stamp, spec):
    import pymupdf
    from math import cos, radians, sin
    angle = float(spec.get("rotation", 0))
    cx, cy, w, h = watermark_box(spec, (stamp[0].rect.width, stamp[0].rect.height), (page.rect.width, page.rect.height))
    # show_pdf_page fits the turned stamp into `rect` (unrotated page coordinates), so rect = its bounding box; on a page
    # with /Rotate the box is turned back and the stamp turned the other way, so it reads as on screen (checked on a
    # /Rotate 90 page: angle - rotation drew it upside down)
    a = radians(angle)
    bw, bh = abs(w * cos(a)) + abs(h * sin(a)), abs(w * sin(a)) + abs(h * cos(a))
    rect = (pymupdf.Rect(cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2) * page.derotation_matrix).normalize()
    page.show_pdf_page(rect, stamp, 0, rotate=angle + page.rotation, overlay=spec.get("layer") != "behind", keep_proportion=True)


def _add_watermark(path, target, pages, spec):
    import pymupdf
    done = 0
    with _watermark_stamp_doc(spec) as stamp, pymupdf.open(path) as doc:
        for number in sorted(set(pages)):
            _stamp_page(doc[number], stamp, spec)
            done += 1
        if not done:
            raise ValueError("Choose at least one page.")
        doc.save(target, garbage=3, deflate=True)
    return done


def watermark_preview(path, page, spec, px=760, marks=None):
    """The page `page` of `path` with the watermark drawn in, `px` pixels on its long side (the dialog's exact preview:
    a watermark behind the drawing is hidden under white fills, which only the real result shows)."""
    return isolated.invoke("app.core.aec:_watermark_preview", str(path), int(page), dict(spec), int(px), marks)


def _watermark_preview(path, number, spec, px, marks=None):
    import pymupdf
    with _watermark_stamp_doc(spec) as stamp, pymupdf.open(path) as doc:
        doc.select([number])   # this in-memory copy only
        page = isolated.place_marks(doc, doc[0], marks) if marks else doc[0]
        _stamp_page(page, stamp, spec)
        page = isolated.ready_to_draw(doc, page)
        scale = px / max(page.rect.width, page.rect.height, 1)
        return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), annots=True).tobytes("png")


def _erase_region(path, target, pages, rect, source=None, shape=None, marks=None):
    import pymupdf
    done, flat = 0, {}
    with pymupdf.open(path) as doc:
        size = lambda page: (page.rect.width, page.rect.height)
        source_size = size(doc[source]) if source is not None else None
        for number in sorted(set(pages)):
            page = doc[number]
            place = corresponding_box(rect, source_size or size(page), size(page))
            box = _visible_box(page, place)
            if box is None:
                continue
            poly = None
            if shape:   # the shape at this page's place, in unrotated page coordinates
                dx, dy = place[0] - rect[0], place[1] - rect[1]
                poly = [tuple(pymupdf.Point(x + dx, y + dy) * page.derotation_matrix) for x, y in shape]
                box = pymupdf.Rect(min(x for x, _ in poly), min(y for _, y in poly), max(x for x, _ in poly), max(y for _, y in poly))
            flat[number] = _flatten_annots(doc, number, box, (marks or {}).get(number))
            if flat[number]:
                page = doc[number]
            within = (lambda r: box.contains(r)) if poly is None else \
                (lambda r: all(inside_shape(p, poly) for p in ((r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1))))
            # text: only the letters fully inside (a small box in the middle of each, so MuPDF takes no neighbour with it)
            inner = []
            for span in page.get_texttrace():
                for char in span["chars"]:
                    r = pymupdf.Rect(char[3])
                    if r.width > 0 and r.height > 0 and within(r):
                        inner.append(pymupdf.Rect(r.x0 + .3 * r.width, r.y0 + .3 * r.height, r.x1 - .3 * r.width, r.y1 - .3 * r.height))
            for r in inner:
                page.add_redact_annot(r, fill=False, cross_out=False)
            if inner:
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                      text=pymupdf.PDF_REDACT_TEXT_REMOVE)
            if poly is None:
                page.add_redact_annot(box, fill=(1, 1, 1), cross_out=False)
            else:
                # ponytail: redactions take boxes only, so a shape is cut into 1 pt strips: image pixels in them go and
                # lines inside one strip are deleted; longer lines inside the shape stay in the file under the white cover
                for strip in shape_strips(poly, max(1.0, box.height / 400)):
                    page.add_redact_annot(pymupdf.Rect(strip), fill=False, cross_out=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                  text=pymupdf.PDF_REDACT_TEXT_NONE)
            if poly is not None:   # the white cover, exactly the shape
                page.draw_polyline([pymupdf.Point(p) for p in poly] + [pymupdf.Point(poly[0])], color=None, fill=(1, 1, 1),
                                   closePath=True, width=0)
            done += 1
        if not done:
            raise ValueError("The box is outside the chosen pages.")
        doc.save(target, garbage=3, deflate=True)
    return done, flat


def box_corners(points, angle=0):
    """The 4 corners (top-left, top-right, bottom-right, bottom-left) of the box `points` turned `angle` degrees clockwise
    on the sheet about its centre (a rotated snapshot)."""
    from math import cos, radians, sin
    (x0, y0), (x1, y1) = points[:2]
    cx, cy, w, h = (x0 + x1) / 2, (y0 + y1) / 2, abs(x1 - x0) / 2, abs(y1 - y0) / 2
    c, s = cos(radians(angle or 0)), sin(radians(angle or 0))
    return [(cx + dx * c - dy * s, cy + dx * s + dy * c) for dx, dy in ((-w, -h), (w, -h), (w, h), (-w, h))]


def snapshot_file(path, snap_id):
    """Where a snapshot's PDF is kept: <drawing folder>/snapshots/<id>.pdf (`path` is the drawing's stored PDF)."""
    if not re.fullmatch(r"[0-9a-f]{32}", snap_id or ""):
        raise ValueError("Not a snapshot id.")
    return Path(path).parent / "snapshots" / f"{snap_id}.pdf"


def make_snapshot(job, page, rect):
    """Snapshot: copy the box `rect` (visible coordinates) of `page` into a one-page PDF of the box's size, kept with the
    drawing. Pasted copies (kind "snapshot") show it; Save / Export PDF draws it into the pages as vectors.
    Returns the snapshot id."""
    snap_id = uuid.uuid4().hex
    target = snapshot_file(job["path"], snap_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    isolated.invoke("app.core.aec:_make_snapshot", job["path"], str(target), int(page), [float(v) for v in rect],
                    takeoff.native_marks(job)[1].get(int(page)))
    return snap_id


def _make_snapshot(path, target, number, rect, marks=None):
    import pymupdf
    with pymupdf.open(path) as source, pymupdf.open() as out:
        source.select([number])   # this in-memory copy only
        page = isolated.place_marks(source, source[0], marks) if marks else source[0]
        clip = _visible_box(page, rect)
        if clip is None:
            raise ValueError("The box is outside the page.")
        rotation = page.rotation
        width, height = (clip.height, clip.width) if rotation % 180 else (clip.width, clip.height)
        _flatten_annots(source, 0)   # the PDF's own markups (a Bluebeam text box ...) are copied as the user sees them
        page = source[0]
        page.set_rotation(0)   # the clip is then plain page coordinates
        page = source[0]
        # drop what lies outside the box (text, lines and image pixels), so the copy carries no hidden text or drawing;
        # letters cut by the edge are kept whole (MuPDF removes every letter a redaction touches), the clip hides the rest
        whole = pymupdf.Rect(0, 0, page.cropbox.width, page.cropbox.height)
        keep = pymupdf.Rect(clip)
        for span in page.get_texttrace():
            for char in span["chars"]:
                if pymupdf.Rect(char[3]).intersects(clip):
                    keep |= pymupdf.Rect(char[3])
        keep = (keep + (-.5, -.5, .5, .5)) & whole
        for band in (pymupdf.Rect(whole.x0, whole.y0, whole.x1, keep.y0), pymupdf.Rect(whole.x0, keep.y1, whole.x1, whole.y1),
                     pymupdf.Rect(whole.x0, keep.y0, keep.x0, keep.y1), pymupdf.Rect(keep.x1, keep.y0, whole.x1, keep.y1)):
            if band.width > 0 and band.height > 0:
                page.add_redact_annot(band, fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        copy = out.new_page(width=width, height=height)
        copy.show_pdf_page(copy.rect, source, 0, keep_proportion=False, clip=clip, rotate=-rotation)
        out.save(target, garbage=3, deflate=True)
    return target


# ---- All PDF Tools › Organize PDF: Split PDF, Remove Pages, Extract Pages (Merge and Crop are above) ---------------------
def parse_page_ranges(text, count):
    """'1-3, 5, 8-' -> [[0, 1, 2], [4], [7, ..., count-1]] (0-based, one list per range, in the order typed).
    Page numbers are 1-based as the user sees them; an open end ('8-') runs to the last page, '-3' starts at page 1."""
    groups = []
    for part in (p.strip() for p in (text or "").replace(";", ",").split(",")):
        if not part:
            continue
        m = re.fullmatch(r"(\d*)\s*-\s*(\d*)|(\d+)", part)
        if not m or (m.group(3) is None and not (m.group(1) or m.group(2))):
            raise ValueError(f"'{part}' is not a page or a range (examples: 3, 2-5, 8-).")
        first = int(m.group(3) or m.group(1) or 1)
        last = int(m.group(3) or m.group(2) or count)
        if not (1 <= first <= count and 1 <= last <= count):
            raise ValueError(f"'{part}': the PDF has pages 1 to {count}.")
        if first > last:
            raise ValueError(f"'{part}': the first page is after the last page.")
        groups.append(list(range(first - 1, last)))
    if not groups:
        raise ValueError("Type at least one page or range, for example 1-3, 5.")
    return groups


def pages_text(pages):
    """[0, 1, 2, 4, 7] -> '1-3, 5, 8' (the inverse of parse_page_ranges for a sorted selection)."""
    out, run = [], []
    for p in sorted(set(pages)):
        if run and p == run[-1] + 1:
            run.append(p)
            continue
        if run:
            out.append(f"{run[0] + 1}-{run[-1] + 1}" if len(run) > 1 else f"{run[0] + 1}")
        run = [p]
    if run:
        out.append(f"{run[0] + 1}-{run[-1] + 1}" if len(run) > 1 else f"{run[0] + 1}")
    return ", ".join(out)


def pdf_pages(path):
    """Checks a PDF for the Organize tools and returns its pages [{page, width, height, label}] (visible size in pt)."""
    return isolated.invoke("app.core.aec:_pdf_pages", str(path))


def _pdf_pages(path):
    import pymupdf
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise ValueError(f"{Path(path).name} could not be opened: the file is damaged or is not a PDF.") from exc
    with doc:
        if not doc.is_pdf:
            raise ValueError(f"{Path(path).name} is not a PDF file.")
        if doc.needs_pass:
            raise ValueError(f"{Path(path).name} is password-protected; save an unprotected copy first.")
        if len(doc) == 0:
            raise ValueError(f"{Path(path).name} has no pages.")
        return [{"page": i, "width": p.rect.width, "height": p.rect.height, "label": isolated.page_label(p)} for i, p in enumerate(doc)]


def write_pages(path, target, pages):
    """A new PDF holding `pages` of `path` (0-based, in the given order). Used by Remove Pages and Extract Pages."""
    return isolated.invoke("app.core.aec:_write_pages", str(path), str(target), [int(p) for p in pages])


def _write_pages(path, target, pages):
    import pymupdf
    if not pages:
        raise ValueError("No pages would be left in the new PDF.")
    with pymupdf.open(path) as doc:
        if any(not 0 <= p < len(doc) for p in pages):
            raise ValueError("A chosen page does not exist in this PDF.")
        doc.select(pages)   # keeps the pages' content, annotations and links between kept pages; drops the others
        doc.save(target, garbage=3, deflate=True)
    return target


def remove_pages(path, target, remove):
    """Copy of `path` without the pages in `remove` (0-based). At least one page must stay."""
    count = len(pdf_pages(path))
    keep = [p for p in range(count) if p not in set(remove)]
    if not remove:
        raise ValueError("Select at least one page to remove.")
    if not keep:
        raise ValueError("You cannot remove every page: at least one page must stay.")
    return write_pages(path, target, keep)


def split_pdf(path, groups, folder, stem=None):
    """One new PDF per group of pages (0-based lists, in order) in `folder`, named <stem>-<pages>.pdf. Returns the paths."""
    return isolated.invoke("app.core.aec:_split_pdf", str(path), [[int(p) for p in g] for g in groups], str(folder), stem)


def _split_pdf(path, groups, folder, stem):
    import pymupdf
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = stem or Path(path).stem
    out = []
    with pymupdf.open(path) as doc:
        isolated.group_links(doc, True)
        for group in groups:
            if not group:
                continue
            name = f"{stem}-p{group[0] + 1}" + (f"-{group[-1] + 1}" if len(group) > 1 else "") + ".pdf"
            target = folder / name
            with pymupdf.open() as part:
                for p in group:
                    part.insert_pdf(doc, from_page=p, to_page=p)
                isolated.group_links(part, False)
                part.save(str(target), garbage=3, deflate=True)
            out.append(str(target))
    if not out:
        raise ValueError("Nothing to split: no pages were chosen.")
    return out


def every_n(count, n):
    """Groups of n consecutive pages: every_n(7, 3) -> [[0,1,2],[3,4,5],[6]]."""
    n = max(1, int(n))
    return [list(range(i, min(i + n, count))) for i in range(0, count, n)]


# ---- All PDF Tools › Organize PDF › Organize Pages: one new PDF from an edited page list ------------------------------
def organize_pdf(path, entries, target):
    """Write `target` from `entries`, in order: [{source, page, rotate, crop}]. `page` is 0-based in `source`; `rotate` is
    added to the page's own rotation (0, 90, 180 or 270, clockwise); `crop` is a box in the page's visible coordinates before
    that turn (what Crop PDF takes) or None. `path` is the PDF the list started from: its pages keep their bookmarks, links and
    markups (Remove / Extract keep them the same way). A page listed twice becomes an independent copy. Returns target."""
    if not entries:
        raise ValueError("No pages would be left in the new PDF.")
    clean = []
    for entry in entries:
        rotate = int(entry.get("rotate") or 0) % 360
        if rotate % 90:
            raise ValueError("Pages can only be turned in steps of 90 degrees.")
        crop = entry.get("crop")
        clean.append({"source": str(entry["source"]), "page": int(entry["page"]), "rotate": rotate,
                      "crop": [float(v) for v in crop] if crop else None})
    return isolated.invoke("app.core.aec:_organize_pdf", str(path), clean, str(target))


def _organize_pdf(path, entries, target):
    import pymupdf
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise ValueError(f"{Path(path).name} is password-protected; save an unprotected copy first.")
        where = {str(path): (0, len(doc))}                       # source -> (first index in doc, page count)
        for entry in entries:                                     # other PDFs' pages go after the original's, once per file
            if entry["source"] not in where:
                with pymupdf.open(entry["source"]) as part:
                    if part.needs_pass:
                        raise ValueError(f"{Path(entry['source']).name} is password-protected; save an unprotected copy first.")
                    where[entry["source"]] = (len(doc), len(part))
                    isolated.group_links(part, True)
                    doc.insert_pdf(part)
        isolated.group_links(doc, False)
        order, used = [], set()
        for entry in entries:
            first, count = where[entry["source"]]
            if not 0 <= entry["page"] < count:
                raise ValueError(f"Page {entry['page'] + 1} is not in {Path(entry['source']).name}.")
            index = first + entry["page"]
            if index in used:                                     # a duplicate: its own content, markups, crop and turn
                isolated.copy_page(doc, index)
                index = len(doc) - 1
            used.add(index)
            order.append(index)
        doc.select(order)                                         # the new order; pages not listed are dropped
        for page, entry in zip(doc, entries):
            if entry["crop"] and not _set_crop(page, entry["crop"]):   # crop first: the box is drawn before the turn
                raise ValueError(f"The crop box of page {page.number + 1} does not cover any part of that page.")
            if entry["rotate"]:
                page.set_rotation((page.rotation + entry["rotate"]) % 360)
        doc.save(target, garbage=3, deflate=True)
    return target
