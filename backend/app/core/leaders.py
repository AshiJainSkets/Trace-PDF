# AJ#: Find drawing leaders by following thin vector strokes back from their arrowheads.
from collections import defaultdict
from math import dist, floor

from . import isolated

JOIN = 1.25
MAX_LEADER = 240


def _cell(point):
    return tuple(floor(v / JOIN) for v in point)


def _neighbors(cell):
    x, y = cell
    return ((x + i, y + j) for i in (-1, 0, 1) for j in (-1, 0, 1))


def _arrow(points):
    # A filled triangular head has two similar long sides and a short, centred base.
    if len(points) != 3:
        return None
    a, b, tip = min(
        ((p, q, r) for p, q, r in (points, points[1:] + points[:1], points[2:] + points[:2])),
        key=lambda triangle: dist(triangle[0], triangle[1]),
    )
    base = dist(a, b)
    sides = [dist(tip, a), dist(tip, b)]
    if not (0.8 <= base <= 12 and 3 <= min(sides) <= max(sides) <= 20
            and min(sides) >= 1.25 * base and abs(sides[0] - sides[1]) <= 0.25 * max(sides)):
        return None
    return tip, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def _cosine(origin, a, b):
    norm = dist(origin, a) * dist(origin, b)
    if norm == 0:
        return 0
    return sum((a[i] - origin[i]) * (b[i] - origin[i]) for i in (0, 1)) / norm


def _leader_geometry(path, page_number):
    import pymupdf
    with pymupdf.open(path) as doc:
        page = doc[page_number]
        isolated.strip_annots(page)
        a, b, c, d, e, f = tuple(page.rotation_matrix)

        def point(raw):
            x, y = raw
            return (round(a*x + c*y + e, 3), round(b*x + d*y + f, 3))

        heads, lines = set(), set()
        for vector in page.get_cdrawings():
            left, top, right, bottom = vector["rect"]
            if max(right - left, bottom - top) > MAX_LEADER:
                continue
            items = vector["items"]
            if "f" in vector["type"] and len(items) in (2, 3) and all(i[0] == "l" for i in items):
                points = tuple(dict.fromkeys(p for item in items for p in item[1:3]))
                arrow = _arrow(tuple(point(p) for p in points))
                if arrow is not None:
                    heads.add(arrow)
            if "s" in vector["type"] and (vector.get("width") or 0) <= 1.5:
                for item in items:
                    if item[0] == "l":
                        segment = tuple(sorted((point(item[1]), point(item[2]))))
                        if 2 <= dist(*segment) <= MAX_LEADER:
                            lines.add(segment)

    graph = defaultdict(list)
    for start, end in sorted(lines):
        graph[_cell(start)].append((start, end))
        graph[_cell(end)].append((end, start))

    def adjacent(point):
        for cell in _neighbors(_cell(point)):
            for start, end in graph.get(cell, ()):
                if dist(start, point) <= JOIN:
                    yield end

    trails = set()
    for tip, base in sorted(heads):
        # Some CAD exports end the shaft at the tip, others at the base of the head.
        shafts = {
            end for origin in (tip, base) for end in adjacent(origin)
            if dist(tip, end) > dist(tip, base) + 1 and _cosine(tip, base, end) >= .96
        }
        for end in shafts:
            queue = [(end, tip, 1)]
            seen = {tip}
            while queue and len(seen) < 80:
                tail, previous, depth = queue.pop()
                if tail in seen or not 6 <= dist(tip, tail) <= MAX_LEADER:
                    continue
                seen.add(tail)
                trails.add((tail, tip))
                if depth < 3:
                    queue.extend((nxt, tail, depth + 1) for nxt in adjacent(tail)
                                 if nxt not in seen and _cosine(tail, previous, nxt) <= .4)
    return sorted(trails), sorted(lines)


def _edge_gap(point, rect):
    x, y = point
    x0, y0, x1, y1 = rect
    if y0 + .2 * (y1-y0) <= y <= y1 - .2 * (y1-y0):
        if x0 - 10 <= x < x0 + 1 or x1 - 1 < x <= x1 + 10:
            return min(abs(x-x0), abs(x-x1))
    if x0 + .2 * (x1-x0) <= x <= x1 - .2 * (x1-x0):
        if y0 - 10 <= y < y0 + 1 or y1 - 1 < y <= y1 + 10:
            return min(abs(y-y0), abs(y-y1))
    return None


class LeaderIndex:
    def __init__(self, geometry):
        self.trails, self.lines = geometry
        self._lookups = {}

    def for_rect(self, rect):
        rect = tuple(rect)
        if rect not in self._lookups:
            tips = []
            for tail, tip in self.trails:
                if _edge_gap(tail, rect) is not None and not any(dist(tip, t) <= 2 for t in tips):
                    tips.append(tip)
            self._lookups[rect] = tips
        return self._lookups[rect]

    def possible(self, rect):
        # A line leaving the text box without a traceable head is review evidence only.
        x0, y0, x1, y1 = rect
        return any(
            _edge_gap(start, rect) is not None and not (x0-10 <= end[0] <= x1+10 and y0-10 <= end[1] <= y1+10)
            for a, b in self.lines for start, end in ((a, b), (b, a))
        )


def load(path, page):
    return LeaderIndex(isolated.invoke("app.core.leaders:_leader_geometry", str(path), page))
