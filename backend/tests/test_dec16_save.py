"""16 December 2026: a PDF whose saved measurements lost their calibration (a merged PDF keeps the markups but not the
scales) opens with those measurements as the shapes they were drawn with; before, it did not open at all."""
import sys
import time
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the V2 folder, for desktop.engine
from desktop import engine  # noqa: E402
from app.core import aec  # noqa: E402


def test_measurements_without_their_scale_open_as_shapes(tmp_path):
    src = tmp_path / "plan.pdf"
    with pymupdf.open() as doc:
        doc.new_page(width=600, height=400).draw_rect(pymupdf.Rect(50, 50, 550, 350))
        doc.save(src)
    job = engine.open_takeoff(str(src))
    now = time.time()
    base = dict(page=0, status="Open", author="t", comment="", created=now, modified=now, scale_id="s1")
    items = [dict(id="a", name="Room", kind="area", points=[(100, 100), (300, 100), (300, 250), (100, 250)], **base),
             dict(id="l", name="Wall", kind="length", points=[(100, 300), (400, 300)], **base),
             dict(id="r", name="Box", kind="rectangle", points=[(400, 60), (500, 120)], **{**base, "scale_id": None})]
    job = engine.save_takeoff(job, [dict(id="s1", name="1:100", page=0, ratio=100)], items)
    saved = aec.export_pdf(job, tmp_path / "saved.pdf")
    with pymupdf.open(saved) as doc:   # what Merge does: the pages and their annotations, not the catalog's scales
        doc.xref_set_key(doc.pdf_catalog(), aec.SCALES_KEY, "null")
        doc.save(tmp_path / "no scales.pdf")
    again = engine.open_takeoff(str(tmp_path / "no scales.pdf"))
    kinds = {i["id"]: i["kind"] for i in again["items"]}
    assert kinds == {"a": "polygon", "l": "polyline", "r": "rectangle"}
    assert engine.unmeasured("count") == "count" and engine.unmeasured("dimension") == "polyline"
