# AJ321: Test helpers: build small synthetic "marked" and "updated" PDFs with known content, and run the real pipeline on them.
import random
from pathlib import Path
import pymupdf as fitz  # AJ322: PyMuPDF creates the synthetic drawings and annotations.
from app import db
from app.core import pipeline, uploads
from app.outputs.annotated_pdf import build_annotated_pdf

W, H = 800, 560
TAG_LOC = (150, 350)   # AJ323: baseline point of the tag text that the client wants replaced (original text SF-206)
ADD_LOC = (450, 350)   # AJ324: blank spot where the client wants a new tag
LINE_Y = 420           # AJ325: the single line the client crosses out with an X
DBL_Y = (480, 486)     # AJ326: a double line (ambiguous X target)


def draw(page, dx=0, dy=0, seed=1, tag1="SF-206", add_tag=None, line=True, tag1_at=TAG_LOC, double=True):
    # AJ327: Draws the same base drawing every time (random lines use a fixed seed) with switches for the edits an update might make.
    rnd = random.Random(seed)
    P = lambda x, y: fitz.Point(x + dx, y + dy)
    page.draw_rect(fitz.Rect(30 + dx, 30 + dy, 770 + dx, 530 + dy), width=1.5)
    for _ in range(90):  # texture so alignment has something to lock onto; all above y=300 so they never sit under the test X marks
        x, y = rnd.uniform(60, 740), rnd.uniform(60, 300)
        page.draw_line(P(x, y), P(x + rnd.uniform(-60, 60), y + rnd.uniform(-40, 40)), width=0.8)
    if line:
        page.draw_line(P(100, LINE_Y), P(400, LINE_Y), width=1.2)
    if double:
        page.draw_line(P(100, DBL_Y[0]), P(400, DBL_Y[0]), width=1.0)
        page.draw_line(P(100, DBL_Y[1]), P(400, DBL_Y[1]), width=1.0)
    if tag1:
        page.insert_text(P(*tag1_at), tag1, fontsize=10)
    if add_tag:
        page.insert_text(P(*ADD_LOC), add_tag, fontsize=10)
    page.insert_text(P(560, 515), "ABC-DEF-GHI-JKL-001", fontsize=9)  # AJ328: drawing number so page matching works
    page.insert_text(P(560, 500), "TITLE: TEST SHEET", fontsize=9)


def make_marked(path):
    # AJ329: The base drawing plus one of each markup type the V1 rules must handle.
    d = fitz.open()
    p = d.new_page(width=W, height=H)
    draw(p)
    p.add_freetext_annot(fitz.Rect(140, 338, 200, 356), "MT-201", fontsize=9, fill_color=(1, 0, 0))      # tag replace
    p.add_freetext_annot(fitz.Rect(440, 338, 500, 356), "AB-100", fontsize=9, fill_color=(0, 0.6, 0))    # tag add at blank spot
    p.add_ink_annot([[(235, LINE_Y - 15), (265, LINE_Y + 15)], [(265, LINE_Y - 15), (235, LINE_Y + 15)]])  # X over the single line
    c = (DBL_Y[0] + DBL_Y[1]) / 2
    p.add_ink_annot([[(235, c - 15), (265, c + 15)], [(265, c - 15), (235, c + 15)]])                      # X over the double line
    p.add_ink_annot([[(740, 45), (750, 65), (760, 45), (770, 65), (780, 45)]])                            # unreadable scribble far from anything
    p.add_freetext_annot(fitz.Rect(60, 320, 200, 336), "Please review circulation space for the furniture", fontsize=8)  # readable, no clear action
    p.add_freetext_annot(fitz.Rect(100, 120, 300, 220), "Remove this wall", fontsize=9)                   # clear change request over unchanged area
    d.save(str(path))


def make_updated(path, **kw):
    d = fitz.open()
    p = d.new_page(width=W, height=H)
    draw(p, **kw)
    d.save(str(path))


def process(marked: Path, updated: Path):
    # AJ330: Same steps as the web API: validate + store, run the pipeline, return (job, requests).
    job_id, mp, up = uploads.store_upload(marked.read_bytes(), updated.read_bytes())
    db.save_job(job_id, {"id": job_id, "state": "queued", "marked_path": str(mp), "updated_path": str(up),
                         "marked_name": marked.name, "updated_name": updated.name})
    pipeline.run_job(job_id)
    job = db.get_job(job_id)
    assert job["state"] == "done", job.get("error")
    return job, db.list_requests(job_id)


def find(reqs, text=None, kind=None):
    hits = [r for r in reqs if (text is None or text in r.comment_text or text in r.requested_value) and (kind is None or r.kind == kind)]
    assert hits, f"no request matching {text!r}/{kind!r}: {[(r.kind, r.comment_text) for r in reqs]}"
    return hits[0]
