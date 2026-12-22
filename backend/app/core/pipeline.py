# AJ204: This file is the conductor: it runs the whole job (match pages, align, extract marks, group, judge, crop, save) and
# AJ205: reports progress. Re-judging a single request later (after a reviewer edit) reuses the same helper functions.
import shutil, threading, traceback, time
from collections import OrderedDict
from dataclasses import asdict
from .. import db
from ..config import GENERATED
from ..models import Mark, Request
from ..comparison import PairContext, evaluate_request, Verdict
from . import differences
from . import extraction as ex
from . import isolated
from .grouping import build_requests, union
from .legend import read_legend
from .ocr import get_engine
from .page_matching import match_pages
from .rendering import render_png, crop_scale

_CTX = OrderedDict()  # AJ206: in-memory cache of PairContext per (job, pair); building one renders and aligns two A0 pages (a few seconds).
# Only the latest CTX_KEEP are kept: each holds two page renders (about 14 MB for a 42 x 30 in sheet), so keeping every pair of a
# 500-page job used 6+ GB. An evicted one is rebuilt the next time a reviewer edit needs it.
CTX_KEEP = 12
_CTX_LOCK = threading.Lock()   # the job thread and a reviewer edit may ask at the same time


def job_dir(job_id):
    d = GENERATED / job_id
    (d / "crops").mkdir(parents=True, exist_ok=True)
    return d


def get_context(job, pair_index):
    # AJ207: Returns (or rebuilds after a server restart) the comparison context for one matched page pair.
    key = (job["id"], pair_index)
    with _CTX_LOCK:
        if key in _CTX:
            _CTX.move_to_end(key)
        else:
            p = job["pairs"][pair_index]
            _CTX[key] = PairContext(job["marked_path"], job["updated_path"], p["marked_page"], p["updated_page"], get_engine())
            while len(_CTX) > CTX_KEEP:
                _CTX.popitem(last=False)
        return _CTX[key]


def apply_verdict(req: Request, v: Verdict):
    # AJ208: Copies a rule's verdict onto the request and fills a plain-language explanation for every status.
    req.status, req.interpreted, req.found = v.status, v.interpreted, v.found
    req.evidence = v.evidence if v.status in ("GREEN", "RED") else ""
    req.reason = v.reason if v.status in ("YELLOW", "BLUE") else ""
    req.method = v.method
    req.findings = {**{k: val for k, val in req.findings.items() if not k.startswith("leader_") and k != "tag_verification_v2"}, **v.findings}
    if v.updated_rect:
        req.updated_rect, req.location_mapped = [float(x) for x in v.updated_rect], True
    else:
        req.updated_rect, req.location_mapped = [], False
    if v.status in ("GREEN", "RED"):
        req.explanation = v.explanation or v.evidence
    elif v.status == "YELLOW":
        req.explanation = "The request is understood, but the PDFs do not give enough evidence for a reliable answer. " + v.reason
    else:
        req.explanation = "This markup could not be understood, so no verdict is given. " + v.reason
        req.interpreted = ""  # AJ209: BLUE keeps interpretation and verdict blank by definition.


def evaluate(req, marks_by_id, ctx):
    # AJ210: Judges one request. With no matched updated page there is nothing to compare, so understood requests are YELLOW.
    if ctx is None:
        if req.kind == "unreadable":
            return Verdict("BLUE", reason="No readable text or recognisable shape, and the page has no matching updated page.", method="unreadable v1")
        return Verdict("YELLOW", interpreted=req.comment_text or "Markup on a page without an updated counterpart", method="page-unmatched",
                       reason="The marked page has no matching page in the updated PDF, so nothing can be compared.")
    marks = {k: v for k, v in marks_by_id.items()}
    return evaluate_request(req, marks, ctx)


def make_crops(req, job, ctx, marks_by_id=None):
    # AJ211: Saves two pictures per request: the marked PDF around the markup (annotations visible) and the matching updated area.
    d = job_dir(job["id"]) / "crops"
    r = union([req.marked_rect] + ([req.target_rect] if req.target_rect else []))
    if (tip := req.findings.get("leader_marked_tip")):
        r = union([r, [tip[0], tip[1], tip[0], tip[1]]])
    w, h = r[2] - r[0], r[3] - r[1]
    pad = max(60.0, 0.6 * max(w, h))
    # 21 Dec 2026: a markup outside the sheet gets a crop reaching round the sheet (the page's workspace); a crop area that
    # misses the page altogether is skipped (it stopped the whole comparison with an engine error)
    bounds = _area(job, "marked_info", req.marked_page)
    clip = [max(bounds[0], r[0] - pad), max(bounds[1], r[1] - pad), r[2] + pad, r[3] + pad]
    clip = [clip[0], clip[1], min(clip[2], clip[0] + 1400), min(clip[3], clip[1] + 1400)]
    sc = crop_scale(clip)
    if _meets(clip, bounds):
        (d / f"{req.id}_marked.png").write_bytes(render_png(job["marked_path"], req.marked_page, sc, True, clip))
        req.crop_marked = f"crops/{req.id}_marked.png"
    if ctx is not None:
        if req.updated_rect:  # AJ212: centre the updated crop on the verdict location so the picture shows what was judged.
            ux, uy = (req.updated_rect[0] + req.updated_rect[2]) / 2, (req.updated_rect[1] + req.updated_rect[3]) / 2
            mx, my = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
            cw, ch = clip[2] - clip[0], clip[3] - clip[1]
            u = [ux - cw / 2 + (mx - (clip[0] + clip[2]) / 2), uy - ch / 2 + (my - (clip[1] + clip[3]) / 2)]
            uclip = [u[0], u[1], u[0] + cw, u[1] + ch]
        else:
            uclip = ctx.aln.rect(clip)
        if (leader_area := req.findings.get("leader_updated_context")):
            x0, y0, x1, y1 = leader_area
            uclip = union([uclip, [x0 - 18, y0 - 18, x1 + 18, y1 + 18]])
        ubounds = _area(job, "updated_info", req.updated_page)
        uclip = [max(ubounds[0], uclip[0]), max(ubounds[1], uclip[1]), uclip[2], uclip[3]]
        if _meets(uclip, ubounds):   # the clean drawing; round its sheet, the updated page's own markups there (if any)
            shown = "outside" if len(ubounds) > 4 else False
            (d / f"{req.id}_updated.png").write_bytes(render_png(job["updated_path"], req.updated_page,
                                                                 crop_scale(uclip) if leader_area else sc, shown, uclip[:4]))
            req.crop_updated = f"crops/{req.id}_updated.png"


def _area(job, key, page):
    """(x0, y0, x1, y1) of a compared page: its sheet, or its workspace (+ a 5th value, True) when markups lie outside it."""
    infos = job.get(key) or []
    info = infos[page] if 0 <= page < len(infos) else None
    if not info:
        return (0, 0, float("inf"), float("inf"))
    return (*info["workspace"], True) if info.get("workspace") else (0, 0, info["width"], info["height"])


def _meets(clip, bounds):
    return clip[0] < bounds[2] and clip[1] < bounds[3] and clip[2] > max(clip[0], bounds[0]) and clip[3] > max(clip[1], bounds[1])


def run_job(job_id, progress=None):
    # AJ213: Public entry point. The whole job runs in an isolated worker process; if the worker dies or the job ends in an error
    # AJ214: (this machine's security software sometimes corrupts memory in the PDF engine, giving random crashes) the job is
    # AJ215: simply retried up to 4 times from the start. Results are always rebuilt from scratch, so a retry is safe.
    err = ""
    for attempt in range(4):
        try:
            isolated.invoke("app.core.pipeline:_run_job", job_id)
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            db.update_job(job_id, state="error", error=err, message="Failed")
        if (db.get_job(job_id) or {}).get("state") == "done":
            return
        db.update_job(job_id, state="running", message=f"Retrying after an engine error (attempt {attempt + 2})")
    db.update_job(job_id, state="error", error=(db.get_job(job_id) or {}).get("error") or err or "unknown error", message="Failed")


def _run_job(job_id, progress=None):
    # AJ216: Whole-job processing. Any exception is caught, stored on the job and shown to the user as a clear error message.
    job = db.get_job(job_id)
    mp, up = job["marked_path"], job["updated_path"]
    try:
        db.update_job(job_id, state="running", progress=3, message="Reading pages")
        n_m, n_u = ex.page_count(mp), ex.page_count(up)
        minfos, uinfos = [ex.page_info(mp, i) for i in range(n_m)], [ex.page_info(up, i) for i in range(n_u)]
        db.update_job(job_id, progress=10, message="Matching pages")
        # Every marked page is scored against every updated page. Above 60 x 60 pages (the old limit) the page pictures are
        # compared all at once (as Overlay does): 500 x 500 pages took 3.5 min the slow way. Smaller jobs score as before.
        pairs, un_m, un_u = match_pages(mp, up, minfos, uinfos, batch_visual=len(minfos) * len(uinfos) > 60 * 60)
        job.update(pairs=pairs, unmatched_marked=un_m, unmatched_updated=un_u, state="running")
        job["marked_info"] = [{k: v for k, v in i.items() if k != "words"} for i in minfos]
        job["updated_info"] = [{k: v for k, v in i.items() if k != "words"} for i in uinfos]
        all_marks, all_reqs, next_mark, legend = {}, [], 1, None
        diffs, diff_failed = [], []
        work = [(p, p["marked_page"]) for p in pairs] + [(None, pg) for pg in un_m]
        for k, (pair, mpage) in enumerate(work):
            db.update_job(job_id, progress=15 + int(75 * k / max(len(work), 1)), message=f"Comparing page {mpage + 1} ({k + 1}/{len(work)})")
            ctx = None
            if pair is not None:
                ctx = get_context(job, pair["index"])
                pair["alignment"] = ctx.aln.to_dict()
                words = ctx.m_words
                try:  # sheet-wide differences (4 December 2026); the comment verdicts below never depend on them
                    diffs += differences.for_pair(ctx, pair["index"])
                except Exception:
                    traceback.print_exc()
                    diff_failed.append(mpage + 1)
            else:
                words = ex.page_words(mp, mpage)
            marks = ex.extract_marks(mp, mpage, next_mark)
            if not marks:  # AJ217: no annotation objects at all -> maybe a flattened/scanned markup; try colour detection.
                from .rendering import render_bgr
                marks = ex.detect_flattened_marks(render_bgr(mp, mpage, 1.0, True), 1.0, mpage, next_mark)
            next_mark += len(marks)
            for m in marks:
                all_marks[m.id] = asdict(m)
            if not marks:
                continue
            # 14 Dec 2026: the client's markup legend, read on the first page that has one and used for that page and every
            # later one (ponytail: a page before the legend page does not get it; legends sit on the first sheet in practice)
            legend = read_legend(marks) or legend
            reqs = build_requests(
                marks, words, job_id, pair["index"] if pair else -1, pair["updated_page"] if pair else -1,
                leader_index=(lambda: ctx.marked_leaders) if ctx else None, legend=legend,
            )
            mbi = {m.id: m for m in marks}
            for i, r in enumerate(reqs):
                r.id = f"R{len(all_reqs) + 1:03d}"  # AJ218: global, unique, human-friendly review id assigned in reading order.
                all_reqs.append(r)
                apply_verdict(r, evaluate(r, mbi, ctx))
                make_crops(r, job, ctx)
                # progress per checked comment (not only per page), so a one-page job does not sit at 15% (display only)
                db.update_job(job_id, progress=15 + int(75 * (k + (i + 1) / len(reqs)) / max(len(work), 1)),
                              message=f"Checking comment {i + 1} of {len(reqs)} on page {mpage + 1}")
        db.replace_requests(job_id, all_reqs)
        job.update(marks=all_marks, differences=differences.number(diffs), differences_failed=diff_failed, differences_version=differences.VERSION,
                   state="done", progress=100, message="Done", finished=time.time())
        db.save_job(job_id, job)
    except Exception as exc:
        traceback.print_exc()
        db.update_job(job_id, state="error", error=f"{type(exc).__name__}: {exc}", message="Failed")
