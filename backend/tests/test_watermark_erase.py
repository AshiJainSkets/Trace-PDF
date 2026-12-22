# Erase Content over pasted snapshots and the Watermark placement (7 December 2026): the pure geometry. The PDF results
# are checked through the real window in Technical Guide\Source\tools\verify\content_tools.py (section 6).
from app.core import aec

SNAP = {"kind": "snapshot", "points": [[100, 200], [180, 240]], "angle": 0}


def test_snapshot_part_left_half_whole_and_miss():
    assert aec.snapshot_part(SNAP, [90, 190, 140, 250]) == (0.0, 0.0, 0.5, 1.0)
    assert aec.snapshot_part(SNAP, [0, 0, 999, 999]) == (0.0, 0.0, 1.0, 1.0)
    assert aec.snapshot_part(SNAP, [300, 300, 400, 400]) is None


def test_snapshot_part_turned_quarter():
    turned = dict(SNAP, angle=90)   # clockwise on screen: the page's top half is the snapshot's left half
    part = aec.snapshot_part(turned, [0, 0, 999, 220])
    assert [round(v, 6) for v in part] == [0.0, 0.0, 0.5, 1.0]


def test_watermark_box_positions():
    text = {"kind": "text", "rotation": 0}
    assert aec.watermark_box(dict(text, position="Center"), (100, 20), (1000, 500)) == (500, 250, 100, 20)
    cx, cy, _w, _h = aec.watermark_box(dict(text, position="Top left"), (100, 20), (1000, 500))
    assert (cx, cy) == (20 + 50, 20 + 10)   # 4 % of the short side (500) free
    cx, cy, _w, _h = aec.watermark_box(dict(text, position="custom", at=[.25, 1.4]), (100, 20), (1000, 500))
    assert (cx, cy) == (250, 500)   # a dragged centre stays on the page


def test_watermark_box_autofit_and_image_scale():
    w = aec.watermark_box({"kind": "text", "rotation": 0, "autofit": True, "position": "Center"}, (100, 20), (1000, 500))[2]
    assert abs(w - 900) < 1e-6   # 90 % of the page width
    image = aec.watermark_box({"kind": "image", "scale": 20, "rotation": 0, "position": "Center"}, (300, 120), (1000, 500))
    assert abs(image[2] - 200) < 1e-6 and abs(image[3] - 80) < 1e-6


# ---- Watermark fonts (17 December 2026) -------------------------------------------------------------------------------
def test_font_key_reads_pdf_font_names():
    assert aec.font_key("ABCDEF+Arial-BoldMT") == ("arial", True)
    assert aec.font_key("ArialMT") == ("arial", False)
    assert aec.font_key("TimesNewRomanPS-BoldMT") == ("timesnewromanps", True)
    assert aec.font_key("Times-Roman") == ("times", False)
    assert aec.font_key("Calibri,Bold") == ("calibri", True)
    assert aec.font_key("Helvetica", 16) == ("helvetica", True)   # the span's bold flag
    assert aec.font_key("SegoeUI-Semibold")[0] != "segoeui"        # another weight is a face of its own


def test_match_watermark_font_same_family_and_weight_only():
    available = ["Arial", "Helvetica", "Helvetica Bold", "Times", "Times New Roman"]
    assert aec.match_watermark_font("arial", False, available) == "Arial"
    assert aec.match_watermark_font("helvetica", True, available) == "Helvetica Bold"
    assert aec.match_watermark_font("timesnewromanps", False, available) == "Times New Roman"
    assert aec.match_watermark_font("arial", True, available) is None        # Arial Bold is not on this "PC": left blank
    assert aec.match_watermark_font("glyphlessfont", False, available) is None   # OCR text
    assert aec.match_watermark_font(None, False, available) is None


def test_watermark_fonts_always_has_the_builtins_and_fallback():
    fonts = aec.watermark_fonts()
    assert all(fonts[name] == ("base", code) for name, code in aec.WATERMARK_FONTS.items())
    assert aec.WATERMARK_FALLBACK in fonts
    assert list(fonts) == sorted(fonts, key=str.lower)


def test_dominant_font_counts_characters(tmp_path):
    import pymupdf
    path = tmp_path / "fonts.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 60), "SHEET TITLE", fontname="hebo", fontsize=30)          # big, but few letters
    for n in range(12):
        page.insert_text((50, 120 + 14 * n), "General note number %d about the drawing" % n, fontname="tiro", fontsize=9)
    doc.save(path)
    found = aec.dominant_font(path)
    assert found["family"] == "times" and not found["bold"] and found["match"] == "Times"
    assert found["chars"] / found["total"] > .9
    empty = tmp_path / "empty.pdf"
    doc = pymupdf.open()
    doc.new_page().draw_rect(pymupdf.Rect(50, 50, 200, 200))
    doc.save(empty)
    found = aec.dominant_font(empty)
    assert found["chars"] == 0 and found["match"] is None


def test_watermark_stamp_falls_back_and_embeds_file_fonts():
    import pymupdf
    with aec._watermark_stamp_doc({"kind": "text", "text": "DRAFT", "font": "", "size": 40}) as doc:
        assert [f[3] for f in doc.get_page_fonts(0)] == ["Helvetica"]   # no font chosen: the fallback
    with aec._watermark_stamp_doc({"kind": "text", "text": "DRAFT", "font": "No Such Font", "size": 40}) as doc:
        assert [f[3] for f in doc.get_page_fonts(0)] == ["Helvetica"]
    file_font = next((name for name, (kind, _src) in aec.watermark_fonts().items() if kind == "file"), None)
    if file_font:   # a Windows font: embedded and cut down to the letters used
        with aec._watermark_stamp_doc({"kind": "text", "text": "DRAFT", "font": file_font, "size": 40}) as doc:
            fonts = doc.get_page_fonts(0)
            assert len(fonts) == 1 and fonts[0][1] == "ttf"
            assert len(doc.tobytes()) < 300_000
            assert "DRAFT" in doc[0].get_text()
