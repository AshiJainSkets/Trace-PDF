"""Erase Content records, 16 December 2026: saved as a standard PDF comment that draws nothing; a review status set on it in
another PDF program (Acrobat / Bluebeam "Completed") comes back as Updated in Model."""
import time

import pymupdf

from app.core import aec


def test_erase_record_is_an_invisible_comment_and_reads_a_status_set_elsewhere(tmp_path):
    src = tmp_path / "plan.pdf"
    with pymupdf.open() as doc:
        doc.new_page(width=400, height=300).draw_rect(pymupdf.Rect(50, 50, 350, 250), width=2)
        doc.save(src)
    now = time.time()
    item = {"id": "e1", "page": 0, "kind": "polygon", "name": "Erased content", "points": [(100, 100), (200, 100), (200, 150), (100, 150)],
            "status": "Open", "author": "tester", "comment": "RFI 7", "created": now, "modified": now, "erasure": True, "model_updated": False}
    out = aec._export_pdf(str(src), str(tmp_path / "out.pdf"), [item], {})
    with pymupdf.open(out) as doc:
        page = doc[0]
        erasure = next(a for a in page.annots() if a.info["subject"] == "Erasure")
        assert "Reason for erasure: RFI 7" in erasure.info["content"] and "Updated in Model: No" in erasure.info["content"]
        assert page.get_pixmap(annots=True).samples == page.get_pixmap(annots=False).samples   # draws nothing
        done = page.add_text_annot(erasure.rect.tl, "Completed set by Reviewer")   # what a reviewer's status change adds
        for key, value in (("IRT", f"{erasure.xref} 0 R"), ("StateModel", "(Review)"), ("State", "(Completed)")):
            doc.xref_set_key(done.xref, key, value)
        doc.save(tmp_path / "reviewed.pdf")
    items, _ = aec._import_annots(str(tmp_path / "reviewed.pdf"), [{"width": 400, "height": 300}])
    assert len(items) == 1 and items[0]["erasure"] and items[0]["comment"] == "RFI 7" and items[0]["model_updated"] is True
    assert items[0]["replies"] == []   # a status is not a reply
