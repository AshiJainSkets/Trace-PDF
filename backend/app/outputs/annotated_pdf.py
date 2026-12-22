# AJ289: This file writes the downloadable annotated COPY of the updated PDF: coloured transparent boxes, review-id labels,
# AJ290: explanation notes and a four-colour legend. The uploaded original file is never opened for writing.
# Readability (Nov 2026): each box is coloured by its RESULT (green resolved, red unresolved, amber needs review, blue
# unreadable), carries a filled label "R3  Verified resolved", and a summary page at the end lists every request with a
# link to its sheet. The drawing-change type (added / modified / deleted) is in the label and the note.
# Differences (4 Dec 2026): every place where the two clean drawings differ gets a magenta cloud annotation (subject
# "Difference", like Bluebeam's Compare Documents), under the result boxes; a list of them follows the request summary.
import pymupdf as fitz  # AJ291: PyMuPDF can add real PDF annotations (rectangles, notes) to a page.
from ..core import differences, isolated
from ..config import GENERATED
from ..core.rendering import render_gray
from ..models import DIFF_RGB, STATUS_LABELS, STATUS_RGB, CHANGE_LABELS

ORDER = ("GREEN", "RED", "YELLOW", "BLUE")
INK = {"GREEN": (0.0, 0.5, 0.16), "RED": (0.8, 0.07, 0.07), "YELLOW": (0.62, 0.42, 0.0), "BLUE": (0.08, 0.3, 0.85)}  # text on white
ON_FILL = {"GREEN": (1, 1, 1), "RED": (1, 1, 1), "YELLOW": (0.1, 0.1, 0.1), "BLUE": (1, 1, 1)}                  # text on the colour
DARK, GREY = (0.12, 0.15, 0.19), (0.42, 0.46, 0.5)


def _empty_corner(gray, w, h):
    # AJ292: Finds the page corner with the least ink to hold the legend and "location not mapped" markers, so important
    # AJ293: drawing content is not covered. Returns (x, y, 'left'|'right', 'top'|'bottom').
    H, W = gray.shape
    best = None
    for cx, sx in ((0, "left"), (W - w, "right")):
        for cy, sy in ((0, "top"), (H - h, "bottom")):
            ink = float((gray[cy:cy + h, cx:cx + w] < 150).mean())
            if best is None or ink < best[0]:
                best = (ink, cx, cy, sx, sy)
    return best[1:]


def build_annotated_pdf(job, reqs, out_path=None):
    # AJ294: Runs the real work in the isolated worker so a MuPDF crash cannot take the web server down.
    return isolated.invoke("app.outputs.annotated_pdf:_build", job, reqs, str(out_path) if out_path else None)


def _note(r):
    st, change = r.final_status, r.drawing_change
    lines = [f"{r.id} - {STATUS_LABELS[st]} [{st}]",
             f"Request: {r.interpreted or r.comment_text or '-'}",
             f"Found: {r.found or '-'}",
             f"Why: {r.explanation or r.evidence or r.reason or '-'}",
             f"Drawing box: {CHANGE_LABELS[change]}"]
    if r.override_status:
        lines.append(f"Reviewer override by {r.reviewer_name}: {r.override_reason}")
    return "\n".join(lines)


def _build(job, reqs, out_path=None):
    # AJ295: Opens a COPY of the updated pdf from the upload folder, draws on it, and saves under generated/<job>/.
    out = out_path or (GENERATED / job["id"] / "updated_annotated.pdf")
    doc = fitz.open(job["updated_path"])
    try:
        sheets = len(doc)
        diffs = job.get("differences") or []
        by_page, diff_page = {}, {}
        for r in reqs:
            if r.updated_page >= 0:
                by_page.setdefault(r.updated_page, []).append(r)
        for d in diffs:
            if 0 <= d["updated_page"] < sheets:
                diff_page.setdefault(d["updated_page"], []).append(d)
        for pno in sorted(set(by_page) | set(diff_page)):
            rs, ds = by_page.get(pno, []), diff_page.get(pno, [])
            page = doc[pno]
            dm = page.derotation_matrix  # AJ296: our coordinates are VISIBLE ones; PDF writing needs unrotated ones, so convert.
            gray = render_gray(job["updated_path"], pno, 1.0, annots=False)
            unmapped = [r for r in rs if not r.updated_rect]
            bw, bh = 300, _legend_height(unmapped, ds)
            lx, ly, _, _ = _empty_corner(gray, bw, int(bh))
            for d in ds:  # first, so the result boxes lie on top of the clouds
                _cloud(page, dm, d, reqs)
            for r in rs:
                if r.updated_rect:
                    _box(page, dm, r)
            _legend(page, dm, lx, ly, bw, rs, unmapped, ds)
        _summary(doc, job, reqs, sheets)
        _differences_list(doc, job, diffs, reqs, sheets)
        doc.save(str(out), garbage=3, deflate=True)
    finally:
        doc.close()
    return out


def _box(page, dm, r):
    st, change = r.final_status, r.drawing_change
    colour, note = STATUS_RGB[st], _note(r)
    x0, y0, x1, y1 = r.updated_rect
    box = fitz.Rect(x0 - 3, y0 - 3, x1 + 3, y1 + 3)
    a = page.add_rect_annot(box * dm)
    a.set_colors(stroke=colour, fill=colour)
    a.set_opacity(0.22)  # AJ299: transparent so the drawing underneath stays visible.
    a.set_border(width=2.5, dashes=[4, 2] if change == "UNCLASSIFIED" else None)  # dashed = change not confirmed in the drawing
    a.set_info(title=r.id, content=note)
    a.update()
    # Filled label above the box (below it when the box touches the top edge): "R3  Verified resolved  (modified)"
    text = f"{r.id}  {STATUS_LABELS[st]}" + ("" if change == "UNCLASSIFIED" else f"  ({CHANGE_LABELS[change].lower()})")
    width = fitz.get_text_length(text, "helv", 9) + 10
    top = box.y0 - 16 if box.y0 - 16 >= page.rect.y0 else box.y1 + 2
    left = max(page.rect.x0, min(box.x0, page.rect.x1 - width))
    t = page.add_freetext_annot(fitz.Rect(left, top, left + width, top + 14) * dm, text, fontsize=9, fontname="helv",
                                text_color=ON_FILL[st], fill_color=colour, border_width=0, rotate=page.rotation)
    t.set_info(title=r.id)  # a FreeText shows its Contents, so the long note stays on the box only
    t.update()


def _cloud(page, dm, d, reqs):
    """One difference: a magenta cloud around each part of the changed ink (Square annotations with a cloudy border; a large
    difference has several parts since 7 December 2026, all with the same title and note)."""
    pad = differences.PAD
    for x0, y0, x1, y1 in differences.clouds(d):
        a = page.add_rect_annot(fitz.Rect(x0 - pad, y0 - pad, x1 + pad, y1 + pad) * dm)
        a.set_colors(stroke=DIFF_RGB)
        a.set_border(width=1.2, clouds=1)
        a.set_info(title=d["id"], subject="Difference", content=differences.note(d, reqs))
        a.update()


def _legend_height(unmapped, diffs=()):
    return 30 + 18 * 4 + (18 if diffs else 0) + 20 + (16 + 13 * min(len(unmapped), 10) if unmapped else 0) + 8


def _legend(page, dm, x, y, w, rs, unmapped, diffs=()):
    # AJ300: The four results with their count on this sheet, how to read the box line, then (if any) one line per request
    # whose location could not be mapped.
    h = _legend_height(unmapped, diffs)
    pt = lambda xx, yy: fitz.Point(xx, yy) * dm
    page.draw_rect(fitz.Rect(x, y, x + w, y + h) * dm, color=GREY, fill=(1, 1, 1), width=0.8)
    page.draw_rect(fitz.Rect(x, y, x + w, y + 22) * dm, color=DARK, fill=DARK, width=0)
    page.insert_text(pt(x + 8, y + 15), "Markup Comparison results", fontsize=10.5, fontname="hebo", color=(1, 1, 1), rotate=page.rotation)
    for i, key in enumerate(ORDER):
        yy = y + 30 + 18 * i
        count = sum(1 for r in rs if r.final_status == key)
        page.draw_rect(fitz.Rect(x + 8, yy, x + 24, yy + 12) * dm, color=STATUS_RGB[key], fill=STATUS_RGB[key], width=0.5)
        page.insert_text(pt(x + 32, yy + 10), STATUS_LABELS[key], fontsize=9, fontname="hebo", color=INK[key], rotate=page.rotation)
        page.insert_text(pt(x + w - 74, yy + 10), f"{count} on this sheet", fontsize=8.5, color=DARK, rotate=page.rotation)
    if diffs:   # the difference clouds: the drawing changed there, whether or not a client commented on it
        yy = y + 30 + 18 * 4
        page.draw_rect(fitz.Rect(x + 8, yy, x + 24, yy + 12) * dm, color=DIFF_RGB, width=1.2)
        page.insert_text(pt(x + 32, yy + 10), "Difference (drawing changed)", fontsize=9, fontname="hebo", color=DIFF_RGB, rotate=page.rotation)
        page.insert_text(pt(x + w - 74, yy + 10), f"{len(diffs)} on this sheet", fontsize=8.5, color=DARK, rotate=page.rotation)
    yy = y + 30 + 18 * 4 + (18 if diffs else 0) + 12
    page.insert_text(pt(x + 8, yy), "Solid box: change confirmed in the drawing.  Dashed: not confirmed.", fontsize=7.5, color=GREY,
                     rotate=page.rotation)
    if unmapped:
        page.insert_text(pt(x + 8, yy + 16), "Location not found on this sheet (see the summary page):", fontsize=8, fontname="hebo",
                         color=DARK, rotate=page.rotation)
        for i, r in enumerate(unmapped[:10]):
            page.insert_text(pt(x + 14, yy + 29 + 13 * i), f"{r.id}  {STATUS_LABELS[r.final_status]}", fontsize=8,
                             color=INK[r.final_status], rotate=page.rotation)


def _wrap(text, width, size, font="helv", lines=3):
    """Words wrapped to `width` points, at most `lines` lines (the last one ends with … when text is cut)."""
    out, line = [], ""
    for word in " ".join(str(text).split()).split(" "):
        trial = f"{line} {word}".strip()
        if fitz.get_text_length(trial, font, size) <= width or not line:
            line = trial
        else:
            out.append(line)
            line = word
    out.append(line)
    if len(out) > lines:
        out = out[:lines]
        while out[-1] and fitz.get_text_length(out[-1] + " ...", font, size) > width:
            out[-1] = out[-1][:-1]
        out[-1] += " ..."
    return out


def _summary(doc, job, reqs, sheets):
    """Summary page(s) after the sheets: totals per result, then one row per request with a link to its sheet."""
    W, H, M = SW, SH, SM
    cols = [("ID", 46), ("Sheet", 40), ("Result", 150), ("Requested", 230), ("Found / why", W - 2 * M - 46 - 40 - 150 - 230)]
    rows = sorted(reqs, key=lambda r: (ORDER.index(r.final_status) if r.final_status in ORDER else 9, r.marked_page, r.id))
    new_page = lambda first: _list_page(doc, job, "Markup Comparison summary" + ("" if first else " (continued)"))
    header = lambda page, y: _list_header(page, y, cols)

    page, x, y = new_page(True), M, 74
    for key in ORDER:  # one chip per result with its total
        label = f"{sum(1 for r in reqs if r.final_status == key)}  {STATUS_LABELS[key]}"
        w = fitz.get_text_length(label, "hebo", 10) + 22
        page.draw_rect(fitz.Rect(x, y, x + w, y + 22), color=None, fill=STATUS_RGB[key], width=0)
        page.insert_text((x + 11, y + 15), label, fontsize=10, fontname="hebo", color=ON_FILL[key])
        x += w + 10
    if job.get("differences"):   # the differences: an outlined chip on a line of its own, as the clouds are not a result
        y += 28
        label = f"{len(job['differences'])}  Differences (magenta clouds, listed after this table)"
        w = fitz.get_text_length(label, "hebo", 10) + 22
        page.draw_rect(fitz.Rect(M, y, M + w, y + 22), color=DIFF_RGB, width=1.4)
        page.insert_text((M + 11, y + 15), label, fontsize=10, fontname="hebo", color=DIFF_RGB)
    page.insert_text((M, y + 38), "Click a row to open its sheet. The boxes on the sheets use the same colours; the pop-up note on each "
                                  "box has the full explanation.", fontsize=8.5, color=GREY)
    y = header(page, y + 48)
    for index, r in enumerate(rows):
        st = r.final_status
        texts = [[r.id], [str(r.updated_page + 1) if r.updated_page >= 0 else "-"],
                 _wrap(STATUS_LABELS[st], cols[2][1] - 14, 8, "hebo", 2) + (["(reviewer override)"] if r.override_status else []),
                 _wrap(r.interpreted or r.comment_text or "-", cols[3][1] - 8, 8),
                 _wrap(r.found or r.explanation or r.evidence or r.reason or "-", cols[4][1] - 8, 8)]
        height = 8 + 10.5 * max(len(t) for t in texts)
        if y + height > H - M:
            page = new_page(False)
            y = header(page, 70)
        if index % 2:
            page.draw_rect(fitz.Rect(M, y, W - M, y + height), color=None, fill=(0.965, 0.972, 0.98), width=0)
        bar = M + cols[0][1] + cols[1][1]
        page.draw_rect(fitz.Rect(bar + 2, y + 3, bar + 6, y + height - 3), color=None, fill=STATUS_RGB[st], width=0)  # result colour bar
        cx = M
        for column, ((_, width), lines) in enumerate(zip(cols, texts)):
            for n, line in enumerate(lines):
                page.insert_text((cx + (10 if column == 2 else 4), y + 11 + 10.5 * n), line, fontsize=8,
                                 fontname="hebo" if column == 0 or (column == 2 and line != "(reviewer override)") else "helv", color=INK[st] if column == 2 else DARK)
            cx += width
        page.draw_line((M, y + height), (W - M, y + height), color=(0.86, 0.88, 0.9), width=0.5)
        if 0 <= r.updated_page < sheets:
            page.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(M, y, W - M, y + height), "page": r.updated_page, "to": fitz.Point(0, 0)})
        y += height
    if not rows:
        page.insert_text((M, y + 16), "No requests were found in the marked PDF.", fontsize=10, color=GREY)


SW, SH, SM = 842, 595, 36   # summary pages: A4 landscape, margin


def _list_page(doc, job, title):
    page = doc.new_page(width=SW, height=SH)
    page.draw_rect(fitz.Rect(0, 0, SW, 56), color=DARK, fill=DARK, width=0)
    page.insert_text((SM, 32), title, fontsize=17, fontname="hebo", color=(1, 1, 1))
    names = f"Marked: {job.get('marked_name', '')}     Updated: {job.get('updated_name', '')}"
    page.insert_text((SM, 48), names[:150], fontsize=8.5, color=(0.8, 0.84, 0.88))
    return page


def _list_header(page, y, cols):
    page.draw_rect(fitz.Rect(SM, y, SW - SM, y + 18), color=None, fill=(0.9, 0.92, 0.94), width=0)
    cx = SM
    for title, width in cols:
        page.insert_text((cx + 4, y + 12.5), title, fontsize=8.5, fontname="hebo", color=DARK)
        cx += width
    return y + 18


def _differences_list(doc, job, diffs, reqs, sheets):
    """After the request summary: one row per difference cloud, with a link to its sheet (Bluebeam lists its Difference
    markups the same way). 'Client comment' is empty where nobody commented on the change, as with a new blank tag."""
    if not diffs:
        return
    cols = [("ID", 46), ("Sheet", 40), ("Change", 64), ("What changed", 380), ("Client comment here", SW - 2 * SM - 46 - 40 - 64 - 380)]
    page = _list_page(doc, job, "Differences between the two PDFs")
    page.insert_text((SM, 74), f"{len(diffs)} places where the two drawings differ, found by comparing the whole sheets (also where "
                               "nobody commented). Click a row to open its sheet.", fontsize=8.5, color=GREY)
    y = _list_header(page, 84, cols)
    for index, d in enumerate(diffs):
        here = differences.requests_at(d, reqs)
        texts = [[d["id"]], [str(d["updated_page"] + 1)], [differences.KINDS[d["kind"]]], _wrap(differences.summary(d), cols[3][1] - 8, 8, lines=2),
                 _wrap(", ".join(here) if here else "none", cols[4][1] - 8, 8, lines=2)]
        height = 8 + 10.5 * max(len(t) for t in texts)
        if y + height > SH - SM:
            page = _list_page(doc, job, "Differences between the two PDFs (continued)")
            y = _list_header(page, 70, cols)
        if index % 2:
            page.draw_rect(fitz.Rect(SM, y, SW - SM, y + height), color=None, fill=(0.965, 0.972, 0.98), width=0)
        cx = SM
        for column, ((_, width), lines) in enumerate(zip(cols, texts)):
            for n, line in enumerate(lines):
                page.insert_text((cx + 4, y + 11 + 10.5 * n), line, fontsize=8, fontname="hebo" if column == 0 else "helv",
                                 color=DIFF_RGB if column == 2 else DARK)
            cx += width
        page.draw_line((SM, y + height), (SW - SM, y + height), color=(0.86, 0.88, 0.9), width=0.5)
        if d["updated_page"] < sheets:
            page.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(SM, y, SW - SM, y + height), "page": d["updated_page"], "to": fitz.Point(0, 0)})
        y += height
