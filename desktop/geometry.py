"""Pure drawing maths for the desktop app (PDF points in, numbers/strings out). No Qt here.

Run `python -m desktop.geometry` for the self-check. Saved quantities are still calculated by
backend/app/core/takeoff.py; these functions preview them and drive snapping, ortho and hit-testing.
"""
from math import atan2, cos, degrees, floor, hypot, log10, pi, sin

METRES_PER_PAPER_POINT = .0254 / 72
TO_METRES = {"mm": .001, "cm": .01, "m": 1.0, "in": .0254, "ft": .3048}
SNAP_NAMES = {1: "Endpoint", 2: "Midpoint", 4: "Center", 8: "Start point", 16: "Vertex", 32: "Intersection"}


def dist(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


def path_length(points, closed=False):
    total = sum(dist(points[i - 1], points[i]) for i in range(1, len(points)))
    return total + dist(points[-1], points[0]) if closed and len(points) > 2 else total


def polygon_area(points):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))) / 2


def centroid(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)


def heading(a, b):
    """Degrees counter-clockwise from +X as a drafter reads it (PDF y grows downwards)."""
    return (degrees(atan2(a[1] - b[1], b[0] - a[0])) + 360) % 360


def angle_at(a, vertex, b):
    u, w = (a[0] - vertex[0], a[1] - vertex[1]), (b[0] - vertex[0], b[1] - vertex[1])
    return degrees(atan2(abs(u[0] * w[1] - u[1] * w[0]), u[0] * w[0] + u[1] * w[1]))


def ortho(start, to):
    """Lock to 0/45/90 degree steps, keeping the cursor's projected length."""
    step = pi / 4
    angle = round(atan2(to[1] - start[1], to[0] - start[0]) / step) * step
    length = (to[0] - start[0]) * cos(angle) + (to[1] - start[1]) * sin(angle)
    return (start[0] + length * cos(angle), start[1] + length * sin(angle))


def nearest_snap(point, targets, mask, radius):
    """targets: [x, y, bits]. Returns ((x, y), name) or None."""
    best, limit = None, radius
    for target in targets:
        if target[2] & mask:
            gap = hypot(target[0] - point[0], target[1] - point[1])
            if gap < limit:
                best, limit = target, gap
    if not best:
        return None
    bit = next(value for value in (32, 1, 16, 8, 2, 4) if best[2] & mask & value)
    return (best[0], best[1]), SNAP_NAMES[bit]


def segment_distance(point, a, b):
    x, y = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((point[0] - a[0]) * x + (point[1] - a[1]) * y) / ((x * x + y * y) or 1)))
    return dist(point, (a[0] + t * x, a[1] + t * y))


def inside_polygon(point, polygon):
    inside, j = False, len(polygon) - 1
    for i in range(len(polygon)):
        (xi, yi), (xj, yj) = polygon[i], polygon[j]
        if (yi > point[1]) != (yj > point[1]) and point[0] < (xj - xi) * (point[1] - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def self_intersects(points):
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


# ---- scales ---------------------------------------------------------------------------------------------------
_ARCH = [("1/16", 192), ("3/32", 128), ("1/8", 96), ("3/16", 64), ("1/4", 48), ("3/8", 32), ("1/2", 24),
         ("3/4", 16), ("1", 12), ("1 1/2", 8), ("3", 4)]
PRESET_SCALES = [
    ("Architectural", [(f'{paper}" = 1\'-0"', ratio) for paper, ratio in _ARCH]),
    ("Engineering", [(f"1\" = {feet}'", feet * 12) for feet in (10, 20, 30, 40, 50, 60, 100)]),
    ("Metric", [(f"1:{n}", n) for n in (1, 2, 5, 10, 20, 25, 50, 75, 100, 200, 250, 500, 1000, 1250, 2500)]),
]


def _number(text):
    total = 0.0
    for part in text.split():
        top, _, bottom = part.partition("/")
        total += float(top) / float(bottom) if bottom else float(top)
    return total


def _inches(text):
    import re
    clean = re.sub(r"ft|feet|foot", "'", text.strip().lower())
    clean = re.sub(r"in(ch(es)?)?", '"', clean)
    clean = re.sub(r"\s*-\s*", " ", clean)
    match = re.fullmatch(r"(?:([\d.\s/]+)')?\s*(?:([\d.\s/]+)\")?", clean)
    if not match or not (match.group(1) or match.group(2)):
        raise ValueError(text)
    return (_number(match.group(1)) * 12 if match.group(1) else 0) + (_number(match.group(2)) if match.group(2) else 0)


def parse_ratio(text):
    """Real length per paper length from '1:100', '1/4" = 1'-0"' or '1" = 20''. None when unreadable."""
    import re
    metric = re.fullmatch(r"\s*1\s*:\s*([\d.]+)\s*", text)
    try:
        if metric:
            value = float(metric.group(1))
        else:
            paper, real = text.split("=")
            value = _inches(real) / _inches(paper)
    except (ValueError, ZeroDivisionError):
        return None
    return value if value > 0 else None


def metres_per_point(scale):
    if scale.get("metres_per_point"):
        return scale["metres_per_point"]
    if scale.get("ratio"):
        return scale["ratio"] * METRES_PER_PAPER_POINT
    return scale["distance"] * TO_METRES[scale["unit"]] / dist(*scale["points"])


# ---- units ----------------------------------------------------------------------------------------------------
UNIT_SYSTEMS = {
    "metric": ("Metric (m)", {"m": ("m", 1), "m²": ("m²", 1), "m³": ("m³", 1)}),
    "metric-mm": ("Metric (mm)", {"m": ("mm", 1000), "m²": ("m²", 1), "m³": ("m³", 1)}),
    "imperial": ("Imperial (ft-in)", {"m": ("ft", 1 / .3048), "m²": ("ft²", 1 / .3048 ** 2), "m³": ("yd³", 1 / .9144 ** 3)}),
    "imperial-in": ("Imperial (in)", {"m": ("in", 1 / .0254), "m²": ("ft²", 1 / .3048 ** 2), "m³": ("ft³", 1 / .3048 ** 3)}),
}


def feet_inches(feet):
    sign = "-" if feet < 0 else ""
    eighths = round(abs(feet) * 96)
    whole, eighths = divmod(eighths, 96)
    inch, fraction = divmod(eighths, 8)
    bottom = 8
    while fraction and fraction % 2 == 0:
        fraction, bottom = fraction // 2, bottom // 2
    return f"{sign}{whole}'-{inch}" + (f" {fraction}/{bottom}" if fraction else "") + '"'


def fixed(value, decimals=2):
    """`decimals` places, or more for small values (two significant digits) so a real quantity never reads 0:
    an area of 0.0034 m² (a drawing calibrated near 1:1) shows 0.0034 m², not 0.00 m²."""
    places = max(decimals, 1 - floor(log10(abs(value)))) if value else decimals
    return f"{value:,.{places}f}"


def format_quantity(value, unit, system="metric"):
    if value is None or not unit:
        return ""
    if unit == "ea":
        return f"{value:,.0f} ea"
    if unit == "°":
        return f"{value:,.2f}°"
    units = UNIT_SYSTEMS.get(system, UNIT_SYSTEMS["metric"])[1]
    if unit not in units:
        return f"{fixed(value)} {unit}"
    label, factor = units[unit]
    if unit == "m" and system == "imperial":
        return feet_inches(value * factor)
    return f"{fixed(value * factor, 0 if label == 'mm' else 2)} {label}"


def quantity(kind, points, scale, depth_metres=None):
    """Preview of core/takeoff.py: returns (value, unit) or (None, '')."""
    if kind == "count":
        return len(points), "ea"
    if kind == "angular":
        return (angle_at(*points), "°") if len(points) == 3 else (None, "")
    if not scale or len(points) < 2:
        return None, ""
    ratio = metres_per_point(scale)
    if kind in ("length", "polylength", "dimension", "radius", "diameter"):
        return path_length(points) * ratio, "m"
    if kind == "perimeter":
        return path_length(points, True) * ratio, "m"
    if kind in ("area", "volume") and len(points) > 2:
        area = polygon_area(points) * ratio ** 2
        if kind == "area":
            return area, "m²"
        return (area * depth_metres, "m³") if depth_metres else (None, "")
    return None, ""


if __name__ == "__main__":
    close = lambda a, b: abs(a - b) < 1e-9
    assert parse_ratio("1:100") == 100 and parse_ratio('1/4" = 1\'-0"') == 48 and parse_ratio("junk") is None
    for _, items in PRESET_SCALES:
        for label, ratio in items:
            assert parse_ratio(label) == ratio, label
    assert close(quantity("length", [(0, 0), (72, 0)], {"ratio": 48})[0], 4 * .3048)
    assert close(quantity("area", [(0, 0), (72, 0), (72, 72), (0, 72)], {"ratio": 100})[0], 2.54 ** 2)
    assert [round(v) for v in ortho((0, 0), (10, 1))] == [10, 0]
    assert nearest_snap((10, 10), [[11, 10, 2], [10.5, 10.5, 32]], 34, 5)[1] == "Intersection"
    assert feet_inches(12.5) == "12'-6\"" and format_quantity(3.048, "m", "imperial") == "10'-0\""
    # small areas (a sheet calibrated near 1:1) must not read 0.00; normal values keep two decimals
    assert format_quantity(0.003394, "m²") == "0.0034 m²" and format_quantity(19.214, "m²") == "19.21 m²"
    assert format_quantity(0.5, "m²") == "0.50 m²" and format_quantity(0, "m²") == "0.00 m²" and format_quantity(0.0004, "m", "metric-mm") == "0.40 mm"
    assert self_intersects([(0, 0), (10, 10), (10, 0), (0, 10)]) and not self_intersects([(0, 0), (10, 0), (10, 10), (0, 10)])
    assert inside_polygon((5, 5), [(0, 0), (10, 0), (10, 10), (0, 10)]) and close(heading((0, 0), (0, -5)), 90)
    print("desktop geometry checks passed")
