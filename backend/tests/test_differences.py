"""Sheet-wide differences (core/differences.py): every place where the two clean drawings differ is one difference, also where
nobody made a comment. Team feedback point 2 (4 December 2026): blank tags and graphic changes were missed."""
import pymupdf as fitz
import pytest

from app.comparison import PairContext
from app.core import differences
from .helpers import W, H, draw

SPOT = fitz.Rect(470, 380, 740, 470)   # blank in the base drawing of helpers.draw; every edit below is drawn here


def blank_tag(page):
    """An empty hexagon tag with a leader and a dot, like the new tag on JHC sheet A-202.0 (no text in it)."""
    cx, cy, r = 640, 410, 9
    corners = ((-1, 0), (-0.5, -0.87), (0.5, -0.87), (1, 0), (0.5, 0.87), (-0.5, 0.87), (-1, 0))
    page.draw_polyline([fitz.Point(cx + r * x, cy + r * y) for x, y in corners], width=0.6)
    page.draw_line(fitz.Point(cx - r, cy), fitz.Point(560, 440), width=0.4)
    page.draw_circle(fitz.Point(560, 440), 1.5, fill=(0, 0, 0), width=0)


def line(y, width=0.8, dashes=None):
    return lambda page: page.draw_line(fitz.Point(480, y), fitz.Point(720, y), width=width, dashes=dashes)


EDITS = {   # name: (drawn on the old sheet, drawn on the new sheet, expected kind)
    "blank tag added": (None, blank_tag, "added"),
    "symbol removed": (blank_tag, None, "removed"),
    "line moved 3 pt": (line(450.5), line(453.5), "changed"),
    "solid line made dashed": (line(450.5), line(450.5, dashes="[6 6] 0"), "removed"),
    "line made heavier": (line(450.5, width=0.24), line(450.5, width=0.6), "added"),
}


def sheet(path, edit=None, size=(W, H), border=False, **shift):
    doc = fitz.open()
    page = doc.new_page(width=size[0], height=size[1])
    draw(page, **shift)
    if edit:
        edit(page)
    if border:
        page.draw_rect(page.rect, width=1.0)   # a line drawn exactly on the page edge
    doc.save(str(path))
    return str(path)


def context(tmp_path, old_edit=None, new_edit=None, old=None, new=None):
    return PairContext(sheet(tmp_path / "old.pdf", old_edit, **(old or {})), sheet(tmp_path / "new.pdf", new_edit, **(new or {})), 0, 0, None)


@pytest.mark.parametrize("name", EDITS)
def test_each_graphic_change_is_one_difference(tmp_path, name):
    old_edit, new_edit, kind = EDITS[name]
    found = differences.for_pair(context(tmp_path, old_edit, new_edit))
    assert len(found) == 1, found
    d = found[0]
    assert d["kind"] == kind and fitz.Rect(d["rect"]).intersects(SPOT)
    assert differences.summary(d) == f"{differences.KINDS[kind]}: lines or shapes only, no text changed"


def test_identical_sheets_have_no_differences(tmp_path):
    assert differences.for_pair(context(tmp_path)) == []


def test_text_changed_in_place_is_found(tmp_path):
    """6454 -> 6619 (JHC sheet 2): the new digits keep almost the same ink, so the word comparison has to catch it."""
    text = lambda value: lambda page: page.insert_text(fitz.Point(600, 420), value, fontsize=8)
    found = differences.for_pair(context(tmp_path, text("6454"), text("6619")))
    assert len(found) == 1, found
    assert found[0]["text_added"] == ["6619"] and found[0]["text_removed"] == ["6454"]
    assert "text added 6619" in differences.summary(found[0]) and "text removed 6454" in differences.summary(found[0])


@pytest.mark.parametrize("dx, dy", [(0.5, 0.5), (3.37, -2.81), (12, 7)])
def test_a_moved_sheet_is_not_a_difference(tmp_path, dx, dy):
    """The whole drawing moved on the paper (another export or plot origin): the drawing itself did not change."""
    assert differences.for_pair(context(tmp_path, new={"dx": dx, "dy": dy})) == []
    found = differences.for_pair(context(tmp_path, None, blank_tag, new={"dx": dx, "dy": dy}))
    assert [d["kind"] for d in found] == ["added"]


def test_the_page_edge_strip_is_not_compared(tmp_path, monkeypatch):
    """Markup 01 (3370.32 x 2384.16 pt) vs Update 01 (3370 x 2384 pt): a line on the page edge falls half off the page,
    so its ink depends on the page size to a fraction of a point. Without the edge strip it became one long false cloud."""
    ctx = context(tmp_path, old={"size": (W + 0.32, H + 0.16), "border": True}, new={"border": True})
    monkeypatch.setattr(differences, "EDGE", 0)
    assert differences.for_pair(ctx), "this page pair no longer shows the edge effect, so the test proves nothing"
    monkeypatch.undo()
    assert differences.for_pair(ctx) == []


def test_summary_names_moved_words():
    """A word in both lists of one difference is printed in both drawings, only somewhere else: it moved."""
    d = {"kind": "changed", "text_added": ["OFFICE", "35.0"], "text_removed": ["OFFICE", "30.0"]}
    assert differences.summary(d) == "Changed: text added 35.0; text removed 30.0; text moved OFFICE"
    assert differences.summary({"kind": "added", "text_added": [], "text_removed": []}) == "Added: lines or shapes only, no text changed"


def test_ids_and_marked_page_area(tmp_path):
    found = differences.number(differences.for_pair(context(tmp_path, None, blank_tag, new={"dx": 12, "dy": 7}), pair_index=0))
    d = found[0]
    assert d["id"] == "D001" and d["pair"] == 0 and d["marked_page"] == d["updated_page"] == 0
    assert d["marked_rect"] == pytest.approx([v - s for v, s in zip(d["rect"], (12, 7, 12, 7))], abs=0.6)
    assert differences.overlaps(d, SPOT) and not differences.overlaps(d, [40, 40, 60, 60])


def view(dx=0, extra=False):
    """A small drawing view (frame, panels, hatching) with its title, drawn dx pt to the side; extra adds one new line inside."""
    def draw_view(page):
        P = lambda x, y: fitz.Point(x + dx, y)
        page.draw_rect(fitz.Rect(P(490, 360), P(720, 440)), width=1.0)
        for x in (540, 590, 640, 690):
            page.draw_line(P(x, 360), P(x, 440), width=0.6)
        for i in range(8):
            page.draw_line(P(495 + 5 * i, 435), P(515 + 5 * i, 365), width=0.3)
        page.insert_text(P(490, 458), "ELEVATION D", fontsize=8)
        page.insert_text(P(490, 467), "1 : 25", fontsize=6)
        if extra:
            page.draw_line(P(600, 400), P(630, 400), width=0.8)
    return draw_view


def test_a_moved_view_keeps_only_its_real_change(tmp_path):
    """7 December 2026 (the user's sample sheet): a view and its title moved on the sheet. Only the line that is really new
    in it is a difference, not the whole view, and the title that moved with it is none."""
    assert differences.for_pair(context(tmp_path, view(), view(dx=-8))) == []
    found = differences.for_pair(context(tmp_path, view(), view(dx=-8, extra=True)))
    assert [d["kind"] for d in found] == ["added"], found
    assert fitz.Rect(found[0]["rect"]).intersects(fitz.Rect(592, 398, 622, 402)) and fitz.Rect(found[0]["rect"]).width < 40


def test_a_large_change_is_clouded_in_parts(tmp_path):
    """Two long new lines that cross: one difference, but its clouds follow the lines instead of one box over the corner."""
    cross = lambda page: (page.draw_line(fitz.Point(480, 455), fitz.Point(740, 455), width=0.8),
                          page.draw_line(fitz.Point(700, 385), fitz.Point(700, 468), width=0.8))
    found = differences.for_pair(context(tmp_path, None, cross))
    assert len(found) == 1, found
    pieces = differences.clouds(found[0])
    area = lambda r: (r[2] - r[0]) * (r[3] - r[1])
    assert len(pieces) >= 2 and sum(map(area, pieces)) < 0.3 * area(found[0]["rect"]), pieces
    assert differences.clouds({"rect": [1, 2, 3, 4], "marked_rect": [0, 1, 2, 3]}, marked=True) == [[0, 1, 2, 3]]   # older jobs


def test_scattered_specks_are_no_difference():
    """Hatch lines and logo edges drawn a little differently leave 1-5 px specks; a new stroke is one connected piece."""
    import numpy as np
    specks = np.zeros((60, 60), bool)
    specks[10:13, 10] = specks[20, 30:33] = specks[40:43, 25] = True   # 3 px each, within the merge distance of each other
    assert differences.group(specks, np.zeros_like(specks)) == []
    specks[50, 10:20] = True   # one 10 px stroke among them
    assert len(differences.group(specks, np.zeros_like(specks))) == 1


def test_older_comparisons_are_found_again():
    """A job without differences, or with ones found by an older engine version, is found again once when opened."""
    assert differences.outdated({}) and differences.outdated({"differences": []})
    assert differences.outdated({"differences": [], "differences_version": differences.VERSION - 1})
    assert not differences.outdated({"differences": [], "differences_version": differences.VERSION})
