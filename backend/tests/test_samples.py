# AJ331: Real supplied sample pairs verify coverage, verdict contracts, exports and the reported R005 case.
from pathlib import Path
import pytest
import pymupdf as fitz
from openpyxl import load_workbook
from .helpers import process
from app.outputs.annotated_pdf import build_annotated_pdf
from app.outputs.reports import build_xlsx
from app.core import differences

SAMPLES = Path(r"D:\Ashi\Projects\Pdf to Pdf Comparision\Sample PDF")
pytestmark = pytest.mark.skipif(not SAMPLES.exists(), reason="sample PDFs not available")


@pytest.fixture(scope="module", params=["01", "02"])
def sample(request):
    n = request.param
    return process(SAMPLES / f"Markup {n}.pdf", SAMPLES / f"Update {n}.pdf")


def test_every_mark_accounted_for(sample):
    job, reqs = sample
    assert len(job["marks"]) > 0
    assert {m for r in reqs for m in r.mark_ids} == set(job["marks"])  # AJ333: no mark silently omitted


def test_pages_matched_and_aligned(sample):
    job, _ = sample
    assert len(job["pairs"]) == 1 and not job["unmatched_marked"] and job["pairs"][0]["alignment"]["ok"]


def test_status_rules_are_consistent(sample):
    job, reqs = sample
    if job["marked_name"] == "Markup 01.pdf":
        r005 = next(r for r in reqs if r.id == "R005")
        assert r005.findings["leader_marked_tip"] == pytest.approx([1213.2, 761.6], abs=1)
        assert r005.findings["leader_candidate"]["tag"] == "MT-201"
        assert r005.status == "YELLOW" and r005.drawing_change == "UNCLASSIFIED"
        assert r005.updated_rect == r005.findings["leader_candidate"]["rect"]
    for r in reqs:
        assert r.status in ("GREEN", "RED", "YELLOW", "BLUE")
        if r.status in ("GREEN", "RED"):
            assert r.evidence and r.location_mapped, r.id  # AJ334: GREEN/RED always carry evidence and a mapped location
        if r.status == "YELLOW":
            assert r.interpreted and r.reason, r.id        # AJ335: YELLOW means understood: interpretation present, reason given
        if r.status == "BLUE":
            assert r.interpreted == "" and r.reason, r.id  # AJ336: BLUE keeps the interpretation blank


def test_outputs_generated(sample, tmp_path):
    job, reqs = sample
    out = build_annotated_pdf(job, reqs, tmp_path / "a.pdf")
    page = fitz.open(str(out))[0]
    annots = list(page.annots())
    boxes = [a for a in annots if a.type[1] == "Square" and a.info["subject"] != "Difference"]
    clouds = {}   # 4 December 2026: the magenta clouds; since 7 December a large difference has one cloud per part
    for a in annots:
        if a.info["subject"] == "Difference":
            clouds.setdefault(a.info["title"], []).append(a.rect * page.rotation_matrix)
    assert len(boxes) == len([r for r in reqs if r.updated_rect])
    for b in boxes:
        assert (page.rect + (-1, -1, 1, 1)).contains(b.rect * page.rotation_matrix)  # AJ337: every box lies on the page
    assert sorted(clouds) == [d["id"] for d in job["differences"]] and clouds
    for d in job["differences"]:   # each part has its cloud around it, also on a rotated sheet; together they cover the rect
        assert len(clouds[d["id"]]) == len(differences.clouds(d)), d["id"]
        for part in differences.clouds(d):
            assert any(c.contains(fitz.Rect(part)) for c in clouds[d["id"]]), (d["id"], part)
        union = fitz.Rect(clouds[d["id"]][0])
        for c in clouds[d["id"]][1:]:
            union |= c
        assert union.contains(fitz.Rect(d["rect"])), d["id"]
    wb =load_workbook(build_xlsx(job, reqs, tmp_path / "r.xlsx"))
    assert len(wb["Requests"]._images) >= len(reqs)
