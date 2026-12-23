# AJ#: Validate measurements in visible PDF coordinates and calculate quantities in SI units.
from math import atan2, degrees, dist, fsum, isfinite
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, FiniteFloat

from ..config import UPLOADS
from . import isolated, uploads

MAX_PAGES = 500  # 200 until 3 Dec 2026, then 2000, then 500 on 9 Dec 2026 by request; Add / Copy Page and Slip Sheet stop here too (aec)
UNIT_TO_METRES = {"mm": .001, "cm": .01, "m": 1.0, "in": .0254, "ft": .3048}
Unit = Literal["mm", "cm", "m", "in", "ft"]
Kind = Literal["length", "polylength", "area", "perimeter", "volume", "count", "dimension", "angular",
               "radius", "diameter", "coordinate", "polyline", "rectangle", "ellipse",
               "arrow", "leader", "label", "cloud", "polygon", "highlight", "link", "stamp", "symbol", "snapshot"]
Point = tuple[FiniteFloat, FiniteFloat]
UNITS = {"length": "m", "polylength": "m", "perimeter": "m", "area": "m²", "volume": "m³", "count": "ea",
         "dimension": "m", "angular": "°", "radius": "m", "diameter": "m", "coordinate": "pt"}
ANNOTATION_POINTS = {"polyline": (2, 500), "rectangle": (2, 2), "ellipse": (2, 2),
                     "arrow": (2, 2), "leader": (2, 3), "label": (1, 1),
                     "cloud": (2, 2), "polygon": (3, 500), "highlight": (2, 2),
                     "link": (2, 2), "stamp": (2, 2), "symbol": (2, 2), "snapshot": (2, 2)}
BOX_KINDS = ("rectangle", "ellipse", "cloud", "highlight", "link", "stamp", "symbol", "snapshot")   # two opposite corners
STATUSES = ("Open", "In Review", "Resolved", "Rejected")
Status = Literal["Open", "In Review", "Resolved", "Rejected"]
COLOUR = r"^#[0-9a-fA-F]{6}$"
METRES_PER_PAPER_POINT = .0254 / 72  # PDF user space is 1/72 inch of paper.
EXACT_POINTS = {"dimension": 2, "angular": 3, "radius": 2, "diameter": 2, "coordinate": 1}


class Calibration(BaseModel):
    """Either two picked points + their real distance, or a printed drawing ratio (real length per paper length)."""
    id: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=80)
    page: int
    points: tuple[Point, Point] | None = None
    distance: FiniteFloat | None = Field(default=None, gt=0, le=1_000_000)
    unit: Unit | None = None
    ratio: FiniteFloat | None = Field(default=None, gt=0, le=1_000_000)
    region: tuple[Point, Point] | None = None


class Style(BaseModel):
    color: str | None = Field(default=None, pattern=COLOUR)
    fill: str | None = Field(default=None, pattern=COLOUR)
    width: FiniteFloat | None = Field(default=None, ge=.25, le=20)
    opacity: FiniteFloat | None = Field(default=None, ge=0, le=1)
    font: FiniteFloat | None = Field(default=None, ge=4, le=96)
    line: Literal["solid", "dashed", "dotted"] | None = None   # line style (Properties › Appearance › Line style)


class Reply(BaseModel):
    id: str = Field(min_length=1, max_length=60)
    author: str = Field(default="", max_length=80)
    text: str = Field(min_length=1, max_length=4000)
    created: FiniteFloat | None = None


class Measurement(BaseModel):
    id: str = Field(min_length=1, max_length=60)
    page: int
    name: str = Field(min_length=1, max_length=2000)   # 2000 since 14 Dec 2026: a reviewer's text box read from a PDF keeps all its words
    kind: Kind
    points: list[Point] = Field(min_length=1, max_length=500)
    scale_id: str | None = None
    depth: FiniteFloat | None = Field(default=None, gt=0, le=1_000_000)
    depth_unit: Unit | None = None
    style: Style | None = None
    status: Status = "Open"
    author: str = Field(default="", max_length=80)
    comment: str = Field(default="", max_length=4000)
    created: FiniteFloat | None = None
    modified: FiniteFloat | None = None
    replies: list[Reply] = Field(default_factory=list, max_length=500)
    link_page: int | None = None      # kind "link": target page (Batch Link)
    symbol: str | None = Field(default=None, max_length=40)  # kind "symbol": Tool Chest symbol id
    text: str | None = Field(default=None, max_length=200)   # kind "symbol": its text, one line per text place
    turn: Literal[0, 90, 180, 270] | None = None              # kind "symbol": quarter turns, clockwise
    mirror: bool | None = None                                # kind "symbol": flipped left-right
    snapshot: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")   # kind "snapshot": its PDF in <job>/snapshots/
    angle: float | None = Field(default=None, ge=0, lt=360)   # kind "snapshot": degrees clockwise about the box centre (7 Dec 2026)
    erasure: bool | None = None          # Erase Content record (15 Dec 2026): where content was erased; comment = the reason
    model_updated: bool | None = None
    stamped: bool | None = None          # Dynamic Fill area with a number stamp in its middle: its value is drawn under it    # ... and whether that erasure is done in the model (Properties › Updated in Model)
    holes: list[list[Point]] | None = Field(default=None, max_length=100)   # kind "area"/"volume": islands cut out (Dynamic Fill, 15 Dec 2026)
    # Dynamic Fill area named from the drawing (18 Dec 2026): the box of the room's printed name; its value is drawn under it
    name_box: list[FiniteFloat] | None = Field(default=None, min_length=4, max_length=4)
    # a text box or callout from another PDF program (22 Dec 2026): its frame (x0, y0, x1, y1) measured from the first point
    box: list[FiniteFloat] | None = Field(default=None, min_length=4, max_length=4)
    # an annotation that came with the PDF, see native_offset: its ref, its points and look then, meta (its texts), and for a
    # sticky note, pen strokes or an odd-shaped cloud "hit", the outline it is picked by (it can be moved, not reshaped)
    native: dict | None = None


def native_look(item):
    """What of a markup would change how it is drawn, apart from its place. A sticky note's words are not on the sheet."""
    words = item["name"] if item["kind"] in ("label", "leader") and item.get("box") else ""
    return [item["kind"], {k: v for k, v in (item.get("style") or {}).items() if v is not None}, words, item.get("box")]


def native_offset(item, info):
    """(dx, dy) that a markup which came with the PDF was moved by, while the PDF's own annotation still shows it: the page
    picture draws it and Save keeps it. None when the app draws the markup: its own, or one whose shape, look or text the user
    changed (22 Dec 2026). Worked out from the markup itself, so Undo and every way of editing need to know nothing of it."""
    native = item.get("native")
    if not native or native.get("ref") not in (info.get("natives") or ()) or native.get("look") != native_look(item) \
            or len(native.get("points") or ()) != len(item["points"]):
        return None
    moves = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(native["points"], item["points"])]
    dx, dy = moves[0]
    if any(abs(x - dx) + abs(y - dy) > .05 for x, y in moves):
        return None
    return (0.0, 0.0) if abs(dx) + abs(dy) < .01 else (round(dx, 3), round(dy, 3))


def native_marks(job):
    """({markup id: its offset} for every markup the PDF still draws, {page: marks} = what isolated.place_marks has to do
    on each page: annotations moved, and those deleted or drawn by the app now)."""
    pages = [set(info.get("natives") or ()) for info in job["pages"]]
    shown, there = {}, [{} for _ in pages]
    for item in job.get("items") or []:
        if item.get("native") and 0 <= item["page"] < len(pages):
            move = native_offset(item, {"natives": pages[item["page"]]})
            if move is not None and item["native"]["ref"] not in there[item["page"]]:   # a copy of it is drawn by the app
                shown[item["id"]] = there[item["page"]][item["native"]["ref"]] = move
    marks = {}
    for page, refs in enumerate(pages):
        todo = {ref: (list(move) if (move := there[page].get(ref)) else None) for ref in refs if there[page].get(ref) != (0.0, 0.0)}
        if todo:
            marks[page] = todo
    return shown, marks


class TakeoffSave(BaseModel):
    revision: int = Field(ge=0)
    scales: list[Calibration] = Field(max_length=1000)
    items: list[Measurement] = Field(max_length=5000)


def open_drawing(data):
    uploads.validate_pdf_bytes(data, "Drawing PDF", max_pages=MAX_PAGES)
    pages = isolated.invoke("app.core.takeoff:_page_dimensions", data)
    job_id = uuid4().hex[:12]
    folder = UPLOADS / job_id
    folder.mkdir()
    target = folder / "takeoff.pdf"
    target.write_bytes(data)
    return job_id, target, pages


def _page_dimensions(data):
    import pymupdf
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return [isolated.page_info(page, i) for i, page in enumerate(doc)]


def bounds(info):
    """The area of a page that markups may use, in its points: the sheet, or the sheet with the markups round it."""
    return tuple(info.get("workspace") or (0, 0, info["width"], info["height"]))


def _check_points(pages, page, points):
    if not 0 <= page < len(pages):
        raise ValueError("The selected PDF page does not exist.")
    x0, y0, x1, y1 = bounds(pages[page])
    if any(not (x0 <= x <= x1 and y0 <= y <= y1) for x, y in points):
        raise ValueError("Place each measurement point within the drawing.")


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _intersects(a, b, c, d):
    if any(max(a[k], b[k]) < min(c[k], d[k]) or max(c[k], d[k]) < min(a[k], b[k]) for k in (0, 1)):
        return False
    return _cross(a, b, c) * _cross(a, b, d) <= 0 and _cross(c, d, a) * _cross(c, d, b) <= 0


def _polygon(points):
    edges = list(zip(points, points[1:] + points[:1]))
    if len(points) < 3 or len(set(points)) != len(points):
        raise ValueError("A closed boundary requires at least three distinct points.")
    for i, (a, b) in enumerate(edges):
        for j in range(i + 2, len(edges)):
            if (i or j != len(edges) - 1) and _intersects(a, b, *edges[j]):
                raise ValueError("The boundary crosses itself. Trace the outside edges in order.")
    area = abs(fsum(a[0]*b[1] - b[0]*a[1] for a, b in edges)) / 2
    if area <= 1e-7:
        raise ValueError("The selected boundary encloses no area.")
    return area, fsum(dist(a, b) for a, b in edges)


def _shape(item):
    """(area, perimeter) of a closed markup: its boundary less its holes (islands such as desks); the holes' edges count
    in the perimeter."""
    area, perimeter = _polygon([tuple(p) for p in item.points])
    for hole in item.holes or ():
        hole_area, hole_perimeter = _polygon([tuple(p) for p in hole])
        area, perimeter = area - hole_area, perimeter + hole_perimeter
    if area <= 1e-7:
        raise ValueError("The cut-outs cover the whole area.")
    return area, perimeter


def _inside_region(point, region):
    return all(min(a, b) <= coordinate <= max(a, b) for coordinate, a, b in zip(point, *region))


def _quantity(item, scales):
    points = item.points
    kind = item.kind
    required = EXACT_POINTS.get(kind)
    if required and len(points) != required:
        raise ValueError(f"This tool requires exactly {required} points.")
    if kind in ANNOTATION_POINTS:
        low, high = ANNOTATION_POINTS[kind]
        if not low <= len(points) <= high or len(set(points)) != len(points):
            raise ValueError("Place the required number of distinct drawing points.")
        if kind in BOX_KINDS and any(a == b for a, b in zip(*points)):
            raise ValueError("Place two opposite corners to give the shape width and height.")
        if kind == "polygon":
            _polygon(points)
        return 0.0, ""
    if kind == "count":
        if len(set(points)) != len(points):
            raise ValueError("A count cannot include the same marker twice.")
        return len(points), "ea"
    if kind == "coordinate":
        return 0.0, "pt"
    if kind == "angular":
        if len(set(points)) != 3:
            raise ValueError("Place three distinct points for an angle.")
        a, v, b = points
        u, w = (a[0]-v[0], a[1]-v[1]), (b[0]-v[0], b[1]-v[1])
        cross, dot = u[0]*w[1]-u[1]*w[0], u[0]*w[0]+u[1]*w[1]
        return degrees(atan2(abs(cross), dot)), "°"

    scale = scales.get(item.scale_id)
    if not scale or scale["page"] != item.page:
        raise ValueError("Select a calibration from this page before measuring.")
    if scale["region"] and not all(_inside_region(point, scale["region"]) for point in points):
        raise ValueError("Place every measurement point inside the selected scale region.")
    ratio = scale["metres_per_point"]
    if kind in ("dimension", "radius", "diameter", "length", "polylength"):
        total = fsum(dist(a, b) for a, b in zip(points, points[1:]))
        if total <= 0:
            raise ValueError("Place at least two different points.")
        return total * ratio, "m"
    area, perimeter = _shape(item)
    if kind == "perimeter":
        return perimeter * ratio, "m"
    value = area * ratio**2
    if kind == "volume":
        if item.depth is None or item.depth_unit is None:
            raise ValueError("Enter the uniform thickness or depth for the volume.")
        value *= item.depth * UNIT_TO_METRES[item.depth_unit]
    return value, UNITS[kind]


def calculate(pages, form):
    scales = {}
    for scale in form.scales:
        if not scale.name.strip() or scale.id in scales:
            raise ValueError("Give each calibration a unique name.")
        if scale.ratio:
            if not 0 <= scale.page < len(pages):
                raise ValueError("The selected PDF page does not exist.")
        else:
            if not scale.points or not scale.distance or not scale.unit:
                raise ValueError("Pick two reference points and enter their real distance, or choose a drawing scale.")
            _check_points(pages, scale.page, scale.points)
            if dist(*scale.points) < .01:
                raise ValueError("Provide a calibration with two distinct points.")
        if scale.region:
            _check_points(pages, scale.page, scale.region)
            if any(a == b for a, b in zip(*scale.region)) or not all(
                _inside_region(point, scale.region) for point in scale.points or ()
            ):
                raise ValueError("Draw a scale region around both reference points.")
        ratio = (scale.ratio * METRES_PER_PAPER_POINT if scale.ratio
                 else scale.distance * UNIT_TO_METRES[scale.unit] / dist(*scale.points))
        scales[scale.id] = {**scale.model_dump(), "name": scale.name.strip(), "metres_per_point": ratio}

    entries = {}
    for item in form.items:
        _check_points(pages, item.page, item.points)
        if not item.name.strip() or item.id in entries:
            raise ValueError("Give each measurement a name and unique ID.")
        if item.kind == "link" and not (item.link_page is not None and 0 <= item.link_page < len(pages)):
            raise ValueError("A link needs a target page in this PDF.")
        if item.kind == "snapshot" and not item.snapshot:
            raise ValueError("A snapshot needs the picture it was copied from.")
        value, unit = _quantity(item, scales)
        if not isfinite(value):
            raise ValueError("The measurement is outside the supported range.")
        entry = {**item.model_dump(), "name": item.name.strip(), "value": value, "unit": unit}
        if item.kind in ("area", "volume", "perimeter") and item.scale_id in scales:
            entry["perimeter"] = _shape(item)[1] * scales[item.scale_id]["metres_per_point"]
        entries[item.id] = entry
    return list(scales.values()), list(entries.values())


# Display/export units. Values are stored in SI; each system says how to show length, area and volume.
UNIT_SYSTEMS = {
    "metric": (("m", 1), ("m²", 1), ("m³", 1)),
    "metric-mm": (("mm", 1000), ("m²", 1), ("m³", 1)),
    "imperial": (("ft", 1 / .3048), ("ft²", 1 / .3048**2), ("yd³", 1 / .9144**3)),
    "imperial-in": (("in", 1 / .0254), ("ft²", 1 / .3048**2), ("ft³", 1 / .3048**3)),
}
_DIMENSION = {"m": 0, "m²": 1, "m³": 2}


def display(value, unit, system):
    """Convert one stored SI quantity to the chosen unit system; counts, angles and points pass through."""
    if unit not in _DIMENSION:
        return value, unit
    label, factor = UNIT_SYSTEMS[system][_DIMENSION[unit]]
    return value * factor, label


# Same names the Review & Takeoff workspace shows (frontend/js/review/render.js KINDS).
KIND_LABELS = {"label": "Text", "leader": "Callout", "angular": "Angle", "coordinate": "Spot", "link": "Link"}


def kind_label(item):
    """The Type a person sees. The Line tool draws a 2-point polyline, so a polyline of two points is a "Line" (9 December 2026)."""
    if item.get("erasure"):   # an Erase Content record (15 Dec 2026)
        return "Erasure"
    if item["kind"] == "polyline" and len(item.get("points") or []) == 2:
        return "Line"
    return KIND_LABELS.get(item["kind"], item["kind"].title())


EXPORT_HEADINGS = ["#", "Page", "Type", "Subject", "Quantity", "Unit", "Perimeter", "Perimeter unit", "Scale", "Depth", "Status", "Author",
                   "Created", "Modified", "Comment", "Updated in Model"]   # the last: Erase Content records only (15 Dec 2026)


def export_rows(job, system):
    from datetime import datetime
    scales = {scale["id"]: scale["name"] for scale in job["scales"]}
    stamp = lambda value: datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M") if value else ""
    rows = []
    for number, item in enumerate(job["items"], 1):
        value, unit = display(item.get("value", 0), item.get("unit", ""), system)
        depth = f"{item['depth']:g} {item['depth_unit']}" if item.get("depth") else ""
        perimeter, perimeter_unit = display(item["perimeter"], "m", system) if item.get("perimeter") is not None else ("", "")
        rows.append([number, item["page"] + 1, kind_label(item), item["name"], round(value, 6) if unit else "",
                     unit, round(perimeter, 6) if perimeter != "" else "", perimeter_unit, scales.get(item.get("scale_id"), ""), depth, item.get("status", "Open"),
                     item.get("author", ""), stamp(item.get("created")), stamp(item.get("modified")),
                     item.get("comment", ""), ("Yes" if item.get("model_updated") else "No") if item.get("erasure") else ""])
    totals = {}
    for row in rows:
        if row[5] and row[2].lower() in ("length", "polylength", "area", "perimeter", "volume", "count"):
            key = (row[3], row[2], row[5])
            totals[key] = totals.get(key, 0) + row[4]
    return rows, [[name, kind, round(total, 6), unit] for (name, kind, unit), total in totals.items()]


def export_csv(job, system):
    import csv, io
    rows, _ = export_rows(job, system)
    out = io.StringIO()
    csv.writer(out).writerows([EXPORT_HEADINGS, *rows])
    return ("\ufeff" + out.getvalue()).encode("utf-8")  # BOM so Excel reads ² and ³ correctly.


def export_xlsx(job, system):
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font
    rows, totals = export_rows(job, system)
    book = Workbook()
    sheet = book.active
    sheet.title = "Markups"
    for table, headings in ((sheet, EXPORT_HEADINGS), (book.create_sheet("Totals"), ["Subject", "Type", "Total", "Unit"])):
        table.append(headings)
        for cell in table[1]:
            cell.font = Font(bold=True)
        for row in rows if table is sheet else totals:
            table.append(row)
        table.freeze_panes = "A2"
        table.auto_filter.ref = table.dimensions
        for column in table.columns:
            table.column_dimensions[column[0].column_letter].width = min(48, max(8, *(len(str(c.value or "")) + 2 for c in column)))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
