# 22 December 2026: "list index out of range" when a PDF was opened. Two kinds of valid PDFs raised it: a page label list that
# starts after page 1 (PyMuPDF's get_label), and a pen markup with an empty stroke. Every step an upload takes must accept both.
import pymupdf
import pytest

from app.core import aec, differences, extraction, isolated, takeoff


def _labelled(nums):
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=300, height=200)
    if nums is not None:
        doc.xref_set_key(doc.pdf_catalog(), "PageLabels", f"<</Nums[{nums}]>>")
    return doc


@pytest.mark.parametrize("nums, expected", [
    ("1<</P(A-)/S/D>>", ["", "A-1", "A-2"]),        # the client's case: the first page has no label
    ("2<</P(Z)>>", ["", "", "Z"]),
    ("", ["", "", ""]),
    (None, ["", "", ""]),
    ("0<</S/r>>", ["i", "ii", "iii"]),                # a normal list still reads as before
    ("0<</P(A-)/St 101/S/D>>", ["A-101", "A-102", "A-103"]),
    ("0 7", ["", "", ""]),                            # a broken list is only a missing name
])
def test_page_labels_never_stop_a_pdf(tmp_path, nums, expected):
    doc = _labelled(nums)
    path = tmp_path / "labels.pdf"
    doc.save(path)
    assert [p["label"] for p in takeoff._page_dimensions(path.read_bytes())] == expected     # Review & Takeoff
    assert [p["label"] for p in aec.pdf_pages(path)] == expected                             # All PDF Tools
    edited = tmp_path / "edited.pdf"
    assert len(aec.edit_pdf_pages(path, edited, "delete", 1)) == 2                           # page edits re-read the labels


def _pen(inklist):
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    annot = page.add_ink_annot([[(10, 10), (50, 50), (90, 20)]])
    doc.xref_set_key(annot.xref, "InkList", inklist)
    return doc


@pytest.mark.parametrize("inklist, strokes", [
    ("[[]]", 0), ("[]", 0), ("[[] [10 190 50 150 90 180]]", 1), ("[[10 190 50 150 90 180][] [20 100 60 100]]", 2)])
def test_empty_pen_strokes(tmp_path, inklist, strokes):
    path = tmp_path / "pen.pdf"
    _pen(inklist).save(path)
    pages = takeoff._page_dimensions(path.read_bytes())
    marks = extraction._extract_marks(path, 0)                          # Markup Comparison
    assert [len(m.vertices) for m in marks] == [strokes]
    differences._outside_marks(str(path), 0) if hasattr(differences, "_outside_marks") else None
    copy = tmp_path / "working copy.pdf"                                # import rewrites the file it is given: a copy
    copy.write_bytes(path.read_bytes())
    items, _ = aec._import_annots(str(copy), pages)
    assert len(items) == (1 if strokes else 0)
    if strokes:
        assert len(items[0]["points"]) == 3


def test_label_reader_swallows_only_the_label():
    class Broken:
        def get_label(self):
            raise IndexError("list index out of range")
    assert isolated.page_label(Broken()) == ""
