"""Drawing symbols for Review & Takeoff (Tool Chest sets "Design symbols", "Construction symbols" and "AEC symbols").

Each symbol is drawn in its own design box (width x height in points, y down) and scaled into the markup's box.
Primitives:
  line x1 y1 x2 y2 | rect x y w h | round x y w h r | ellipse x y w h | arc x y w h start span (degrees, anticlockwise
  from 3 o'clock, as Qt) | poly closed points | solid points (a filled polygon) | pie x y w h start span (a filled wedge) |
  cloud x y w h | text cx cy w h (the place of one line of the symbol's text, centred on cx, cy).
The screen (desktop/review_extras.paint_symbol) and the PDF export (aec._symbol_stamp) both draw from shapes() and
places(), so a symbol looks the same in both. Turn (0/90/180/270, clockwise) and mirror (left-right) are applied
in the design box before scaling, so text stays upright.
"""
from math import cos, pi, radians, sin

_ROUND_TOP = [(14 + 14 * cos(radians(a)), 14 - 14 * sin(radians(a))) for a in range(0, 181, 6)] + [(0, 26), (28, 26)]

# key: (name, design size, default text (one line per text place), primitives)
SYMBOLS = {
    # Design symbols (as Bluebeam's Design Symbols set)
    "grid": ("Grid bubble", (120, 24), "A", [("ellipse", 0, 0, 24, 24), ("line", 24, 12, 104, 12),
                                            ("solid", [(104, 10.5), (120, 10.5), (120, 13.5), (104, 13.5)]), ("text", 12, 12, 17, 13)]),
    "datum": ("Level datum", (96, 24), "+0.00", [("line", 0, 12, 72, 12), ("ellipse", 72, 0, 24, 24), ("pie", 72, 0, 24, 24, 0, 90),
                                                ("pie", 72, 0, 24, 24, 180, 90), ("line", 72, 12, 96, 12), ("line", 84, 0, 84, 24),
                                                ("text", 34, 5.5, 64, 9)]),
    "ielev": ("Interior elevation", (64, 64), "A101\n1\n2\n3\n4",
              [("poly", True, [(32, 0), (64, 32), (32, 64), (0, 32)]), ("rect", 16, 16, 32, 32), ("text", 32, 32, 28, 10),
               ("text", 32, 9, 12, 8), ("text", 55, 32, 10, 8), ("text", 32, 55, 12, 8), ("text", 9, 32, 10, 8)]),
    "walltag": ("Wall tag", (64, 16), "#", [("rect", 0, 0, 64, 16), ("text", 32, 8, 56, 10)]),
    "roundtag": ("Rounded tag", (60, 16), "#", [("round", 0, 0, 60, 16, 8), ("text", 30, 8, 44, 10)]),
    "revcloud": ("Revision cloud + delta", (72, 44), "1", [("cloud", 2, 2, 38, 22), ("line", 38, 23, 52, 33),
                                                           ("poly", True, [(60, 22), (72, 44), (48, 44)]), ("text", 60, 37.5, 10, 8)]),
    "swing": ("Door swing", (48, 48), "", [("solid", [(0, 0), (2.5, 0), (2.5, 48), (0, 48)]), ("arc", -48, 0, 96, 96, 0, 90)]),
    # Construction symbols (as Bluebeam's Construction Symbols set)
    "cutbox": ("Cut-corner box", (32, 32), "", [("poly", True, [(10, 0), (32, 0), (32, 32), (0, 32), (0, 10)])]),
    "roundtop": ("Round-top box", (28, 26), "", [("poly", True, _ROUND_TOP)]),
    "sbox": ("Letter box", (26, 34), "S", [("rect", 0, 0, 26, 34), ("text", 13, 17, 20, 24)]),
    "xbox": ("X box", (18, 36), "", [("rect", 0, 0, 18, 36), ("line", 0, 0, 18, 36), ("line", 18, 0, 0, 36)]),
    "diagbox": ("Diagonal box", (24, 24), "", [("rect", 0, 0, 24, 24), ("line", 0, 24, 24, 0)]),
    "valve": ("Bowtie valve", (30, 14), "", [("poly", True, [(0, 0), (15, 7), (0, 14)]), ("poly", True, [(30, 0), (15, 7), (30, 14)])]),
    "hextag": ("Hexagon tag", (40, 30), "XX\nXXXX", [("poly", True, [(10, 0), (30, 0), (40, 15), (30, 30), (10, 30), (0, 15)]),
                                                    ("line", 2, 15, 38, 15), ("text", 20, 8, 18, 8), ("text", 20, 22.5, 26, 8)]),
    "circbar": ("Circle with bar", (40, 24), "", [("ellipse", 0, 0, 24, 24), ("line", 1, 8, 40, 8), ("line", 1, 14, 23, 14)]),
    # AEC symbols (the first set, unit box 0..1)
    "door": ("Door swing (plan)", (1, 1), "", [("line", 0, 1, 0, 0), ("arc", -1, 0, 2, 2, 0, 90), ("line", 0, 1, 1, 1)]),
    "window": ("Window", (1, 1), "", [("rect", 0, .35, 1, .3), ("line", 0, .5, 1, .5)]),
    "outlet": ("Duplex outlet", (1, 1), "", [("ellipse", .2, .2, .6, .6), ("line", .38, .4, .38, .6), ("line", .62, .4, .62, .6), ("line", .5, .8, .5, 1)]),
    "light": ("Light fixture", (1, 1), "", [("ellipse", .1, .1, .8, .8), ("line", .22, .22, .78, .78), ("line", .78, .22, .22, .78)]),
    "smoke": ("Smoke detector", (1, 1), "", [("ellipse", .08, .08, .84, .84), ("ellipse", .35, .35, .3, .3)]),
    "sprinkler": ("Sprinkler head", (1, 1), "", [("ellipse", .25, .25, .5, .5), ("line", .5, 0, .5, 1), ("line", 0, .5, 1, .5)]),
    "supply": ("Supply diffuser", (1, 1), "", [("rect", .05, .05, .9, .9), ("line", .05, .05, .95, .95), ("line", .95, .05, .05, .95)]),
    "return": ("Return grille", (1, 1), "", [("rect", .05, .05, .9, .9), ("line", .05, .05, .95, .95)]),
    "wc": ("WC", (1, 1), "", [("rect", .25, 0, .5, .25), ("arc", .2, .2, .6, .8, 0, 360)]),
    "basin": ("Wash basin", (1, 1), "", [("rect", 0, 0, 1, .8), ("arc", .15, .1, .7, .6, 0, 360)]),
    "north": ("North arrow", (1, 1), "", [("ellipse", .05, .05, .9, .9), ("line", .5, .1, .3, .8), ("line", .5, .1, .7, .8),
                                          ("line", .3, .8, .5, .62), ("line", .7, .8, .5, .62)]),
    "column": ("Column", (1, 1), "", [("rect", .1, .1, .8, .8), ("line", .1, .1, .9, .9), ("line", .9, .1, .1, .9)]),
}
DESIGN = ["grid", "datum", "ielev", "walltag", "roundtag", "revcloud", "swing"]
CONSTRUCTION = ["cutbox", "roundtop", "sbox", "xbox", "diagbox", "valve", "hextag", "circbar"]
AEC = ["door", "window", "outlet", "light", "smoke", "sprinkler", "supply", "return", "wc", "basin", "north", "column"]
TURNS = (0, 90, 180, 270)


def name(key):
    return SYMBOLS.get(key, (key or "Symbol",))[0]


def size(key, turn=0):
    """Design size in points, width and height swapped for a quarter turn (the AEC set is 28 x 28)."""
    w, h = SYMBOLS[key][1] if key in SYMBOLS else (1, 1)
    if (w, h) == (1, 1):
        w = h = 28
    return (h, w) if turn % 180 else (w, h)


def default_text(key):
    return SYMBOLS.get(key, ("", (1, 1), ""))[2]


def place_count(key):
    return sum(1 for p in SYMBOLS.get(key, ("", (1, 1), "", []))[3] if p[0] == "text")


def _mapper(key, rect, turn, mirror):
    """Design point -> page point for the box rect (x0, y0, x1, y1)."""
    w, h = SYMBOLS[key][1]
    x0, y0, x1, y1 = min(rect[0], rect[2]), min(rect[1], rect[3]), max(rect[0], rect[2]), max(rect[1], rect[3])
    turned_w, turned_h = (h, w) if turn % 180 else (w, h)
    sx, sy = (x1 - x0) / turned_w, (y1 - y0) / turned_h

    def to_page(point):
        x, y = point
        if mirror:
            x = w - x
        x, y = {0: (x, y), 90: (h - y, x), 180: (w - x, h - y), 270: (y, w - x)}[turn % 360]
        return (x0 + x * sx, y0 + y * sy)
    return to_page


def _ellipse_points(x, y, w, h, start=0.0, span=360.0):
    """Points along an ellipse arc (Qt angles: anticlockwise from 3 o'clock on screen)."""
    steps = max(4, int(abs(span) / 360 * 96))
    cx, cy, rx, ry = x + w / 2, y + h / 2, w / 2, h / 2
    return [(cx + rx * cos(radians(start + span * i / steps)), cy - ry * sin(radians(start + span * i / steps))) for i in range(steps + 1)]


def _rounded(x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    points = []
    for cx, cy, start in ((x + w - r, y + r, 0), (x + r, y + r, 90), (x + r, y + h - r, 180), (x + w - r, y + h - r, 270)):
        points += _ellipse_points(cx - r, cy - r, 2 * r, 2 * r, start, 90)
    return points


def _cloud(x, y, w, h):
    """A scalloped box: whole bumps along each side, so it keeps its look when scaled."""
    corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    points = []
    for a, b in zip(corners, corners[1:] + corners[:1]):
        length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** .5
        bumps = max(2, round(length / 7))
        for j in range(bumps):
            start = (a[0] + (b[0] - a[0]) * j / bumps, a[1] + (b[1] - a[1]) * j / bumps)
            end = (a[0] + (b[0] - a[0]) * (j + 1) / bumps, a[1] + (b[1] - a[1]) * (j + 1) / bumps)
            mid = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
            dx, dy = (end[0] - start[0]) / 2, (end[1] - start[1]) / 2
            # half circle bulging outwards (left of the travel direction on this clockwise-on-screen loop)
            for i in range(9):
                t = pi * i / 8
                points.append((mid[0] - dx * cos(t) + dy * sin(t), mid[1] - dy * cos(t) - dx * sin(t)))
    return points


def shapes(key, rect, turn=0, mirror=False):
    """[(points, closed, solid)] in page coordinates. Closed shapes take the markup's fill; solid ones are always filled
    with the markup's colour (arrow heads, the datum's quarters)."""
    if key not in SYMBOLS:
        return []
    to_page = _mapper(key, rect, turn, mirror)
    out = []
    for primitive in SYMBOLS[key][3]:
        kind, *v = primitive
        if kind == "line":
            points, closed, solid = [(v[0], v[1]), (v[2], v[3])], False, False
        elif kind == "rect":
            x, y, w, h = v
            points, closed, solid = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True, False
        elif kind == "round":
            points, closed, solid = _rounded(*v), True, False
        elif kind == "ellipse":
            points, closed, solid = _ellipse_points(*v)[:-1], True, False
        elif kind == "arc":
            whole = abs(v[5]) >= 360
            points, closed, solid = (_ellipse_points(*v)[:-1] if whole else _ellipse_points(*v)), whole, False
        elif kind == "pie":
            x, y, w, h = v[:4]
            points, closed, solid = [(x + w / 2, y + h / 2)] + _ellipse_points(*v), True, True
        elif kind == "poly":
            points, closed, solid = list(v[1]), v[0], False
        elif kind == "solid":
            points, closed, solid = list(v[0]), True, True
        elif kind == "cloud":
            points, closed, solid = _cloud(*v), True, False
        else:
            continue
        points = [to_page(p) for p in points]
        if closed and sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])) < 0:
            points.reverse()   # every closed shape runs the same way round, so a non-zero fill of all of them is their union
        out.append((points, closed, solid))
    return out


def places(key, rect, turn=0, mirror=False):
    """The text places as upright page boxes (x0, y0, x1, y1), in the order the text lines fill them."""
    if key not in SYMBOLS:
        return []
    to_page = _mapper(key, rect, turn, mirror)
    boxes = []
    for kind, *v in SYMBOLS[key][3]:
        if kind == "text":
            cx, cy, w, h = v
            (ax, ay), (bx, by) = to_page((cx - w / 2, cy - h / 2)), to_page((cx + w / 2, cy + h / 2))
            boxes.append((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
    return boxes


def texts(text, count):
    """One line of the symbol's text per place; extra lines join the last place."""
    lines = [line.strip() for line in (text or "").split("\n")]
    if count <= 0:
        return []
    lines += [""] * (count - len(lines))
    return lines[:count - 1] + [" ".join(filter(None, lines[count - 1:]))]


def fit(box, text, width_per_point):
    """Font size that fits `text` in the place `box`: the box height, smaller if the text is too wide. Arial on screen
    and Helvetica in the PDF have the same widths, so both sides get the same size."""
    width, height = box[2] - box[0], box[3] - box[1]
    if not text or width <= 0 or height <= 0:
        return 0
    return min(height, width / max(width_per_point, 1e-6))


CAP_HEIGHT = .716   # Arial / Helvetica capital height per point of font size: the text is centred on its capitals


if __name__ == "__main__":   # self-check: python -m app.core.symbols
    assert size("grid") == (120, 24) and size("grid", 90) == (24, 120) and size("door") == (28, 28)
    box = (100, 100, 220, 124)
    first = shapes("grid", box)[0][0]
    assert abs(min(p[0] for p in first) - 100) < .01 and abs(max(p[0] for p in first) - 124) < .01   # the bubble is on the left
    turned = shapes("grid", (100, 100, 124, 220), 90)[0][0]
    assert abs(min(p[1] for p in turned) - 100) < .01 and abs(max(p[1] for p in turned) - 124) < .01   # ... on top when turned
    mirrored = shapes("grid", box, 0, True)[0][0]
    assert abs(max(p[0] for p in mirrored) - 220) < .01                                                # ... on the right when mirrored
    assert texts("A101\n1\n2", 5) == ["A101", "1", "2", "", ""] and texts("a\nb\nc", 2) == ["a", "b c"] and texts("x", 0) == []
    assert places("ielev", (0, 0, 64, 64))[0] == (18, 27, 46, 37)
    assert all(shapes(key, (0, 0, 50, 40)) for key in SYMBOLS)
    print("symbols ok:", len(SYMBOLS))
