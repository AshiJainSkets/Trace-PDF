# 15 December 2026 (second request): one Fill Area box over a whole big sheet finds every room, the small ones and the
# ones drawn in thin grey lines too, and leaves out grid bubbles, table rows and grey wall fills.
import pymupdf as fitz

from app.core import aec

GREY = (.67, .67, .67)
ROOMS = [(300, 300, 700, 600), (700, 300, 900, 450), (700, 450, 900, 600), (900, 300, 927, 327)]   # the last is a closet
LEAST = .5 / (96 * .0254 / 72) ** 2   # 0.5 m² at 1/8" = 1'-0" (1:96), as the app passes it


def big_sheet(path):
    """An ARCH E sheet (3024 x 2160 pt) with rooms in 0.25 pt grey lines, a grid bubble, a table and a grey wall fill."""
    d = fitz.open()
    p = d.new_page(width=3024, height=2160)
    for r in ROOMS:
        p.draw_rect(fitz.Rect(r), color=GREY, width=.25)
    p.insert_text((450, 450), "LIVING ROOM", fontsize=9)
    p.draw_circle((1200, 400), 12, color=(0, 0, 0), width=.5)                              # a grid bubble
    for i in range(6):
        p.draw_rect(fitz.Rect(1400, 300 + i * 12, 1540, 312 + i * 12), width=.5)           # table rows
    p.draw_rect(fitz.Rect(1600, 300, 1680, 340), color=(0, 0, 0), fill=(.8, .8, .8), width=.5)   # a grey wall fill
    d.save(path)
    d.close()


def test_box_over_a_whole_big_sheet(tmp_path):
    path = str(tmp_path / "plan.pdf")
    big_sheet(path)
    shapes = aec._fill_area(path, 0, 3024, 2160, [100, 100, 2900, 2000], 2.0, LEAST)
    boxes = sorted(tuple(round(v / 10) * 10 for v in (min(x for x, _ in s["points"]), min(y for _, y in s["points"]),
                                                       max(x for x, _ in s["points"]), max(y for _, y in s["points"])))
                   for s in shapes)
    assert len(shapes) == 4, boxes   # the four rooms; no bubble, no table rows, no wall fill
    assert any(b[2] - b[0] < 40 for b in boxes)   # the closet is found
