# AJ301: This file writes the review report in three formats from the SAME table: Excel (pictures in cells), PDF (pictures in a
# AJ302: table) and CSV (text only, because a CSV file cannot hold pictures). Column order: serial no, marked snapshot, updated
# AJ303: snapshot, marked page number, then the other details.
# Differences (4 Dec 2026): the sheet-wide difference clouds get their own Excel sheet, follow the requests in the CSV (Review ID
# D001…, Colour DIFFERENCE) and get their own table pages at the end of the PDF report.
import csv, io
from pathlib import Path
from openpyxl import Workbook  # AJ304: openpyxl creates .xlsx files and can embed pictures into cells.
from openpyxl.drawing.image import Image as XlImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from PIL import Image  # AJ305: Pillow shrinks crops to a sensible size before they are embedded (keeps the file small and readable).
from ..config import GENERATED
from ..core import differences, isolated
from ..models import DIFF_RGB, STATUS_LABELS, STATUS_RGB

FILL = {"GREEN": "C6EFCE", "RED": "FFC7CE", "YELLOW": "FFEB9C", "BLUE": "BDD7EE"}  # AJ306: pale cell colours for each status.
# AJ307: (header, Excel width in characters). The first four columns are fixed by the client's request; images sit in columns 2-3.
COLS = [
    ("Sr. No.", 7), ("Snapshot of client comment / markup (marked PDF)", 55), ("Snapshot of change in updated PDF", 55),
    ("Marked PDF page no.", 11), ("Review ID", 9), ("Colour", 9), ("Status", 20), ("Original comment / markup", 40),
    ("Interpreted requested change", 40), ("Original tag/value", 14), ("Requested tag/value", 14), ("Updated PDF page no.", 11),
    ("Marked drawing no.", 24), ("Updated drawing no.", 24), ("Found in updated PDF", 44), ("Explanation (plain language)", 50),
    ("Evidence (GREEN/RED)", 44), ("Reason (YELLOW/BLUE)", 44), ("Method / rule", 28), ("Reviewer override", 12),
    ("Reviewer name", 14), ("Review date", 12), ("Override reason", 30),
]
IMG_COLS = (1, 2)  # AJ308: zero-based positions of the two picture columns inside COLS.
IMG_W, IMG_H, ROW_H = 380, 240, 185  # AJ309: embedded image box in pixels and the matching row height in points.


def _drawing_nos(job, r):
    mi, ui = job.get("marked_info") or [], job.get("updated_info") or []
    mdn = mi[r.marked_page].get("drawing_number", "") if 0 <= r.marked_page < len(mi) else ""
    udn = ui[r.updated_page].get("drawing_number", "") if 0 <= r.updated_page < len(ui) else ""
    return mdn, udn


def _row(job, r, n):
    # AJ310: One table row. The two picture cells are None here; each writer puts the picture (or nothing, for CSV) there.
    mdn, udn = _drawing_nos(job, r)
    st = r.final_status
    return [n, None, None, r.marked_page + 1, r.id, st, STATUS_LABELS[st], r.comment_text or "(no readable text)", r.interpreted,
            r.original_value, r.requested_value, r.updated_page + 1 if r.updated_page >= 0 else "(no matching page)", mdn, udn,
            r.found, r.explanation, r.evidence, r.reason, r.method, r.override_status, r.reviewer_name, r.review_date, r.override_reason]


DIFF_COLS = [("Difference ID", 12), ("Marked PDF page no.", 11), ("Updated PDF page no.", 11), ("Change", 10), ("What changed", 48),
             ("Text added", 24), ("Text removed", 24), ("Ink added (px)", 10), ("Ink removed (px)", 10),
             ("Area on updated page (x0, y0, x1, y1 pt)", 26), ("Area on marked page (pt)", 26), ("Client comment here", 22)]


def _area(rect):
    return ", ".join(f"{v:g}" for v in rect)


def _diff_values(d, reqs):
    here = differences.requests_at(d, reqs)
    return [d["id"], d["marked_page"] + 1, d["updated_page"] + 1, differences.KINDS[d["kind"]], differences.summary(d),
            " ".join(d.get("text_added") or []), " ".join(d.get("text_removed") or []), d["added"], d["removed"],
            _area(d["rect"]), _area(d["marked_rect"]), ", ".join(here) if here else "none"]


def _diff_row(job, d, reqs, n):
    """A difference as a row of the request table (CSV): Review ID D001, Colour DIFFERENCE, no pictures."""
    mi, ui = job.get("marked_info") or [], job.get("updated_info") or []
    mdn = mi[d["marked_page"]].get("drawing_number", "") if 0 <= d["marked_page"] < len(mi) else ""
    udn = ui[d["updated_page"]].get("drawing_number", "") if 0 <= d["updated_page"] < len(ui) else ""
    here = differences.requests_at(d, reqs)
    return [n, None, None, d["marked_page"] + 1, d["id"], "DIFFERENCE", "Difference (drawing changed)",
            "Client comment here: " + ", ".join(here) if here else "(no client comment here)", "",
            " ".join(d.get("text_removed") or []), " ".join(d.get("text_added") or []), d["updated_page"] + 1, mdn, udn,
            differences.summary(d), f"The two clean drawings differ here: {d['added']} px of ink added, {d['removed']} px removed "
            f"(area {_area(d['rect'])} pt on the updated page).", "", "", "Sheet-wide comparison", "", "", "", ""]


def _thumb(path: Path, w, h):
    # AJ311: Scales an image to fit the cell box, keeping its proportions; returns a PNG in memory.
    im = Image.open(path).convert("RGB")
    im.thumbnail((w, h))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    buf.seek(0)
    return buf, im.size


def _cell_anchor(col, row, width, height, column_chars):
    """15 Dec 2026 (user: two snapshots stacked in one cell): pin the picture by BOTH corners inside its own cell
    ("move and size with cells"). With the old one-corner anchor a picture kept its size when Excel hid, filtered, sorted or
    shrank its row, so it slid over the next row's picture. col / row are 1-based; width / height in pixels."""
    cell_w = int(column_chars * 7 + 5)          # Excel's pixel width of a column of `column_chars` characters (Calibri 11)
    cell_h = int(ROW_H * 96 / 72)               # the row height in pixels
    x, y = max(2, (cell_w - width) // 2), 3
    width, height = min(width, cell_w - x - 2), min(height, cell_h - y - 2)
    px = 9525                                   # EMU per pixel
    return TwoCellAnchor(editAs="twoCell", _from=AnchorMarker(col - 1, x * px, row - 1, y * px),
                         to=AnchorMarker(col - 1, (x + width) * px, row - 1, (y + height) * px))


def build_xlsx(job, reqs, out_path=None, statuses=None):
    """statuses (14 December 2026): the result colours to list on the Requests sheet (GREEN, RED, YELLOW, BLUE), as ticked in
    the export dialog; None = all. The Summary still counts every request and names the statuses the report lists."""
    out = out_path or (GENERATED / job["id"] / "review_report.xlsx")
    chosen = [k for k in STATUS_LABELS if statuses is None or k in statuses]
    wb = Workbook()
    s = wb.active
    s.title = "Summary"
    counts = {k: sum(1 for r in reqs if r.final_status == k) for k in STATUS_LABELS}
    ungrouped = sum(1 for r in reqs if r.ungrouped)
    rows = [("PDF review report", ""), ("Marked PDF", job["marked_name"]), ("Updated PDF", job["updated_name"]), ("Total review requests", len(reqs)),
            ("Statuses listed on the Requests sheet", ", ".join(STATUS_LABELS[k] for k in chosen) or "none"),
            ("Requests listed on the Requests sheet", sum(1 for r in reqs if r.final_status in chosen)), ("", "")]
    rows += [(f"{k} - {lab}", counts[k]) for k, lab in STATUS_LABELS.items()]
    rows += [("", ""), ("Unmatched marked pages", ", ".join(str(p + 1) for p in job.get("unmatched_marked", [])) or "none"),
             ("Unmatched updated pages", ", ".join(str(p + 1) for p in job.get("unmatched_updated", [])) or "none"),
             ("Ungrouped marks (requests listing a mark that has no comment of its own)", ungrouped),
             ("Total marks detected", len(job.get("marks", {}))), ("Marks accounted for in requests", len({m for r in reqs for m in r.mark_ids}))]
    diffs = job.get("differences")
    if diffs is None:
        rows += [("", ""), ("Differences between the two PDFs (clouds)", "not checked (comparison made before 4 December 2026)")]
    else:
        kinds = [sum(1 for d in diffs if d["kind"] == k) for k in differences.KINDS]
        rows += [("", ""), ("Differences between the two PDFs (clouds)", len(diffs)),
                 ("Added / removed / changed", " / ".join(map(str, kinds))),
                 ("Differences with no client comment on them", sum(1 for d in diffs if not differences.requests_at(d, reqs))),
                 ("Pages where differences could not be checked", ", ".join(map(str, job.get("differences_failed") or [])) or "none")]
    for i, (a, b) in enumerate(rows, 1):
        s.cell(i, 1, a).font = Font(bold=i == 1 or a.split(" ")[0] in STATUS_LABELS)
        s.cell(i, 2, b)
        if a.split(" ")[0] in STATUS_LABELS:
            s.cell(i, 1).fill = PatternFill("solid", fgColor=FILL[a.split(" ")[0]])
    s.column_dimensions["A"].width, s.column_dimensions["B"].width = 70, 40

    w = wb.create_sheet("Requests")
    thin = Side(style="thin", color="999999")
    for c, (h, wd) in enumerate(COLS, 1):
        cell = w.cell(1, c, h)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="404040")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        w.column_dimensions[get_column_letter(c)].width = wd
    w.freeze_panes = "B2"
    gen = GENERATED / job["id"]
    listed = [r for r in reqs if r.final_status in chosen]
    for i, r in enumerate(listed, 2):
        for c, v in enumerate(_row(job, r, i - 1), 1):
            cell = w.cell(i, c, v)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        w.cell(i, 6).fill = w.cell(i, 7).fill = PatternFill("solid", fgColor=FILL[r.final_status])
        w.row_dimensions[i].height = ROW_H
        for col, rel in ((IMG_COLS[0] + 1, r.crop_marked), (IMG_COLS[1] + 1, r.crop_updated)):
            p = gen / rel if rel else None
            if p and p.exists():
                buf, size = _thumb(p, IMG_W, IMG_H)
                img = XlImage(buf)
                img.width, img.height = size
                img.anchor = _cell_anchor(col, i, *size, COLS[col - 1][1])
                w.add_image(img)
    w.auto_filter.ref = f"A1:{get_column_letter(len(COLS))}{len(listed) + 1}"
    if job.get("differences"):
        x = wb.create_sheet("Differences")
        for c, (h, wd) in enumerate(DIFF_COLS, 1):
            cell = x.cell(1, c, h)
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="404040")
            cell.alignment = Alignment(wrap_text=True, vertical="center")
            x.column_dimensions[get_column_letter(c)].width = wd
        x.freeze_panes = "B2"
        for i, d in enumerate(job["differences"], 2):
            for c, v in enumerate(_diff_values(d, reqs), 1):
                cell = x.cell(i, c, v)
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
            x.cell(i, 1).font = Font(bold=True, color="CC1A99")
        x.auto_filter.ref = f"A1:{get_column_letter(len(DIFF_COLS))}{len(job['differences']) + 1}"
    wb.save(out)
    return out


def build_csv(job, reqs, out_path=None):
    # AJ312: ONE plain .csv file. CSV cannot contain pictures, so the two snapshot columns are left out here; the Excel and PDF
    # AJ313: reports carry them. Everything else keeps the same order, and Sr. No. matches the other two formats.
    out = out_path or (GENERATED / job["id"] / "review_report.csv")
    keep = [i for i in range(len(COLS)) if i not in IMG_COLS]
    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow([COLS[i][0] for i in keep])
    for n, r in enumerate(reqs, 1):
        row = _row(job, r, n)
        wr.writerow([row[i] for i in keep])
    for n, d in enumerate(job.get("differences") or [], len(reqs) + 1):
        row = _diff_row(job, d, reqs, n)
        wr.writerow([row[i] for i in keep])
    Path(out).write_text("﻿" + buf.getvalue(), encoding="utf-8", newline="")  # AJ314: the BOM makes Excel open UTF-8 text correctly.
    return out


def build_pdf(job, reqs, out_path=None):
    # AJ315: Runs in the isolated worker like every other PyMuPDF job, so an engine crash cannot take the web server down.
    out = out_path or (GENERATED / job["id"] / "review_report.pdf")
    return isolated.invoke("app.outputs.reports:_build_pdf", job, reqs, str(out))


def _jpeg(path: Path):
    # AJ316: The crops are large PNGs; a 700x440 JPEG is sharp enough at the size shown in the PDF and keeps the file small.
    im = Image.open(path).convert("RGB")
    im.thumbnail((700, 440))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return buf.getvalue()


def _fit_text(page, rect, text, size=8.0):
    # AJ317: Writes text into a box, shrinking the font until it fits; if even the smallest size overflows the text is cut with "...".
    while size >= 5:
        if page.insert_textbox(rect, text, fontsize=size, fontname="helv") >= 0:
            return
        size -= 0.5
    cut = text
    while len(cut) > 20:
        cut = cut[: int(len(cut) * 0.85)]
        if page.insert_textbox(rect, cut.rstrip() + "...", fontsize=5, fontname="helv") >= 0:
            return


def _build_pdf(job, reqs, out):
    # AJ318: A3 landscape table, ~5 rows per page: Sr. No. | marked snapshot | updated snapshot | page no. | request | comment | findings.
    import pymupdf as fitz
    W, H, M, HEAD, ROW = 1190, 842, 20, 26, 150
    widths = [34, 235, 235, 48, 140, 225, 233]
    heads = ["Sr. No.", "Snapshot of client comment / markup (marked PDF)", "Snapshot of change in updated PDF", "Marked PDF page no.",
             "Request", "Original comment / interpreted request", "Found / reason / explanation"]
    xs = [M]
    for wd in widths:
        xs.append(xs[-1] + wd)
    gen = GENERATED / job["id"]
    doc = fitz.open()
    try:
        page, y = None, 0
        per_page = (H - 2 * M - HEAD) // ROW
        for n, r in enumerate(reqs):
            if page is None or (n % per_page == 0):
                page = doc.new_page(width=W, height=H)
                y = M
                page.insert_textbox(fitz.Rect(M, 4, W - M, M), f"Review report - {job['marked_name']} vs {job['updated_name']}", fontsize=8, fontname="helv")
                for i, h in enumerate(heads):
                    cell = fitz.Rect(xs[i], y, xs[i + 1], y + HEAD)
                    page.draw_rect(cell, color=(0.3, 0.3, 0.3), fill=(0.25, 0.25, 0.25), width=0.5)
                    page.insert_textbox(cell + (2, 3, -2, -1), h, fontsize=7, fontname="helv", color=(1, 1, 1))
                y += HEAD
            mdn, udn = _drawing_nos(job, r)
            st = r.final_status
            for i in range(len(widths)):
                page.draw_rect(fitz.Rect(xs[i], y, xs[i + 1], y + ROW), color=(0.6, 0.6, 0.6), width=0.5)
            _fit_text(page, fitz.Rect(xs[0] + 3, y + 3, xs[1] - 3, y + ROW - 3), str(n + 1), 9)
            for col, rel in ((1, r.crop_marked), (2, r.crop_updated)):
                p = gen / rel if rel else None
                if p and p.exists():
                    page.insert_image(fitz.Rect(xs[col] + 3, y + 3, xs[col + 1] - 3, y + ROW - 3), stream=_jpeg(p), keep_proportion=True)
                else:
                    _fit_text(page, fitz.Rect(xs[col] + 4, y + 4, xs[col + 1] - 4, y + 40), "(no image)", 8)
            _fit_text(page, fitz.Rect(xs[3] + 3, y + 3, xs[4] - 3, y + ROW - 3), str(r.marked_page + 1), 12)
            band = fitz.Rect(xs[4] + 1, y + 1, xs[5] - 1, y + 16)
            page.draw_rect(band, fill=STATUS_RGB[st], width=0)
            page.insert_textbox(band + (3, 1, 0, 6), f"{r.id}  {st}", fontsize=8, fontname="helv", color=(1, 1, 1))
            info = [STATUS_LABELS[st], f"Updated page: {r.updated_page + 1 if r.updated_page >= 0 else 'no matching page'}",
                    f"Tag: {r.original_value or '-'} -> {r.requested_value or '-'}", f"Marked dwg: {mdn or '-'}", f"Updated dwg: {udn or '-'}",
                    f"Method: {r.method}"]
            if r.override_status:
                info.append(f"Override: {r.override_status} by {r.reviewer_name} {r.review_date}")
            _fit_text(page, fitz.Rect(xs[4] + 3, y + 19, xs[5] - 3, y + ROW - 3), "\n".join(info), 7.5)
            _fit_text(page, fitz.Rect(xs[5] + 3, y + 3, xs[6] - 3, y + ROW - 3),
                      f"COMMENT: {r.comment_text or '(no readable text)'}\n\nREQUEST: {r.interpreted or '-'}", 8)
            _fit_text(page, fitz.Rect(xs[6] + 3, y + 3, xs[7] - 3, y + ROW - 3),
                      f"FOUND: {r.found or '-'}\n\n{'EVIDENCE' if st in ('GREEN', 'RED') else 'REASON'}: {r.evidence or r.reason or '-'}\n\n"
                      f"EXPLANATION: {r.explanation or '-'}", 7.5)
            y += ROW
        if not reqs:
            page = doc.new_page(width=W, height=H)
            page.insert_textbox(fitz.Rect(M, M, W - M, 60), "No review requests were found.", fontsize=12, fontname="helv")
        _difference_pages(doc, job, reqs, len(reqs), W, H, M)
        doc.save(out)
    finally:
        doc.close()
    return out


def _difference_pages(doc, job, reqs, numbered, W, H, M):
    """The difference clouds as a text table after the requests (Sr. No. goes on from the requests)."""
    import pymupdf as fitz
    diffs = job.get("differences") or []
    widths = [34, 60, 48, 48, 64, 420, 180, W - 2 * M - 34 - 60 - 48 - 48 - 64 - 420 - 180]
    heads = ["Sr. No.", "Difference ID", "Marked PDF page no.", "Updated PDF page no.", "Change", "What changed",
             "Client comment here", "Area on updated page (pt)"]
    xs = [M]
    for wd in widths:
        xs.append(xs[-1] + wd)
    HEAD, ROW = 26, 16
    per_page = (H - 2 * M - HEAD) // ROW
    page = None
    for n, d in enumerate(diffs):
        if n % per_page == 0:
            page = doc.new_page(width=W, height=H)
            page.insert_textbox(fitz.Rect(M, 4, W - M, M), f"Differences between the two PDFs ({len(diffs)}, magenta clouds in the "
                                f"annotated PDF) - {job['marked_name']} vs {job['updated_name']}", fontsize=8, fontname="helv")
            for i, h in enumerate(heads):
                cell = fitz.Rect(xs[i], M, xs[i + 1], M + HEAD)
                page.draw_rect(cell, color=(0.3, 0.3, 0.3), fill=(0.25, 0.25, 0.25), width=0.5)
                page.insert_textbox(cell + (2, 3, -2, -1), h, fontsize=7, fontname="helv", color=(1, 1, 1))
        y = M + HEAD + ROW * (n % per_page)
        here = differences.requests_at(d, reqs)
        values = [str(numbered + n + 1), d["id"], str(d["marked_page"] + 1), str(d["updated_page"] + 1), differences.KINDS[d["kind"]],
                  differences.summary(d), ", ".join(here) if here else "none", _area(d["rect"])]
        for i, value in enumerate(values):
            page.draw_rect(fitz.Rect(xs[i], y, xs[i + 1], y + ROW), color=(0.6, 0.6, 0.6), width=0.5)
            _fit_text(page, fitz.Rect(xs[i] + (7 if i == 1 else 3), y + 2, xs[i + 1] - 3, y + ROW), value, 7.5)
        page.draw_rect(fitz.Rect(xs[1] + 1, y + 1, xs[1] + 4, y + ROW - 1), color=None, fill=DIFF_RGB, width=0)   # magenta: a difference
