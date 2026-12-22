# AJ#: Upload, reopen and inspect a two-revision Overlay Pages job.
from fastapi import APIRouter, BackgroundTasks, File, HTTPException, UploadFile
from fastapi.responses import Response

from .. import db
from ..core import overlay, rendering, uploads

router = APIRouter(prefix="/api/overlay/jobs", tags=["Overlay Pages"])
PUBLIC_FIELDS = (
    "id", "state", "message", "earlier_name", "revised_name", "earlier_pages", "revised_pages",
    "matches", "unmatched_earlier", "unmatched_revised",
)


def _job(job_id, ready=False):
    job = db.get_job(job_id)
    if not job or job.get("tool") != "overlay":
        raise HTTPException(404, "Overlay job not found.")
    if ready and job["state"] != "done":
        raise HTTPException(409, "The revisions are not ready yet.")
    return job


@router.post("", status_code=202)
def create_job(background: BackgroundTasks, earlier: UploadFile = File(...), revised: UploadFile = File(...)):
    try:
        job_id, earlier_path, revised_path = uploads.store_upload(
            earlier.file.read(), revised.file.read(),
            labels=("Earlier PDF", "Revised PDF"), max_pages=overlay.MAX_PAGES,
        )
    except uploads.UploadError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.save_job(job_id, {
        "id": job_id,
        "tool": "overlay",
        "state": "queued",
        "message": "Revisions uploaded",
        "earlier_path": str(earlier_path),
        "revised_path": str(revised_path),
        "earlier_name": earlier.filename or "Earlier PDF",
        "revised_name": revised.filename or "Revised PDF",
    })
    background.add_task(overlay.prepare_job, job_id)
    return {"job_id": job_id}


@router.get("/{job_id}")
def job_status(job_id: str):
    job = _job(job_id)
    return {key: job[key] for key in PUBLIC_FIELDS if key in job}


def _page(job, side, number):
    pages = job.get(f"{side}_pages")
    if pages is None or not 0 <= number < len(pages):
        raise HTTPException(404, "Page not found in this revision.")
    return pages[number]


@router.get("/{job_id}/layers/{side}/{page}.png")
def layer(job_id: str, side: str, page: int, thumbnail: bool = False):
    job = _job(job_id, ready=True)
    info = _page(job, side, page)
    path = job[f"{side}_path"]
    png = rendering.thumbnail_png(path, page, info, annots=False) if thumbnail else overlay.layer_png(path, info)
    return Response(png, media_type="image/png")


@router.get("/{job_id}/detail/{side}/{page}.png")
def detail(job_id: str, side: str, page: int, left: int, top: int, right: int, bottom: int, scale: int):
    job = _job(job_id, ready=True)
    info = _page(job, side, page)
    try:
        png = overlay.detail_png(job[f"{side}_path"], info, (left, top, right, bottom), scale)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(png, media_type="image/png")


@router.get("/{job_id}/alignment/{earlier_page}/{revised_page}")
def alignment(job_id: str, earlier_page: int, revised_page: int):
    job = _job(job_id, ready=True)
    _page(job, "earlier", earlier_page)
    _page(job, "revised", revised_page)
    return overlay.alignment(job, earlier_page, revised_page)
