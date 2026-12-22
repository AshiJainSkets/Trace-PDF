# All PDF Tools › Organize PDF: Split PDF, Remove Pages, Extract Pages (engine side, backend/app/core/aec.py).
import pymupdf
import pytest

from app.core import aec


def _pdf(path, n):
    with pymupdf.open() as doc:
        for i in range(n):
            doc.new_page(width=300, height=200).insert_text((20, 40), f"PAGE-{i + 1}")
        doc.save(path)
    return path


def _texts(path):
    with pymupdf.open(path) as doc:
        return [p.get_text().strip() for p in doc]


def test_ranges():
    assert aec.parse_page_ranges("1-3, 5, 8-", 10) == [[0, 1, 2], [4], [7, 8, 9]]
    assert aec.parse_page_ranges("-2; 4", 5) == [[0, 1], [3]]
    assert aec.pages_text([0, 1, 2, 4, 7]) == "1-3, 5, 8"
    assert aec.every_n(7, 3) == [[0, 1, 2], [3, 4, 5], [6]]
    for bad in ("0", "3-1", "11", "x", "", "-"):
        with pytest.raises(ValueError):
            aec.parse_page_ranges(bad, 10)


def test_split_remove_extract(tmp_path):
    src = _pdf(tmp_path / "set.pdf", 6)
    assert len(aec.pdf_pages(src)) == 6
    files = aec.split_pdf(src, aec.parse_page_ranges("1-2, 4, 5-6", 6), tmp_path / "out")
    assert [_texts(f) for f in files] == [["PAGE-1", "PAGE-2"], ["PAGE-4"], ["PAGE-5", "PAGE-6"]]
    assert files[0].endswith("set-p1-2.pdf")
    assert _texts(aec.remove_pages(src, tmp_path / "removed.pdf", [1, 2])) == ["PAGE-1", "PAGE-4", "PAGE-5", "PAGE-6"]
    with pytest.raises(ValueError):
        aec.remove_pages(src, tmp_path / "none.pdf", list(range(6)))
    assert _texts(aec.write_pages(src, tmp_path / "extract.pdf", [1, 2, 4])) == ["PAGE-2", "PAGE-3", "PAGE-5"]


def test_bad_file(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_text("not a pdf")
    with pytest.raises(Exception):
        aec.pdf_pages(bad)


def test_organize_pages(tmp_path):
    """Organize Pages: reorder, rotate, insert from another PDF, duplicate, crop (before the turn) and remove, saved once."""
    src = tmp_path / "set.pdf"
    with pymupdf.open() as doc:
        for i in range(4):
            page = doc.new_page(width=300, height=200)
            page.insert_text((20, 40), f"PAGE-{i + 1}")
            page.add_text_annot((60, 60), f"note {i + 1}")
        doc[1].set_rotation(90)                       # a sheet that is already turned in the original
        doc.set_toc([[1, "First", 1], [1, "Second", 2], [1, "Fourth", 4]])
        doc.save(src)
    other = tmp_path / "other.pdf"
    with pymupdf.open() as doc:
        for i in range(3):
            doc.new_page(width=400, height=250).insert_text((20, 40), f"OTHER-{i + 1}")
        doc.save(other)
    entries = [
        {"source": src, "page": 3},                                          # page 4 moved to the front
        {"source": src, "page": 0, "rotate": 90},                            # turned right
        {"source": other, "page": 1, "crop": [0, 0, 200, 125]},              # inserted from another PDF, cropped
        {"source": src, "page": 0, "crop": [10, 20, 110, 120]},              # a duplicate of page 1 with its own crop
        {"source": src, "page": 1, "rotate": 90, "crop": [100, 0, 200, 150]},  # crop drawn on the page as it looked (200 x 300; text at x 160)
        # page 3 is removed
    ]
    out = aec.organize_pdf(src, entries, tmp_path / "out.pdf")
    with pymupdf.open(out) as doc:
        assert [p.get_text().strip() for p in doc] == ["PAGE-4", "PAGE-1", "OTHER-2", "PAGE-1", "PAGE-2"]
        assert [p.rotation for p in doc] == [0, 90, 0, 0, 180]
        assert [tuple(round(v) for v in p.rect) for p in doc] == [(0, 0, 300, 200), (0, 0, 200, 300), (0, 0, 200, 125),
                                                                (0, 0, 100, 100), (0, 0, 150, 100)]   # 100 x 150 as drawn, turned once more
        notes = [[a.info["content"] for a in p.annots()] for p in doc]
        assert notes == [["note 4"], ["note 1"], [], ["note 1"], ["note 2"]]
        assert doc[1].first_annot.xref != doc[3].first_annot.xref   # the duplicate is an independent copy
        assert doc.get_toc() == [[1, "First", 2], [1, "Second", 5], [1, "Fourth", 1]]
    # the original is never changed
    with pymupdf.open(src) as doc:
        assert len(doc) == 4 and doc[0].rotation == 0
    # a bare list in the original order (Extract-like) gives the same pages as write_pages
    same = aec.organize_pdf(src, [{"source": src, "page": p} for p in (1, 2)], tmp_path / "two.pdf")
    assert _texts(same) == _texts(aec.write_pages(src, tmp_path / "two_w.pdf", [1, 2]))


def test_organize_pages_errors(tmp_path):
    src = _pdf(tmp_path / "set.pdf", 2)
    with pytest.raises(ValueError):
        aec.organize_pdf(src, [], tmp_path / "x.pdf")
    with pytest.raises(ValueError):
        aec.organize_pdf(src, [{"source": src, "page": 0, "rotate": 45}], tmp_path / "x.pdf")
    with pytest.raises(ValueError):
        aec.organize_pdf(src, [{"source": src, "page": 5}], tmp_path / "x.pdf")
    with pytest.raises(ValueError):
        aec.organize_pdf(src, [{"source": src, "page": 0, "crop": [900, 900, 950, 950]}], tmp_path / "x.pdf")
    locked = tmp_path / "locked.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(locked, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    with pytest.raises(ValueError, match="password"):
        aec.organize_pdf(src, [{"source": locked, "page": 0}], tmp_path / "x.pdf")
