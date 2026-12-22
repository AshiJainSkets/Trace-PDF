# 15 December 2026: Dynamic Fill leaves islands (desks) out of a room, a sheet index can have more than two parts, and
# Save PDF writes clouds and callouts as they look on screen.
import pymupdf as fitz
import pytest

from app.core import aec, takeoff


def _office(path):
    d = fitz.open()
    p = d.new_page(width=600, height=400)
    p.draw_rect(fitz.Rect(50, 50, 550, 300), width=2)
    for x in (100, 250, 400):
        p.draw_rect(fitz.Rect(x, 120, x + 60, 200), width=1)   # desks, free inside the room
    p.draw_line((300, 250), (360, 250), width=1)                # a stray line: not an island
    d.save(path)
    return {"page": 0, "width": 600, "height": 400}


def test_fill_cuts_out_desks_but_not_stray_lines(tmp_path):
    info = _office(str(tmp_path / "office.pdf"))
    shape = aec._dynamic_fill(str(tmp_path / "office.pdf"), 0, 600, 400, [70, 280], 2.0, True)
    assert len(shape["holes"]) == 3
    assert isinstance(aec._dynamic_fill(str(tmp_path / "office.pdf"), 0, 600, 400, [70, 280], 2.0), list)   # old callers
    boxes = aec._fill_area(str(tmp_path / "office.pdf"), 0, 600, 400, [20, 20, 580, 380], 2.0)
    assert len(boxes) == 4 and len(boxes[0]["holes"]) == 3 and not boxes[1]["holes"]


def test_area_less_its_holes():
    item = takeoff.Measurement(id="a", page=0, name="Office", kind="area", points=[(0, 0), (100, 0), (100, 50), (0, 50)],
                               holes=[[(10, 10), (20, 10), (20, 20), (10, 20)]])
    area, perimeter = takeoff._shape(item)
    assert area == pytest.approx(5000 - 100) and perimeter == pytest.approx(300 + 40)


def test_label_point_avoids_holes():
    room = [(0, 0), (100, 0), (100, 40), (0, 40)]
    desk = [(40, 0), (60, 0), (60, 40), (40, 40)]   # through the middle
    x, y = aec.label_point(room, [desk])
    assert not 40 <= x <= 60
    assert aec.label_point(room) == (50, 20)


def test_sheet_index_excel_has_a_column_per_part(tmp_path):
    from openpyxl import load_workbook
    index = [{"page": 0, "parts": ["A-101", "PLAN", "REV C"], "number": "A-101", "title": "PLAN - REV C", "revision": "C"}]
    target = aec.sheet_index_xlsx(index, tmp_path / "i.xlsx")
    rows = [[c.value for c in r] for r in load_workbook(target).active.iter_rows()]
    assert rows[0] == ["Page", "Page label", "Part 1", "Part 2", "Part 3", "Revision", "Entry"]
    assert rows[1][2:] == ["A-101", "PLAN", "REV C", "C", "A-101 - PLAN - REV C"]


def test_export_draws_cloud_and_callout(tmp_path):
    src = tmp_path / "s.pdf"
    d = fitz.open()
    d.new_page(width=400, height=300)
    d.save(src)
    base = {"page": 0, "status": "Open", "author": "", "scale_id": None}
    items = [{**base, "id": "c", "kind": "cloud", "name": "Cloud", "points": [[50, 50], [150, 120]]},
             {**base, "id": "l", "kind": "leader", "name": "see", "points": [[250, 60], [280, 90], [200, 150]]}]
    out = aec._export_pdf(str(src), str(tmp_path / "o.pdf"), items, {})
    with fitz.open(out) as d:
        cloud, callout = list(d[0].annots())
        assert "/BE<</S/C" in d.xref_object(cloud.xref, compressed=True)
        assert d.xref_stream(int(d.xref_get_key(cloud.xref, "AP/N")[1].split()[0])).count(b" c\n") >= 10
        obj = d.xref_object(callout.xref, compressed=True)
        assert "/CL[" in obj and "FreeTextCallout" in obj
        pix = d[0].get_pixmap()
        assert pix.pixel(265, 75)[1] < 120   # on the callout's line, half way from the text to the bend
