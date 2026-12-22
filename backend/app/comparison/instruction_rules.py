# AJ32: This file handles written instructions, tick marks and unreadable marks. Written instructions are the hardest
# AJ33: category (they are design judgements), so this rule is deliberately cautious.
import numpy as np

from .base import Rule, Verdict, register, evaluate_request
from ..core.interpretation import classify_text, interpret_text, is_readable
from ..core.rendering import render_bgr
from ..core.legend import colour_asked
from .colour_rules import colour_change, printed_share


@register
class InstructionRule(Rule):
    name = "instruction v2 (local change, printed dimension, named curve / fill at the marked point)"
    kinds = ("instruction",)

    def evaluate(self, req, marks, ctx):
        text = req.comment_text.strip()
        if not is_readable(text):  # AJ34: defensive: an "instruction" without readable text is really an unreadable mark.
            return UnreadableRule().evaluate(req, marks, ctx)
        c = classify_text(text)
        interp = req.edited.get("interpreted") or interpret_text(text)
        V = lambda status, **kw: Verdict(status, interpreted=interp, method=self.name, **kw)
        if not ctx.aln.ok:
            return V("YELLOW", reason=f"The comment is understood, but the drawings could not be aligned with confidence ({ctx.aln.note}) so the marked area cannot be found in the update.")
        rect = list(req.target_rect)
        if rect[2] - rect[0] > 1200 or rect[3] - rect[1] > 1200:  # AJ35: giant regions (a whole sheet) say nothing about one comment.
            cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
            rect = [cx - 600, cy - 600, cx + 600, cy + 600]
        tip = req.findings.get("tip")
        if tip and (rect[2] - rect[0] > 420 or rect[3] - rect[1] > 420):  # AJ36: a huge union of clouds says little; focus on where the arrow points.
            rect = [tip[0] - 150, tip[1] - 150, tip[0] + 150, tip[1] + 150]
        loc = ctx.locate(rect, pad=30)
        ch = ctx.change(rect, loc.shift)
        base = {"action": c["action"], "mapped_rect": [round(v, 1) for v in loc.rect], "local_score": round(loc.score, 2),
                "changed_ratio": round(ch["changed_ratio"], 3), "gray_diff": round(ch["gray_diff"], 2), "removed_px": ch["removed"], "added_px": ch["added"], "dims": c["dims"]}

        # AJ37: Printed-dimension evidence: "make it 500mm" is supported when the number 500 now appears near the target
        # AJ38: but did not appear there in the original, AND the drawing really changed there. Still requires local alignment.
        if c["dims"] and loc.local_ok and ch["changed_ratio"] > 0.02:
            def tokens(words, r):
                return {x[0] for x in ctx.words_near(words, r, (r[2] - r[0]) / 2 + 120, (r[3] - r[1]) / 2 + 120)}
            new_t, old_t = tokens(ctx.u_words, loc.rect), tokens(ctx.m_words, rect)
            fresh = [d for d in c["dims"] if d in new_t and d not in old_t]
            base["new_dimension_tokens"] = fresh
            if fresh:
                return V("GREEN", updated_rect=loc.rect, findings=base,
                         found=f"Printed dimension {', '.join(fresh)} now appears near the marked area (not there originally).",
                         evidence=f"The comment asks for {', '.join(c['dims'])} mm; {', '.join(fresh)} is newly printed within 120 pt of the mapped area, the area changed by {ch['changed_ratio']:.0%}, and the local drawing matched the original (score {loc.score:.2f}).",
                         explanation=f"The requested dimension {', '.join(fresh)} appears in the updated drawing at the marked place.")

        # 14 Dec 2026: "MAKE THE FLASHING RED" - a colour request is invisible in the grey comparison, so count ink of that colour
        # where the client points, before and after. Only GREEN comes from here; no proof falls through to the checks below.
        want = colour_asked(text)
        if want and loc.local_ok:
            before, after, _ = colour_change(ctx, rect, loc, want)
            base["colour_px"] = [before, after]
            if after >= 40 and after >= 2 * before + 20:
                return V("GREEN", updated_rect=loc.rect, findings=base, found=f"{want.capitalize()} ink where the client points: {before} px before, {after} px now.",
                         evidence=f"The comment asks for {want}; at the mapped place (match score {loc.score:.2f}) the {want} ink grew from {before} to {after} px.",
                         explanation=f"The marked part is now drawn in {want}.")
        # 14 Dec 2026: a note with no action word ("DOUBLE TOP WALL PLATE", "VENEER") usually names what should be shown there;
        # GREEN when its words are now printed at that place and were not before.
        if c["action"] == "comment":
            new, old, seen = printed_share(ctx, text, req.marked_rect or rect, tip)
            base["printed_share"] = [round(old, 2), round(new, 2)]
            if new >= 0.8 and old < 0.5:
                return V("GREEN", updated_rect=loc.rect if loc.local_ok else [], findings=base,
                         found=f"Printed near the note's place in the update: \"{seen[:120]}\".",
                         evidence=f"{new:.0%} of the note's words are printed in order near its place in the update ({old:.0%} in the original).",
                         explanation="The note's text is now shown in the drawing.")

        named = self._named_object_evidence(req, marks, ctx, c, loc, base)
        if named is not None:
            status, found, evidence, explanation, where = named
            return V(status, updated_rect=where, findings=base, found=found, evidence=evidence, explanation=explanation)

        # AJ39: WHY RED: only when the comment demands a visible change, the original neighbourhood was found again with a very
        # AJ40: high match, and essentially nothing changed there. That is positive evidence the request was ignored.
        if c["requires_change"] and loc.local_ok and loc.score >= 0.85 and ch["old_ink"] >= 200 and ch["changed_ratio"] <= 0.01 and ch["gray_diff"] <= 2.0:
            return V("RED", updated_rect=loc.rect, findings=base,
                     found=f"The marked area is identical in the update (only {ch['changed_ratio']:.1%} of the drawing there differs).",
                     evidence=f"The comment asks to {c['action']} something, but the original neighbourhood matches the update almost perfectly (score {loc.score:.2f}) with {ch['changed_ratio']:.1%} change.",
                     explanation="The client asked for a change here, but this part of the drawing is unchanged.")

        # AJ41: Everything else is YELLOW: the request is understood but whether the change matches the wording is a design
        # AJ42: judgement, or the area could not be reliably located.
        if loc.blank:
            why = "The marked area is blank in the original drawing (or is a pasted image), so the matching place in the update cannot be found automatically."
        elif not loc.local_ok:
            why = f"The marked area does not match the update well (score {loc.score:.2f}); it was probably redrawn, so changes cannot be compared reliably."
        elif ch["changed_ratio"] > 0.01 or ch["gray_diff"] > 2.0:
            why = f"The marked area did change ({ch['changed_ratio']:.0%} of the ink differs: {ch['removed']} px removed, {ch['added']} px added; average brightness difference {ch['gray_diff']:.1f}), but whether the change satisfies this instruction is a design judgement the program cannot verify."
        else:
            why = "The area is unchanged but the comment does not clearly demand a visible change, or the evidence is not strong enough for RED."
        found = ("Mapped area compared: " + f"{ch['removed']} px of old ink removed, {ch['added']} px of new ink added.")
        # AJ43: A box is drawn only when the local match proves we found the right place; otherwise the location is reported as
        # AJ44: "not mapped" (approximate guess kept in findings) instead of inventing a precise position.
        return V("YELLOW", updated_rect=loc.rect if loc.local_ok else [], findings=base, found=found, reason=why)

    @staticmethod
    def _named_object_evidence(req, marks, ctx, c, loc, base):
        """AJ44b: NAMED OBJECT, RIGHT PLACE, RIGHT DIRECTION. When the comment names something measurable (a curve, a fill/poche)
        and asks to remove or add it, look at exactly the place the client points to (arrow tip, or their cloud) and check that
        thing changed the way the comment asks. Returns (GREEN, found, evidence, explanation, rect) or None (no proof)."""
        if c.get("object") is None or not loc.local_ok or loc.score < 0.7:
            return None
        tip = req.findings.get("tip")
        if c["object"] == "curve" and c["action"] in ("remove", "add"):
            p = tip or [(req.target_rect[0] + req.target_rect[2]) / 2, (req.target_rect[1] + req.target_rect[3]) / 2]
            q = ctx.point(*p, loc.shift)
            before, after = _curvy_count(ctx.segments(), p), _curvy_count(ctx.u_segments, q)
            base["curve_pieces"] = [before, after]
            where = [q[0] - CURVE_REACH, q[1] - CURVE_REACH, q[0] + CURVE_REACH, q[1] + CURVE_REACH]
            seen = f"Curve pieces within {CURVE_REACH:.0f} pt of the point the client marks: {before} in the original, {after} in the update."
            if c["action"] == "remove" and before >= 6 and after <= 0.3 * before:
                return ("GREEN", seen, f"The comment asks to remove a curve; the curve drawn at the marked point in the original is gone in the update "
                                       f"({before} -> {after} curve pieces) and the surroundings match (score {loc.score:.2f}).",
                        "The curve the client pointed at has been removed.", where)
            if c["action"] == "add" and after >= before + 6 and after >= 1.5 * max(before, 1):
                return ("GREEN", seen, f"The comment asks to add a curve; new curves are drawn at the marked point in the update "
                                       f"({before} -> {after} curve pieces) and the surroundings match (score {loc.score:.2f}).",
                        "A curve has been added where the client pointed.", where)
            return None
        if c["object"] == "fill" and c.get("fill_direction"):
            regions = [marks[m].rect for m in req.mark_ids if m in marks and marks[m].kind == "region"]
            if not regions and tip:
                regions = [[tip[0] - 25, tip[1] - 25, tip[0] + 25, tip[1] + 25]]
            shares = [s for s in (_fill_share(ctx, r, loc.shift) for r in regions) if s is not None]
            if not shares:
                return None
            before, after = sum(s[0] for s in shares) / len(shares), sum(s[1] for s in shares) / len(shares)
            base["fill_share"] = [round(before, 3), round(after, 3)]
            grew = after - before
            where = list(ctx.aln.rect(regions[0]))
            seen = f"Share of the marked area covered by grey fill: {before:.0%} in the original, {after:.0%} in the update."
            if c["fill_direction"] == "more" and grew >= FILL_STEP:
                return ("GREEN", seen, f"The comment asks for (more / darker) fill; the grey fill inside the marked area grew from {before:.0%} to {after:.0%} "
                                       f"and the surroundings match (score {loc.score:.2f}).", "The requested fill/poche has been applied.", where)
            if c["fill_direction"] == "less" and -grew >= FILL_STEP:
                return ("GREEN", seen, f"The comment asks for less / lighter fill; the grey fill inside the marked area fell from {before:.0%} to {after:.0%} "
                                       f"and the surroundings match (score {loc.score:.2f}).", "The fill/poche has been reduced as requested.", where)
        return None


CURVE_REACH = 25.0   # pt around the point the client marks
FILL_STEP = 0.05     # ponytail: fixed share step; tune it if an office's poche styles differ a lot


def _curvy_count(segs, p, reach=CURVE_REACH):
    # AJ44c: CAD exports draw arcs either as Bezier curves (negative width in page_segments) or as many very short straight
    # AJ44d: pieces. Both count as "curve pieces"; long straight lines do not.
    if len(segs) == 0:
        return 0
    mid = (segs[:, 0:2] + segs[:, 2:4]) / 2
    length = np.hypot(segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1])
    near = (abs(mid[:, 0] - p[0]) <= reach) & (abs(mid[:, 1] - p[1]) <= reach)
    return int((near & ((segs[:, 4] < 0) | (length < 6))).sum())


def _fill_share(ctx, rect, shift):
    # AJ44e: Fraction of a region that is grey fill (neither white paper nor black linework): grey 60-230 at 1 px per pt.
    g = ctx.aln.rect(rect)
    a = ctx.m_gray[max(0, int(rect[1])):int(rect[3]), max(0, int(rect[0])):int(rect[2])]
    b = ctx.u_gray[max(0, int(g[1] + shift[1])):int(g[3] + shift[1]), max(0, int(g[0] + shift[0])):int(g[2] + shift[0])]
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    if h < 4 or w < 4:
        return None
    share = lambda x: float(((x > 60) & (x < 230)).mean())
    return share(a[:h, :w]), share(b[:h, :w])


@register
class ApprovalRule(Rule):
    name = "approval_mark v2 (ticked item kept at its place)"
    kinds = ("approval",)

    def evaluate(self, req, marks, ctx):
        interp = "A tick / check mark: 'OK as drawn' for the item it sits on, so that item should stay in the update"
        V = lambda status, **kw: Verdict(status, interpreted=interp, method=self.name, **kw)
        if not ctx.aln.ok:
            return V("YELLOW", reason=f"The drawings could not be aligned with confidence ({ctx.aln.note}), so the ticked item cannot be found in the update.")
        r = req.target_rect
        loc = ctx.locate(r, pad=60)
        # AJ45: WHAT A TICK APPROVES: the printed words it touches (a tag, a label, a value). If every one of them is still printed
        # AJ45b: at the mapped place, the approved item was kept: GREEN. With no words under it, an unchanged drawing there is the
        # AJ45c: kept item. Anything else (item gone, or changed) is left to a reviewer, since a tick can also mean "checked" or "done".
        grab = [r[0] - 8, r[1] - 8, r[2] + 8, r[3] + 8]
        ticked = [w for w in ctx.m_words if w[0] < grab[2] and w[2] > grab[0] and w[1] < grab[3] and w[3] > grab[1]]
        base = {"mapped_rect": [round(v, 1) for v in loc.rect], "local_score": round(loc.score, 2), "ticked_words": [w[4] for w in ticked]}
        if ticked:
            kept = []
            for w in ticked:
                where = ctx.point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2, loc.shift)
                box = [where[0] - 1, where[1] - 1, where[0] + 1, where[1] + 1]
                tol_x, tol_y = max(12.0, 0.6 * (w[2] - w[0])), max(8.0, 0.8 * (w[3] - w[1]))
                hit = [x for x in ctx.words_near(ctx.u_words, box, tol_x, tol_y) if x[0] == w[4]]
                if hit:
                    kept.append(hit[0])
            base["kept_words"] = [k[0] for k in kept]
            names = ", ".join(w[4] for w in ticked)
            if len(kept) == len(ticked):
                return V("GREEN", updated_rect=kept[0][1], findings=base, found=f"The ticked item ({names}) is printed at the same place in the update.",
                         evidence=f"The tick sits on {names}; the same text is still printed at the mapped place in the updated drawing, so the approved item was kept.",
                         explanation=f"The approved item {names} is still in the updated drawing.")
            return V("YELLOW", updated_rect=loc.rect, findings=base, found=f"Ticked item: {names}; still at its place: {', '.join(base['kept_words']) or 'none'}.",
                     reason=f"The tick approves {names}, but {'it is' if len(ticked) == 1 else 'not all of it is'} no longer printed at the same place; check whether it was moved or changed on purpose.")
        ch = ctx.change(r, loc.shift)
        base.update({"changed_ratio": round(ch["changed_ratio"], 3), "gray_diff": round(ch["gray_diff"], 2)})
        if loc.local_ok and loc.score >= 0.8 and ch["old_ink"] >= 30 and ch["changed_ratio"] <= 0.02 and ch["gray_diff"] <= 2.0:
            return V("GREEN", updated_rect=loc.rect, findings=base, found=f"The ticked part of the drawing is unchanged ({ch['changed_ratio']:.1%} differs).",
                     evidence=f"The ticked part of the drawing is unchanged in the update (match score {loc.score:.2f}, {ch['changed_ratio']:.1%} of the ink differs), so the approved item was kept.",
                     explanation="The approved part of the drawing is unchanged.")
        return V("YELLOW", updated_rect=loc.rect if loc.local_ok else [], findings=base,
                 reason="A tick mark is understood to mean 'approved / OK', but the ticked part of the drawing changed or could not be matched; confirm by eye that the item is as intended.")


@register
class HandwrittenValueRule(Rule):
    name = "handwritten_value v1"
    kinds = ("handwritten_value",)

    def evaluate(self, req, marks, ctx):
        v = req.requested_value
        interp = f"A white box covers an item and the client handwrote '{v}' on it: the covered value/symbol should become '{v}'"
        loc = ctx.locate(req.target_rect, pad=60) if ctx.aln.ok else None
        ch = ctx.change(req.target_rect, loc.shift) if loc else None
        # AJ46: The handwriting comes from annotation data only (no OCR confirmation) and the covered item is unknown, so the
        # AJ47: strongest honest answer is YELLOW together with how much the area changed.
        return Verdict("YELLOW", interpreted=interp, method=self.name, updated_rect=loc.rect if loc else [],
                       found=(f"Area changed {ch['changed_ratio']:.0%} in the update." if ch else ""),
                       findings={"changed_ratio": ch["changed_ratio"]} if ch else {},
                       reason=f"The handwritten '{v}' was read only from annotation data (OCR unavailable or unconfirmed) and the covered original item cannot be identified, so the result cannot be proven.")


class UnreadableRule(Rule):
    name = "unreadable v1 (annotation data, nearby marks, OCR on crop)"
    kinds = ("unreadable",)

    def evaluate(self, req, marks, ctx):
        # AJ48: Before giving up we try OCR on a high-resolution crop. OCR output is never trusted as certain: below 85%
        # AJ49: confidence the result is capped at YELLOW so a misread can never turn into GREEN or RED.
        text, conf = "", 0.0
        try:
            r = req.marked_rect
            pad = 20
            img = render_bgr(ctx.mpath, ctx.mpno, 3.0, True, [r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad])
            text, conf = ctx.ocr.read(img)
        except Exception:
            pass
        if is_readable(text) and conf >= 0.5:
            req2 = type(req).from_dict(req.to_dict())
            req2.comment_text, req2.kind = text, "instruction"
            v = InstructionRule().evaluate(req2, marks, ctx)
            v.findings["ocr"] = {"engine": ctx.ocr.name, "text": text, "confidence": round(conf, 2)}
            if conf < 0.85 and v.status in ("GREEN", "RED"):
                v.reason = f"OCR read '{text}' with only {conf:.0%} confidence, so the {v.status} result was downgraded. " + v.reason
                v.status = "YELLOW"
            return v
        # AJ50: WHY BLUE: the annotation data holds no readable text, no recognisable shape is attached, and OCR (if any)
        # AJ51: could not read the crop. We keep the interpretation and verdict BLANK so nobody mistakes this for a result.
        return Verdict("BLUE", interpreted="", method=self.name, found="",
                       reason="The markup could not be understood: it has no readable text in the PDF annotation data, no recognisable X/tick/arrow shape, "
                              f"and OCR {'was not available' if ctx.ocr.name == 'none' else 'could not read the crop'}. A reviewer must transcribe it (use the transcription box and rerun).",
                       findings={"ocr": {"engine": ctx.ocr.name, "text": text, "confidence": round(conf, 2)}})


from .base import RULES  # noqa: E402  AJ52: UnreadableRule is registered by hand because InstructionRule instantiates it directly above.
RULES.append(UnreadableRule())
