"""Extract PDF-vector snap targets in the same (visible, rotated) coordinates as the drawing viewer.

Kind bits: 1 endpoint, 2 midpoint, 4 centre, 8 start point, 16 vertex, 32 intersection.
Coordinates are transformed with plain float maths rather than millions of pymupdf.Point objects: faster on big
sheets, and it avoided a native crash seen inside Point * Matrix on this hardware.
"""
from functools import lru_cache

from . import isolated

MAX_POINTS = 30000


@lru_cache(maxsize=24)
def targets(path, page):
    return isolated.invoke("app.core.drawing_snap:_extract", path, page)


def _extract(path, number):
    import pymupdf

    points = {}
    segments = []
    with pymupdf.open(path) as doc:
        page = doc[number]
        a, b, c, d, e, f = tuple(page.rotation_matrix)
        width, height = page.rect.width, page.rect.height
        isolated.strip_annots(page)
        drawings = page.get_drawings()

    def visible(point):
        x, y = float(point[0]), float(point[1])
        return a * x + c * y + e, b * x + d * y + f

    def add(point, kind):
        x, y = point
        if 0 <= x <= width and 0 <= y <= height:
            key = (round(x, 3), round(y, 3))
            points[key] = points.get(key, 0) | kind

    def edge(start, end, first=False):
        p, q = visible(start), visible(end)
        segments.append((p, q))
        add(p, 1 | (8 if first else 0))
        add(q, 1)
        add(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), 2)

    for drawing in drawings:
        items = drawing["items"]
        if not items:
            continue
        for index, item in enumerate(items):
            kind = item[0]
            if kind == "l":
                edge(item[1], item[2], index == 0)
            elif kind in ("re", "qu"):
                quad = item[1].quad if kind == "re" else item[1]
                corners = [quad.ul, quad.ur, quad.lr, quad.ll]
                for i, corner in enumerate(corners):
                    add(visible(corner), 16)
                    edge(corner, corners[(i + 1) % 4], i == 0)
                add(visible(((quad.ul.x + quad.lr.x) / 2, (quad.ul.y + quad.lr.y) / 2)), 4)
            elif kind == "c":
                add(visible(item[1]), 1 | (8 if index == 0 else 0))
                add(visible(item[4]), 1)
        if all(item[0] == "c" for item in items) and items[0][1] == items[-1][4]:
            rect = drawing["rect"]
            add(visible(((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)), 4)

    for point in _intersections(segments):
        add(point, 32)
    found = [[x, y, kind] for (x, y), kind in points.items()]
    if len(found) > MAX_POINTS:
        # Keep corners, ends and crossings ahead of midpoints and centres when a sheet is too dense to send in full.
        found.sort(key=lambda target: not target[2] & (1 | 16 | 32))
        del found[MAX_POINTS:]
    return found


def _intersections(segments, cell=40.0, crowded=150, max_cells=400):
    """Proper crossings of line segments, found per grid cell so dense sheets stay fast."""
    # ponytail: cells holding more than `crowded` segments (hatching, outlined text) are skipped, and a segment spanning
    # more than `max_cells` cells (long diagonals) is only registered along its length; a sweep line would find every
    # crossing if users need intersections inside hatch patterns.
    grid = {}
    for index, ((x0, y0), (x1, y1)) in enumerate(segments):
        cells_x = range(int(min(x0, x1) // cell), int(max(x0, x1) // cell) + 1)
        cells_y = range(int(min(y0, y1) // cell), int(max(y0, y1) // cell) + 1)
        if len(cells_x) * len(cells_y) <= max_cells:
            keys = ((gx, gy) for gx in cells_x for gy in cells_y)
        else:
            steps = int(max(abs(x1 - x0), abs(y1 - y0)) / (cell / 2)) + 1
            keys = {(int((x0 + (x1 - x0) * k / steps) // cell), int((y0 + (y1 - y0) * k / steps) // cell)) for k in range(steps + 1)}
        for key in keys:
            grid.setdefault(key, []).append(index)
    found = set()
    for (gx, gy), members in grid.items():
        if len(members) > crowded:
            continue
        for i, first in enumerate(members):
            (ax, ay), (bx, by) = segments[first]
            rx, ry = bx - ax, by - ay
            for second in members[i + 1:]:
                (cx, cy), (dx, dy) = segments[second]
                sx, sy = dx - cx, dy - cy
                denominator = rx * sy - ry * sx
                if abs(denominator) < 1e-9:
                    continue
                t = ((cx - ax) * sy - (cy - ay) * sx) / denominator
                u = ((cx - ax) * ry - (cy - ay) * rx) / denominator
                if 1e-6 < t < 1 - 1e-6 and 1e-6 < u < 1 - 1e-6:
                    x, y = ax + rx * t, ay + ry * t
                    if int(x // cell) == gx and int(y // cell) == gy:
                        found.add((x, y))
    return found
