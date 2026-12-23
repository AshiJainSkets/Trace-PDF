"""22 December 2026: annotations made in other PDF programs keep the look those programs gave them. Opening leaves them in
the PDF untouched, the page picture shows them, Save writes them back as they were; only what the user changes is changed."""
import copy
import re
import shutil

import numpy as np
import pymupdf
import pytest

from app.core import aec, isolated, rendering, takeoff

KINDS = ("line", "arrow", "textbox", "callout", "note", "highlight", "underline", "strikeout", "squiggly", "square", "circle",
         "polygon", "polyline", "cloud", "ink", "stamp", "measure")


def _look(doc, xref, content, box, extra=""):
    """An appearance stream as another program would write it: its own drawing, nothing MuPDF would make of the basic data."""
    ap = doc.get_new_xref()
    doc.update_object(ap, f"<</Type/XObject/Subtype/Form/BBox[{box}]/Matrix[1 0 0 1 0 0]/Resources<</Font<</F0<</Type/Font/Subtype/Type1"
                          f"/BaseFont/Times-Bold>>>>/ExtGState<</G0<</ca .5/CA .5{extra}>>>>>>>>")
    doc.update_stream(ap, content.encode(), new=True)
    doc.xref_set_key(xref, "AP", f"<</N {ap} 0 R>>")


def reviewer_pdf(path, looks="own"):
    """Pages: 0 plain, 1 turned 90, 2 cropped, 3 turned 270. Each has one annotation of every kind, a group (cloud + callout,
    /IRT /RT Group) and a note with a pop-up and a reply. looks: "own" (another program's appearance streams), "none" (no
    /AP), "broken" (/AP to nothing, an empty one, a dictionary of states)."""
    doc = pymupdf.open()
    for number, (turn, crop) in enumerate(((0, None), (90, None), (0, (60, 40, 760, 560)), (270, None))):
        page = doc.new_page(width=842, height=595)
        page.insert_text((60, 575), "SHEET A-10%d" % number, fontsize=14)
        if crop:
            page.set_cropbox(pymupdf.Rect(crop))
        if turn:
            page.set_rotation(turn)
        page = doc[number]
        at = lambda col, row: pymupdf.Rect(40 + col * 130, 40 + row * 110, 130 + col * 130, 110 + row * 110)
        made = {}
        for i, kind in enumerate(KINDS):
            r = at(i % 5, i // 5)
            a, b, mid = r.tl, r.br, (r.tl + r.br) / 2
            made[kind] = {
                "line": lambda: page.add_line_annot(a, b), "arrow": lambda: page.add_line_annot(a, b), "measure": lambda: page.add_line_annot(a, b),
                "textbox": lambda: page.add_freetext_annot(r, "Text box words", fontsize=9),
                "callout": lambda: page.add_freetext_annot(r, "See detail 5", fontsize=9),
                "note": lambda: page.add_text_annot(a, "Check this"),
                "highlight": lambda: page.add_highlight_annot(r), "underline": lambda: page.add_underline_annot(r),
                "strikeout": lambda: page.add_strikeout_annot(r), "squiggly": lambda: page.add_squiggly_annot(r),
                "square": lambda: page.add_rect_annot(r), "circle": lambda: page.add_circle_annot(r),
                "polygon": lambda: page.add_polygon_annot([a, r.tr, mid, r.bl]), "cloud": lambda: page.add_polygon_annot([a, r.tr, b, r.bl]),
                "polyline": lambda: page.add_polyline_annot([a, mid, r.tr]),
                "ink": lambda: page.add_ink_annot([[(a.x, a.y), (mid.x, mid.y)], [(b.x, b.y), (mid.x, r.y1)]]),
                "stamp": lambda: page.add_stamp_annot(r, stamp=0)}[kind]()
            made[kind].set_info(title="Reviewer", content={"textbox": "Text box words", "callout": "See detail 5", "note": "Check this"}.get(kind, kind))
            if kind == "arrow":
                made[kind].set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_OPEN_ARROW)
            if kind == "cloud":
                made[kind].set_border(width=1, clouds=1)
            made[kind].update()
        xref = {kind: annot.xref for kind, annot in made.items()}
        x, y = made["callout"].rect.tl * ~page.transformation_matrix
        rect = [float(v) for v in re.findall(r"-?[\d.]+", doc.xref_get_key(xref["callout"], "Rect")[1])]
        doc.xref_set_key(xref["callout"], "CL", "[%.2f %.2f %.2f %.2f %.2f %.2f]" % (rect[0], rect[1], rect[0] + 20, rect[1] + 30, rect[0] + 40, rect[1] + 40))
        doc.xref_set_key(xref["callout"], "RD", "[40 25 0 0]")
        doc.xref_set_key(xref["callout"], "IT", "/FreeTextCallout")
        doc.xref_set_key(xref["cloud"], "IRT", f"{xref['callout']} 0 R")   # Bluebeam's Cloud+
        doc.xref_set_key(xref["cloud"], "RT", "/Group")
        doc.xref_set_key(xref["measure"], "Measure", "<</Type/Measure/Subtype/RL/R(1 in = 1 ft)>>")
        made["note"].set_popup(pymupdf.Rect(300, 300, 400, 400))
        reply = page.add_text_annot((20, 20), "Agreed")
        doc.xref_set_key(reply.xref, "IRT", f"{xref['note']} 0 R")
        for n, (kind, x) in enumerate(xref.items()):
            r = [float(v) for v in re.findall(r"-?[\d.]+", doc.xref_get_key(x, "Rect")[1])]
            if looks == "own":
                w, h = r[2] - r[0], r[3] - r[1]
                _look(doc, x, f"q /G0 gs .1 {n / 20:.2f} .9 rg 2 2 {w / 2:.2f} {h / 2:.2f} re f 1 0 0 RG 3 w 2 2 m {w - 2:.2f} {h - 2:.2f} l S "
                              f"BT /F0 11 Tf 0 0 0 rg 3 3 Td ({kind}) Tj ET Q", f"0 0 {w:.2f} {h:.2f}", "/BM/Multiply" if n % 2 else "")
            elif looks == "none":
                isolated.drop_key(doc, x, "AP")
            else:
                doc.xref_set_key(x, "AP", "null")
                if n % 4 == 3:
                    continue
                if looks == "broken" and n % 3 == 0:
                    doc.xref_set_key(x, "AP", "<</N 9999 0 R>>")
                elif looks == "broken" and n % 3 == 1:
                    empty = doc.get_new_xref()
                    doc.update_object(empty, "<<>>")
                    doc.xref_set_key(x, "AP", f"<</N {empty} 0 R>>")
                elif looks == "broken":
                    doc.xref_set_key(x, "AP", "<</N<</Off null>>>>")
    doc.save(path)
    doc.close()
    return path


def annotations(path):
    """[(page, every key but the pointers to other objects, the look's drawing)] in page order."""
    out = []
    with pymupdf.open(path) as doc:
        for page in doc:
            for xref, *_ in page.annot_xrefs():
                kind, value = doc.xref_get_key(xref, "AP/N")
                look = int(value.split()[0]) if kind == "xref" else 0
                if look >= doc.xref_length():   # a pointer to nothing means the same as null, which saving writes instead
                    doc.xref_set_key(xref, "AP/N", "null")
                    look = 0
                body = {k: re.sub(r"\d+ 0 R", "R", doc.xref_get_key(xref, k)[1]) for k in doc.xref_get_keys(xref)
                        if k not in ("P", "Popup", "Parent", isolated.MARK_REF)}
                try:
                    out.append((page.number, body, doc.xref_stream(look) if look else None))
                except (ValueError, RuntimeError):   # /AP points at nothing
                    out.append((page.number, body, None))
    return out


def opened(path):
    """What the app keeps of an opened PDF (engine.open_takeoff without its database)."""
    with pymupdf.open(path) as doc:
        pages = [isolated.page_info(page, i) for i, page in enumerate(doc)]
    items, scales = aec._import_annots(str(path), pages)
    for item in items:
        if item.get("native"):
            pages[item["page"]].setdefault("natives", []).append(item["native"]["ref"])
    return {"id": "test", "path": str(path), "name": "test.pdf", "pages": pages, "items": items, "scales": scales}


def save(job, target):
    aec._export_pdf(job["path"], str(target), job["items"], {}, looks={}, scales=[], **dict(zip(("shown", "marks"), takeoff.native_marks(job))))
    return target


def picture(path, page, marks=None, scale=1.0):
    _, w, h, n, data = isolated.w_render(str(path), page, scale, True, None, False, False, marks=marks)
    return np.frombuffer(data, np.uint8).reshape(h, w, n).astype(int)


def item_of(job, page, words):
    return next(i for i in job["items"] if i["page"] == page and (i["name"] == words or i["comment"] == words))


@pytest.fixture
def files(tmp_path):
    source = reviewer_pdf(tmp_path / "reviewer.pdf")
    work = tmp_path / "work.pdf"
    shutil.copyfile(source, work)
    return source, work, tmp_path


@pytest.mark.parametrize("looks", ["own", "none", "broken"])
def test_opening_and_saving_leave_every_annotation_as_it_was(tmp_path, looks):
    source, work = reviewer_pdf(tmp_path / "a.pdf", looks), tmp_path / "b.pdf"
    shutil.copyfile(source, work)
    before = annotations(source)
    job = opened(work)
    assert annotations(work) == before, "opening changed the annotations"
    shown, marks = takeoff.native_marks(job)
    assert not marks and len(shown) == len(job["items"]) == 4 * 13   # underline, strikeout, squiggly, stamp: picture only
    out = save(job, tmp_path / "c.pdf")
    assert annotations(out) == before, "saving changed the annotations"
    assert b"SketsRef" not in out.read_bytes()
    for page in range(4):   # the page as the app draws it, and as saved, is the page as it was
        assert np.array_equal(picture(source, page), picture(work, page)) and np.array_equal(picture(source, page), picture(out, page))


def test_a_reply_is_not_drawn_on_the_page(files):
    source, work, folder = files
    with pymupdf.open(source) as doc:   # the reply's place: a note icon in the sheet's corner, in MuPDF only
        drawn = np.frombuffer(doc[0].get_pixmap(clip=(0, 0, 45, 45)).samples, np.uint8)
        assert (drawn != 255).any()
    corner = picture(source, 0)[:45, :45]
    assert (corner == 255).all()
    with pymupdf.open(source) as doc:   # flattened for Erase Content: no icon either, and the reply goes with its note
        aec._flatten_annots(doc, 0)
        assert (np.frombuffer(doc[0].get_pixmap(clip=(0, 0, 45, 45)).samples, np.uint8) == 255).all()
        assert not [x for x, *_ in doc[0].annot_xrefs() if isolated.is_reply(doc, x)]


@pytest.mark.parametrize("looks", ["none", "broken"])
def test_an_annotation_without_a_look_is_still_drawn(tmp_path, looks):
    source = reviewer_pdf(tmp_path / "a.pdf", looks)
    shown = picture(source, 0)
    if looks == "broken":   # drawn as if it had no look at all, on screen and when it is flattened into the page
        assert np.array_equal(shown, picture(reviewer_pdf(tmp_path / "none.pdf", "none"), 0))
        with pymupdf.open(source) as doc:
            aec._flatten_annots(doc, 0)
            flat = np.frombuffer(doc[0].get_pixmap(alpha=False).samples, np.uint8).reshape(shown.shape)
        assert (np.abs(flat - shown).max(2) > 60).mean() < .002
        return
    with pymupdf.open(source) as doc:
        for xref, kind, _ in doc[0].annot_xrefs():
            if kind == pymupdf.PDF_ANNOT_POPUP:
                continue
            page = doc[0]
            keep = doc.xref_get_key(page.xref, "Annots")[1]
            doc.xref_set_key(page.xref, "Annots", f"[{xref} 0 R]")
            page = doc.reload_page(page)
            annot = next(iter(page.annots()))
            with_it = np.frombuffer(page.get_pixmap().samples, np.uint8)
            assert (with_it != np.frombuffer(page.get_pixmap(annots=False).samples, np.uint8)).any(), annot.type
            doc.xref_set_key(page.xref, "Annots", keep)


@pytest.mark.parametrize("page", [0, 1, 2, 3])
@pytest.mark.parametrize("words", ["polygon", "See detail 5", "Check this", "ink", "line", "highlight"])
def test_moving_moves_the_same_look(files, page, words):
    """Moved by whole points, the annotation's pixels are the same pixels, moved, on turned and cropped pages too."""
    source, work, folder = files
    job = opened(work)
    item = item_of(job, page, words)
    alone = {**job, "items": [item]}   # everything else taken away: the others' pixels cannot mix in
    still = picture(work, page, takeoff.native_marks(alone)[1].get(page))
    moved = copy.deepcopy(item)
    moved["points"] = [[x + 30, y + 12] for x, y in item["points"]]
    shown, marks = takeoff.native_marks({**job, "items": [moved]})
    assert shown == {item["id"]: (30, 12)}
    now = picture(work, page, marks[page])
    changed = lambda p: (p != picture(work, page, {ref: None for ref in job["pages"][page]["natives"]})).any(axis=2)
    a, b = changed(still), changed(now)
    assert a.any() and np.array_equal(a[:-12, :-30], b[12:, 30:])
    out = opened(shutil.copyfile(save({**job, "items": [moved]}, folder / "moved.pdf"), folder / "again.pdf"))
    back = item_of(out, page, words)
    assert np.allclose(back["points"], moved["points"], atol=.02) and np.array_equal(picture(folder / "moved.pdf", page), now)


def test_deleting_one_leaves_its_group_and_takes_its_replies(files):
    source, work, folder = files
    job = opened(work)
    names = {"See detail 5", "Check this"}
    left = {**job, "items": [i for i in job["items"] if i["page"] != 0 or i["name"] not in names]}
    out = save(left, folder / "less.pdf")
    with pymupdf.open(source) as doc, pymupdf.open(out) as after:
        was, now = ([a.info["content"] for a in d[0].annots()] for d in (doc, after))
        assert sorted(was) == sorted(now + ["See detail 5", "Check this", "Agreed"])   # the cloud of the group stays
        cloud = next(a for a in after[0].annots() if a.info["content"] == "cloud")
        assert after.xref_get_key(cloud.xref, "IRT")[0] == "null"
    assert annotations(out)[len(annotations(out)) // 4 * 3:] and [a for a in annotations(out) if a[0]] == [a for a in annotations(source) if a[0]]


def test_status_and_comment_are_kept_without_touching_the_look(files):
    source, work, folder = files
    job = opened(work)
    item = item_of(job, 1, "polygon")
    item.update(status="Resolved", comment="Done on site", replies=[{"id": "r1", "author": "Me", "text": "ok", "created": 1.0}])
    out = save(job, folder / "status.pdf")
    before, after = annotations(source), annotations(out)
    assert [a[2] for a in before] == [a[2] for a in after]
    assert sum(a != b for a, b in zip(before, after)) == 1
    again = opened(shutil.copyfile(out, folder / "again.pdf"))
    back = item_of(again, 1, "Done on site")
    assert back["status"] == "Resolved" and back["replies"][0]["text"] == "ok" and back["id"] == item["id"] and back["native"]
    assert not takeoff.native_marks(again)[1]


def test_a_changed_text_box_becomes_an_app_markup_with_its_frame(files):
    source, work, folder = files
    job = opened(work)
    item = item_of(job, 0, "See detail 5")
    assert item["kind"] == "leader" and len(item["points"]) == 3 and item["box"]
    x0, y0, x1, y1 = (item["points"][0][i % 2] + v for i, v in enumerate(item["box"]))
    with pymupdf.open(source) as doc:
        sheet = doc[0]
        r = next(a.rect for a in sheet.annots() if a.info["content"] == "See detail 5")
        assert np.allclose((x0, y0, x1, y1), (r.x0 + 40, r.y0, r.x1, r.y1 - 25), atol=.6)   # /Rect less /RD (its y runs up)
    item.update(name="See detail 7", modified=2.0)
    shown, marks = takeoff.native_marks(job)
    assert item["id"] not in shown and marks == {0: {item["native"]["ref"]: None}}
    again = opened(shutil.copyfile(save(job, folder / "changed.pdf"), folder / "again.pdf"))
    texts = [i["name"] for i in again["items"] if i["page"] == 0]
    assert texts.count("See detail 7") == 1 and "See detail 5" not in texts
    back = item_of(again, 0, "See detail 7")
    assert back["box"] == item["box"] and back.get("native") is None and len(again["items"]) == len(job["items"])


def test_a_changed_text_box_stays_a_text_box_in_its_colour(files):
    """PyMuPDF writes a line to the page's corner (/CL) into every text box, and "0 g" (black) as its colour."""
    source, work, folder = files
    job = opened(work)
    item = item_of(job, 0, "Text box words")
    assert item["kind"] == "label" and len(item["points"]) == 1 and item["style"]["color"] == "#000000"
    item["name"] = "Other words"
    back = item_of(opened(shutil.copyfile(save(job, folder / "t.pdf"), folder / "again.pdf")), 0, "Other words")
    assert back["kind"] == "label" and back["points"] == item["points"] and back["box"] == item["box"]


def test_the_page_stays_in_place_when_no_annotation_is_left_outside_it(files):
    """The app's own markups are taken out of the stored copy: a page whose only markup round the sheet is one of them was
    drawn stretched over the whole area, a little out of place."""
    source, work, folder = files
    with pymupdf.open(work) as doc:
        assert isolated.workspace(doc[0]) is None
    area = (-40.0, -20.0, 842.0, 595.0)
    _, w, h, n, data = isolated.w_render(str(work), 0, 1.0, True, area, False, False, clear=True)
    whole = np.frombuffer(data, np.uint8).reshape(h, w, n)
    assert (w, h, n) == (882, 615, 4) and not whole[:20, :, 3].any() and not whole[:, :40, 3].any()
    assert np.array_equal(whole[20:, 40:, :3], picture(source, 0))


def test_pages_copied_moved_and_deleted_take_their_markups_along(files):
    source, work, folder = files
    job = opened(work)
    for action, count, at in (("copy", 5, 1), ("delete", 3, None)):
        done = aec.edit_pages(job, action, 0)
        new = {**job, **{k: done[k] for k in ("path", "pages", "items", "scales")}}
        assert len(new["pages"]) == count
        shown, marks = takeoff.native_marks(new)
        assert not marks and len(shown) == len(new["items"])
        if at:
            assert np.array_equal(picture(new["path"], at), picture(source, 0))
            one = item_of(new, at, "polygon")   # moving it on the copy must not move the original's
            one["points"] = [[x + 40, y] for x, y in one["points"]]
            save(new, folder / "copy.pdf")
            assert np.array_equal(picture(folder / "copy.pdf", 0), picture(source, 0))
            assert not np.array_equal(picture(folder / "copy.pdf", at), picture(source, 0))
    done = aec.move_page(job, 0, 4)
    assert not takeoff.native_marks({**job, **{k: done[k] for k in ("path", "pages", "items", "scales")}})[1]
    assert np.array_equal(picture(done["path"], 3), picture(source, 0))


def test_joining_pdfs_keeps_grouped_markups(files):
    source, work, folder = files
    aec._merge_pdfs([str(source), str(source)], str(folder / "merged.pdf"))
    seen = lambda path: [body["Subtype"] for _, body, _ in annotations(path) if body["Subtype"] != "/Popup"]   # viewers make those
    assert seen(folder / "merged.pdf") == 2 * seen(source)


def test_erased_markups_leave_the_list(files):
    source, work, folder = files
    job = opened(work)
    item = item_of(job, 0, "polygon")
    xs, ys = zip(*item["points"])
    done = aec.erase_region(job, [0], [min(xs) - 3, min(ys) - 3, max(xs) + 3, max(ys) + 3], 0)
    left = [i["id"] for i in done["items"]]
    assert item["id"] not in left and len(left) == len(job["items"]) - 1


def test_wrap_text():
    assert aec.wrap_text("one two three\nfour", 7, len) == ["one two", "three", "four"]
    assert aec.wrap_text("unbreakable", 3, len) == ["unbreakable"]
