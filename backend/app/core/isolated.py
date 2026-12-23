# AJ176: This file runs the PDF operations that can crash the native MuPDF engine (rendering pages, reading clean text) inside a
# AJ177: separate worker process. On the supplied "Markup 01.pdf" PyMuPDF/MuPDF sometimes corrupts memory after repeated renders and
# AJ178: kills the whole Python process. In a worker, a crash only kills the worker: the call is simply retried in a fresh one.
import re
import threading
import multiprocessing as mp  # AJ179: "spawn" gives each worker a brand-new interpreter with clean memory.
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool


def w_render(path, pno, scale, annots, clip, gray, png, clear=False, thin=False, marks=None):
    # AJ180: Worker-side function (must live at module level so it can be sent to the worker). Renders one page.
    # 21 Dec 2026 (workspace): a clip reaching past the sheet of a page with annotations outside it (Bluebeam reference
    # pictures, callouts... on the pasteboard) draws them too, see _pasteboard. clear: the page viewers' pictures; outside
    # the sheet they are see-through (RGBA), so the canvas grey shows there as in Bluebeam. Every other render is as before.
    # annots="outside": the markups round the sheet only, the sheet itself clean (Markup Comparison's updated page).
    # thin (22 Dec 2026, Line weights off, Ctrl+5): every line of the drawing 1 screen pixel wide, see _thin_lines.
    # marks (22 Dec 2026): the PDF's own annotations that were moved or taken away in the app, see place_marks.
    import pymupdf
    doc = pymupdf.open(path)
    try:
        page = doc[pno]
        if marks:
            page = place_marks(doc, page, marks)
        if annots:
            page = ready_to_draw(doc, page)
        if thin:
            page = _thin_lines(doc, page, path)
            pymupdf.TOOLS.set_graphics_min_line_width(1.0)   # width 0 = MuPDF's hairline, too faint alone: 1 px, solid
        cs = pymupdf.csGRAY if gray else pymupdf.csRGB
        c = pymupdf.Rect(*clip) if clip is not None else None
        matrix = pymupdf.Matrix(scale, scale)
        sheet = pymupdf.Rect(0, 0, page.rect.width, page.rect.height)
        on_sheet = bool(annots) and annots != "outside"
        # whatever the clip asks for round the sheet: the app may have taken the last markup out of it (22 Dec 2026: such a page was
        # drawn a little too large and out of place). Less than a point is the rounding of a sheet's size, not the grey round it.
        if annots and c is not None and not (sheet + (-1.01, -1.01, 1.01, 1.01)).contains(c):
            page, c, sheet = _pasteboard(doc, page, c)
            if (clear or annots == "outside") and not gray:
                pix = _clear_outside(page, matrix, c, sheet, on_sheet)
                if not clear:   # a report crop: white paper all round
                    pix = _on_white(pix)
                if png:
                    return ("png", pix.tobytes("png"))
                return ("raw", pix.width, pix.height, pix.n, bytes(pix.samples))
        pix = page.get_pixmap(matrix=matrix, colorspace=cs, alpha=False, annots=on_sheet, clip=c)
        if png:
            return ("png", pix.tobytes("png"))
        return ("raw", pix.width, pix.height, pix.n, bytes(pix.samples))
    finally:
        if thin:
            pymupdf.TOOLS.set_graphics_min_line_width(0)   # MuPDF's default; the worker's other renders keep real widths
        doc.close()


# Line weights off (user, 22 Dec 2026: "When disabled, all lines should appear with a uniform thin width"). PyMuPDF has no
# render switch for it, so the page's content streams are rewritten in this worker's in-memory copy (the file is never
# written): every "<width> w" becomes "0 w", every "gs" (an ExtGState may set /LW) is followed by "0 w", and each stream
# starts with "0 w" (the default width is 1). Width 0 is the thinnest line the device can draw; with MuPDF's minimum line
# width of 1 px it is one solid pixel at every zoom. Strings, hex strings, comments and inline images are matched first
# and left as they are, so text that reads "2 w" is not touched.
_SEP = rb"[\s\[\]()<>{}/%]"
_THIN_TOKENS = re.compile(rb"(?P<skip>\((?:[^()\\]|\\.|\((?:[^()\\]|\\.|\((?:[^()\\]|\\.)*\))*\))*\)"
                          rb"|<[0-9A-Fa-f\s]*>|%[^\r\n]*|\bBI\b.*?\bID\b.*?\bEI\b)"
                          rb"|(?P<w>(?<!" + _SEP.replace(b"[", b"[^", 1) + rb")[-+]?(?:\d+\.?\d*|\.\d+)\s+w(?!" + _SEP.replace(b"[", b"[^", 1) + rb"))"
                          rb"|(?P<gs>(?<!" + _SEP.replace(b"[", b"[^", 1) + rb")gs(?!" + _SEP.replace(b"[", b"[^", 1) + rb"))", re.S)
_THIN_CACHE, THIN_CACHE_BYTES = {}, 256 * 2 ** 20   # rewritten streams, per file version: zooming re-renders the same page


def thin_stream(data):
    """A content stream with every line width set to 0 (see above)."""
    return b"0 w\n" + _THIN_TOKENS.sub(lambda m: b"0 w" if m.lastgroup == "w" else b"gs 0 w" if m.lastgroup == "gs" else m.group(0), data)


def _thin_lines(doc, page, path):
    """The page's own content and every Form XObject it draws (nested ones too: get_xobjects lists them) with thin lines.
    Several /Contents streams are joined into the first one, as a token may not be split but an operand and its operator
    may sit in different streams. Annotation appearances keep their widths (markups are drawn by the app anyway)."""
    import os
    stat = os.stat(path)
    stamp = (path, stat.st_mtime_ns, stat.st_size)

    def rewritten(key, read):
        data = _THIN_CACHE.get(stamp + key)
        if data is None:
            data = thin_stream(read())
            if sum(map(len, _THIN_CACHE.values())) + len(data) > THIN_CACHE_BYTES:
                _THIN_CACHE.clear()   # ponytail: drop all, not least-recent; a 256 MB cache only overflows on huge sets
            _THIN_CACHE[stamp + key] = data
        return data
    contents = page.get_contents()
    if contents:
        doc.update_stream(contents[0], rewritten(("page", page.number), page.read_contents), compress=False)
        if len(contents) > 1:
            doc.xref_set_key(page.xref, "Contents", f"{contents[0]} 0 R")
    for xref, *_ in page.get_xobjects():
        if doc.xref_get_key(xref, "Subtype")[1] == "/Form":
            doc.update_stream(xref, rewritten(("form", xref), lambda x=xref: doc.xref_stream(x)), compress=False)
    return doc.reload_page(page)


def page_label(page):
    """The page's own name in the PDF ("A-101"), or "" when it has none. PyMuPDF raises "list index out of range" when the
    PDF's label list starts after this page (22 Dec 2026: such a PDF did not open at all), and a label it cannot read must
    never stop a PDF either: it is only a name."""
    try:
        return page.get_label()
    except Exception:
        return ""


# ---- annotations made in other PDF programs (22 Dec 2026) ----------------------------------------------------------------
# A PDF annotation carries its own finished look (/AP, the appearance stream): the frame, fonts, colours, arrow heads and
# cloud bumps exactly as Bluebeam, Acrobat... drew them, and every PDF viewer shows that. From 14 Dec 2026 opening a PDF
# deleted the annotations from the app's copy and drew them again from their basic data (type, points, colour), so callouts
# lost their box and their text landed on the leader. Now they stay in the PDF and the page picture shows them; the app's
# markup only points at one with its MARK_REF (see takeoff.native_offset), and the PDF object is changed only when the user
# moves it, deletes it or makes it an app markup by changing its shape, look or text.
MARK_REF = "SketsRef"   # written into the app's working copy only: Save takes it out again


def drop_key(doc, xref, key):
    """Takes a key out of a PDF object (xref_set_key(..., "null") leaves the key there with nothing in it)."""
    import pymupdf
    pymupdf.mupdf.pdf_dict_dels(pymupdf.mupdf.pdf_new_indirect(pymupdf._as_pdf_document(doc), xref, 0), key)


def mark_refs(doc, page):
    """{ref: xref} of the page's annotations that have a markup in the app."""
    found = {}
    for xref, *_ in page.annot_xrefs():
        kind, value = doc.xref_get_key(xref, MARK_REF)
        if kind == "string":
            found[value] = xref
    return found


def place_marks(doc, page, marks):
    """`marks` {ref: [dx, dy] moved by that much in visible points, or None = not in the PDF any more} applied to the page's
    annotations in `doc`. The objects are edited directly: MuPDF's own annotation calls would draw the looks anew."""
    refs = mark_refs(doc, page)
    for ref, move in marks.items():
        if move and ref in refs:
            for xref in with_replies(doc, page, refs[ref]):
                shift_annot(doc, page, xref, *move)
    drop_annots(doc, page, [refs[ref] for ref, move in marks.items() if move is None and ref in refs])
    return doc.reload_page(page)


def clear_refs(doc):
    """Takes the app's pointers out before a PDF is written for the user."""
    for page in doc:
        for xref in mark_refs(doc, page).values():
            drop_key(doc, xref, MARK_REF)


def shift_annot(doc, page, xref, dx, dy):
    """Move an annotation by (dx, dy) visible points: its /Rect (the look goes with it) and the points of its shape."""
    m = page.derotation_matrix * ~page.transformation_matrix
    vx, vy = dx * m.a + dy * m.c, dx * m.b + dy * m.d

    def moved(text):
        turn = iter(range(10 ** 9))
        return re.sub(r"[-+]?(?:\d+\.?\d*|\.\d+)", lambda n: "%.4f" % (float(n[0]) + (vy if next(turn) % 2 else vx)), text)
    for key in ("Rect", "L", "CL", "Vertices", "QuadPoints", "InkList", "Path"):
        kind, value = doc.xref_get_key(xref, key)
        at = xref
        while kind == "xref":   # the numbers are in an object of their own
            at = int(value.split()[0])
            value = doc.xref_object(at)
            kind = "array" if value.lstrip().startswith("[") else "?"
        if kind != "array":
            continue
        inner = [int(x) for x in re.findall(r"(\d+)\s+\d+\s+R", value)]   # /InkList [10 0 R 11 0 R]
        for stroke in inner:
            doc.update_object(stroke, moved(doc.xref_object(stroke)))
        if not inner:
            doc.xref_set_key(xref, key, moved(value)) if at == xref else doc.update_object(at, moved(value))


def is_reply(doc, xref):
    """A comment on another markup (/IRT, not /RT /Group). The PDF standard: shown in the comments list, not on the page."""
    return doc.xref_get_key(xref, "Subtype")[1] == "/Text" and doc.xref_get_key(xref, "IRT")[0] == "xref" \
        and doc.xref_get_key(xref, "RT")[1] != "/Group"


def look_is_broken(doc, xref):
    """The annotation says it has a look (/AP) but there is no drawing behind it (a missing or empty object)."""
    if "AP" not in doc.xref_get_keys(xref) or doc.xref_get_key(xref, "Subtype")[1] in ("/Widget", "/Popup", "/Link"):
        return False   # no look at all: MuPDF draws the markup itself ("/AP null" stops it from doing so)
    kind, value = doc.xref_get_key(xref, "AP/N")
    streams = [int(x) for x in re.findall(r"(\d+)\s+\d+\s+R", value)] if kind in ("xref", "dict") else []
    if kind == "xref" and 0 < streams[0] < doc.xref_length() and not doc.xref_is_stream(streams[0]):   # a dictionary of states
        streams = [int(x) for x in re.findall(r"(\d+)\s+\d+\s+R", doc.xref_object(streams[0]))]
    return not any(0 < x < doc.xref_length() and doc.xref_is_stream(x) for x in streams)


def ready_to_draw(doc, page):
    """The page of an in-memory copy that is only drawn, its annotations as the PDF standard wants them shown: replies hidden
    (MuPDF puts a note icon on the page for each one, no other viewer does), and a broken look taken out, so MuPDF draws the
    markup from its own points, colour and width (it draws nothing at all for a broken one). Any edit needs the reload:
    without it MuPDF forgets the looks it made for markups that have none."""
    edited = False
    for xref, *_ in page.annot_xrefs():
        if is_reply(doc, xref):
            doc.xref_set_key(xref, "F", "2")   # Hidden
        elif look_is_broken(doc, xref):
            drop_key(doc, xref, "AP")
        else:
            continue
        edited = True
    return doc.reload_page(page) if edited else page


def with_replies(doc, page, xref):
    """The annotation and the replies to it that have no markup in the app: other programs draw a reply's icon on its note."""
    found = [xref]
    for x, *_ in page.annot_xrefs():
        kind, value = doc.xref_get_key(x, "IRT")
        if kind == "xref" and int(value.split()[0]) in found and x not in found and doc.xref_get_key(x, "RT")[1] != "/Group" \
                and doc.xref_get_key(x, MARK_REF)[0] != "string":
            found.append(x)
    return found


def drop_annots(doc, page, xrefs):
    """Take annotations out of the page, with their pop-up windows, replies and review states. Members of a group
    (Bluebeam's Cloud+: a cloud that belongs to its callout) stay, on their own; MuPDF's delete_annot removes them too."""
    gone, listed = set(xrefs), [xref for xref, *_ in page.annot_xrefs()]
    if not gone:
        return
    link = lambda x, key: int(v.split()[0]) if (v := doc.xref_get_key(x, key)[1]).split(" ")[0].isdigit() else 0
    size = -1
    while size != len(gone):   # a reply to a reply goes too
        size = len(gone)
        for x in listed:
            if x not in gone and link(x, "IRT") in gone and doc.xref_get_key(x, "RT")[1] != "/Group" or link(x, "Parent") in gone:
                gone.add(x)
    for x in listed:
        if x not in gone and link(x, "IRT") in gone:
            drop_key(doc, x, "IRT")
            drop_key(doc, x, "RT")
    kind, value = doc.xref_get_key(page.xref, "Annots")
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]))
    doc.xref_set_key(page.xref, "Annots", re.sub(r"\b(\d+)\s+\d+\s+R\b", lambda n: "" if int(n[1]) in gone else n[0], value))


def group_links(doc, hide, pages=None):
    """PyMuPDF leaves out every annotation that points at another one (/IRT: Bluebeam's grouped markups, replies) when it
    copies pages (insert_pdf, fullcopy_page): a client's 79 markups became 45. hide=True before the copy keeps the pointer
    under another name, hide=False on the result puts it back."""
    here, there = ("IRT", "SketsIRT") if hide else ("SketsIRT", "IRT")
    for page in doc if pages is None else [doc[p] for p in pages]:
        for xref, *_ in page.annot_xrefs():
            kind, value = doc.xref_get_key(xref, here)
            if kind == "xref":
                doc.xref_set_key(xref, there, value)
                drop_key(doc, xref, here)


def copy_page(doc, number, to=-1):
    """fullcopy_page (a page copied with its own content and annotations, before page `to`, -1 = at the end) that keeps grouped
    markups and replies, each pointing at its partner on the copy."""
    group_links(doc, True, [number])
    old = [xref for xref, kind, _ in doc[number].annot_xrefs() if kind != 16]   # 16: pop-ups, which are not copied
    doc.fullcopy_page(number, to)
    copy = doc[len(doc) - 1 if to == -1 else to]
    new = [xref for xref, *_ in copy.annot_xrefs()]
    twin = dict(zip(old, new)) if len(old) == len(new) else {}
    for xref in new:
        doc.xref_set_key(xref, "P", f"{copy.xref} 0 R")   # else saving merges it with its twin and both pages share one markup
        kind, value = doc.xref_get_key(xref, "SketsIRT")
        if kind == "xref":
            partner = twin.get(int(value.split()[0]))
            drop_key(doc, xref, "SketsIRT")
            if partner:
                doc.xref_set_key(xref, "IRT", f"{partner} 0 R")
    group_links(doc, False, [number if to == -1 or to > number else number + 1])


def page_info(page, number):
    """What the app keeps of a page of a drawing: its size as seen, its name, the area its markups use outside the sheet
    (workspace) and the refs of the annotations that are markups in the app (natives)."""
    info = {"page": number, "width": page.rect.width, "height": page.rect.height, "label": page_label(page)}
    if area := workspace(page):
        info["workspace"] = area
    if refs := mark_refs(page.parent, page):
        info["natives"] = list(refs)
    return info


def w_mark_picture(path, pno, ref, move, density):
    """One annotation alone on a see-through background, for dragging it: ((x0, y0, x1, y1) where it is now, its raw
    pixels), or None when it is not there."""
    import pymupdf
    with pymupdf.open(path) as doc:
        page = doc[pno]
        xref = mark_refs(doc, page).get(ref)
        if not xref:
            return None
        if move:
            shift_annot(doc, page, xref, *move)
        doc.xref_set_key(page.xref, "Annots", f"[{xref} 0 R]")
        doc.xref_set_key(page.xref, "Contents", "null")
        page = ready_to_draw(doc, doc.reload_page(page))
        box = (page.load_annot(xref).rect * page.rotation_matrix).normalize() + (-1, -1, 1, 1)
        density = min(density, 2400 / max(box.width, box.height))
        page, clip, _ = _pasteboard(doc, page, box)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(density, density), alpha=True, clip=clip)
        return tuple(box), (pix.width, pix.height, pix.n, bytes(pix.samples))


WORKSPACE_SKIP = ("Popup", "Link", "Widget")
WORKSPACE_REACH = 4   # ponytail: annotations further than 4 sheet lengths off the sheet are left out of the workspace (one
                      # stray markup a mile away would shrink everything else to a dot); raise it if a real set needs more


def workspace(page):
    """The sheet plus every annotation drawn outside it, in visible page points [x0, y0, x1, y1] (x0, y0 <= 0), or None
    when every annotation is on the sheet (21 Dec 2026). Bluebeam keeps reference pictures, callouts, arrows and clouds on
    the grey round the sheet: their /Rect lies outside the CropBox, and PDF engines cut them off at the sheet's edge.
    Only annotations count: page content outside the CropBox is cropped on purpose and stays hidden."""
    import pymupdf
    w, h = page.rect.width, page.rect.height
    box, rm = pymupdf.Rect(0, 0, w, h), page.rotation_matrix
    for annot in page.annots() or []:
        if annot.type[1] in WORKSPACE_SKIP or annot.flags & (pymupdf.PDF_ANNOT_IS_HIDDEN | pymupdf.PDF_ANNOT_IS_NO_VIEW):
            continue
        if is_reply(page.parent, annot.xref):
            continue
        box |= annot.rect * rm
    reach = WORKSPACE_REACH * max(w, h)
    box &= pymupdf.Rect(-reach, -reach, w + reach, h + reach)
    if box.x0 > -1 and box.y0 > -1 and box.x1 < w + 1 and box.y1 < h + 1:
        return None
    return [round(v, 2) for v in (box.x0, box.y0, box.x1, box.y1)]


def _pasteboard(doc, page, clip):
    """In this worker's in-memory copy only (the file is never written): the page's MediaBox and CropBox grow to hold `clip`,
    and its own content is clipped to the old CropBox, so what was cropped stays hidden and only the annotations outside
    the sheet appear. Returns (page, clip, sheet) in the grown page's visible points (a pure shift of the old ones)."""
    import pymupdf
    sheet = pymupdf.Rect(0, 0, page.rect.width, page.rect.height)
    to_pdf = page.derotation_matrix * ~page.transformation_matrix
    crop = (sheet * to_pdf).normalize()
    grown = ((clip | sheet) * to_pdf).normalize()
    contents = page.get_contents()
    if contents:
        ends = []
        for data in (f"q {crop.x0:.4f} {crop.y0:.4f} {crop.width:.4f} {crop.height:.4f} re W n\n".encode(), b"\nQ"):
            xref = doc.get_new_xref()
            doc.update_object(xref, "<<>>")
            doc.update_stream(xref, data, new=True)
            ends.append(xref)
        doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{x} 0 R" for x in [ends[0], *contents, ends[1]]) + "]")
    box = f"[{grown.x0:.4f} {grown.y0:.4f} {grown.x1:.4f} {grown.y1:.4f}]"
    doc.xref_set_key(page.xref, "MediaBox", box)
    doc.xref_set_key(page.xref, "CropBox", box)
    page = doc.reload_page(page)
    shift = to_pdf * page.transformation_matrix * page.rotation_matrix
    return page, clip * shift, sheet * shift


def _on_white(pix):
    import numpy as np
    import pymupdf
    rgba = np.frombuffer(pix.samples_mv, np.uint8).reshape(pix.height, pix.width, 4).astype(np.uint16)
    rgb = np.minimum(255, rgba[..., :3] + (255 - rgba[..., 3:4])).astype(np.uint8)   # premultiplied over white
    return pymupdf.Pixmap(pymupdf.csRGB, pix.width, pix.height, rgb.tobytes(), False)


def _clear_outside(page, matrix, clip, sheet, on_sheet=True):
    """RGBA picture of `clip`: the sheet drawn as usual (white paper, so multiplied markups look as always) and, round it,
    only the annotations, on a see-through background."""
    import numpy as np
    import pymupdf
    full = page.get_pixmap(matrix=matrix, alpha=True, clip=clip)
    pixels = np.frombuffer(full.samples_mv, np.uint8).reshape(full.height, full.width, 4).copy()
    inner = clip & sheet
    if not inner.is_empty:
        paper = page.get_pixmap(matrix=matrix, alpha=False, clip=inner, annots=on_sheet)
        x, y = paper.x - full.x, paper.y - full.y
        part = np.frombuffer(paper.samples_mv, np.uint8).reshape(paper.height, paper.width, 3)
        hh, ww = min(paper.height, full.height - y), min(paper.width, full.width - x)
        if hh > 0 and ww > 0 and x >= 0 and y >= 0:
            pixels[y:y + hh, x:x + ww, :3] = part[:hh, :ww]
            pixels[y:y + hh, x:x + ww, 3] = 255
    return pymupdf.Pixmap(pymupdf.csRGB, full.width, full.height, pixels.tobytes(), True)   # premultiplied, as MuPDF's


def strip_annots(page):
    """Removes every annotation from an in-memory page (the copy is never saved), so only the drawing itself is read.
    Deleting one annotation also deletes the ones that point to it with /IRT: Bluebeam group members ("I belong to the
    ellipse") and replies to a comment. A list made beforehand then still holds markups that are gone, and deleting one
    of those raised "Annot is not bound to a page" and stopped the whole job (14 Dec 2026, a client's grouped backer rod
    in a Bluebeam set). So always delete whatever is first on the page now. The xref guard stops the loop if MuPDF ever
    refused a deletion, instead of spinning forever."""
    done = set()
    while (annot := page.first_annot) is not None and annot.xref not in done:
        done.add(annot.xref)
        page.delete_annot(annot)


def w_clean_words(path, pno):
    # AJ181: Worker-side: words of the page's OWN content. Annotations are deleted from the in-memory copy first because PyMuPDF
    # AJ182: also reports text typed inside annotations (the client's labels), which must not look like original drawing text.
    # AJ183: Coordinates are converted to VISIBLE ones (rotation_matrix) so they line up with rendered pictures.
    import pymupdf
    doc = pymupdf.open(path)
    try:
        page = doc[pno]
        strip_annots(page)
        rm = page.rotation_matrix
        out = []
        for w in page.get_text("words"):
            r = pymupdf.Rect(w[:4]) * rm
            out.append((r.x0, r.y0, r.x1, r.y1, w[4]))
        return out
    finally:
        doc.close()


_IN_WORKER = False


# 8 December 2026: the mask lives in its own key. In the app's settings key (the old place, still read) any
# QSettings("SKETS Studio", "Trace PDF").clear() wiped it: the guide's test scripts do that while they run, and from
# 7 Dec 17:45 every start logged "no CPU mask set", so the PDF engine ran on the faulty core and a comparison hung.
MASK_KEYS = (r"Software\SKETS Studio\Trace PDF Machine", r"Software\SKETS Studio\Trace PDF")


def cpu_mask():
    """Optional hex CPU mask (e.g. FFFFFCFF) from the value cpu_affinity under HKCU\\MASK_KEYS (first found), else None."""
    try:
        import winreg
    except ImportError:
        return None
    for path in MASK_KEYS:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return int(str(winreg.QueryValueEx(key, "cpu_affinity")[0]), 16) or None
        except (OSError, ValueError):
            continue
    return None


CPU_MASK_HOW = ""   # how apply_cpu_mask kept this process off the masked cores: "affinity" or "CPU Sets" (start-up log)


def _cpu_set_ids(mask):
    """Windows CPU Set ids of the logical processors (processor group 0) that `mask` allows."""
    import ctypes
    import struct
    from ctypes import wintypes
    kernel32 = ctypes.windll.kernel32
    kernel32.GetSystemCpuSetInformation.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                                    wintypes.HANDLE, ctypes.c_ulong]
    size = ctypes.c_ulong()
    kernel32.GetSystemCpuSetInformation(None, 0, ctypes.byref(size), None, 0)   # asks for the buffer size
    buf = ctypes.create_string_buffer(size.value)
    if not kernel32.GetSystemCpuSetInformation(buf, size.value, ctypes.byref(size), None, 0):
        return []
    ids, at = [], 0
    while at + 16 <= size.value:
        # SYSTEM_CPU_SET_INFORMATION: Size, Type (0 = CpuSetInformation), Id, Group, LogicalProcessorIndex, ...
        length, kind, cpu_set_id, group, index = struct.unpack_from("<IIIHB", buf.raw, at)
        if kind == 0 and group == 0 and mask >> index & 1:
            ids.append(cpu_set_id)
        at += length or 32
    return ids


def apply_cpu_mask():
    """Keep this process off unstable CPU cores when the setting exists (PCs where PyMuPDF otherwise crashes at random).
    Returns the mask now in effect, or None when the setting is absent or the call failed."""
    global CPU_MASK_HOW
    mask = cpu_mask()
    if not mask:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE   # 64-bit handle; the ctypes default (int) would truncate it
        kernel32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
        kernel32.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t),
                                                    ctypes.POINTER(ctypes.c_size_t)]
        process = kernel32.GetCurrentProcess()
        now, system = ctypes.c_size_t(), ctypes.c_size_t()
        if (kernel32.SetProcessAffinityMask(process, mask)
                and kernel32.GetProcessAffinityMask(process, ctypes.byref(now), ctypes.byref(system))
                and now.value & ~mask == 0):
            CPU_MASK_HOW = "affinity"
            return mask
        # 7 December 2026: inside a Windows job object that fixes the CPU affinity (the copy started by the installer ran in
        # one on this PC) the call is refused ("The parameter is incorrect", even for the mask already in force) or accepted
        # and silently ignored, so the app and its PDF engine ran on every core. CPU Sets still work there: the threads of
        # this process keep to the allowed cores.
        ids = _cpu_set_ids(mask)
        kernel32.SetProcessDefaultCpuSets.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_ulong), ctypes.c_ulong]
        if ids and kernel32.SetProcessDefaultCpuSets(process, (ctypes.c_ulong * len(ids))(*ids), len(ids)):
            CPU_MASK_HOW = "CPU Sets"
            return mask
        return None
    except Exception:   # the mask is optional: it must never stop the app or the PDF engine from starting
        return None


def leave(code=0):
    """End this process at once, after the window has closed (9 Dec 2026). os._exit is not enough: Windows still runs the
    exit code of every loaded DLL, and PySide's crashed there (pyside6.abi3.dll +0x1c91e, 43 times in 30 days on the
    development PC). TerminateProcess runs none of it. Settings (registry) and work (database) are already written; the
    logs are flushed first."""
    import os
    import sys
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream:
                stream.flush()
        except (OSError, ValueError):
            pass
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.TerminateProcess(ctypes.c_void_p(kernel32.GetCurrentProcess()), ctypes.c_uint(code & 0xFFFFFFFF))
    except (OSError, AttributeError):
        pass
    os._exit(code)   # only if TerminateProcess is not there or failed


def crash_log(name):
    """9 Dec 2026: a native crash (access violation in MuPDF, Python or Qt) used to leave no trace. faulthandler writes the
    Python stack of every thread to run\\crash.log (next to launcher.py) when this process dies that way. Each process
    adds one start line (time, name, pid) so a stack can be matched to Windows' crash records; the file starts again
    when it passes 1 MB. Returns the open log file (keep it open), or None when the folder is not writable."""
    import faulthandler
    import os
    import time
    from pathlib import Path
    try:
        path = Path(__file__).resolve().parents[3] / "run" / "crash.log"
        path.parent.mkdir(exist_ok=True)
        big = path.exists() and path.stat().st_size > 1_000_000
        log = open(path, "w" if big else "a", buffering=1, encoding="utf-8")
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {name} started, pid {os.getpid()}\n")
        faulthandler.enable(log, all_threads=True)
        _c_stderr_to(path)
        return log
    except (OSError, RuntimeError, ValueError):
        return None


def _c_stderr_to(path):
    """pythonw (the installed window and its PDF worker) has no C-level stderr, so the "Fatal Python error: ..." text
    Python writes there just before it aborts was lost. Point it at the crash log, only when it goes nowhere."""
    try:
        import ctypes
        ucrt = ctypes.CDLL("ucrtbase")
        ucrt.__acrt_iob_func.restype = ctypes.c_void_p
        stream = ctypes.c_void_p(ucrt.__acrt_iob_func(2))
        if ucrt._fileno(stream) < 0:
            ucrt._wfreopen.restype = ctypes.c_void_p
            ucrt._wfreopen(str(path), "a", stream)
    except (OSError, AttributeError):
        pass


def _exit_with_app():
    """9 Dec 2026: after the app crashed, its PDF worker stayed alive with no window (two found on the user's PC, using
    memory until a reboot). The worker now waits on the app process in the background and leaves as soon as it is gone."""
    import os
    parent = mp.parent_process()
    if parent is None:
        return

    def watch():
        parent.join()   # returns when the app process has ended, however it ended
        os._exit(0)
    threading.Thread(target=watch, name="exit-with-app", daemon=True).start()


_crash_file = None


def _mark_worker():
    # AJ184: Runs once inside each worker. Code already running in a worker must call functions directly, never start another pool.
    global _IN_WORKER, _crash_file
    _IN_WORKER = True
    apply_cpu_mask()  # the PDF engine applies the mask itself, not only by inheriting it from the app
    _crash_file = crash_log("PDF engine")
    _exit_with_app()


def w_invoke(spec, *args):
    # AJ185: Worker-side: runs "package.module:function" with the given arguments, so any PyMuPDF-using function can be isolated.
    import importlib
    mod, fn = spec.split(":")
    return getattr(importlib.import_module(mod), fn)(*args)


def invoke(spec, *args):
    # AJ186: Public helper: run the function named by spec in the worker (or directly when already inside the worker).
    if _IN_WORKER:
        return w_invoke(spec, *args)
    return call(w_invoke, spec, *args)


_pool = None
# A worker retires after this many calls. It was 3 (so MuPDF memory damage could not build up), but that damage was the
# faulty CPU core (handoff, 23 Nov and 7 Dec 2026), and every new worker costs ~0.35 s: measured 7 Dec 2026 on the JHC
# drawing, 21 zoom pictures 3.5-4.1 s with 3 vs 2.2 s with 50, 21 page-rail thumbnails 2.4-2.5 s vs 0.8 s. A crashed
# worker is still replaced at once (BrokenProcessPool below).
TASKS_PER_WORKER = 50
_lock = threading.Lock()  # AJ187: one job at a time talks to the single worker, which also keeps memory use predictable.


def shutdown():
    """End the PDF worker now (used when the desktop window closes). Python's exit handler would otherwise wait for a
    busy or stuck worker and keep the app process alive with no window, which also blocks the installer."""
    global _pool
    pool, _pool = _pool, None
    if pool is None:
        return
    restart_worker(pool)
    pool.shutdown(wait=False, cancel_futures=True)


def restart_worker(pool=None):
    """Refresh (Markup Comparison, 8 December 2026): end the PDF worker process. A call waiting on it gets
    BrokenProcessPool, and call() below retries it on a fresh worker, so a stuck job starts again by itself.
    Returns how many worker processes were ended."""
    ended = 0
    for process in list((getattr(pool or _pool, "_processes", None) or {}).values()):
        try:
            process.terminate()
            ended += 1
        except (OSError, ValueError, AttributeError):
            pass
    return ended


def call(fn, *args, retries=6):
    # AJ188: Sends fn(*args) to the worker. If the worker dies (BrokenProcessPool) a new one is started and the call retried.
    # AJ189: Workers also retire after a few tasks (max_tasks_per_child) so memory corruption cannot build up.
    global _pool
    if _IN_WORKER:
        return fn(*args)
    with _lock:
        for _ in range(retries):
            if _pool is None:
                _pool = ProcessPoolExecutor(1, mp_context=mp.get_context("spawn"), max_tasks_per_child=TASKS_PER_WORKER,
                                            initializer=_mark_worker)
            try:
                return _pool.submit(fn, *args).result()
            except BrokenProcessPool:
                _pool.shutdown(wait=False, cancel_futures=True)
                _pool = None
        raise RuntimeError("The PDF engine crashed repeatedly while processing this file.")
