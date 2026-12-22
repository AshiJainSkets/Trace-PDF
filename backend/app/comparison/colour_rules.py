# 14 December 2026: rules for the markup styles a client's LEGEND explains (core/legend.py), and two checks the instruction
# rule shares: "is the text of this note now printed in the drawing?" and "did the marked part turn the asked colour?".
# Before, all of these could only end as "needs human review" (client CPM set: 64 of 70 requests YELLOW, none GREEN).
import re
from difflib import SequenceMatcher

import cv2
import numpy as np

from .base import Rule, Verdict, register
from ..core.legend import COLOURS, tokens as _tokens
from ..core.rendering import render_bgr

# HSV hue windows (OpenCV 0..180) of the colours a comment can ask for; black is "dark", not a hue
HUES = {"red": ((0, 8), (172, 180)), "orange": ((9, 22),), "yellow": ((23, 34),), "green": ((35, 85),), "cyan": ((86, 99),),
        "blue": ((100, 130),), "magenta": ((131, 171),)}


def is_colour(rgb, name):
    """rgb: 0..1 list or a PyMuPDF span colour int."""
    if isinstance(rgb, int):
        rgb = [(rgb >> 16 & 255) / 255, (rgb >> 8 & 255) / 255, (rgb & 255) / 255]
    return sum((a - b) ** 2 for a, b in zip(rgb, COLOURS[name])) ** 0.5 < 0.4


def colour_pixels(path, pno, rect, name, words=()):
    """(pixels of the asked colour, ink pixels) in a rect of the drawing WITHOUT the client's markups, at 2 px per pt.
    Printed words are blanked first: a red note added nearby must not count as "the line turned red"."""
    img = render_bgr(path, pno, 2.0, False, [rect[0], rect[1], rect[2], rect[3]])
    for w in words:
        if w[2] < rect[0] or w[0] > rect[2] or w[3] < rect[1] or w[1] > rect[3]:
            continue
        cv2.rectangle(img, (int((w[0] - rect[0]) * 2) - 2, int((w[1] - rect[1]) * 2) - 2),
                      (int((w[2] - rect[0]) * 2) + 2, int((w[3] - rect[1]) * 2) + 2), (255, 255, 255), -1)
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    ink = (v < 200) | (s > 80)
    if name == "black":
        hit = (v < 70) & (s < 80)
    else:
        hit = np.zeros(h.shape, bool)
        for lo, hi in HUES[name]:
            hit |= (h >= lo) & (h <= hi)
        hit &= (s > 90) & (v > 70)
    return int(hit.sum()), int(ink.sum())


def colour_change(ctx, rect, loc, name):
    """Asked-colour pixels at the marked place before and after: (before, after, ink before)."""
    shift = loc.shift if loc.local_ok else (0.0, 0.0)
    m_hit, m_ink = colour_pixels(ctx.mpath, ctx.mpno, rect, name, ctx.m_words)
    g = ctx.aln.rect(rect)
    u_hit, _ = colour_pixels(ctx.upath, ctx.upno, [g[0] + shift[0], g[1] + shift[1], g[2] + shift[0], g[3] + shift[1]], name, ctx.u_words)
    return m_hit, u_hit, m_ink


def _share(tokens, words):
    """Share of a note's words found printed IN ORDER among `words` (runs of 2+ words; a one-word note needs that word)."""
    if not tokens:
        return 0.0, ""
    found = [w[4].upper() for w in words]
    flat = [t for w in found for t in _tokens(w)]
    blocks = SequenceMatcher(None, tokens, flat, autojunk=False).get_matching_blocks()
    least = 1 if len(tokens) == 1 else 2
    hit = sum(b.size for b in blocks if b.size >= least)
    seen = " ".join(" ".join(tokens[b.a:b.a + b.size]) for b in blocks if b.size >= least)
    return hit / len(tokens), seen


def printed_share(ctx, text, rect, tip=None):
    """How much of a note's text is printed near its place: (share in the update, share in the original, words seen).
    Near = the note's box, or where its arrow points, widened 150 pt sideways and 60 pt up and down."""
    tokens = _tokens(text)
    areas = [rect] + ([[tip[0] - 60, tip[1] - 60, tip[0] + 60, tip[1] + 60]] if tip else [])

    def near(words, boxes):
        return [w for w in words if any(b[0] - 150 <= (w[0] + w[2]) / 2 <= b[2] + 150 and b[1] - 60 <= (w[1] + w[3]) / 2 <= b[3] + 60
                                        for b in boxes)]
    new, seen = _share(tokens, near(ctx.u_words, [ctx.aln.rect(a) for a in areas]))
    old, _ = _share(tokens, near(ctx.m_words, areas))
    return new, old, seen


@register
class LegendRule(Rule):
    name = "legend v1 (the client's markup key)"
    kinds = ("legend",)

    def evaluate(self, req, marks, ctx):
        return Verdict("YELLOW", interpreted="An entry of the client's markup legend: it explains what one markup style means.",
                       method=self.name, found="Legend entry, not a change request.",
                       reason="This is part of the client's markup legend (the key that says what each markup colour means). "
                              "The comparison used it to read the other markups; there is nothing to check in the drawing for it.")


@register
class TextColourRule(Rule):
    name = "text_colour v1 (legend box: printed text or ink turned the asked colour)"
    kinds = ("text_colour",)

    def evaluate(self, req, marks, ctx):
        want = req.requested_value or "red"
        interp = f"Change the text or dimension inside the box to {want} (client legend: this box style means 'change to {want}')"
        V = lambda status, **kw: Verdict(status, interpreted=interp, method=self.name, **kw)
        if not ctx.aln.ok:
            return V("YELLOW", reason=f"The drawings could not be aligned with confidence ({ctx.aln.note}), so the box cannot be found in the update.")
        box = req.target_rect
        loc = ctx.locate(box, pad=60)
        shift = loc.shift if loc.local_ok else (0.0, 0.0)
        old = [s for s in ctx.m_spans if box[0] - 1 <= (s[0] + s[2]) / 2 <= box[2] + 1 and box[1] - 1 <= (s[1] + s[3]) / 2 <= box[3] + 1]
        where = list(loc.rect) if loc.local_ok else []
        if not old:   # no printed words in the box: a dimension or a line, so look at the colour of the ink itself
            before, after, ink = colour_change(ctx, box, loc, want)
            base = {"asked_colour": want, "colour_px": [before, after], "ink_px": ink, "local_score": round(loc.score, 2)}
            seen = f"{want.capitalize()} ink in the box: {before} px in the original, {after} px in the update."
            if after >= 40 and after >= 2 * before + 20:
                return V("GREEN", updated_rect=where, findings=base, found=seen, explanation=f"The marked part is now drawn in {want}.",
                         evidence=f"The box asks for {want}; the {want} ink at the mapped place grew from {before} to {after} px.")
            if loc.local_ok and loc.score >= 0.85 and ink >= 100 and after <= before + 10 and before < 40:
                return V("RED", updated_rect=where, findings=base, found=seen, explanation=f"The marked part is still not {want}.",
                         evidence=f"The box asks for {want}, but the mapped place (match score {loc.score:.2f}) has no more {want} ink than before.")
            return V("YELLOW", updated_rect=where, findings=base, found=seen,
                     reason=f"The box asks for {want}, but the colour of the ink there did not change clearly enough to decide.")
        # each boxed word is looked for by its TEXT near its mapped place (labels often move a few lines when a note is re-laid
        # out), then its colour decides: asked colour = done, other colour = not done, not there = reworded or removed
        done, undone, missing = 0, 0, 0
        for s in old:
            cx, cy = ctx.point((s[0] + s[2]) / 2, (s[1] + s[3]) / 2, shift)
            key = s[4].strip(".,;:").upper()
            same = [u for u in ctx.u_spans if u[4].strip(".,;:").upper() == key and abs((u[0] + u[2]) / 2 - cx) <= 120
                    and abs((u[1] + u[3]) / 2 - cy) <= 60]
            n = len(s[4])
            if not same:
                missing += n
            elif is_colour(min(same, key=lambda u: abs((u[0] + u[2]) / 2 - cx) + 2 * abs((u[1] + u[3]) / 2 - cy))[5], want):
                done += n
            else:
                undone += n
        total = max(done + undone + missing, 1)
        words = " / ".join(s[4] for s in old)
        base = {"asked_colour": want, "chars_done": done, "chars_not_done": undone, "chars_not_found": missing, "local_score": round(loc.score, 2)}
        seen = f"Text in the box: {words[:120]}. Now {want} in the update: {done * 100 // total}%; still the old colour: {undone * 100 // total}%; not found at that place: {missing * 100 // total}%."
        # GREEN: what is still there is (almost) all in the asked colour, and most of the text is still there (a value the
        # designer also corrected, 1 7/8" -> 1", is simply not found; it does not count against the colour change)
        if done >= 0.75 * (done + undone) and done >= 0.5 * total:
            note = "" if missing == 0 else f" Some of it ({missing} characters) was reworded or removed at the same time."
            return V("GREEN", updated_rect=where, findings=base, found=seen, explanation=f"The text in the box is now {want}.",
                     evidence=f"The box covers \"{words[:80]}\"; at the same place in the update that text is printed in {want} ({done} of {total} characters).{note}")
        if undone >= 0.75 * total and loc.local_ok:
            return V("RED", updated_rect=where, findings=base, found=seen, explanation=f"The text in the box is still not {want}.",
                     evidence=f"The box covers \"{words[:80]}\"; the same text is still printed in its old colour at the mapped place ({undone} of {total} characters).")
        return V("YELLOW", updated_rect=where, findings=base, found=seen,
                 reason="Only part of the boxed text is now in the asked colour, or the text was reworded or moved, so a person should look.")


@register
class NoteAddRule(Rule):
    name = "note_add v1 (the note's own words printed at its place)"
    kinds = ("note_add",)

    def evaluate(self, req, marks, ctx):
        seed = marks.get(req.mark_ids[0]) if req.mark_ids else None
        rect = seed.rect if seed else req.marked_rect
        one = re.sub(r"\s+", " ", req.comment_text).strip()
        interp = f"Add the client's note to the drawing at this place: \"{one[:160]}\" (client legend: this text style is a note to add directly to the drawing)"
        V = lambda status, **kw: Verdict(status, interpreted=interp, method=self.name, **kw)
        if not ctx.aln.ok:
            return V("YELLOW", reason=f"The drawings could not be aligned with confidence ({ctx.aln.note}), so the note's place cannot be found in the update.")
        new, old, seen = printed_share(ctx, req.comment_text, rect, req.findings.get("tip"))
        base = {"printed_share_update": round(new, 2), "printed_share_original": round(old, 2)}
        where = list(ctx.aln.rect(rect))
        if old >= 0.8:
            return V("YELLOW", updated_rect=where, findings=base, found=f"The note's words were already printed there in the original ({old:.0%}).",
                     reason="The drawing already showed this text before, so the note may ask for something else; a person should look.")
        if new >= 0.8:
            return V("GREEN", updated_rect=where, findings=base, found=f"Printed near the note's place in the update: \"{seen[:120]}\".",
                     explanation="The client's note is now printed in the drawing.",
                     evidence=f"{new:.0%} of the note's words are printed in order within 150 pt of its place in the update ({old:.0%} in the original).")
        # a word of the note newly printed right where it sits ("ZIP SYSTEM ROOF SHEATHING" -> "ZIP / MEMBRANE") means it was
        # reworded, not ignored: a person decides
        box = [rect[0] - 20, rect[1] - 10, rect[2] + 20, rect[3] + 10]
        here = lambda words, b: {t for w in words if b[0] <= (w[0] + w[2]) / 2 <= b[2] and b[1] <= (w[1] + w[3]) / 2 <= b[3] for t in _tokens(w[4])}
        reworded = sorted((set(_tokens(req.comment_text)) & here(ctx.u_words, ctx.aln.rect(box))) - here(ctx.m_words, box))
        base["new_words_at_note"] = reworded
        if new < 0.2 and reworded:
            return V("YELLOW", updated_rect=where, findings=base, found=f"New text at the note's place shares only some words with it: {', '.join(reworded)}.",
                     reason="Something new is printed where the note sits, but with different wording; it may be the note reworded, so a person should compare.")
        if new < 0.2:
            return V("RED", updated_rect=where, findings=base, found=f"Only {new:.0%} of the note's words are printed near its place.",
                     explanation="The client's note has not been added to the drawing.",
                     evidence=f"The note asks for its text to be added; within 150 pt of its place the update prints {new:.0%} of its words.")
        return V("YELLOW", updated_rect=where, findings=base, found=f"Printed near the note's place: \"{seen[:120]}\" ({new:.0%} of its words).",
                 reason="Part of the note is printed there, but not all of it: it may have been reworded. A person should compare the wording.")
