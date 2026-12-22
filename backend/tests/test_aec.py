# A revised sheet is shifted as a whole (e.g. re-exported with other margins).
# Dynamic Fill, OCR, Batch Link, Batch Slip Sheet, packages, XFDF and PDF export on real generated PDFs.
import time

import pymupdf
import pytest

from app import db
from app.core import aec, takeoff


def _sheet(doc, number, shift=(0, 0), note=None, gap=False):
    page = doc.new_page(width=800, height=600)
    dx, dy = shift
    page.draw_rect(pymupdf.Rect(20 + dx, 20 + dy, 780 + dx, 580 + dy), width=1.2)
    if gap:  # room with a 3 pt door opening in the top wall
        page.draw_line((100 + dx, 100 + dy), (198 + dx, 100 + dy))
        page.draw_line((201 + dx, 100 + dy), (300 + dx, 100 + dy))
        page.draw_line((300 + dx, 100 + dy), (300 + dx, 250 + dy))
        page.draw_line((300 + dx, 250 + dy), (100 + dx, 250 + dy))
        page.draw_line((100 + dx, 250 + dy), (100 + dx, 100 + dy))
    else:
        page.draw_rect(pymupdf.Rect(100 + dx, 100 + dy, 300 + dx, 250 + dy), width=1)
    page.draw_line((400 + dx, 300 + dy), (700 + dx, 420 + dy))
    page.insert_text((640 + dx, 560 + dy), number, fontsize=16)
    if note:
        page.insert_text((420, 200), note, fontsize=10)
    return page


def _job(data, name="set.pdf"):
    job_id, path, pages = takeoff.open_drawing(data)
    job = {"id": job_id, "tool": "takeoff", "path": str(path), "name": name, "pages": pages, "revision": 0, "scales": [], "items": []}
    db.save_job(job_id, job)
    return job


def _item(kind, page, points, **extra):
    now = time.time()
    return {"id": f"{kind}-{page}-{len(points)}", "page": page, "kind": kind, "name": kind, "points": points, "status": "Open",
            "author": "tester", "comment": "", "created": now, "modified": now, **extra}


def test_dynamic_fill_finds_rooms_and_respects_gap_tolerance():
    with pymupdf.open() as doc:
        _sheet(doc, "A-101")
        _sheet(doc, "A-102", gap=True)
        job = _job(doc.tobytes())
    points = aec.dynamic_fill(job["path"], job["pages"][0], (200, 175), gap=2)
    area = takeoff._polygon([tuple(p) for p in points])[0]
    assert area == pytest.approx(200 * 150, rel=.03)
    with pytest.raises(ValueError, match="not enclosed"):
        aec.dynamic_fill(job["path"], job["pages"][1], (200, 175), gap=1)
    closed = aec.dynamic_fill(job["path"], job["pages"][1], (200, 175), gap=6)
    assert takeoff._polygon([tuple(p) for p in closed])[0] == pytest.approx(200 * 150, rel=.05)
    with pytest.raises(ValueError, match="on a line"):
        aec.dynamic_fill(job["path"], job["pages"][0], (100, 175), gap=2)


def test_sheet_index_batch_link_and_pdf_export(tmp_path):
    with pymupdf.open() as doc:
        _sheet(doc, "A-101", note="SEE DETAIL 3/A-501")
        _sheet(doc, "A-102")
        _sheet(doc, "A-501")
        job = _job(doc.tobytes())
    assert [entry["number"] for entry in aec.sheet_index(job)] == ["A-101", "A-102", "A-501"]
    assert aec.search(job, "detail")[0]["page"] == 0
    items = aec.batch_link(job)
    links = [item for item in items if item["kind"] == "link"]
    assert len(links) == 1 and links[0]["page"] == 0 and links[0]["link_page"] == 2
    assert len(aec.batch_link({**job, "items": items})) == len(items)  # re-running replaces, not duplicates
    scales, saved = takeoff.calculate(job["pages"], takeoff.TakeoffSave(revision=0, scales=[], items=items + [
        _item("cloud", 1, [[50, 50], [150, 120]]), _item("label", 1, [[60, 300]])]))
    out = aec.export_pdf({**job, "items": saved}, tmp_path / "out.pdf")
    with pymupdf.open(out) as result:
        assert len(list(result[0].get_links())) == 1 and result[0].get_links()[0]["page"] == 2
        assert len(list(result[1].annots())) == 2


def test_ocr_reads_a_scanned_sheet():
    if not aec.ocr_available():
        pytest.skip("RapidOCR not installed")
    with pymupdf.open() as text_doc:
        page = text_doc.new_page(width=800, height=600)
        page.insert_text((80, 300), "LOBBY  ROOM 104", fontsize=40)
        image = page.get_pixmap(dpi=150).tobytes("png")
    with pymupdf.open() as doc:
        doc.new_page(width=800, height=600).insert_image(pymupdf.Rect(0, 0, 800, 600), stream=image)
        job = _job(doc.tobytes(), "scan.pdf")
    words = aec.page_text(job, 0)
    assert words and all(word[5] == "ocr" for word in words)
    hit = aec.search(job, "lobby")[0]
    assert 60 < hit["rect"][0] < 140 and 250 < hit["rect"][3] < 320


def test_slip_sheet_replaces_matched_sheet_and_moves_markups(tmp_path):
    with pymupdf.open() as doc:
        for number in ("A-101", "A-102"):
            _sheet(doc, number)
        job = _job(doc.tobytes())
    with pymupdf.open() as revised:
        _sheet(revised, "A-102", shift=(20, 10), note="REV B: STORE ENLARGED")   # a real change (16 Dec 2026: unchanged sheets stay)
        revised_path = tmp_path / "A-102 rev B.pdf"
        revised.save(revised_path)
    scale = {"id": "s", "name": "1:100", "page": 1, "ratio": 100}
    job["scales"], job["items"] = takeoff.calculate(job["pages"], takeoff.TakeoffSave(revision=0, scales=[scale], items=[
        _item("area", 1, [[100, 100], [300, 100], [300, 250], [100, 250]], scale_id="s"), _item("cloud", 0, [[10, 10], [50, 50]])]))
    result = aec.slip_sheet(job, revised_path)
    assert len(result["pages"]) == 3 and result["slip_log"][0]["pages"] == [2]
    moved = next(i for i in result["items"] if i["page"] == 1)
    assert moved["points"][0] == pytest.approx([120, 110], abs=1.5)
    kept = next(i for i in result["items"] if i["page"] == 2)
    assert list(kept["points"][0]) == [100, 100] and kept["scale_id"] != "s"
    scales, items = takeoff.calculate(result["pages"], takeoff.TakeoffSave(revision=0, scales=result["scales"], items=result["items"]))
    areas = {i["page"]: i["value"] for i in items if i["kind"] == "area"}
    expected = 200 * 150 * (100 * .0254 / 72) ** 2  # 37.34 m2; the moved copy carries the alignment's small scale error
    assert areas[2] == pytest.approx(expected) and areas[1] == pytest.approx(expected, rel=.01)
    with pymupdf.open(result["path"]) as out:
        assert "SUPERSEDED" in out[2].get_text() and "A-102" in out[1].get_text()
    assert open(job["path"], "rb").read()[:4] == b"%PDF"  # original set untouched


def test_packages_merge_and_xfdf_round_trip():
    with pymupdf.open() as doc:
        _sheet(doc, "A-101")
        doc[0].set_rotation(90)
        job = _job(doc.tobytes())
    mine = _item("rectangle", 0, [[50, 50], [150, 120]], replies=[{"id": "r1", "author": "a", "text": "Check", "created": 1}])
    job["items"] = [mine]
    theirs = {**mine, "status": "Resolved", "modified": mine["modified"] + 10, "replies": [{"id": "r2", "author": "b", "text": "Done", "created": 2}]}
    new = _item("polygon", 0, [[10, 10], [60, 10], [30, 40]])
    scales, items, summary = aec.merge(job, {"format": "tracepdf-markups/1", "items": [theirs, new], "scales": []})
    merged = {i["id"]: i for i in items}
    assert summary == {"added": 1, "updated": 1}
    assert merged[mine["id"]]["status"] == "Resolved" and [r["id"] for r in merged[mine["id"]]["replies"]] == ["r1", "r2"]
    with pytest.raises(ValueError):
        aec.merge(job, {"format": "other"})
    data = aec.export_xfdf({**job, "items": items})
    back = {i["id"]: i for i in aec.import_xfdf(job, data)}
    assert back[mine["id"]]["kind"] == "rectangle"
    assert [sorted(p) for p in back[new["id"]]["points"]] == [sorted(p) for p in new["points"]] or \
        all(abs(a - b) < .01 for p, q in zip(back[new["id"]]["points"], new["points"]) for a, b in zip(p, q))


def test_sheet_metadata_bookmarks_and_perimeter(tmp_path):
    with pymupdf.open() as doc:
        for number, title, rev in (("A-101", "GROUND FLOOR PLAN", "P02"), ("A-102", "FIRST FLOOR PLAN", "C1")):
            page = doc.new_page(width=800, height=600)
            page.draw_rect(pymupdf.Rect(100, 100, 300, 250))
            page.insert_text((470, 470), "DRAWING TITLE:", fontsize=8)
            page.insert_text((470, 490), title, fontsize=12)
            page.insert_text((470, 530), "REV", fontsize=8)
            page.insert_text((510, 530), rev, fontsize=10)
            page.insert_text((640, 560), number, fontsize=16)
        job = _job(doc.tobytes())
    index = aec.sheet_index(job)
    assert [(e["number"], e["title"], e["revision"]) for e in index] == [
        ("A-101", "GROUND FLOOR PLAN", "P02"), ("A-102", "FIRST FLOOR PLAN", "C1")]
    scale = {"id": "s", "name": "1:100", "page": 0, "ratio": 100}
    _, items = takeoff.calculate(job["pages"], takeoff.TakeoffSave(revision=0, scales=[scale], items=[
        _item("area", 0, [[100, 100], [300, 100], [300, 250], [100, 250]], scale_id="s")]))
    assert items[0]["perimeter"] == pytest.approx(700 * 100 * .0254 / 72)
    csv = takeoff.export_csv({**job, "scales": [], "items": items}, "metric").decode("utf-8-sig")
    assert "Perimeter" in csv.splitlines()[0] and "24.69" in csv
    out = aec.export_pdf({**job, "items": items}, tmp_path / "out.pdf")
    with pymupdf.open(out) as result:
        assert result.get_toc() == [[1, "A-101  GROUND FLOOR PLAN  (Rev P02)", 1], [1, "A-102  FIRST FLOOR PLAN  (Rev C1)", 2]]


def test_page_labels_from_title_block_regions(tmp_path):
    sheets = (("A-101", "GROUND FLOOR PLAN"), ("A-102", "FIRST FLOOR PLAN"), (None, None))
    with pymupdf.open() as doc:
        for number, title in sheets:
            page = doc.new_page(width=800, height=600)
            if number:
                page.insert_text((600, 540), number, fontsize=14)
                page.insert_text((470, 500), title, fontsize=11)
        job = _job(doc.tobytes())
    regions = [{"token": 1, "rect": [590, 520, 700, 550]}, {"token": 2, "rect": [460, 485, 700, 510]}]
    labels = aec.build_labels(job, "{OCR1} - {OCR2}", regions)
    assert labels == ["A-101 - GROUND FLOOR PLAN", "A-102 - FIRST FLOOR PLAN", "Page 3"]
    assert aec.build_labels(job, "{OCR2}", regions, pages=[1]) == ["FIRST FLOOR PLAN"]
    with pytest.raises(ValueError):
        aec.clean_labels(["one"], 3)
    out = aec.export_pdf({**job, "page_labels": labels[:2] + ["A-501 Details (rev B)"]}, tmp_path / "labelled.pdf")
    with pymupdf.open(out) as result:
        assert [page.get_label() for page in result] == labels[:2] + ["A-501 Details [rev B]"]
        assert result.get_toc()[0] == [1, "A-101 - GROUND FLOOR PLAN", 1]


def test_found_on_sample_testing(tmp_path):
    """Regressions from testing the Sample PDF folders (24 November 2026)."""
    with pymupdf.open() as doc:
        for number in ("A-101", "A-102", "A-103"):
            page = _sheet(doc, number)
            page.insert_text((150, 180), "STORE ROOM", fontsize=10)  # a room label right where people click
            page.insert_text((420, 480), "SECTION A-A", fontsize=10)
        job = _job(doc.tobytes())
    # Dynamic Fill: clicking on the room's own label works and the text does not cut the boundary
    points = aec.dynamic_fill(job["path"], job["pages"][0], (160, 177), gap=2)
    assert takeoff._polygon([tuple(p) for p in points])[0] == pytest.approx(200 * 150, rel=.03)
    # search: phrases across words, and spacing ignored (OCR often reads "OPENOFFICE")
    assert [h["page"] for h in aec.search(job, "section a-a")] == [0, 1, 2]
    assert [h["page"] for h in aec.search(job, "STOREROOM")] == [0, 1, 2]
    # Slip Sheet: a revised package of several sheets with short sheet numbers (A-102, A-103) is matched by number
    with pymupdf.open() as revised:
        _sheet(revised, "A-102", shift=(12, 8), note="REV B")
        _sheet(revised, "A-103", shift=(12, 8), note="REV B")
        revised.save(tmp_path / "package.pdf")
    assert aec.slip_sheet(job, tmp_path / "package.pdf")["slip_log"][-1]["pages"] == [2, 3]


def test_text_box_without_arrow_has_no_tip():
    from app.core.grouping import tip_of
    from app.models import Mark
    box = Mark(id="M1", page=0, kind="freetext", subtype="FreeText", color=[1, 0, 0], rect=[100, 100, 200, 120],
               vertices=[[[0.0, 0.0], [150.0, 120.0]]], text="Add print room here")
    assert tip_of(box) is None
    box.vertices = [[[300.0, 250.0], [150.0, 120.0]]]
    assert tip_of(box) == [300.0, 250.0]


def test_slip_sheet_old_sheet_placement(tmp_path):
    """Old sheets right after their new sheet, at the end, or removed; stamped or not. Links and labels follow the order."""
    with pymupdf.open() as doc:
        for number in ("A-101", "A-102", "A-103"):
            _sheet(doc, number)
        job = _job(doc.tobytes())
    with pymupdf.open() as revised:
        _sheet(revised, "A-102", shift=(20, 10), note="REV B")
        revised.save(tmp_path / "A-102 rev B.pdf")
    link = {**_item("link", 0, [[10, 10], [40, 20]]), "link_page": 2}      # A-101 -> A-103
    cloud = _item("cloud", 1, [[100, 100], [300, 250]])                    # on A-102
    job["items"], job["page_labels"] = [link, cloud], ["A-101", "A-102", "A-103"]
    stamped = lambda path: [("SUPERSEDED" in p.get_text()) for p in pymupdf.open(path)]
    after = aec.slip_sheet(job, tmp_path / "A-102 rev B.pdf", "after", stamp=True)
    assert stamped(after["path"]) == [False, False, True, False]           # A-101, new A-102, old A-102, A-103
    assert after["page_labels"] == ["A-101", "A-102", "SUPERSEDED - A-102", "A-103"]
    assert sorted(i["page"] for i in after["items"] if i["kind"] == "cloud") == [1, 2]
    assert next(i for i in after["items"] if i["kind"] == "link")["link_page"] == 3   # still points at A-103
    end = aec.slip_sheet(job, tmp_path / "A-102 rev B.pdf", "end", stamp=False)
    assert stamped(end["path"]) == [False, False, False, False] and end["page_labels"][3] == "OLD - A-102"
    gone = aec.slip_sheet(job, tmp_path / "A-102 rev B.pdf", "remove")
    assert len(gone["pages"]) == 3 and [i["page"] for i in gone["items"] if i["kind"] == "cloud"] == [1]
    assert next(i for i in gone["items"] if i["kind"] == "cloud")["points"][0] == pytest.approx([120, 110], abs=1.5)
    with pytest.raises(ValueError):
        aec.slip_sheet(job, tmp_path / "A-102 rev B.pdf", "sideways")


def test_slip_sheet_replaces_only_revised_sheets(tmp_path):
    """16 Dec 2026: a re-plotted package (every sheet 20/10 pt off) replaces only the sheets whose drawing changed; an
    unchanged sheet stays as it is, a sheet the set does not have is added in number order, and a package of only unchanged
    sheets replaces nothing."""
    with pymupdf.open() as doc:
        for number in ("A-101", "A-102", "A-103"):
            _sheet(doc, number)
        job = _job(doc.tobytes())
    with pymupdf.open() as revised:
        _sheet(revised, "A-101", shift=(20, 10))                    # unchanged
        _sheet(revised, "A-102", shift=(20, 10)).draw_line((120, 175), (320, 175))   # a new partition across the room
        _sheet(revised, "A-104", shift=(20, 10))                    # new to the set
        revised.save(tmp_path / "package.pdf")
        del revised[1:]
        revised.save(tmp_path / "same.pdf")
    result = aec.slip_sheet(job, tmp_path / "package.pdf", "end", stamp=True)
    assert result["replaced_numbers"] == ["A-102"] and result["unchanged"] == ["A-101"] and result["added_numbers"] == ["A-104"]
    assert len(result["pages"]) == 5   # A-101, new A-102, A-103, A-104, old A-102
    with pymupdf.open(result["path"]) as out, pymupdf.open(job["path"]) as old:
        assert [aec.sheet_number({**job, **result}, p) for p in range(4)] == ["A-101", "A-102", "A-103", "A-104"]
        assert out[0].get_pixmap(dpi=30).samples == old[0].get_pixmap(dpi=30).samples   # A-101 kept, not swapped
        assert "SUPERSEDED" in out[4].get_text()
    nothing = aec.slip_sheet(job, tmp_path / "same.pdf")
    assert nothing["nothing"] and nothing["unchanged"] == ["A-101"] and "path" not in nothing

def test_review_takeoff_page_limit(tmp_path, monkeypatch):
    """500 pages since 9 Dec 2026: opening refuses more, and Add / Copy Page and Slip Sheet (old sheets kept) cannot grow the
    drawing past it. Delete Page and Slip Sheet "remove" still work. The limit is shrunk to 3 here so the test stays fast."""
    assert takeoff.MAX_PAGES == 500
    monkeypatch.setattr(takeoff, "MAX_PAGES", 3)
    with pymupdf.open() as doc:
        for number in ("A-101", "A-102", "A-103", "A-104"):
            _sheet(doc, number)
        with pytest.raises(ValueError, match="has 4 pages; the limit is 3"):
            takeoff.open_drawing(doc.tobytes())
        doc.delete_page(3)
        job = _job(doc.tobytes())
    for action in ("add", "copy"):
        with pytest.raises(ValueError, match="up to 3 pages"):
            aec.edit_pages(job, action, 0)
    assert len(aec.edit_pages(job, "delete", 0)["pages"]) == 2
    with pymupdf.open() as revised:
        _sheet(revised, "A-102", shift=(20, 10), note="REV B")
        revised.save(tmp_path / "A-102 rev B.pdf")
    for kept in ("after", "end"):
        with pytest.raises(RuntimeError, match="would make 4 pages"):   # not a ValueError, so the batch is not read as "no match"
            aec.slip_sheet(job, tmp_path / "A-102 rev B.pdf", kept)
    assert len(aec.slip_sheet(job, tmp_path / "A-102 rev B.pdf", "remove")["pages"]) == 3


def test_merge_and_crop_pdfs(tmp_path):
    """File tab: Merge PDFs keeps every page in order with a bookmark per file; Crop pages takes visible coordinates,
    also on rotated pages and pages that already have a crop box."""
    paths = []
    for name, count, rotation in (("a", 2, 0), ("b", 1, 90)):
        doc = pymupdf.open()
        for _ in range(count):
            doc.new_page(width=842, height=595).set_rotation(rotation)
        doc.save(tmp_path / f"{name}.pdf")
        paths.append(tmp_path / f"{name}.pdf")
    merged = aec.merge_pdfs(paths, tmp_path / "merged.pdf")
    with pymupdf.open(merged) as doc:
        assert len(doc) == 3 and [entry[1:] for entry in doc.get_toc()] == [["a", 1], ["b", 3]]
    cropped = aec.crop_pdf(merged, tmp_path / "cropped.pdf", [0, 2], [10, 20, 300, 200])
    with pymupdf.open(cropped) as doc:
        assert [(round(doc[i].rect.width), round(doc[i].rect.height)) for i in range(3)] == [(290, 180), (842, 595), (290, 180)]
    again = aec.crop_pdf(cropped, tmp_path / "again.pdf", [0], [10, 10, 110, 60])
    with pymupdf.open(again) as doc:
        assert (round(doc[0].cropbox.x0), round(doc[0].cropbox.y0), round(doc[0].rect.width)) == (20, 30, 100)
    with pytest.raises(ValueError):
        aec.crop_pdf(merged, tmp_path / "none.pdf", [0], [900, 900, 950, 950])


def test_page_panel_add_copy_delete(tmp_path):
    """Right-click a page: Add New Page, Copy Page, Delete Page. Markups, scales, links and labels follow their pages and
    the exported PDF has the new page order."""
    with pymupdf.open() as doc:
        for number in ("A-101", "A-102", "A-103"):
            _sheet(doc, number)
        job = _job(doc.tobytes())
    scale = {"id": "s", "name": "1:100", "page": 1, "ratio": 100}
    job["scales"], job["items"] = takeoff.calculate(job["pages"], takeoff.TakeoffSave(revision=0, scales=[scale], items=[
        _item("area", 1, [[100, 100], [300, 100], [300, 250], [100, 250]], scale_id="s"),
        _item("link", 0, [[10, 10], [50, 50]], link_page=2), _item("link", 2, [[10, 10], [50, 50]], link_page=1)]))
    job["page_labels"] = ["A-101", "A-102", "A-103"]
    text = lambda path: [pymupdf.open(path)[i].get_text().strip()[-5:] for i in range(len(pymupdf.open(path)))]

    copied = {**job, **aec.edit_pages(job, "copy", 1)}
    assert text(copied["path"]) == ["A-101", "A-102", "A-102", "A-103"]
    assert copied["page_labels"] == ["A-101", "A-102", "A-102 (copy)", "A-103"]
    areas = sorted((i["page"], i["scale_id"] == "s") for i in copied["items"] if i["kind"] == "area")
    assert areas == [(1, True), (2, False)] and {s["page"] for s in copied["scales"]} == {1, 2}
    assert sorted((i["page"], i["link_page"]) for i in copied["items"] if i["kind"] == "link") == [(0, 3), (3, 1)]

    added = {**copied, **aec.edit_pages(copied, "add", 3)}
    assert len(added["pages"]) == 5 and text(added["path"])[4] == "" and added["page_labels"][4] == "New page"
    assert (added["pages"][4]["width"], added["pages"][4]["height"]) == (800, 600)

    deleted = {**added, **aec.edit_pages(added, "delete", 1)}
    assert text(deleted["path"]) == ["A-101", "A-102", "A-103", ""]
    assert [i["page"] for i in deleted["items"] if i["kind"] == "area"] == [1]
    assert [s["page"] for s in deleted["scales"]] == [1]
    # the link to the deleted sheet is gone, the other one now points one page earlier
    assert sorted((i["page"], i["link_page"]) for i in deleted["items"] if i["kind"] == "link") == [(0, 2)]
    takeoff.calculate(deleted["pages"], takeoff.TakeoffSave(revision=0, scales=deleted["scales"], items=deleted["items"]))
    out = aec.export_pdf(deleted, tmp_path / "saved.pdf")
    with pymupdf.open(out) as doc:
        assert len(doc) == 4 and doc[1].first_annot is not None and doc[3].get_label() == "New page"
    with pymupdf.open() as single:
        _sheet(single, "A-101")
        one = _job(single.tobytes())
    with pytest.raises(ValueError, match="only page"):
        aec.edit_pages(one, "delete", 0)


def test_line_styles_are_kept_and_exported(tmp_path):
    with pymupdf.open() as doc:
        _sheet(doc, "A-101")
        job = _job(doc.tobytes())
    arrow = _item("arrow", 0, [[100, 100], [300, 200]], style={"color": "#e03131", "width": 2, "line": "dashed"})
    dotted = _item("polyline", 0, [[100, 300], [200, 350], [300, 300]], style={"line": "dotted"})
    _, items = takeoff.calculate(job["pages"], takeoff.TakeoffSave(revision=0, scales=[], items=[arrow, dotted]))
    assert [i["style"]["line"] for i in items] == ["dashed", "dotted"]   # the saved data keeps the line style
    with pytest.raises(ValueError):
        takeoff.TakeoffSave(revision=0, scales=[], items=[_item("arrow", 0, [[1, 1], [9, 9]], style={"line": "wavy"})])
    out = aec.export_pdf({**job, "items": items}, tmp_path / "styles.pdf")
    with pymupdf.open(out) as result:
        facts = {a.info["subject"]: (a.border, a.line_ends, a.type[1]) for a in result[0].annots()}
    assert tuple(facts["arrow"][0]["dashes"]) == (8, 5) and facts["arrow"][0]["width"] == 2
    assert tuple(facts["arrow"][1]) == (pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
    assert facts["arrow"][2] == "Line"   # one head: on a PolyLine, PyMuPDF's update() draws a second, hollow one
    assert tuple(facts["polyline"][0]["dashes"]) == (2, 3)
    back = {i["kind"]: i for i in aec.import_xfdf(job, aec.export_xfdf({**job, "items": items}))}
    assert back["arrow"]["style"]["line"] == "dashed" and back["polyline"]["style"]["line"] == "dotted"


def test_move_page_takes_markups_links_and_labels_along():
    """14 December 2026: drag a page in Review & Takeoff's page panel."""
    with pymupdf.open() as doc:
        for number in ("A-101", "A-102", "A-103"):
            _sheet(doc, number)
        job = _job(doc.tobytes())
    job["items"] = [_item("cloud", 0, [[50, 50], [150, 150]]),
                    _item("link", 1, [[10, 10], [60, 30]], link_page=0)]
    job["page_labels"] = ["One", "Two", "Three"]
    moved = aec.move_page(job, 0, 3)            # the first page goes after the last
    assert moved["order"] == [1, 2, 0] and moved["page_labels"] == ["Two", "Three", "One"]
    cloud, link = moved["items"]
    assert cloud["page"] == 2 and link["page"] == 0 and link["link_page"] == 2
    with pymupdf.open(moved["path"]) as out:
        assert ["A-102" in p.get_text() for p in out] == [True, False, False] and "A-101" in out[2].get_text()
    back = aec.move_page({**job, **moved}, 2, 0)  # and back to the front
    assert back["order"] == [2, 0, 1] and back["page_labels"] == ["One", "Two", "Three"]
    with pytest.raises(ValueError, match="already there"):
        aec.move_page(job, 1, 2)
