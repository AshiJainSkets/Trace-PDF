# All PDF Tools › Optimize / Convert (backend/app/core/pdf_convert.py): every tool writes a real, readable file.
import io

import numpy as np
import pymupdf
import pytest

from app.core import aec, pdf_convert


def _pdf(path, with_photo=False):
    """Page 1: a title and a ruled 3 x 3 table; page 2: a paragraph (and optionally a big noisy photo)."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 72), "Door schedule", fontsize=18)
        x, y, cw, rh = 72, 100, 150, 24
        cells = [["Mark", "Width", "Height"], ["D01", "900", "2100"], ["D02", "1,200", "2100"]]
        for r in range(4):
            page.draw_line((x, y + r * rh), (x + 3 * cw, y + r * rh))
        for c in range(4):
            page.draw_line((x + c * cw, y), (x + c * cw, y + 3 * rh))
        for r, row in enumerate(cells):
            for c, value in enumerate(row):
                page.insert_text((x + c * cw + 6, y + r * rh + 16), value, fontsize=11)
        page2 = doc.new_page(width=842, height=595)
        page2.insert_text((72, 72), "General notes for the contractor", fontsize=12)
        if with_photo:
            noise = (np.random.default_rng(1).random((1200, 1600, 3)) * 255).astype("uint8")
            pix = pymupdf.Pixmap(pymupdf.csRGB, 1600, 1200, noise.tobytes(), False)
            page2.insert_image(pymupdf.Rect(72, 100, 472, 400), pixmap=pix)
        doc.save(path)
    return path


def test_compress(tmp_path):
    src = _pdf(tmp_path / "photo.pdf", with_photo=True)
    result = pdf_convert.compress_pdf(src, tmp_path / "small.pdf", "extreme")
    assert result["images"] == 1 and result["after"] < result["before"] * 0.6
    with pymupdf.open(tmp_path / "small.pdf") as d:
        assert len(d) == 2 and "Door schedule" in d[0].get_text()
    with pytest.raises(ValueError):
        pdf_convert.compress_pdf(src, tmp_path / "x.pdf", "huge")


def test_jpg_word_powerpoint_excel(tmp_path):
    src = _pdf(tmp_path / "set.pdf")
    jpgs = pdf_convert.pdf_to_jpg(src, tmp_path / "jpg", dpi=72)
    assert [p.split("\\")[-1].split("/")[-1] for p in jpgs] == ["set-p001.jpg", "set-p002.jpg"]
    with open(jpgs[0], "rb") as f:
        assert f.read(3) == b"\xff\xd8\xff"   # JPEG signature

    from docx import Document
    pdf_convert.pdf_to_word(src, tmp_path / "set.docx")
    word = Document(tmp_path / "set.docx")
    text = "\n".join(p.text for p in word.paragraphs)
    assert "Door schedule" in text and "General notes" in text
    assert len(word.sections) == 2 and word.sections[1].page_width > word.sections[1].page_height   # page 2 is landscape
    assert word.tables and word.tables[0].cell(1, 0).text == "D01"

    from pptx import Presentation
    pdf_convert.pdf_to_powerpoint(src, tmp_path / "set.pptx", dpi=72)
    deck = Presentation(tmp_path / "set.pptx")
    assert len(deck.slides) == 2 and "Door schedule" in deck.slides[0].notes_slide.notes_text_frame.text

    from openpyxl import load_workbook
    result = pdf_convert.pdf_to_excel(src, tmp_path / "set.xlsx")
    book = load_workbook(tmp_path / "set.xlsx")
    assert result["tables"] == 1 and "P1-T1" in book.sheetnames
    sheet = book["P1-T1"]
    assert sheet["A2"].value == "D01" and sheet["B3"].value == 1200   # "1,200" became a number
    assert "Text" in book.sheetnames   # page 2 has no table: its lines are kept


@pytest.mark.skipif(not aec.ocr_available(), reason="RapidOCR not installed")
def test_ocr_pdf_makes_a_scan_searchable(tmp_path):
    with pymupdf.open() as doc:   # a "scan": text rendered to a picture, no real text
        page = doc.new_page(width=595, height=300)
        page.insert_text((60, 120), "GROUND FLOOR PLAN", fontsize=36)
        pix = page.get_pixmap(dpi=150)
        scan = pymupdf.open()
        scan.new_page(width=595, height=300).insert_image(pymupdf.Rect(0, 0, 595, 300), pixmap=pix)
        scan.save(tmp_path / "scan.pdf")
    result = pdf_convert.ocr_pdf(tmp_path / "scan.pdf", tmp_path / "searchable.pdf")
    assert result["pages"] == 1 and result["words"] >= 1
    with pymupdf.open(tmp_path / "searchable.pdf") as d:
        assert "FLOOR" in d[0].get_text().upper()
    with pytest.raises(ValueError):   # pages with real text (5+ words) are not read unless forced
        pdf_convert.ocr_pdf(_pdf(tmp_path / "text.pdf"), tmp_path / "again.pdf")
