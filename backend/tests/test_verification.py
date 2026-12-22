# Done-correctly cases must come out Verified resolved (GREEN); the same request NOT done must not.
import math

import pymupdf as fitz
import pytest

from .helpers import DBL_Y, H, W, draw, find, make_marked, make_updated, process

ARC_C, ARC_R = (600, 200), 30


def _arc(page):
    # an arc exported the way CAD does it: many short straight pieces
    pts = [(ARC_C[0] + ARC_R * math.cos(math.radians(a)), ARC_C[1] + ARC_R * math.sin(math.radians(a))) for a in range(180, 361, 6)]
    for a, b in zip(pts, pts[1:]):
        page.draw_line(a, b, width=1.0)


def _sheet(path, arc=True, tag=True, note=None, tick=False):
    d = fitz.open()
    p = d.new_page(width=W, height=H)
    draw(p, tag1="SF-206" if tag else None)
    if arc:
        _arc(p)
    if note:
        p.add_freetext_annot(fitz.Rect(570, 170, 630, 190), note, fontsize=8)
    if tick:
        p.add_ink_annot([[(150, 342), (156, 350), (172, 326)]])
    d.save(str(path))


@pytest.mark.parametrize(("removed", "green"), [(True, True), (False, False)])
def test_remove_curve_instruction(tmp_path, removed, green):
    marked, updated = tmp_path / "m.pdf", tmp_path / "u.pdf"
    _sheet(marked, note="Remove this curve here")
    _sheet(updated, arc=not removed)
    _, reqs = process(marked, updated)
    req = find(reqs, "curve")
    assert (req.status == "GREEN") == green, (req.status, req.reason, req.evidence, req.findings)


@pytest.mark.parametrize(("kept", "expected"), [(True, "GREEN"), (False, "YELLOW")])
def test_tick_keeps_the_ticked_tag(tmp_path, kept, expected):
    marked, updated = tmp_path / "m.pdf", tmp_path / "u.pdf"
    _sheet(marked, arc=False, tick=True)
    _sheet(updated, arc=False, tag=kept)
    _, reqs = process(marked, updated)
    req = find(reqs, kind="approval")
    assert req.status == expected, (req.reason, req.evidence, req.findings)


def test_x_over_a_double_line_that_was_removed(tmp_path):
    marked, updated = tmp_path / "m.pdf", tmp_path / "u.pdf"
    make_marked(marked)
    make_updated(updated, double=False)
    _, reqs = process(marked, updated)
    xs = [r for r in reqs if r.kind == "object_remove" and abs((r.target_rect[1] + r.target_rect[3]) / 2 - sum(DBL_Y) / 2) < 10]
    assert xs and xs[0].status == "GREEN", [(r.status, r.reason, r.findings) for r in xs]
