# 14 December 2026: a client who explains their markup styles in a legend (CPM set): orange box = "change this text to red",
# red text = "note to add to the drawing", and "delete" drawn as two crossing straight lines. Each must be judged on its own.
import pytest
import pymupdf as fitz
from .helpers import W, H, draw, process, find
from app.core.legend import colour_asked

ORANGE = (1, 0.71, 0.5)
LABEL, GONE, NOTE = (480, 400), (480, 440), "ZIP SYSTEM SHEATHING"


def _box(page, rect):
    a = page.add_rect_annot(fitz.Rect(rect))
    a.set_colors(stroke=(1, 0, 0), fill=ORANGE)
    a.update()


def _sheet(path, red_label=False, deleted=False, note=False, marked=False):
    d = fitz.open()
    p = d.new_page(width=W, height=H)
    draw(p)
    p.insert_text(LABEL, "GABLE END TRIM BEYOND", fontsize=9, color=(1, 0, 0) if red_label else (0, 0, 0))
    if not deleted:
        p.insert_text(GONE, "OLD LABEL TO DELETE", fontsize=9)
    if note:
        p.insert_text((600, 372), NOTE, fontsize=8)
    if marked:
        p.add_freetext_annot(fitz.Rect(40, 35, 160, 50), "CHANGE TEXT TO RED", fontsize=8)        # the legend
        _box(p, (38, 34, 162, 51))
        p.add_freetext_annot(fitz.Rect(40, 56, 200, 70), "NOTE TO ADD DIRECTLY TO DRAWING", fontsize=8, text_color=(1, 0, 0))
        _box(p, (476, 390, 582, 404))                                                              # change this label to red
        p.add_freetext_annot(fitz.Rect(600, 362, 760, 376), NOTE, fontsize=8, text_color=(1, 0, 0))  # add this note
        for a, b in (((478, 430), (566, 445)), ((478, 445), (566, 430))):                          # X made of two lines
            ln = p.add_line_annot(a, b)
            ln.set_colors(stroke=(1, 0, 0))
            ln.update()
    d.save(str(path))


@pytest.fixture(scope="module")
def marked(tmp_path_factory):
    p = tmp_path_factory.mktemp("leg") / "marked.pdf"
    _sheet(p, marked=True)
    return p


def test_legend_styles_are_checked_and_done(marked, tmp_path):
    _sheet(tmp_path / "u.pdf", red_label=True, deleted=True, note=True)
    job, reqs = process(marked, tmp_path / "u.pdf")
    assert {r.kind for r in reqs} >= {"legend", "text_colour", "note_add", "label_remove"}
    assert all(r.status == "YELLOW" for r in reqs if r.kind == "legend")
    assert find(reqs, kind="text_colour").status == "GREEN"
    assert find(reqs, NOTE, "note_add").status == "GREEN"
    assert find(reqs, "OLD LABEL", "label_remove").status == "GREEN"


def test_legend_styles_not_done(marked, tmp_path):
    _sheet(tmp_path / "u.pdf")
    job, reqs = process(marked, tmp_path / "u.pdf")
    assert find(reqs, kind="text_colour").status == "RED"
    assert find(reqs, NOTE, "note_add").status == "RED"
    assert find(reqs, "OLD LABEL", "label_remove").status == "RED"


def test_colour_asked():
    assert colour_asked("MAKE THE FLASHING RED") == "red"
    assert colour_asked("UPDATE THE METAL FLASHING TO BE A RED LINE") == "red"
    assert colour_asked("LINE COLOR UPDATED TO BLUE IN THE CONTAINER FILE") == "blue"
    assert colour_asked("ALIGN TOP PLATES TYP.") is None
