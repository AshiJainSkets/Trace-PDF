# AJ3: This file is the HTTP API (FastAPI): upload, progress, request list, page images, crops, review actions, downloads.
import threading
from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import FileResponse, Response  # AJ4: FileResponse streams generated files; Response returns raw PNG bytes.
from pydantic import BaseModel  # AJ5: pydantic validates JSON bodies for the edit/override/merge/split endpoints.
from typing import List, Optional
from .. import db
from ..config import GENERATED, VIEW_SCALE
from ..core import pipeline, review, uploads
from ..core.rendering import render_png, thumbnail_png
from ..models import STATUS_LABELS
from ..outputs.annotated_pdf import build_annotated_pdf
from ..outputs.reports import build_xlsx, build_csv, build_pdf

router = APIRouter(prefix="/api")


def _job(job_id):
    j = db.get_job(job_id)
    if not j or j.get("tool") in {"overlay", "takeoff"}:
        raise HTTPException(404, "Unknown job.")
    return j


@router.post("/jobs")
async def create_job(marked: UploadFile = File(...), updated: UploadFile = File(...)):
    # AJ6: Receives both PDFs, validates them (400 with a readable message on failure) and starts processing in a thread
    # AJ7: so the browser can poll progress instead of waiting on one long request.
    mb, ub = await marked.read(), await updated.read()
    try:
        job_id, mp, up = uploads.store_upload(mb, ub)
    except uploads.UploadError as exc:
        raise HTTPException(400, str(exc))
    db.save_job(job_id, {"id": job_id, "state": "queued", "progress": 0, "message": "Queued", "marked_path": str(mp), "updated_path": str(up),
                         "marked_name": marked.filename or "marked.pdf", "updated_name": updated.filename or "updated.pdf"})
    threading.Thread(target=pipeline.run_job, args=(job_id,), daemon=True).start()
    return {"job_id": job_id}


@router.get("/jobs/{job_id}")
def job_status(job_id: str):
    j = _job(job_id)
    keep = ("id", "state", "progress", "message", "error", "marked_name", "updated_name", "pairs", "unmatched_marked", "unmatched_updated", "marked_info", "updated_info")
    out = {k: j.get(k) for k in keep}
    reqs = db.list_requests(job_id) if j.get("state") == "done" else []
    out["counts"] = {k: sum(1 for r in reqs if r.final_status == k) for k in STATUS_LABELS}
    out["marks_total"] = len(j.get("marks", {}))
    out["marks_accounted"] = len({m for r in reqs for m in r.mark_ids})
    return out


@router.get("/jobs/{job_id}/requests")
def list_requests(job_id: str):
    _job(job_id)
    return [r.to_dict() for r in db.list_requests(job_id)]


@router.get("/jobs/{job_id}/requests/{rid}")
def get_request(job_id: str, rid: str):
    j, r = _job(job_id), db.get_request(job_id, rid)
    if not r:
        raise HTTPException(404, "Unknown request.")
    d = r.to_dict()
    d["marks"] = [j["marks"][m] for m in r.mark_ids if m in j.get("marks", {})]
    return d


@router.get("/jobs/{job_id}/pages/{pair}/{which}.png")
def page_image(job_id: str, pair: int, which: str):
    # AJ8: The viewers show server-rendered page images at 1 px = 1 PDF point, so overlay boxes use PDF coordinates directly.
    j = _job(job_id)
    if which not in ("marked", "updated") or not (0 <= pair < len(j.get("pairs", []))):
        raise HTTPException(404, "Unknown page.")
    p = j["pairs"][pair]
    cache = GENERATED / job_id / "pages" / f"{pair}_{which}.png"
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        path, pno = (j["marked_path"], p["marked_page"]) if which == "marked" else (j["updated_path"], p["updated_page"])
        cache.write_bytes(render_png(path, pno, VIEW_SCALE, annots=(which == "marked")))
    return FileResponse(cache, media_type="image/png")


@router.get("/jobs/{job_id}/sheets/{side}/{page}.png")
def sheet_image(job_id: str, side: str, page: int, thumbnail: bool = False):
    job = _job(job_id)
    pages = job.get(f"{side}_info") or []
    if side not in ("marked", "updated") or not 0 <= page < len(pages):
        raise HTTPException(404, "Unknown PDF page.")
    path = job[f"{side}_path"]
    png = (thumbnail_png(path, page, pages[page], annots=side == "marked") if thumbnail
           else render_png(path, page, VIEW_SCALE, annots=side == "marked"))
    return Response(png, media_type="image/png")


@router.get("/jobs/{job_id}/crops/{name}")
def crop(job_id: str, name: str):
    _job(job_id)
    p = (GENERATED / job_id / "crops" / name).resolve()
    if not str(p).startswith(str((GENERATED / job_id / "crops").resolve())) or not p.exists():  # AJ9: blocks ../ path tricks.
        raise HTTPException(404, "No such crop.")
    return FileResponse(p, media_type="image/png", headers={"Cache-Control": "no-cache"})


class Edit(BaseModel):
    transcription: Optional[str] = None
    comment_text: Optional[str] = None
    interpreted: Optional[str] = None
    original_value: Optional[str] = None
    requested_value: Optional[str] = None


class Override(BaseModel):
    status: str = ""
    reviewer_name: str = ""
    reason: str = ""


class Merge(BaseModel):
    request_ids: List[str]


class Split(BaseModel):
    mark_ids: List[str]


def _guard(fn, *a):
    try:
        return fn(*a)
    except review.ReviewError as exc:
        raise HTTPException(400, str(exc))


@router.patch("/jobs/{job_id}/requests/{rid}")
def edit_request(job_id: str, rid: str, body: Edit):
    _job(job_id)
    return _guard(review.rerun, job_id, rid, body.model_dump(exclude_none=True)).to_dict()


@router.post("/jobs/{job_id}/requests/{rid}/override")
def override_request(job_id: str, rid: str, body: Override):
    _job(job_id)
    return _guard(review.override, job_id, rid, body.status, body.reviewer_name, body.reason).to_dict()


@router.post("/jobs/{job_id}/merge")
def merge_requests(job_id: str, body: Merge):
    _job(job_id)
    return _guard(review.merge, job_id, body.request_ids).to_dict()


@router.post("/jobs/{job_id}/requests/{rid}/split")
def split_request(job_id: str, rid: str, body: Split):
    _job(job_id)
    return [r.to_dict() for r in _guard(review.split, job_id, rid, body.mark_ids)]


@router.get("/jobs/{job_id}/download/annotated.pdf")
def dl_pdf(job_id: str):
    j = _job(job_id)
    return FileResponse(build_annotated_pdf(j, db.list_requests(job_id)), media_type="application/pdf", filename="updated_annotated.pdf")


# AJ10: One endpoint for the review report; the user picks the format (xlsx, csv or pdf) in the download menu.
REPORTS = {"xlsx": (build_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
           "csv": (build_csv, "text/csv"), "pdf": (build_pdf, "application/pdf")}


@router.get("/jobs/{job_id}/download/report.{fmt}")
def dl_report(job_id: str, fmt: str):
    j = _job(job_id)
    if fmt not in REPORTS:
        raise HTTPException(400, "Choose one of: " + ", ".join(REPORTS))
    build, mime = REPORTS[fmt]
    return FileResponse(build(j, db.list_requests(job_id)), filename=f"review_report.{fmt}", media_type=mime)
