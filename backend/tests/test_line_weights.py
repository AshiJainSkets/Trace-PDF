# Line weights off (View > Line weights, Ctrl+5; 22 December 2026): isolated._thin_lines draws every line 1 px wide in the
# worker's in-memory copy only. Checks the token rewrite, the render (page content and a Form XObject), that the next
# normal render is thick again, and that the file is never changed.
import numpy as np
import pymupdf

from app.core import isolated, overlay, rendering


def test_thin_stream_rewrites_widths_only():
    data = b"q 2.5 w 0 0 m 9 9 l S (stroke 2 w here) Tj <3220770a> Tj % 4 w note\n/GS1 gs .5 w 1 J [3 2] 0 d"
    assert isolated.thin_stream(data) == (b"0 w\nq 0 w 0 0 m 9 9 l S (stroke 2 w here) Tj <3220770a> Tj % 4 w note\n"
                                          b"/GS1 gs 0 w 0 w 1 J [3 2] 0 d")
    assert isolated.thin_stream(b"(a (nested 3 w) b) Tj 4 w") == b"0 w\n(a (nested 3 w) b) Tj 0 w"   # nested string kept


def _dark_rows(path, thin, column):
    width, height, n, pixels = rendering.render_png(path, 0, 2.0, raw=True, thin=thin)
    grey = np.frombuffer(pixels, np.uint8).reshape(height, width, n)[:, :, 0]
    return int((grey[:, column] < 128).sum())


def test_thin_render_page_and_form(tmp_path):
    inner = pymupdf.open()
    inner.new_page(width=200, height=200).draw_line((20, 150), (180, 150), width=10)   # becomes a Form XObject below
    path = tmp_path / "thick.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.draw_line((20, 50), (180, 50), width=12)       # 12 pt in the page's own content
    page.show_pdf_page(page.rect, inner, 0)              # 10 pt inside a Form XObject
    doc.save(path)
    before = path.read_bytes()

    assert _dark_rows(path, False, 200) >= 40            # 12 + 10 pt at 2 px per pt: about 44 dark rows
    assert _dark_rows(path, True, 200) <= 4               # two lines, about 1 px each
    assert _dark_rows(path, False, 200) >= 40            # the worker's next normal render has its widths back
    assert path.read_bytes() == before                    # the PDF itself is never written

    info = {"page": 0, "width": 200, "height": 200}
    thick = overlay.detail_png(path, info, (0, 0, 200, 200), 2.0, raw=True)
    thin = overlay.detail_png(path, info, (0, 0, 200, 200), 2.0, raw=True, thin=True)
    dark = lambda result: int((np.frombuffer(result[3], np.uint8) < 128).sum())
    assert dark(thin) < dark(thick) / 5                  # Overlay Pages' sharp tiles follow the switch too
