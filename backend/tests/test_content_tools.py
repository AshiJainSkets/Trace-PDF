"""Review & Takeoff › Content: drawing symbols (vector PDF export), Erase Content and Snapshot, on sheets rotated
0/90/180/270 degrees. Every sheet is built to LOOK the same, so each result must look the same on all four.
Set CONTENT_TOOLS_OUT to a folder to keep the rendered pictures."""
import os
from pathlib import Path

import numpy as np
import pymupdf
import pytest

from app.core import aec, symbols, takeoff

ROTATIONS = (0, 90, 180, 270)
ERASE = (130, 375, 400, 470)      # covers "ERASE ME", a small square and the middle of four vertical lines
SOURCE = (40, 40, 260, 130)       # the black square and the start of the blue line
TARGET = (420, 430, 640, 520)     # where the snapshot is pasted


def _sheets(path):
    """Four pages that look identical (792 x 612 visible) but are stored with /Rotate 0, 90, 180 and 270."""
    with pymupdf.open() as doc:
        for rotation in ROTATIONS:
            page = doc.new_page(width=612 if rotation % 180 else 792, height=792 if rotation % 180 else 612)
            page.set_rotation(rotation)
            m = page.derotation_matrix
            v = lambda x, y: pymupdf.Point(x, y) * m
            box = lambda x0, y0, x1, y1: pymupdf.Rect(v(x0, y0), v(x1, y1)).normalize()
            page.draw_rect(box(50, 50, 110, 110), color=(0, 0, 0), fill=(0, 0, 0))
            page.draw_line(v(150, 60), v(700, 60), color=(0, 0, 1), width=4)
            for i in range(10):
                page.draw_line(v(60 + 60 * i, 150), v(60 + 60 * i, 560), color=(0, 0, 0), width=1)
            page.draw_rect(box(300, 420, 340, 450), color=(0, .5, 0), width=2)
            page.draw_circle(v(500, 300), 40, color=(1, 0, 0), fill=(1, 0, 0))
            page.insert_text(v(150, 410), "ERASE ME", fontsize=20, rotate=rotation)
            page.insert_text(v(150, 545), "KEEP ME", fontsize=20, rotate=rotation)
        doc.save(path)
    return path


def _render(page, scale=1, clip=None, annots=True):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip, annots=annots, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).astype(int)


def _differs(a, b):
    """Share of pixels that differ clearly between two same-sized pictures."""
    assert a.shape == b.shape
    return float((np.abs(a - b).max(axis=2) > 60).mean())


def _keep(name, page, **kw):
    folder = os.environ.get("CONTENT_TOOLS_OUT")
    if folder:
        page.get_pixmap(matrix=pymupdf.Matrix(2, 2), **kw).save(str(Path(folder) / name))


def _visible_words(page):
    rotate = page.rotation_matrix
    return [((pymupdf.Rect(w[:4]) * rotate), w[4]) for w in page.get_text("words")]


@pytest.fixture()
def job(tmp_path):
    folder = tmp_path / "job"
    folder.mkdir()
    path = _sheets(folder / "takeoff.pdf")
    with pymupdf.open(path) as doc:
        first = _render(doc[0])
        for page in doc:   # the fixture itself: all four sheets look the same
            assert _differs(_render(page), first) < .004, page.rotation
    return {"id": "test", "path": str(path), "pages": [{"page": i, "width": 792, "height": 612} for i in range(4)], "page_edits": 0}


def test_erase_region_on_every_rotation(job):
    with pymupdf.open(job["path"]) as doc:
        before = [_render(page) for page in doc]
    result = aec.erase_region(job, [0, 1, 2, 3], ERASE)
    assert result["erased"] == 4 and result["page_edits"] == 1 and result["path"].endswith("takeoff~1.pdf")
    x0, y0, x1, y1 = ERASE
    with pymupdf.open(result["path"]) as doc:
        for page, old in zip(doc, before):
            new = _render(page)
            _keep(f"erased_{page.rotation}.png", page)
            assert new[y0 + 2:y1 - 2, x0 + 2:x1 - 2].min() >= 250, page.rotation        # nothing left inside the box
            outside = np.ones(new.shape[:2], bool)
            outside[y0 - 2:y1 + 2, x0 - 2:x1 + 2] = False
            assert (np.abs(new - old).max(axis=2)[outside] > 60).mean() < .0005, page.rotation   # the rest is untouched
            for rows in (slice(300, 370), slice(480, 540)):                              # cut lines continue above and below
                assert new[rows, 178:183].min(axis=(1, 2)).max() < 200, page.rotation
            words = " ".join(word for _, word in _visible_words(page))
            assert "ERASE" not in words and "KEEP" in words, words                      # the text is really gone
            covered = [d for d in page.get_drawings() if d.get("fill") != (1.0, 1.0, 1.0) and (d["rect"] * page.rotation_matrix) in pymupdf.Rect(ERASE)]
            assert not covered, covered                                                 # the square inside is deleted (only the white cover is there)
    with pytest.raises(ValueError):
        aec.erase_region(job, [0], (900, 700, 950, 750))   # outside the page


TILTED = [(130, 385), (300, 370), (305, 430), (135, 445)]   # a tilted box over "ERASE ME" (14 December 2026)


def test_erase_tilted_shape_on_every_rotation(job):
    result = aec.erase_region(job, [0, 1, 2, 3], None, None, TILTED)
    assert result["erased"] == 4
    with pymupdf.open(result["path"]) as doc:
        for page in doc:
            new = _render(page)
            _keep(f"erased_shape_{page.rotation}.png", page)
            words = " ".join(word for _, word in _visible_words(page))
            assert "ERASE" not in words and "KEEP" in words, words        # the text inside the shape is really gone
            assert new[395:405, 298:303].min() >= 250, page.rotation      # the line at x = 300 is gone inside the shape
            assert new[437:443, 299:302].min() < 120, page.rotation       # ...and kept just below it (inside the box around it)
            assert new[372:378, 178:183].min() < 120, page.rotation       # the line at x = 180 above the shape is kept


def test_shape_strips_stay_inside():
    strips = aec.shape_strips([(0, 0), (100, 50), (0, 100)], 1)
    assert strips and all(aec.inside_shape(((x0 + x1) / 2, (y0 + y1) / 2), [(0, 0), (100, 50), (0, 100)]) for x0, y0, x1, y1 in strips)
    assert all(x1 <= 100 * min(y0, 100 - y1) / 50 + 1e-3 for x0, y0, x1, y1 in strips)   # never past the slanted edges


def test_erase_this_page_only_keeps_the_others(job):
    result = aec.erase_region(job, [2], ERASE)
    with pymupdf.open(result["path"]) as doc:
        texts = ["ERASE" in page.get_text() for page in doc]
    assert texts == [True, True, False, True]


def test_snapshot_copies_the_box_upright(job):
    for page_number in range(4):
        snap_id = aec.make_snapshot(job, page_number, SOURCE)
        file = aec.snapshot_file(job["path"], snap_id)
        with pymupdf.open(job["path"]) as doc, pymupdf.open(file) as snap:
            page = snap[0]
            assert (round(page.rect.width), round(page.rect.height), page.rotation) == (220, 90, 0)
            expected = _render(doc[page_number], 2, clip=pymupdf.Rect(SOURCE), annots=False)
            got = _render(page, 2)
            _keep(f"snapshot_from_{doc[page_number].rotation}.png", page)
            assert _differs(got, expected) < .01, doc[page_number].rotation
            assert "ERASE" not in page.get_text() and "KEEP" not in page.get_text()   # no hidden text from outside the box
    with pytest.raises(ValueError):
        aec.snapshot_file(job["path"], "../../evil")


def test_snapshot_pasted_in_place_on_every_rotation(job, tmp_path):
    snap_id = aec.make_snapshot(job, 0, SOURCE)
    with pymupdf.open(aec.snapshot_file(job["path"], snap_id)) as snap:
        expected = _render(snap[0], 2)
    items = [{"id": f"s{p}", "page": p, "kind": "snapshot", "name": "Snapshot", "snapshot": snap_id,
              "points": [[TARGET[0], TARGET[1]], [TARGET[2], TARGET[3]]]} for p in range(4)]
    target = tmp_path / "pasted.pdf"
    aec._export_pdf(job["path"], str(target), items, {})
    with pymupdf.open(target) as doc:
        for page in doc:
            _keep(f"pasted_{page.rotation}.png", page)
            assert _differs(_render(page, 2, clip=pymupdf.Rect(TARGET)), expected) < .01, page.rotation
        forms = {x[0] for page in doc for x in page.get_xobjects()}
        content = [x for x in forms if "/XObject" not in _resources(doc, x)]
        assert len(content) == 1, (len(content), len(forms))   # each copy has a tiny form pointing to ONE shared drawing
    assert target.stat().st_size < Path(job["path"]).stat().st_size * 3


@pytest.mark.parametrize("angle", [30, 90, 235])
def test_turned_snapshot_exports_as_seen(job, tmp_path, angle):
    """7 December 2026: a snapshot turned `angle` degrees clockwise about its centre (Properties › Rotation or the
    round handle) exports turned the same way, on sheets of every /Rotate."""
    import cv2
    snap_id = aec.make_snapshot(job, 0, SOURCE)
    with pymupdf.open(aec.snapshot_file(job["path"], snap_id)) as snap:
        picture = _render(snap[0], 2).astype(np.uint8)
    canvas = np.full((612 * 2, 792 * 2, 3), 255, np.uint8)
    canvas[TARGET[1] * 2:TARGET[1] * 2 + picture.shape[0], TARGET[0] * 2:TARGET[0] * 2 + picture.shape[1]] = picture
    inside = np.zeros(canvas.shape[:2], np.uint8)
    inside[TARGET[1] * 2:TARGET[3] * 2, TARGET[0] * 2:TARGET[2] * 2] = 1
    turn = cv2.getRotationMatrix2D(((TARGET[0] + TARGET[2]), (TARGET[1] + TARGET[3])), -angle, 1)   # cv2: + is anticlockwise
    expected = cv2.warpAffine(canvas, turn, canvas.shape[1::-1], flags=cv2.INTER_NEAREST, borderValue=(255, 255, 255)).astype(int)
    inside = cv2.erode(cv2.warpAffine(inside, turn, canvas.shape[1::-1], flags=cv2.INTER_NEAREST), np.ones((7, 7), np.uint8)) > 0
    items = [{"id": f"s{p}", "page": p, "kind": "snapshot", "name": "Snapshot", "snapshot": snap_id, "angle": angle,
              "points": [[TARGET[0], TARGET[1]], [TARGET[2], TARGET[3]]]} for p in range(4)]
    target = tmp_path / "turned.pdf"
    aec._export_pdf(job["path"], str(target), items, {})
    with pymupdf.open(target) as doc:
        for page in doc:
            _keep(f"turned_{angle}_{page.rotation}.png", page)
            got = _render(page, 2)
            assert (np.abs(got - expected).max(axis=2)[inside] > 60).mean() < .02, page.rotation
    assert [round(c) for c in aec.box_corners([[0, 0], [20, 10]], 90)[0]] == [15, -5]   # top-left goes to the top right


def _resources(doc, xref):
    kind, value = doc.xref_get_key(xref, "Resources")
    return doc.xref_object(int(value.split()[0])) if kind == "xref" else value


def _red(picture):
    return (picture[:, :, 0] > 150) & (picture[:, :, 1] < 120) & (picture[:, :, 2] < 120)


def test_symbols_export_as_one_vector_stamp(job, tmp_path):
    items = []
    for p in range(4):
        items += [
            {"id": f"g{p}", "page": p, "kind": "symbol", "symbol": "grid", "name": "Grid bubble", "text": "B",
             "points": [[200, 250], [320, 274]], "style": {"color": "#e03131", "width": 1}},
            {"id": f"t{p}", "page": p, "kind": "symbol", "symbol": "grid", "name": "Grid bubble", "text": "C", "turn": 90,
             "points": [[640, 300], [664, 420]], "style": {"color": "#e03131", "width": 1}},
            {"id": f"h{p}", "page": p, "kind": "symbol", "symbol": "hextag", "name": "Hexagon tag", "text": "AB\n1234",
             "points": [[660, 440], [740, 500]], "style": {"color": "#e03131", "width": 1.5, "fill": "#1971c2", "opacity": .5}},
        ]
    target = tmp_path / "symbols.pdf"
    aec._export_pdf(job["path"], str(target), items, {})
    pictures = []
    with pymupdf.open(target) as doc:
        for page in doc:
            stamps = [a for a in page.annots() if a.type[1] == "Stamp"]
            assert len(stamps) == 3, page.rotation
            for annot in stamps:   # each stamp sits on its box as seen on screen
                visible = annot.rect * page.rotation_matrix
                box = next(i["points"] for i in items if i["page"] == page.number and i["name"] == annot.info["subject"]
                           and abs(i["points"][0][0] - visible.x0) < 1)
                assert abs(visible.x1 - box[1][0]) < 1 and abs(visible.y0 - box[0][1]) < 1 and abs(visible.y1 - box[1][1]) < 1
            _keep(f"symbols_{page.rotation}.png", page)
            picture = _render(page, 2)
            pictures.append(picture)
            grid = _red(picture[500:548, 400:640])
            assert grid[:, :48].sum() > 40 and grid[:, 220:].sum() > 20     # bubble on the left, thick end on the right
            assert grid[:, 60:200].sum() > 40                                  # the line
            turned = _red(picture[600:840, 1280:1328])
            assert turned[:48].sum() > 40 and turned[60:200].sum() > 40       # turned a quarter: the bubble is on top
            inside = picture[960, 1352]                                        # inside the hexagon, left of its text
            assert inside[2] > inside[0] + 40                                  # the blue fill shows through
        for picture in pictures[1:]:   # all rotations look the same
            assert _differs(picture, pictures[0]) < .004


def test_takeoff_accepts_the_new_fields():
    pages = [{"page": 0, "width": 792, "height": 612}]
    base = {"page": 0, "name": "x", "points": [[10, 10], [50, 40]]}
    form = takeoff.TakeoffSave(revision=0, scales=[], items=[
        {**base, "id": "a", "kind": "symbol", "symbol": "ielev", "text": "A101\n1", "turn": 270, "mirror": True},
        {**base, "id": "b", "kind": "snapshot", "snapshot": "0" * 32, "angle": 12.5}])
    _, items = takeoff.calculate(pages, form)
    assert items[0]["turn"] == 270 and items[1]["snapshot"] == "0" * 32 and items[1]["angle"] == 12.5
    for bad in ({**base, "id": "c", "kind": "snapshot"}, {**base, "id": "d", "kind": "snapshot", "snapshot": "../x"},
                {**base, "id": "e", "kind": "symbol", "turn": 45}, {**base, "id": "f", "kind": "snapshot", "snapshot": "0" * 32, "angle": 360}):
        with pytest.raises(ValueError):
            takeoff.calculate(pages, takeoff.TakeoffSave(revision=0, scales=[], items=[bad]))


@pytest.fixture()
def noted(tmp_path):
    """A sheet with drawn text and two text boxes made in another program (FreeText annotations, like Bluebeam's):
    one holds two lines, as the user's "1. SEE MARKUPS / 2. UPDATE DOORS ..." did."""
    folder = tmp_path / "noted"
    folder.mkdir()
    path = folder / "takeoff.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=792, height=612)
        page.insert_text((300, 120), "ABCDEFGH", fontsize=20)
        page.add_freetext_annot(pymupdf.Rect(50, 200, 500, 300), "1. SEE MARKUPS\n2. UPDATE DOORS", fontsize=14, text_color=(1, 0, 0))
        page.add_freetext_annot(pymupdf.Rect(50, 400, 300, 440), "KEEP THIS NOTE", fontsize=14)
        doc.save(path)
    return {"id": "noted", "path": str(path), "pages": [{"page": 0, "width": 792, "height": 612}], "page_edits": 0}


def test_erase_takes_only_the_boxed_line_of_a_text_box(noted):
    with pymupdf.open(noted["path"]) as doc:
        line = doc[0].search_for("1. SEE MARKUPS")[0]
        before = _render(doc[0], 2)
    box = (line.x0 - 2, line.y0, line.x1 + 2, line.y1 - 1)
    result = aec.erase_region(noted, [0], box, 0)
    with pymupdf.open(result["path"]) as doc:
        page = doc[0]
        text = page.get_text()
        assert "SEE" not in text and "2. UPDATE DOORS" in text and "KEEP THIS NOTE" in text, text
        assert [a.info["content"] for a in page.annots()] == ["KEEP THIS NOTE"]   # the boxed one became sheet content, the other stays a note
        after = _render(page, 2)
    outside = np.ones(after.shape[:2], bool)
    outside[int(box[1] * 2) - 2:int(box[3] * 2) + 2, int(box[0] * 2) - 2:int(box[2] * 2) + 2] = False
    assert (np.abs(after - before).max(axis=2)[outside] > 60).sum() == 0          # nothing outside the box changes


def test_erase_cuts_a_letter_exactly_at_the_edge(noted):
    with pymupdf.open(noted["path"]) as doc:
        before = _render(doc[0], 2)
        d = next(pymupdf.Rect(c[3]) for s in doc[0].get_texttrace() for c in s["chars"] if chr(c[0]) == "D")
    box = (290, 95, (d.x0 + d.x1) / 2, 130)   # ends in the middle of the D
    result = aec.erase_region(noted, [0], box, 0)
    with pymupdf.open(result["path"]) as doc:
        assert doc[0].get_text(clip=pymupdf.Rect(280, 90, 520, 135)).split() == ["DEFGH"]   # A B C removed, the cut D stays
        after = _render(doc[0], 2)
    outside = np.ones(after.shape[:2], bool)
    outside[int(box[1] * 2) - 1:int(box[3] * 2) + 2, int(box[0] * 2) - 1:int(box[2] * 2) + 2] = False
    assert (np.abs(after - before).max(axis=2)[outside] > 60).sum() == 0          # the right half of the D is still drawn
    assert after[int(box[1] * 2) + 2:int(box[3] * 2) - 2, int(box[0] * 2) + 2:int(box[2] * 2) - 2].min() >= 250


def test_snapshot_copies_a_text_box_made_in_another_program(noted):
    with pymupdf.open(noted["path"]) as doc:
        line = doc[0].search_for("1. SEE MARKUPS")[0]
    snap_id = aec.make_snapshot(noted, 0, (line.x0 - 2, line.y0, line.x1 + 2, line.y1 - 1))
    with pymupdf.open(aec.snapshot_file(noted["path"], snap_id)) as snap:
        assert snap[0].get_text().split() == ["1.", "SEE", "MARKUPS"]


def test_corresponding_place_on_pages_of_another_size():
    box = [57.386, 479.279, 143.207, 497.242]                        # near the bottom left of a letter page
    assert aec.corresponding_box(box, (612, 792), (612, 792)) == box  # the same size: exactly the same place
    other = aec.corresponding_box(box, (612, 792), (3024, 2160))     # a 42 x 30 in sheet: same distance from the bottom-left corner
    assert other[0] == box[0] and abs((2160 - other[3]) - (792 - box[3])) < 1e-9 and aec.box_fits(other, (3024, 2160))
    title = aec.corresponding_box([500, 700, 600, 780], (612, 792), (3024, 2160))   # near the bottom right: stays there
    assert abs((3024 - title[2]) - 12) < 1e-9 and abs((2160 - title[3]) - 12) < 1e-9
    assert not aec.box_fits(aec.corresponding_box([0, 0, 700, 500], (3024, 2160), (612, 792)), (612, 792))   # wider than the page


def test_symbol_geometry():
    assert symbols.size("grid", 90) == (24, 120)
    assert symbols.texts("A101\n1\n2", 5) == ["A101", "1", "2", "", ""]
    assert [symbols.place_count(k) for k in symbols.DESIGN] == [1, 1, 5, 1, 1, 1, 0]
    assert symbols.CONSTRUCTION[:2] == ["cutbox", "roundtop"] and len(symbols.CONSTRUCTION) == 8
    assert all(symbols.shapes(key, (0, 0, 40, 30), turn, mirror) for key in symbols.SYMBOLS for turn in symbols.TURNS for mirror in (0, 1))


def test_area_and_highlight_export_as_on_screen(job, tmp_path):
    """14 December 2026: an exported area lost its fill and its value, and a highlight became a red outline."""
    items, looks = [], {}
    for page in range(4):
        items += [{"id": f"a{page}", "page": page, "kind": "area", "name": "Area", "points": [[450, 200], [700, 200], [700, 400], [450, 400]],
                   "value": 30.0, "unit": "m²", "author": "", "comment": ""},
                  {"id": f"h{page}", "page": page, "kind": "highlight", "name": "Highlight", "points": [[60, 200], [140, 260]],
                   "author": "", "comment": ""}]
        looks[f"a{page}"] = {"color": "#1971c2", "fill": "#1971c2", "opacity": .22, "width": 1.5, "line": "solid", "font": 10, "text": "30.00 m²"}
        looks[f"h{page}"] = {"color": "#fab005", "fill": "#fab005", "opacity": .38, "width": 0, "line": "solid", "font": 10, "text": ""}
    target = tmp_path / "looks.pdf"
    aec._export_pdf(job["path"], str(target), items, {}, (), None, looks)
    with pymupdf.open(target) as doc:
        for page in doc:
            new = _render(page)
            _keep(f"looks_{page.rotation}.png", page)
            b, g, r = new[230, 620][::-1]
            assert b > r + 25 and b < 250, (page.rotation, new[230, 620])           # the area is filled blue, see-through
            assert new[296:304, 560:600].min() < 120, page.rotation                   # its value is written in the middle
            yellow = new[215, 100]
            assert yellow[0] > 200 and yellow[2] < 200, (page.rotation, yellow)       # the highlight is yellow...
            assert new[200, 95:105, 0].min() > 200, page.rotation                     # ...with no red outline
            types = sorted(a.type[1] for a in page.annots())
            assert types == ["Polygon", "Square"], types                              # still real markups for other viewers


def test_edit_text_on_every_rotation_keeps_annotations(job, tmp_path):
    """14 December 2026: Edit Text swaps the words of one line, in place, and leaves the PDF's own markups alone."""
    with pymupdf.open(job["path"]) as doc:
        for page in doc:
            page.add_rect_annot(pymupdf.Rect(140, 380, 300, 420) * page.derotation_matrix)   # a client markup over the line
        noted = tmp_path / "noted.pdf"
        doc.save(noted)
    edited = {**job, "path": str(noted)}
    for number in range(4):
        lines = aec.text_lines(edited, number)
        line = next(l for l in lines if l["text"] == "ERASE ME")
        assert abs(line["size"] - 20) < .5 and line["rect"][1] < 410 < line["rect"][3], line
        result = aec.replace_text(edited, number, line["rect"], "CHANGED 2")
        edited = {**edited, **result}
    with pymupdf.open(edited["path"]) as doc:
        for page in doc:
            _keep(f"edit_text_{page.rotation}.png", page)
            words = [(r, w) for r, w in _visible_words(page)]
            assert "ERASE" not in " ".join(w for _, w in words) and "KEEP" in " ".join(w for _, w in words)
            changed = next(r for r, w in words if w == "CHANGED")
            assert abs(changed.x0 - 150) < 2 and abs(changed.y1 - 410) < 6, (page.rotation, changed)   # same place, upright
            assert len(list(page.annots())) == 1, page.rotation                                      # the markup is still there
    with pytest.raises(ValueError, match="no longer there"):
        aec.replace_text(edited, 0, [600, 20, 700, 30], "x")
