# AJ#: Verify the target of a leadered tag before deciding whether the markup was addressed.
from math import dist

from .base import Verdict
from ..core.extraction import is_tag
from ..core.grouping import tip_of, union


def _center(rect):
    return ((rect[0]+rect[2])/2, (rect[1]+rect[3])/2)


def _point_rect(point, pad=3):
    x, y = point
    return [x-pad, y-pad, x+pad, y+pad]


def _overlaps(a, b):
    return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]


def evaluate(req, marks, ctx, loc, exact, near, findings, found, interpreted, method):
    old_values = set(req.original_value.split(" / "))
    want = req.requested_value
    subject = [list(w[:4]) for w in ctx.m_words
               if w[4] in old_values and _overlaps(w[:4], req.target_rect)]
    source_rects = subject or [req.target_rect]
    request_marks = (marks[mark_id] for mark_id in req.mark_ids if mark_id in marks)
    explicit = [tip for mark in request_marks if (tip := tip_of(mark)) and any(tip)]
    # PDF FreeText callouts can describe a target even when their arrow is absent from clean page graphics.
    drawn_tips = [pt for rect in source_rects for pt in ctx.marked_leaders.for_rect(rect)]
    old_tips = []
    for tip in explicit or drawn_tips:
        if not any(dist(tip, existing) <= 2 for existing in old_tips):
            old_tips.append(tip)

    updated_exact = [box for _, box, _, _ in exact] + [box for tag, box, _, _ in near if tag == want]
    source_has_leader = bool(old_tips) or any(ctx.marked_leaders.possible(rect) for rect in source_rects)
    update_has_leader = any(ctx.updated_leaders.for_rect(box) or ctx.updated_leaders.possible(box)
                            for box in updated_exact)
    if not source_has_leader and not update_has_leader:
        return None  # Text without a detected leader keeps the position-based rule.

    def verdict(status, message, where=None):
        common = dict(interpreted=interpreted, found=found, method=method, findings=findings,
                      updated_rect=list(where or loc.rect))
        findings["leader_check"] = "verified" if status in ("GREEN", "RED") else "needs_review"
        if status in ("GREEN", "RED"):
            return Verdict(status, explanation=message, evidence=message, **common)
        return Verdict(status, reason=message, **common)

    findings["leader_original_tip_count"] = len(old_tips)
    if explicit and subject and not any(dist(a, b) <= 8 for a in explicit for b in drawn_tips):
        return verdict("YELLOW", "The client callout could not be associated with the original printed tag's leader.")
    if len(old_tips) != 1:
        return verdict("YELLOW", "A leader is present or suspected, but the original request has no single verified arrow endpoint.")

    original = old_tips[0]
    expected = ctx.aln.point(*original)
    target = ctx.locate(_point_rect(original), pad=52)
    local = _center(target.rect)
    findings["leader_marked_tip"] = list(original)
    findings["leader_expected_tip"] = list(expected)
    findings["leader_target_score"] = round(target.score, 2)

    candidates = []
    for w in ctx.u_words:
        if not is_tag(w[4]) or dist(_center(w[:4]), expected) > 360:
            continue
        tips = ctx.updated_leaders.for_rect(w[:4])
        for tip in tips:
            if dist(tip, expected) <= 120:
                candidates.append((w[4], list(w[:4]), tip, len(tips) == 1))
    same_target = [c for c in candidates if dist(c[2], expected) <= 16 and dist(c[2], local) <= 10]
    relevant = [c for c in candidates if c[0] == want or c[0] in old_values]
    best = min(same_target or relevant or candidates, key=lambda c: dist(c[2], expected), default=None)
    if best:
        tag, box, tip, _ = best
        findings["leader_candidate"] = {"tag": tag, "rect": box, "tip": list(tip),
                                         "distance": round(dist(tip, expected), 1)}
        findings["leader_updated_context"] = union([loc.rect, box, _point_rect(tip), _point_rect(expected)])
        found = f"{found} Leader candidate: {tag}, endpoint {dist(tip, expected):.0f} pt from the projected original endpoint."

    if (req.kind == "tag_remove" and not same_target and not candidates
            and target.local_ok and target.score >= .85 and dist(local, expected) <= 8
            and not any(w[4] in old_values for w in ctx.u_words)):
        return verdict("GREEN", "The original leader target still matches, and the old tag is absent from the revised sheet's selectable text.", _point_rect(local, 10))

    if not target.local_ok or len(same_target) != 1 or not same_target[0][3]:
        why = "The revised leader endpoint could not be verified as the same target."
        if best:
            why += f" Inspect the nearby {best[0]} leader and the original target."
        return verdict("YELLOW", why, best[1] if best else None)

    tag, box, _, _ = same_target[0]
    if tag == want and req.kind not in ("tag_remove", "label_remove"):
        return verdict("GREEN", f"{tag} was verified at a leader endpoint matching the original target.", box)
    if tag in old_values and (req.kind in ("tag_remove", "label_remove") or (req.kind == "tag_replace" and tag != want)):
        return verdict("RED", f"{tag} still points to the verified original target.", box)
    return verdict("YELLOW", f"The leader at the verified target reads {tag}. The requested outcome could not be verified.", box)
