# AJ227: This file holds reviewer actions: edit/transcribe and rerun a request, override a status, merge and split requests.
# AJ228: A reviewer override NEVER deletes the machine verdict; both are stored so the audit trail stays honest.
import datetime
from dataclasses import asdict
from .. import db
from ..models import Mark, Request, STATUS_LABELS
from .extraction import is_tag
from .grouping import build_requests, union
from .interpretation import is_readable
from .pipeline import apply_verdict, evaluate, get_context, make_crops


class ReviewError(ValueError):
    """AJ229: Turned into an HTTP 400 by the API."""


def _marks_of(job, ids):
    return {i: Mark(**job["marks"][i]) for i in ids}


def _words_for(job, req):
    ctx = get_context(job, req.pair_index) if req.pair_index >= 0 else None
    return ctx


def rerun(job_id, rid, edits):
    # AJ230: Applies reviewer edits (transcription, comment text, original/requested tag, interpreted text) and re-judges the request.
    job, req = db.get_job(job_id), db.get_request(job_id, rid)
    if not req:
        raise ReviewError("Unknown review request.")
    for k in ("original_value", "requested_value"):
        if k in edits:
            setattr(req, k, (edits[k] or "").strip())
            req.edited[k] = True
    if edits.get("comment_text") is not None and edits["comment_text"].strip():
        req.comment_text = edits["comment_text"].strip()
        req.edited["comment_text"] = True
    # AJ231: The transcription is applied AFTER the plain comment edit, so an empty comment box in the form can never wipe it out.
    if edits.get("transcription") is not None and edits["transcription"].strip():
        req.transcription = edits["transcription"].strip()
        req.comment_text = req.transcription  # AJ232: a transcription replaces the unreadable/misread text before re-judging.
        req.edited["comment_text"] = True
    if edits.get("interpreted"):
        req.edited["interpreted"] = edits["interpreted"].strip()
    # AJ233: A tag typed by the reviewer turns the request into a tag request judged by the strict tag rule.
    if is_tag(req.requested_value) and req.kind not in ("tag_remove", "object_remove", "label_remove"):
        req.kind = "tag_replace" if req.original_value else "tag_add"
        if req.original_value == req.requested_value:
            req.kind = "tag_confirm"
        req.target_rect = req.target_rect or req.marked_rect
    elif req.kind in ("unreadable", "approval", "handwritten_value") and is_readable(req.comment_text):
        req.kind = "instruction"
    ctx = get_context(job, req.pair_index) if req.pair_index >= 0 else None
    marks = _marks_of(job, req.mark_ids)
    v = evaluate(req, marks, ctx)
    apply_verdict(req, v)
    if req.edited.get("interpreted") and req.status != "BLUE":
        req.interpreted = req.edited["interpreted"]
    make_crops(req, job, ctx)
    db.save_request(req)
    return req


def override(job_id, rid, status, name, reason):
    # AJ234: Manual status override; a reviewer name and a reason are mandatory so every override can be audited later.
    if status and status not in STATUS_LABELS:
        raise ReviewError("Status must be GREEN, RED, YELLOW or BLUE (or empty to clear the override).")
    if status and (not name.strip() or not reason.strip()):
        raise ReviewError("A reviewer name and a reason are required for an override.")
    req = db.get_request(job_id, rid)
    if not req:
        raise ReviewError("Unknown review request.")
    req.override_status, req.reviewer_name, req.override_reason = status, name.strip(), reason.strip()
    req.review_date = datetime.date.today().isoformat() if status else ""
    db.save_request(req)
    return req


def _next_ids(reqs, n):
    top = max([int(r.id[1:]) for r in reqs] + [0])
    return [f"R{top + i + 1:03d}" for i in range(n)]


def _finish(job, new_reqs):
    for r in new_reqs:
        ctx = get_context(job, r.pair_index) if r.pair_index >= 0 else None
        marks = _marks_of(job, r.mark_ids)
        apply_verdict(r, evaluate(r, marks, ctx))
        make_crops(r, job, ctx)


def merge(job_id, rids):
    # AJ235: Merges several requests (same page pair) into one instruction request whose text is the combined comments.
    job = db.get_job(job_id)
    reqs = [db.get_request(job_id, r) for r in rids]
    if len(reqs) < 2 or any(r is None for r in reqs):
        raise ReviewError("Select at least two existing requests to merge.")
    if len({(r.pair_index, r.marked_page) for r in reqs}) != 1:
        raise ReviewError("Only requests on the same page can be merged.")
    keep = min(reqs, key=lambda r: r.id)
    ids = [m for r in reqs for m in r.mark_ids]
    texts = [r.comment_text for r in reqs if r.comment_text.strip()]
    merged = Request(id=keep.id, job_id=job_id, pair_index=keep.pair_index, marked_page=keep.marked_page,
                     updated_page=keep.updated_page, mark_ids=ids, kind="instruction" if texts else "unreadable",
                     comment_text="\n".join(texts), marked_rect=union([r.marked_rect for r in reqs]),
                     target_rect=union([r.target_rect or r.marked_rect for r in reqs]), edited={"merged_from": [r.id for r in reqs]})
    _finish(job, [merged])
    all_reqs = [r for r in db.list_requests(job_id) if r.id not in rids] + [merged]
    db.replace_requests(job_id, all_reqs)
    return merged


def split(job_id, rid, mark_ids):
    # AJ236: Splits chosen marks out of a request. Both halves are regrouped from scratch by the normal grouping logic.
    job, req = db.get_job(job_id), db.get_request(job_id, rid)
    if not req or not set(mark_ids) < set(req.mark_ids):
        raise ReviewError("Choose some (but not all) of the request's marks to split off.")
    rest = [m for m in req.mark_ids if m not in mark_ids]
    ctx = get_context(job, req.pair_index) if req.pair_index >= 0 else None
    if ctx is not None:
        words = ctx.m_words
    else:
        from .extraction import page_words
        words = page_words(job["marked_path"], req.marked_page)
    new_all = []
    for ids in (rest, list(mark_ids)):
        marks = [Mark(**job["marks"][i]) for i in ids]
        new_all += build_requests(marks, words, job_id, req.pair_index, req.updated_page,
                                  leader_index=(lambda: ctx.marked_leaders) if ctx else None)
    others = [r for r in db.list_requests(job_id) if r.id != rid]
    for r, new_id in zip(new_all, [rid] + _next_ids(others, len(new_all) - 1)):
        r.id = new_id
        r.edited = {"split_from": rid}
    _finish(job, new_all)
    db.replace_requests(job_id, others + new_all)
    return new_all
