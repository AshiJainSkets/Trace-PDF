# AJ#: Guard against false verdicts when a label moves or its arrow points to another room.
import pymupdf as fitz
import pytest

from .helpers import draw, process


def _sheet(path, labels, *, marked=False):
    with fitz.open() as doc:
        page = doc.new_page(width=800, height=560)
        draw(page, tag1=None, line=False)
        for x, name in ((110, "Room A"), (295, "Room B")):
            page.draw_rect(fitz.Rect(x, 377, x+145, 450), width=1.2)
            page.insert_text((x+12, 424), name, fontsize=15)
        for value, x, tip_x in labels:
            page.insert_text((x, 350), value, fontsize=10)
            shaft = page.new_shape()
            shaft.draw_line((x+17, 353), (tip_x, 377))
            shaft.finish(width=.65)
            shaft.commit()
            dx, dy = x+17-tip_x, -24
            length = (dx*dx+dy*dy)**.5
            ux, uy = dx/length, dy/length
            head = page.new_shape()
            head.draw_polyline([(tip_x, 377), (tip_x+7*ux-2*uy, 377+7*uy+2*ux),
                                (tip_x+7*ux+2*uy, 377+7*uy-2*ux), (tip_x, 377)])
            head.finish(width=.25, fill=(0, 0, 0))
            head.commit()
        if marked:
            page.add_freetext_annot(fitz.Rect(146, 337, 195, 354), "MT-201", fontsize=10)
        doc.save(path)


@pytest.mark.parametrize(("labels", "expected", "box_change"), [
    ([("MT-201", 223, 175)], "GREEN", "MODIFIED"),
    ([("MT-201", 150, 365), ("SF-206", 286, 175)], "RED", "UNCLASSIFIED"),
    ([("SF-206", 150, 365), ("MT-201", 286, 175)], "GREEN", "MODIFIED"),
    ([("MT-201", 150, 365)], "YELLOW", "UNCLASSIFIED"),
    ([("MT-201", 223, 175), ("SF-206", 286, 175)], "YELLOW", "UNCLASSIFIED"),
])
def test_tag_follows_arrow_to_the_verified_room(tmp_path, labels, expected, box_change):
    marked, revised = tmp_path / "marked.pdf", tmp_path / "revised.pdf"
    _sheet(marked, [("SF-206", 150, 175)], marked=True)
    _sheet(revised, labels)
    _, requests = process(marked, revised)
    req, = requests
    assert req.status == expected, (req.reason, req.evidence, req.findings)
    assert req.findings["leader_marked_tip"] == pytest.approx([175, 377])
    assert req.requested_change == "MODIFIED"
    assert req.drawing_change == box_change


@pytest.mark.parametrize(("tip_x", "expected"), [(205, "GREEN"), (365, "YELLOW")])
def test_tag_at_the_spot_with_a_redrawn_arrow(tmp_path, tip_x, expected):
    # The requested tag is printed where the client asked. Its arrow moved 30 pt inside the same room (a redrawn panel): GREEN.
    # Moved 190 pt into the next room: it may describe another room, so it stays YELLOW.
    marked, revised = tmp_path / "marked.pdf", tmp_path / "revised.pdf"
    _sheet(marked, [("SF-206", 150, 175)], marked=True)
    _sheet(revised, [("MT-201", 150, tip_x)])
    _, requests = process(marked, revised)
    req, = requests
    assert req.status == expected, (req.reason, req.evidence, req.findings)
    if expected == "GREEN":
        assert req.findings["leader_shift_pt"] == pytest.approx(30, abs=4)
