"""In-process calls into the existing engine (backend/app). Same SQLite jobs and storage folders as before, so jobs
created by the earlier web version open here unchanged. Rendering goes through app.core.isolated (a spawned PDF
worker), which keeps a native PDF crash from taking the window down."""
import json
import threading
import time
from pathlib import Path

from app import db
from app.core import aec, drawing_snap, isolated, overlay, pipeline, rendering, takeoff, uploads

PREVIEW_EDGE = 2600
# View › Line weights, Ctrl+5 (user, 22 Dec 2026). False: the page viewers draw every line of the drawing 1 px wide
# (isolated._thin_lines). MainWindow keeps it in step with its button and QSettings "line_weights". Print, export,
# thumbnails, snapshots and the comparison reports always keep the PDF's own widths.
line_weights = True


def thin_lines(thin=None):
    """None: as the Line weights button says; True / False: forced (Print and the snapshot picture keep the real widths)."""
    return not line_weights if thin is None else thin


# ---- rendering ------------------------------------------------------------------------------------------------
def preview(path, info, annots=True, gray=False, thin=None, marks=None):
    # small pages (A4 reports) used to stop at 1 px per point, 842 px tall: soft on screen and blurred when zoomed
    # (8 December 2026). Now every page gets up to PREVIEW_EDGE px; an A4 page takes 0.10 s instead of 0.03 s.
    # 21 Dec 2026: a page with markups outside its sheet (info "workspace") is drawn with them, the grey showing round them
    area = info.get("workspace")
    x0, y0, x1, y1 = area or (0, 0, info["width"], info["height"])
    scale = min(4.0, PREVIEW_EDGE / max(x1 - x0, y1 - y0))
    return rendering.render_png(path, info["page"], scale, annots=_shown(info, annots), gray=gray, raw=True, clip=area, clear=True,
                                thin=thin_lines(thin), marks=marks)


def detail(path, info, box, density, annots=True, gray=False, thin=None, marks=None):
    # marks (22 Dec 2026): the PDF's own markups that were moved, deleted or restyled in the app (takeoff.native_marks)
    # raw pixels, not PNG (9 December 2026): widgets.image_from_png takes both
    return overlay.detail_png(path, info, box, density, annots=_shown(info, annots), gray=gray, raw=True, clear=True,
                              thin=thin_lines(thin), marks=marks)


def _shown(info, annots):
    """A page drawn without its markups (Markup Comparison's updated page) still shows those OUTSIDE its sheet when it has
    some: there is nothing else to see there, and the outside differences are clouded on them (21 Dec 2026)."""
    return "outside" if not annots and info.get("workspace") else annots


def thumbnail(path, info, annots=True, px=190, marks=None):
    return rendering.thumbnail_png(path, info["page"], info, annots=annots, px=px, marks=marks)


def mark_picture(path, page, ref, move, density):
    """One of the PDF's own markups alone, for dragging it: ((x0, y0, x1, y1) where it is, raw pixels) or None."""
    return isolated.call(isolated.w_mark_picture, str(path), page, ref, move, density)


def snap_targets(path, page):
    return drawing_snap.targets(path, page)


# ---- jobs -----------------------------------------------------------------------------------------------------
def recent_jobs(limit=30):
    with db._lock:
        rows = db._conn.execute("SELECT data FROM jobs").fetchall()
    jobs = []
    for (data,) in rows:
        job = json.loads(data)
        tool = job.get("tool") or "markup"
        name = job.get("name") or " vs ".join(filter(None, (job.get("marked_name") or job.get("earlier_name"),
                                                            job.get("updated_name") or job.get("revised_name"))))
        stamp = job.get("updated") or job.get("opened") or _folder_time(job["id"])
        jobs.append({"id": job["id"], "tool": tool, "name": name or job["id"], "updated": stamp, "state": job.get("state", "done")})
    jobs.sort(key=lambda job: job["updated"], reverse=True)
    return jobs[:limit]


def _folder_time(job_id):
    """Older jobs have no timestamp; their upload folder's time is the next best thing."""
    from app.config import UPLOADS
    folder = UPLOADS / job_id
    return folder.stat().st_mtime if folder.exists() else 0


def get_job(job_id):
    return db.get_job(job_id)


# ---- takeoff --------------------------------------------------------------------------------------------------
def file_stamp(path):
    stat = Path(path).stat()
    return [stat.st_size, stat.st_mtime_ns]


def open_takeoff(path):
    data = Path(path).read_bytes()
    job_id, stored, pages = takeoff.open_drawing(data)
    # source / source_stamp: where the PDF was opened from and its size and time then (9 December 2026), so opening the same,
    # unchanged file again brings its tab forward (a file rewritten since, e.g. by Crop or Save As, opens fresh)
    job = {"id": job_id, "tool": "takeoff", "path": str(stored), "name": Path(path).name, "pages": pages,
           "source": str(Path(path).resolve()), "source_stamp": file_stamp(path), "revision": 0, "scales": [], "items": [],
           "opened": time.time(), "updated": time.time()}
    db.save_job(job_id, job)
    # 14 Dec 2026: the PDF's own markups (saved here before, or from Bluebeam / Acrobat) come back as markups you can select
    # (22 Dec 2026: those of other programs stay in the PDF, which goes on drawing them; the page lists them as "natives")
    items, scales = aec.import_annots(stored, pages)
    for item in items:
        if item.get("native"):
            pages[item["page"]].setdefault("natives", []).append(item["native"]["ref"])
    if items or scales:
        try:
            job = save_takeoff(job, scales, items)
        except ValueError:   # a calibration that no longer fits, or none came with the file (a merged PDF): keep the markups,
            # measurements as the shapes they were drawn with (16 Dec 2026: before, the PDF did not open at all), measure again
            job = save_takeoff(job, [], [{**item, "scale_id": None, "kind": unmeasured(item["kind"])} for item in items])
    return mark_pdf_saved(job)


# 17 Dec 2026: "unsaved" = the drawing differs from what is in its PDF on disk: what was opened, or last written by Save.
# The fingerprint covers everything Save writes (markups, scales, the stored PDF with its page edits, labels...) and
# leaves out what changes without changing the drawing (revision counter, times, the file's own size / time).
PDF_STATE_SKIP = ("revision", "updated", "opened", "source_stamp", "pdf_saved", "name")


def pdf_state(job):
    import hashlib
    import json
    kept = {key: value for key, value in job.items() if key not in PDF_STATE_SKIP}
    return hashlib.sha1(json.dumps(kept, sort_keys=True, default=str).encode()).hexdigest()


def mark_pdf_saved(job):
    """Remember that `job` is what its PDF now holds (opened from it, or just saved into it); kept in the database, so a
    drawing reopened from Recent work knows it too."""
    job["pdf_saved"] = pdf_state(job)
    stored = db.get_job(job["id"])
    if stored is None or stored.get("revision") == job.get("revision"):   # never write an older revision over a newer one
        db.save_job(job["id"], {**(stored or job), "pdf_saved": job["pdf_saved"]})
    return job


def pdf_unsaved(job):
    """True when the drawing has changes its PDF does not have yet. A drawing from an older build (no fingerprint) counts
    as saved: nothing is known to be missing."""
    return bool(job.get("pdf_saved")) and job["pdf_saved"] != pdf_state(job)


def unmeasured(kind):
    """The drawn shape of a measurement that has lost its calibration: areas a polygon, lengths a polyline."""
    if kind in takeoff.ANNOTATION_POINTS or kind in ("count", "coordinate", "angular"):
        return kind
    return "polygon" if kind in ("area", "perimeter", "volume") else "polyline"


def save_takeoff(job, scales, items, **changes):
    """Validate and calculate with core/takeoff.py, then store with the revision check. Returns the new job.
    `changes` replaces job fields first (Batch Slip Sheet passes the new path and pages)."""
    job = {**job, **changes}
    form = takeoff.TakeoffSave(revision=job["revision"], scales=scales, items=items)
    calculated_scales, calculated_items = takeoff.calculate(job["pages"], form)
    saved = {**job, "revision": job["revision"] + 1, "scales": calculated_scales, "items": calculated_items, "updated": time.time()}
    if not db.replace_job_revision(job["id"], job["revision"], saved):
        raise ValueError("This drawing was changed elsewhere. Reopen it before saving again.")
    return saved


def touch(job_id):
    job = db.get_job(job_id)
    if job:
        job["updated"] = time.time()
        db.save_job(job_id, job)


# ---- overlay & markup comparison ------------------------------------------------------------------------------
def start_overlay(earlier, revised, names=None, pages=None):
    """`names` (earlier, revised) keeps the original file names when a side is re-run from its stored copy (Browse…).
    `pages` ([earlier pages], [revised pages], 0-based, same length) pairs those pages in order instead of by drawing number."""
    job_id, earlier_path, revised_path = uploads.store_upload(
        Path(earlier).read_bytes(), Path(revised).read_bytes(), labels=("Earlier PDF", "Revised PDF"), max_pages=overlay.MAX_PAGES)
    earlier_name, revised_name = names or (Path(earlier).name, Path(revised).name)
    db.save_job(job_id, {"id": job_id, "tool": "overlay", "state": "queued", "message": "Revisions uploaded",
                         "earlier_path": str(earlier_path), "revised_path": str(revised_path),
                         "earlier_name": earlier_name, "revised_name": revised_name, "pages": pages, "updated": time.time()})
    _run_job(job_id, overlay.prepare_job)
    return job_id


def start_markup(marked, updated):
    job_id, marked_path, updated_path = uploads.store_upload(Path(marked).read_bytes(), Path(updated).read_bytes())
    db.save_job(job_id, {"id": job_id, "state": "queued", "progress": 0, "message": "Queued",
                         "marked_path": str(marked_path), "updated_path": str(updated_path),
                         "marked_name": Path(marked).name, "updated_name": Path(updated).name, "updated": time.time()})
    _run_job(job_id, pipeline.run_job)
    return job_id


_job_threads = {}   # job id -> the thread running it in this app session (Refresh tells a stuck run from a gone one)


def _run_job(job_id, target):
    thread = _job_threads[job_id] = threading.Thread(target=target, args=(job_id,), daemon=True)
    thread.start()


def job_running(job_id):
    """True while this app session runs the overlay or comparison job. One saved as running by an app that closed has no thread."""
    thread = _job_threads.get(job_id)
    return bool(thread and thread.is_alive())


def rerun_job(job_id):
    """Top bar Refresh (8 December 2026): run again an overlay or comparison job whose run is gone (Trace PDF closed during
    it, or it failed). A job still running is left alone: Refresh restarted the PDF worker, so it starts again from the top
    by itself (results are rebuilt from scratch, so that is safe). Returns True when it started a new run."""
    job = db.get_job(job_id)
    if not job or job.get("state") == "done" or job_running(job_id):
        return False
    is_overlay = job.get("tool") == "overlay"
    db.update_job(job_id, state="queued", message="Queued again (Refresh)", error=None, **({} if is_overlay else {"progress": 0}))
    _run_job(job_id, overlay.prepare_job if is_overlay else pipeline.run_job)
    return True


def overlay_alignment(job, earlier_page, revised_page):
    return overlay.alignment(job, earlier_page, revised_page)
