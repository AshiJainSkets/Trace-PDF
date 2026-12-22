# AJ114: This file reads the PDFs: page facts (size, drawing number, words), client annotations (marks), and drawing line segments.
import re
import pymupdf as fitz   # AJ115: PyMuPDF exposes annotations, text words and vector drawing commands.
import numpy as np
import cv2    # AJ116: OpenCV finds coloured blobs when a markup has been flattened into the page pixels.
from ..models import Mark
from . import isolated

TAG_RE = re.compile(r"^[A-Z]{1,4}-\d{1,4}[A-Z]?$")  # AJ117: finishes/tags look like MT-201, SF-209, ID-208; this regex recognises them.
DN_RE = re.compile(r"^[A-Z0-9]{2,8}(?:-[A-Z0-9]{1,10}){3,}$")  # AJ118: drawing numbers look like JNU-GAC-T01-XX-DR-ID-203012.

# AJ119: Map of PDF annotation type names to our simpler mark kinds.
KIND_MAP = {"FreeText": "freetext", "Ink": "ink", "Line": "line", "Square": "region", "Circle": "region",
            "Polygon": "region", "PolyLine": "polyline", "Stamp": "stamp", "Text": "note", "Highlight": "highlight",
            "Underline": "underline", "Squiggly": "underline", "StrikeOut": "strike", "Caret": "caret"}
SKIP_TYPES = {"Popup", "Link", "Widget"}  # AJ120: these are not client markups (links, form fields, popup windows).


def is_tag(text):
    return bool(TAG_RE.match((text or "").strip()))


def page_words(path, pno):
    # AJ121: Words (x0,y0,x1,y1,text) of the page's own content in VISIBLE coordinates (annotation text excluded, rotation applied).
    # AJ122: Done in an isolated worker process; see core/isolated.py for why.
    return isolated.call(isolated.w_clean_words, str(path), pno)


def _page_info(path, pno):
    # AJ123: Facts used for page matching and reporting: size, rotation, drawing number, title, text and annotation counts.
    doc = fitz.open(str(path))
    try:
        page = doc[pno]
        n_annots = len([a for a in (page.annots() or []) if a.type[1] not in SKIP_TYPES])  # AJ124: count BEFORE page_words strips them
        width, height, rotation = page.rect.width, page.rect.height, page.rotation
        words = page_words(path, pno)
        dns = [w[4] for w in words if DN_RE.match(w[4])]
        dn = max(dns, key=lambda s: (dns.count(s), len(s))) if dns else ""  # AJ125: the most repeated long code is the sheet number.
        texts = [w[4] for w in words]
        title = ""
        lab = next((w for w in words if w[4] == "TITLE:"), None)
        if lab:  # AJ126: title blocks have a "DRAWING TITLE:" label; the title words sit just below it, so pick them by position.
            below = sorted((w for w in words if w[0] >= lab[0] - 5 and lab[1] + 3 < w[1] < lab[1] + 80 and w[4] not in ("AUTHOR:",)),
                           key=lambda w: (round(w[1] / 8), w[0]))
            title = " ".join(w[4] for w in below[:14])
        info = {"page": pno, "width": width, "height": height, "rotation": rotation,
                "drawing_number": dn, "title": title, "n_words": len(words), "n_annots": n_annots,
                "words": set(t for t in texts if len(t) > 2)}
        if area := isolated.workspace(page):   # markups outside the sheet (21 Dec 2026): shown by Markup Comparison's viewer
            info["workspace"] = area
        return info
    finally:
        doc.close()


def _color(a):
    # AJ127: Picks the annotation's stroke colour (or fill) as an RGB list; grey/CMYK are converted roughly.
    c = a.colors.get("stroke") or a.colors.get("fill") or []
    if len(c) == 1:
        return [c[0]] * 3
    if len(c) == 4:
        k = c[3]
        return [(1 - c[0]) * (1 - k), (1 - c[1]) * (1 - k), (1 - c[2]) * (1 - k)]
    return list(c)


def _rgb(c):
    if len(c) == 1:
        return [c[0]] * 3
    if len(c) == 4:
        return [(1 - c[0]) * (1 - c[3]), (1 - c[1]) * (1 - c[3]), (1 - c[2]) * (1 - c[3])]
    return [float(v) for v in c]


def _fill(a):
    # 14 Dec 2026: the inside colour of a box / circle / polygon. A client legend can give each fill colour a meaning
    # ("orange box = change this text to red"), see core/legend.py.
    return _rgb(a.colors.get("fill") or [])


def _text_color(doc, a):
    # 14 Dec 2026: colour of the words typed in a FreeText (/DA "r g b rg", or the rich-text style "color:#rrggbb").
    # A legend can say "red text = note to add to the drawing".
    if a.type[1] != "FreeText":
        return []
    style = doc.xref_get_key(a.xref, "DS")[1] or ""
    hit = re.search(r"color:\s*#([0-9a-fA-F]{6})", style)
    if hit:
        return [int(hit.group(1)[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    da = doc.xref_get_key(a.xref, "DA")[1] or ""
    rgb = re.search(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg", da)
    if rgb:
        return [float(v) for v in rgb.groups()]
    grey = re.search(r"([\d.]+)\s+g\b", da)
    return [float(grey.group(1))] * 3 if grey else []


def _pt(x, y, rm):
    p = fitz.Point(x, y) * rm
    return [float(p.x), float(p.y)]


def _strokes(a, rm):
    # AJ128: Normalises annotation vertices into a list of strokes (Ink already is; others become one stroke).
    v = [s for s in a.vertices or [] if s]  # a pen markup can hold an empty stroke (22 Dec 2026: "list index out of range")
    if not v:
        return []
    if isinstance(v[0], (list, tuple)) and isinstance(v[0][0], (list, tuple)):
        return [[_pt(x, y, rm) for x, y in s] for s in v]
    return [[_pt(x, y, rm) for x, y in v]]


def count_markups(path):
    """15 Dec 2026: how many client markups (annotations the comparison reads as marks) a PDF has, for the check before
    Markup Comparison runs (Marked PDF with none, Updated PDF with some = the two PDFs are probably swapped)."""
    return isolated.invoke("app.core.extraction:_count_markups", str(path))


def _count_markups(path):
    with fitz.open(str(path)) as doc:
        return sum(1 for page in doc for a in (page.annots() or []) if a.type[1] not in SKIP_TYPES)


def _extract_marks(path, pno, id_start=1):
    # AJ129: Reads every real markup annotation on one page into Mark records (nothing is dropped silently).
    doc = fitz.open(str(path))
    marks = []
    try:
        page = doc[pno]
        n = id_start
        for a in (page.annots() or []):
            if a.type[1] in SKIP_TYPES:
                continue
            rm = page.rotation_matrix  # AJ130: PyMuPDF reports annotation geometry UNROTATED; multiply to get visible coordinates (no-op when /Rotate is 0).
            r = a.rect * rm
            m = Mark(id=f"M{n:03d}", page=pno, kind=KIND_MAP.get(a.type[1], "other"), subtype=a.type[1],
                     color=_color(a), rect=[r.x0, r.y0, r.x1, r.y1], vertices=_strokes(a, rm),
                     text=(a.info.get("content") or "").replace("\r", "\n").strip(), author=a.info.get("title", "") or "",
                     xref=a.xref, fill=_fill(a), text_color=_text_color(doc, a))
            marks.append(m)
            n += 1
        return marks
    finally:
        doc.close()


def detect_flattened_marks(img_bgr, scale, page, id_start):
    # AJ131: FALLBACK for flattened markups: when a page has no annotation objects, saturated coloured blobs on an otherwise
    # AJ132: black-and-white drawing are probably the client's pen marks. They become Mark(kind="flattened") and, because their
    # AJ133: meaning cannot be read without OCR, usually end up BLUE (never silently dropped).
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    mask = ((hsv[..., 1] > 120) & (hsv[..., 2] > 80)).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((int(25 * scale) | 1,) * 2, np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    marks = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area < 40 * scale * scale or max(w, h) < 8 * scale:
            continue
        marks.append(Mark(id=f"M{id_start + len(marks):03d}", page=page, kind="flattened", subtype="Flattened",
                          rect=[x / scale, y / scale, (x + w) / scale, (y + h) / scale], source="flattened"))
    return marks


def _page_segments(path, pno):
    # AJ134: Collects straight line segments of the underlying drawing (from vector commands) as an array
    # AJ135: [x0,y0,x1,y1,width]. The "X over a line" rule uses it to find which line lies under the client's X.
    doc = fitz.open(str(path))
    segs = []
    try:
        page = doc[pno]
        isolated.strip_annots(page)  # AJ136: remove the client's markup from the in-memory copy so only the ORIGINAL drawing's lines remain (never saved; groups safe).
        rm = page.rotation_matrix
        for d in page.get_drawings():
            w = d.get("width") or 0.5
            for it in d["items"]:
                if it[0] == "l":
                    p1, p2 = it[1] * rm, it[2] * rm
                    segs.append((p1.x, p1.y, p2.x, p2.y, w))
                elif it[0] == "re" or it[0] == "qu":
                    q = it[1].quad if it[0] == "re" else it[1]
                    pts = [q.ul * rm, q.ur * rm, q.lr * rm, q.ll * rm]
                    for i in range(4):
                        segs.append((pts[i].x, pts[i].y, pts[(i + 1) % 4].x, pts[(i + 1) % 4].y, w))
                elif it[0] == "c":  # AJ137: curves are approximated by their chord; the rule treats them as "curved", not a clean line.
                    p1, p2 = it[1] * rm, it[4] * rm
                    segs.append((p1.x, p1.y, p2.x, p2.y, -w))  # AJ138: negative width flags a curve chord.
        return np.array(segs, dtype=np.float32).reshape(-1, 5)
    finally:
        doc.close()


# AJ139: Public entry points. Each one runs its _implementation inside the isolated worker (see core/isolated.py).
def page_info(path, pno):
    return isolated.invoke("app.core.extraction:_page_info", str(path), pno)


def extract_marks(path, pno, id_start=1):
    return isolated.invoke("app.core.extraction:_extract_marks", str(path), pno, id_start)


def page_segments(path, pno):
    return isolated.invoke("app.core.extraction:_page_segments", str(path), pno)


def _page_count(path):
    d = fitz.open(path)
    try:
        return len(d)
    finally:
        d.close()


def page_count(path):
    return isolated.invoke("app.core.extraction:_page_count", str(path))


def _page_spans(path, pno):
    # 14 Dec 2026: WORDS of the page's OWN content with their colour: (x0, y0, x1, y1, word, rgb int), visible coordinates. Words are
    # cut from each coloured text piece (span), placed by character count (close enough to find them again).
    # The client's "change this text to red" boxes are checked with these (comparison/colour_rules.py).
    # ponytail: upright text only; a rotated word gets a rough box, fine for "is this word here and what colour".
    doc = fitz.open(str(path))
    try:
        page = doc[pno]
        isolated.strip_annots(page)
        rm = page.rotation_matrix
        out = []
        for b in page.get_text("dict")["blocks"]:
            for line in b.get("lines", []):
                for s in line["spans"]:
                    t, (x0, y0, x1, y1) = s["text"], s["bbox"]
                    step = (x1 - x0) / max(len(t), 1)
                    for hit in re.finditer(r"\S+", t):
                        r = fitz.Rect(x0 + hit.start() * step, y0, x0 + hit.end() * step, y1) * rm
                        out.append((r.x0, r.y0, r.x1, r.y1, hit.group(), s["color"]))
        return out
    finally:
        doc.close()


def page_spans(path, pno):
    return isolated.invoke("app.core.extraction:_page_spans", str(path), pno)
