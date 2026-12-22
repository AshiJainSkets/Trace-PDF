# AJ#: Open, render, and save local takeoff workspaces.
import getpass
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response

from .. import db
from ..core import drawing_snap, overlay, rendering, takeoff, uploads

router = APIRouter(prefix="/api/takeoff/jobs", tags=["Quantity Takeoff"])


def _job(job_id):
    job = db.get_job(job_id)
    if not job or job.get("tool") != "takeoff":
        raise HTTPException(404, "Takeoff drawing not found.")
    return job


def _page(job, page):
    if not 0 <= page < len(job["pages"]):
        raise HTTPException(404, "Drawing page not found.")
    return job["pages"][page]


def _public(job):
    # "user" is the Windows sign-in name, the default author for new markups on this local tool.
    return {**{key: job[key] for key in ("id", "name", "pages", "revision", "scales", "items")}, "user": getpass.getuser()}


@router.post("", status_code=201)
def create(drawing: UploadFile = File(...)):
    try:
        job_id, path, pages = takeoff.open_drawing(drawing.file.read())
    except uploads.UploadError as error:
        raise HTTPException(400, str(error)) from error
    job = {"id": job_id, "tool": "takeoff", "path": str(path), "name": drawing.filename or "Drawing PDF",
           "pages": pages, "revision": 0, "scales": [], "items": []}
    db.save_job(job_id, job)
    return _public(job)


@router.post("/source/{source_id}/{side}")
def open_source(source_id: str, side: Literal["marked", "updated", "earlier", "revised"]):
    source = db.get_job(source_id)
    overlay_side = side in ("earlier", "revised")
    expected_tool = "overlay" if overlay_side else None
    if not source or source.get("tool") != expected_tool:
        raise HTTPException(404, "This comparison drawing was not found.")
    path = source.get(f"{side}_path")
    pages = source.get(f"{side}_{'pages' if overlay_side else 'info'}")
    if source.get("state") != "done" or not pages:
        raise HTTPException(409, "Wait for the comparison to finish opening this drawing.")
    if not path or not Path(path).is_file():
        raise HTTPException(404, "The original comparison PDF is missing.")
    job_id = f"drawing-{source_id}-{side}"
    db.create_job_once(job_id, {"id": job_id, "tool": "takeoff", "path": path,
                               "name": source.get(f"{side}_name", "Drawing PDF"),
                               "pages": pages, "revision": 0, "scales": [], "items": []})
    return _public(_job(job_id))


@router.get("/{job_id}/snap/{page}")
def snap(job_id: str, page: int):
    job = _job(job_id)
    _page(job, page)
    return drawing_snap.targets(job["path"], page)


@router.get("/{job_id}/export.{fmt}")
def export(job_id: str, fmt: Literal["csv", "xlsx"], units: Literal[tuple(takeoff.UNIT_SYSTEMS)] = "metric"):
    job = _job(job_id)
    data = (takeoff.export_csv if fmt == "csv" else takeoff.export_xlsx)(job, units)
    media = "text/csv" if fmt == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    name = Path(job["name"]).stem or "takeoff"
    return Response(data, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{name}-markups.{fmt}"'.encode("ascii", "replace").decode()})


@router.get("/{job_id}")
def get(job_id: str):
    return _public(_job(job_id))


@router.put("/{job_id}")
def save(job_id: str, form: takeoff.TakeoffSave):
    job = _job(job_id)
    try:
        scales, items = takeoff.calculate(job["pages"], form)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    job.update(revision=form.revision + 1, scales=scales, items=items)
    if not db.replace_job_revision(job_id, form.revision, job):
        raise HTTPException(409, "This drawing changed in another tab. Reload before saving again.")
    return _public(job)


@router.get("/{job_id}/pages/{page}.png")
def render(job_id: str, page: int, thumbnail: bool = False):
    job = _job(job_id)
    info = _page(job, page)
    png = (rendering.thumbnail_png(job["path"], page, info, annots=True) if thumbnail
           else rendering.render_png(job["path"], page, min(1.0, 2600 / max(info["width"], info["height"]))))
    return Response(png, media_type="image/png")


@router.get("/{job_id}/detail/{page}.png")
def detail(job_id: str, page: int, left: int, top: int, right: int, bottom: int, scale: int):
    job = _job(job_id)
    info = _page(job, page)
    try:
        png = overlay.detail_png(job["path"], info, (left, top, right, bottom), scale, annots=True, gray=False)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return Response(png, media_type="image/png")
