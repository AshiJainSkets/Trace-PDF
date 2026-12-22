# AJ338: Tests on small synthetic PDFs whose correct answers are known. They prove each of the four statuses can be produced
# AJ339: for the right reason, and that GREEN needs evidence at the mapped location (not elsewhere on the page).
import csv
import hashlib
import pytest
import pymupdf as fitz
from openpyxl import load_workbook
from .helpers import make_marked, make_updated, process, find, ADD_LOC, LINE_Y, TAG_LOC
from app.core import differences
from app.models import STATUS_LABELS
from app.outputs.annotated_pdf import build_annotated_pdf
from app.outputs.reports import COLS, build_xlsx, build_csv, build_pdf


@pytest.fixture(scope="module")
def marked(tmp_path_factory):
    p = tmp_path_factory.mktemp("syn") / "marked.pdf"
    make_marked(p)
    return p


@pytest.fixture(scope="module")
def resolved(marked, tmp_path_factory):
    u = tmp_path_factory.mktemp("res") / "updated.pdf"
    make_updated(u, tag1="MT-201", add_tag="AB-100", line=False)
    return process(marked, u), u


@pytest.fixture(scope="module")
def unresolved(marked, tmp_path_factory):
    u = tmp_path_factory.mktemp("unres") / "updated.pdf"
    make_updated(u)  # AJ340: identical to the original: nothing was done
    return process(marked, u), u


def test_every_mark_is_accounted_for(resolved):
    (job, reqs), _ = resolved
    assert len(job["marks"]) == 7
    assert {m for r in reqs for m in r.mark_ids} == set(job["marks"])


def test_resolved_tag_replace_is_green(resolved):
    (job, reqs), _ = resolved
    r = find(reqs, "MT-201", "tag_replace")
    assert r.status == "GREEN" and "SF-206" in r.original_value and r.location_mapped


def test_resolved_tag_add_is_green(resolved):
    (job, reqs), _ = resolved
    added = find(reqs, "AB-100")
    assert added.status == "GREEN" and added.drawing_change == "ADDED"


def test_resolved_line_removal_is_green(resolved):
    (job, reqs), _ = resolved
    objs = [r for r in reqs if r.kind == "object_remove"]
    assert sorted(r.status for r in objs) == ["GREEN", "YELLOW"]  # single line removed = GREEN, double line = ambiguous YELLOW


def test_unresolved_is_red(unresolved):
    (job, reqs), _ = unresolved
    assert find(reqs, "MT-201", "tag_replace").status == "RED"
    assert find(reqs, "AB-100").status == "RED"
    assert sorted(r.status for r in reqs if r.kind == "object_remove") == ["RED", "YELLOW"]
    assert find(reqs, "Remove this wall").status == "RED"


def test_readable_but_uncertain_is_yellow_with_interpretation(unresolved):
    (job, reqs), _ = unresolved
    r = find(reqs, "review circulation")
    assert r.status == "YELLOW" and r.interpreted and r.reason


def test_unreadable_is_blue_and_blank(unresolved):
    (job, reqs), _ = unresolved
    blues = [r for r in reqs if r.status == "BLUE"]
    assert len(blues) == 1 and blues[0].interpreted == "" and blues[0].reason and blues[0].crop_marked


def test_blue_can_be_transcribed_and_rerun(unresolved):
    from app.core import review
    (job, reqs), _ = unresolved
    blue = [r for r in reqs if r.status == "BLUE"][0]
    r = review.rerun(job["id"], blue.id, {"transcription": "Add a window here"})
    assert r.status != "BLUE" and r.interpreted  # AJ341: after transcription it is understood (YELLOW or better), never silently BLUE


def test_ui_style_transcription_payload_is_not_wiped(unresolved):
    from app.core import review
    (job, reqs), _ = unresolved
    blue = [r for r in reqs if r.id and r.interpreted == "" and r.kind == "unreadable"][0]
    # AJ342: the web form always sends comment_text (empty for BLUE) together with the transcription; the transcription must win.
    r = review.rerun(job["id"], blue.id, {"comment_text": "", "original_value": "", "requested_value": "", "transcription": "Add a window here"})
    assert r.status != "BLUE" and r.comment_text == "Add a window here"


def test_tag_found_elsewhere_is_not_green(marked, tmp_path):
    u = tmp_path / "moved.pdf"
    make_updated(u, tag1="MT-201", add_tag="AB-100", line=False, tag1_at=(TAG_LOC[0] + 300, TAG_LOC[1] + 120))
    job, reqs = process(marked, u)
    r = find(reqs, "MT-201", "tag_replace")
    assert r.status == "YELLOW", (r.status, r.reason)  # AJ343: MT-201 exists on the sheet, but not at the mapped location


def test_shifted_update_is_aligned(marked, tmp_path):
    u = tmp_path / "shift.pdf"
    make_updated(u, dx=14, dy=-9, tag1="MT-201", add_tag="AB-100", line=False)
    job, reqs = process(marked, u)
    assert job["pairs"][0]["alignment"]["ok"]
    assert find(reqs, "MT-201", "tag_replace").status == "GREEN"


def test_unalignable_update_is_yellow_never_green_or_red(marked, tmp_path):
    u = tmp_path / "other.pdf"
    make_updated(u, seed=99, tag1="MT-201", add_tag="AB-100", line=False)
    job, reqs = process(marked, u)
    assert not job["pairs"][0]["alignment"]["ok"]
    assert all(r.status in ("YELLOW", "BLUE") for r in reqs)


def test_annotated_pdf_boxes_and_original_untouched(resolved, tmp_path):
    (job, reqs), upd = resolved
    before = hashlib.sha256(open(job["updated_path"], "rb").read()).hexdigest()
    out = build_annotated_pdf(job, reqs, tmp_path / "a.pdf")
    assert hashlib.sha256(open(job["updated_path"], "rb").read()).hexdigest() == before
    page = fitz.open(str(out))[0]
    rects = {a.info["title"]: a.rect for a in page.annots() if a.type[1] == "Square"}
    g = find(reqs, "MT-201", "tag_replace")
    assert fitz.Rect(TAG_LOC[0], TAG_LOC[1] - 12, TAG_LOC[0] + 35, TAG_LOC[1]).intersects(rects[g.id])  # AJ344: the box really sits on the replaced tag
    assert any("GREEN" in a.info["content"] for a in page.annots())
    annotations = {a.info["title"]: a for a in page.annots() if a.type[1] == "Square"}
    assert "Drawing box: Modified" in annotations[g.id].info["content"]
    assert "Drawing box: Added" in annotations[find(reqs, "AB-100").id].info["content"]
    assert "Drawing box: Deleted" in next(
        annotations[r.id].info["content"] for r in reqs if r.kind == "object_remove" and r.status == "GREEN"
    )


def test_reports_have_embedded_images(resolved, tmp_path):
    (job, reqs), _ = resolved
    x = build_xlsx(job, reqs, tmp_path / "r.xlsx")
    wb = load_workbook(x)
    assert wb.sheetnames == ["Summary", "Requests", "Differences"]
    assert len(wb["Requests"]._images) == 2 * len(reqs)
    # 15 Dec 2026: each snapshot pinned by both corners inside its own cell (move and size with cells), exactly one per
    # picture cell, so hiding / filtering / sorting rows can never stack two pictures
    from openpyxl.utils import get_column_letter
    from app.outputs.reports import ROW_H
    cells = {}
    for img in wb["Requests"]._images:
        a = img.anchor
        assert type(a).__name__ == "TwoCellAnchor" and a.editAs == "twoCell"
        assert (a._from.col, a._from.row) == (a.to.col, a.to.row), "a picture must not reach into another cell"
        assert a.to.rowOff <= ROW_H * 96 / 72 * 9525 and a.to.colOff <= (COLS[a._from.col][1] * 7 + 5) * 9525
        cells[(a._from.row, a._from.col)] = cells.get((a._from.row, a._from.col), 0) + 1
    assert set(cells.values()) == {1} and sorted({c for _, c in cells}) == [1, 2]
    assert sorted({r for r, _ in cells}) == list(range(1, len(reqs) + 1)), "one marked and one updated snapshot in every row"
    head = [c.value for c in wb["Requests"][1]]
    assert head[:4] == ["Sr. No.", COLS[1][0], COLS[2][0], "Marked PDF page no."]
    assert [wb["Requests"].cell(i, 1).value for i in range(2, len(reqs) + 2)] == list(range(1, len(reqs) + 1))
    assert [wb["Differences"].cell(i, 1).value for i in range(2, 5)] == ["D001", "D002", "D003"]
    c = build_csv(job, reqs, tmp_path / "r.csv")
    rows = list(csv.reader(c.read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0][:2] == ["Sr. No.", "Marked PDF page no."] and len(rows) == len(reqs) + 3 + 1
    assert [(row[0], row[2], row[3]) for row in rows[-3:]] == [(str(len(reqs) + n), f"D00{n}", "DIFFERENCE") for n in (1, 2, 3)]
    p = build_pdf(job, reqs, tmp_path / "r.pdf")
    import pymupdf
    d = pymupdf.open(p)
    assert len(d) >= 1 and len(d[0].get_images()) >= 2
    assert "Differences between the two PDFs" in d[-1].get_text() and "D003" in d[-1].get_text()
    d.close()


def test_differences_cover_every_drawing_change(resolved, unresolved):
    """Sheet-wide differences (4 Dec 2026): the three edits of the update are clouded, each next to its request; an update that
    changed nothing has none."""
    (job, reqs), _ = resolved
    d1, d2, d3 = job["differences"]
    assert (d1["kind"], d1["text_added"], d1["text_removed"]) == ("changed", ["MT-201"], ["SF-206"])
    assert (d2["kind"], d2["text_added"]) == ("added", ["AB-100"])
    assert d3["kind"] == "removed" and not d3["text_removed"] and d3["rect"][1] < LINE_Y < d3["rect"][3]
    assert find(reqs, "MT-201", "tag_replace").id in differences.requests_at(d1, reqs)
    assert find(reqs, "AB-100").id in differences.requests_at(d2, reqs)
    assert job["differences_failed"] == []
    (job, _), _ = unresolved
    assert job["differences"] == []


def test_annotated_pdf_clouds_and_list(resolved, tmp_path):
    (job, reqs), _ = resolved
    doc = fitz.open(str(build_annotated_pdf(job, reqs, tmp_path / "a.pdf")))
    page = doc[0]   # annotations stay usable only while their page object lives
    clouds = [a for a in page.annots() if a.info["subject"] == "Difference"]
    assert sorted(a.info["title"] for a in clouds) == ["D001", "D002", "D003"]
    assert all(a.border["clouds"] == 1 for a in clouds)
    assert "Client comment here: none" not in next(a for a in clouds if a.info["title"] == "D001").info["content"]
    assert "Differences between the two PDFs" in doc[-1].get_text()


@pytest.mark.parametrize("unmapped", [0, 3])
def test_legend_box_holds_every_line(unmapped):
    # 4 December 2026: the box was drawn without the Difference row, 18 pt short, and its border crossed the last line
    from types import SimpleNamespace
    from app.outputs import annotated_pdf
    rs = [SimpleNamespace(id=f"R00{i}", final_status="BLUE", updated_rect=None) for i in range(unmapped)]
    doc = fitz.open()   # kept in a name: a page lives only while its document does
    page = doc.new_page(width=400, height=300)
    annotated_pdf._legend(page, fitz.Identity, 20, 20, 300, rs, rs, [{"id": "D001"}])
    box = next(d["rect"] for d in page.get_drawings() if d.get("fill") == (1.0, 1.0, 1.0))
    words = page.get_text("words")
    assert words and all(box.contains(fitz.Rect(w[:4])) for w in words), [w[4] for w in words if not box.contains(fitz.Rect(w[:4]))]


def test_override_requires_name_and_reason(unresolved):
    from app.core import review
    (job, reqs), _ = unresolved
    with pytest.raises(review.ReviewError):
        review.override(job["id"], reqs[0].id, "GREEN", "", "")
    r = review.override(job["id"], reqs[0].id, "GREEN", "Alex", "Checked by eye")
    assert r.final_status == "GREEN" and r.status != "" and r.reviewer_name == "Alex"


def test_upload_validation():
    from app.core import uploads
    with pytest.raises(uploads.UploadError):
        uploads.validate_pdf_bytes(b"hello", "X")
    with pytest.raises(uploads.UploadError):
        uploads.validate_pdf_bytes(b"%PDF-1.4 garbage", "X")


def test_excel_report_lists_only_the_ticked_statuses(resolved, tmp_path):
    """14 December 2026: the export dialog's tick boxes choose which results the Requests sheet lists."""
    (job, reqs), _ = resolved
    keep = sorted({r.final_status for r in reqs})[:1]
    wb = load_workbook(build_xlsx(job, reqs, tmp_path / "some.xlsx", keep))
    listed = [wb["Requests"].cell(i, 7).value for i in range(2, wb["Requests"].max_row + 1)]
    wanted = [r for r in reqs if r.final_status in keep]
    assert len(listed) == len(wanted) and set(listed) == {STATUS_LABELS[keep[0]]}
    assert [wb["Requests"].cell(i, 1).value for i in range(2, len(wanted) + 2)] == list(range(1, len(wanted) + 1))
    assert len(wb["Requests"]._images) == 2 * len(wanted)
    summary = {wb["Summary"].cell(i, 1).value: wb["Summary"].cell(i, 2).value for i in range(1, wb["Summary"].max_row + 1)}
    assert summary["Total review requests"] == len(reqs) and summary["Requests listed on the Requests sheet"] == len(wanted)
