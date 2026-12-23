"""All PDF Tools › Optimize PDF and Convert from PDF: Compress PDF, OCR PDF, PDF to JPG / Word / PowerPoint / Excel.

Every public function runs its work in the isolated PDF worker (core/isolated.py), like the rest of the engine, and writes new
files; the source PDF is never changed. Libraries: PyMuPDF (reading, rendering, image re-compression, table detection),
python-docx (Word), python-pptx (PowerPoint), openpyxl (Excel). OCR PDF reuses the Review & Takeoff OCR (aec._ocr_page,
RapidOCR) and the invisible text layer writer of Export PDF (aec._export_pdf)."""
import io
import re
from pathlib import Path

from . import isolated

# Compress PDF presets: images above dpi_threshold are resampled to dpi_target and re-encoded as JPEG at `quality`.
COMPRESS_LEVELS = {
    "low": {"label": "Less compression (best quality)", "dpi_threshold": 300, "dpi_target": 200, "quality": 85},
    "recommended": {"label": "Recommended", "dpi_threshold": 200, "dpi_target": 150, "quality": 70},
    "extreme": {"label": "Extreme compression (smallest file)", "dpi_threshold": 120, "dpi_target": 96, "quality": 45},
}


def _stem(path):
    return Path(path).stem


# ---- Compress PDF -------------------------------------------------------------------------------------------------
def compress_pdf(path, target, level="recommended"):
    """Smaller copy of `path`: images re-sampled / re-encoded by the preset, then unused objects removed and every stream
    compressed. Returns {"before": bytes, "after": bytes, "images": count}."""
    if level not in COMPRESS_LEVELS:
        raise ValueError(f"level must be one of {sorted(COMPRESS_LEVELS)}.")
    return isolated.invoke("app.core.pdf_convert:_compress_pdf", str(path), str(target), level)


def _compress_pdf(path, target, level):
    import pymupdf
    preset = COMPRESS_LEVELS[level]
    with pymupdf.open(path) as doc:
        images = sum(len(page.get_images(full=True)) for page in doc)
        if images:
            # lossy for colour/grey photos, lossless kept for bitonal scans; only images above the threshold are touched
            doc.rewrite_images(dpi_threshold=preset["dpi_threshold"], dpi_target=preset["dpi_target"], quality=preset["quality"],
                               lossy=True, lossless=True, bitonal=False, color=True, gray=True)
        doc.subset_fonts()   # keep only the glyphs that are used
        doc.save(target, garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, clean=True, use_objstms=1)
    return {"before": Path(path).stat().st_size, "after": Path(target).stat().st_size, "images": images}


# ---- OCR PDF (reuses the Review & Takeoff OCR) --------------------------------------------------------------------
def ocr_pdf(path, target, pages=None, force=False):
    """Searchable copy of `path`: pages without real text (fewer than 5 words), or every chosen page when `force`, are read
    with the existing RapidOCR reader and get an invisible text layer. Returns {"pages": n read, "words": n added}."""
    from . import aec, extraction
    if not aec.ocr_available():
        raise ValueError("OCR is not installed in this copy of Skets Trace PDF.")
    info = aec.pdf_pages(path)
    chosen = list(range(len(info))) if pages is None else list(pages)
    text, words_added = {}, 0
    for p in chosen:
        native = extraction.page_words(str(path), p)
        if len(native) >= 5 and not force:
            continue   # real text already: nothing to add
        words = isolated.invoke("app.core.aec:_ocr_page", str(path), p, info[p]["width"], info[p]["height"])
        text[p] = [w for w in words if w[5] == "ocr"]
        words_added += len(text[p])
    if not text:
        raise ValueError("Every chosen page already has real text, so nothing was read. Tick 'Read every page again' to OCR them anyway.")
    isolated.invoke("app.core.aec:_export_pdf", str(path), str(target), [], text)   # the Export PDF text-layer writer
    return {"pages": len(text), "words": words_added, "target": str(target)}


# ---- PDF to JPG ---------------------------------------------------------------------------------------------------
def pdf_to_jpg(path, folder, pages=None, dpi=150, quality=90):
    """One JPG per page in `folder` (<stem>-p001.jpg …). Returns the file paths."""
    return isolated.invoke("app.core.pdf_convert:_pdf_to_jpg", str(path), str(folder), pages, int(dpi), int(quality))


def _pdf_to_jpg(path, folder, pages, dpi, quality):
    import pymupdf
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    with pymupdf.open(path) as doc:
        for p in (pages if pages is not None else range(len(doc))):
            page = isolated.ready_to_draw(doc, doc[p])
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            target = folder / f"{_stem(path)}-p{p + 1:03d}.jpg"
            pix.save(str(target), jpg_quality=quality)
            out.append(str(target))
    return out


# ---- PDF to Word --------------------------------------------------------------------------------------------------
def pdf_to_word(path, target, mode="editable"):
    """Word document: mode "editable" rebuilds text (fonts, sizes, bold, italic, colour), tables and pictures in page order;
    mode "picture" puts one picture of each page on its own page (exact look, not editable)."""
    return isolated.invoke("app.core.pdf_convert:_pdf_to_word", str(path), str(target), mode)


def _inside(rect, boxes):
    x0, y0, x1, y1 = rect
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in boxes)


def _tables(page):
    """Real tables of a page as [{"bbox", "rows"}]. PyMuPDF's find_tables also reports a drawing's border frame as one huge
    "table" holding the whole sheet; anything covering more than 60 % of the page, or smaller than 2 x 2 cells, or empty,
    is not treated as a table (its text stays normal text)."""
    found = []
    try:
        candidates = page.find_tables().tables
    except Exception:  # noqa: BLE001 - table detection is a bonus; text still comes out
        return found
    page_area = page.rect.width * page.rect.height
    for t in candidates:
        x0, y0, x1, y1 = t.bbox
        rows = [[(c or "").strip() for c in row] for row in t.extract()]
        if (x1 - x0) * (y1 - y0) > 0.6 * page_area or len(rows) < 2 or max(len(r) for r in rows) < 2:
            continue
        if not any(any(cell for cell in row) for row in rows):
            continue
        found.append({"bbox": tuple(t.bbox), "rows": rows})
    return found


def _page_content(page):
    """Text blocks, image blocks and tables of one page, in reading order (top to bottom, then left to right)."""
    tables = [{"kind": "table", **t} for t in _tables(page)]
    boxes = [t["bbox"] for t in tables]
    items = list(tables)
    for block in page.get_text("dict")["blocks"]:
        if _inside(block["bbox"], boxes):
            continue
        if block["type"] == 0 and any(span["text"].strip() for line in block["lines"] for span in line["spans"]):
            items.append({"kind": "text", "bbox": tuple(block["bbox"]), "lines": block["lines"]})
        elif block["type"] == 1 and block.get("image"):
            items.append({"kind": "image", "bbox": tuple(block["bbox"]), "image": block["image"], "ext": block.get("ext", "png")})
    items.sort(key=lambda it: (round(it["bbox"][1] / 4), it["bbox"][0]))
    return items


def _pdf_to_word(path, target, mode):
    import pymupdf
    from docx import Document
    from docx.enum.section import WD_ORIENT, WD_SECTION
    from docx.shared import Pt, RGBColor
    word = Document()
    with pymupdf.open(path) as doc:
        for number, page in enumerate(doc):
            section = word.sections[0] if number == 0 else word.add_section(WD_SECTION.NEW_PAGE)
            w, h = page.rect.width, page.rect.height
            section.page_width, section.page_height = Pt(w), Pt(h)
            section.orientation = WD_ORIENT.LANDSCAPE if w > h else WD_ORIENT.PORTRAIT
            margin = Pt(min(36, w * 0.05))
            section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = margin
            usable = w - 2 * margin.pt
            if mode == "picture":
                pix = page.get_pixmap(dpi=150, alpha=False)
                word.add_picture(io.BytesIO(pix.tobytes("png")), width=Pt(usable))
                continue
            items = _page_content(page)
            if not items:
                word.add_paragraph("")
            for item in items:
                if item["kind"] == "text":
                    for line in item["lines"]:
                        para = word.add_paragraph()
                        para.paragraph_format.space_after = Pt(0)
                        for span in line["spans"]:
                            if not span["text"]:
                                continue
                            run = para.add_run(span["text"])
                            run.font.size = Pt(max(4, round(span["size"], 1)))
                            run.font.bold = bool(span["flags"] & 16) or "bold" in span["font"].lower()
                            run.font.italic = bool(span["flags"] & 2) or "italic" in span["font"].lower()
                            colour = span.get("color", 0)
                            if colour:
                                run.font.color.rgb = RGBColor((colour >> 16) & 255, (colour >> 8) & 255, colour & 255)
                elif item["kind"] == "image":
                    width = min(usable, max(12, item["bbox"][2] - item["bbox"][0]))
                    try:
                        word.add_picture(io.BytesIO(item["image"]), width=Pt(width))
                    except Exception:  # noqa: BLE001 - an image format Word cannot read (e.g. JPX): convert it
                        pix = pymupdf.Pixmap(item["image"])
                        word.add_picture(io.BytesIO(pix.tobytes("png")), width=Pt(width))
                else:
                    rows = item["rows"]
                    table = word.add_table(rows=len(rows), cols=max(len(r) for r in rows))
                    table.style = "Table Grid"
                    for r, row in enumerate(rows):
                        for c, value in enumerate(row):
                            table.cell(r, c).text = value
                    word.add_paragraph("")
    word.save(target)
    return str(target)


# ---- PDF to PowerPoint --------------------------------------------------------------------------------------------
def pdf_to_powerpoint(path, target, dpi=150):
    """One slide per page: the page as a picture filling the slide (layout kept exactly), the page's text in the notes."""
    return isolated.invoke("app.core.pdf_convert:_pdf_to_powerpoint", str(path), str(target), int(dpi))


def _pdf_to_powerpoint(path, target, dpi):
    import pymupdf
    from pptx import Presentation
    from pptx.util import Emu
    EMU_PER_PT = 12700
    deck = Presentation()
    with pymupdf.open(path) as doc:
        first = doc[0].rect
        # PowerPoint allows slides up to 56 inches; scale big sheets (A0 drawings) down, keeping the shape
        scale = min(1.0, (56 * 72) / max(first.width, first.height))
        deck.slide_width, deck.slide_height = Emu(int(first.width * scale * EMU_PER_PT)), Emu(int(first.height * scale * EMU_PER_PT))
        blank = deck.slide_layouts[6]
        for page in doc:
            slide = deck.slides.add_slide(blank)
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            # fit the page into the slide, centred (pages of other shapes keep their proportions)
            sw, sh = deck.slide_width, deck.slide_height
            fit = min(sw / page.rect.width, sh / page.rect.height)
            pw, ph = int(page.rect.width * fit), int(page.rect.height * fit)
            slide.shapes.add_picture(io.BytesIO(pix.tobytes("png")), (sw - pw) // 2, (sh - ph) // 2, width=pw, height=ph)
            text = page.get_text().strip()
            if text:
                slide.notes_slide.notes_text_frame.text = text
    deck.save(target)
    return str(target)


# ---- PDF to Excel -------------------------------------------------------------------------------------------------
def pdf_to_excel(path, target):
    """Excel workbook: every table PyMuPDF finds becomes a sheet (P1-T1, P1-T2, …); a Summary sheet lists them. If a page has
    no table, its text lines go to a "Text" sheet (page, line, then the line split into cells at wide gaps).
    Returns {"tables": n, "text_lines": n, "target": path}."""
    return isolated.invoke("app.core.pdf_convert:_pdf_to_excel", str(path), str(target))


def _number(value):
    """'1,234.50' -> 1234.5 so Excel can calculate with it; anything else stays text."""
    clean = value.replace(",", "").strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", clean):
        return float(clean) if "." in clean else int(clean)
    return value


def _line_cells(line):
    """Splits one text line into cells where the gap between two spans is wider than 2 x the font size (column gaps)."""
    cells, last_x1 = [], None
    for span in line["spans"]:
        text = span["text"].strip()
        if not text:
            continue
        if cells and last_x1 is not None and span["bbox"][0] - last_x1 <= 2 * span["size"]:
            cells[-1] += " " + text
        else:
            cells.append(text)
        last_x1 = span["bbox"][2]
    return cells


def _pdf_to_excel(path, target):
    import pymupdf
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    summary.append(["Sheet", "Page", "Rows", "Columns"])
    head_fill, bold = PatternFill("solid", fgColor="DDEBF7"), Font(bold=True)
    text_sheet, tables, lines = None, 0, 0
    with pymupdf.open(path) as doc:
        for number, page in enumerate(doc):
            found = 0
            for t in _tables(page):
                rows = t["rows"]
                found += 1
                tables += 1
                sheet = book.create_sheet(f"P{number + 1}-T{found}")
                for row in rows:
                    sheet.append([_number(cell) for cell in row])
                for cell in sheet[1]:
                    cell.font, cell.fill = bold, head_fill
                for col in range(1, sheet.max_column + 1):
                    width = max(len(str(sheet.cell(r, col).value or "")) for r in range(1, sheet.max_row + 1))
                    sheet.column_dimensions[get_column_letter(col)].width = min(60, max(8, width + 2))
                summary.append([sheet.title, number + 1, len(rows), max(len(r) for r in rows)])
            if found:
                continue
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    cells = _line_cells(line)
                    if not cells:
                        continue
                    if text_sheet is None:
                        text_sheet = book.create_sheet("Text")
                        text_sheet.append(["Page", "Line"])
                        for cell in text_sheet[1]:
                            cell.font, cell.fill = bold, head_fill
                    lines += 1
                    text_sheet.append([number + 1, lines] + [_number(c) for c in cells])
    for cell in summary[1]:
        cell.font, cell.fill = bold, head_fill
    if not tables:
        summary.append(["(no tables found)", "", "", ""])
    if text_sheet is not None:
        summary.append(["Text", "pages without tables", lines, ""])
    book.save(target)
    return {"tables": tables, "text_lines": lines, "target": str(target)}
