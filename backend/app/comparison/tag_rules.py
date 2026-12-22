# AJ63: This file checks tag requests: replace a tag, add a tag at a blank spot, confirm a tag, remove a tag or label.
# AJ64: The key principle is LOCATION: a tag counts only if it is found at the mapped place. The same tag text elsewhere on the
# AJ65: sheet (very common, e.g. many MT-201 tags) is never accepted as proof.
from math import dist

from .base import Rule, Verdict, register
from . import leader_tags
from ..core.extraction import is_tag
from .colour_rules import _tokens, _share

# ponytail: a fixed distance, not "same enclosed area"; switch to a room/panel test if a redrawn panel moves an arrow further.
ARROW_TOLERANCE = 60  # pt
NEAR_PLACEMENT = 60   # pt (horizontal + vertical) a newly placed tag may sit from the marked spot and still count as "placed there"


@register
class TagRule(Rule):
    name = "tag_rule v4 (text at the location, count near it, then leader endpoint)"
    kinds = ("tag_replace", "tag_add", "tag_confirm", "tag_remove", "label_remove")

    def evaluate(self, req, marks, ctx):
        kind, want = req.kind, req.requested_value.strip()
        origs = [o.strip() for o in req.original_value.split(" / ") if o.strip()]
        orig_txt = " / ".join(origs)
        interp = {"tag_replace": f"Replace tag {orig_txt} with {want} at this location",
                  "tag_add": f"Add tag {want} at this blank location",
                  "tag_confirm": f"Tag {want} should be shown at this location",
                  "tag_remove": f"Remove tag {orig_txt}",
                  "label_remove": f"Remove label '{orig_txt}'"}[kind]
        V = lambda status, **kw: Verdict(status, interpreted=interp, method=self.name, **kw)

        # AJ66: WHY YELLOW HERE: if the two sheets could not be aligned, we do not know where the marked spot is in the update,
        # AJ67: so any "found / not found" answer would be a guess. We understand the request, so it is YELLOW, not BLUE.
        if not ctx.aln.ok:
            return V("YELLOW", reason=f"The marked and updated drawings could not be aligned with confidence ({ctx.aln.note}), so the location cannot be mapped.")
        if not ctx.u_words:
            return V("YELLOW", reason="The updated page has no selectable text (possibly scanned); OCR is needed to read tags.")

        rect = req.target_rect
        w, h = max(rect[2] - rect[0], 40), max(rect[3] - rect[1], 12)
        loc = ctx.locate(rect, pad=220 if kind == "tag_add" else 90)  # AJ68: a blank-spot request needs a wider look to find enough surrounding drawing to match.
        sel = (lambda t: is_tag(t)) if kind != "label_remove" else (lambda t: True)
        exact = [x for x in ctx.words_near(ctx.u_words, loc.rect, 0.55 * w, 0.8 * h) if sel(x[0])]
        near = [x for x in ctx.words_near(ctx.u_words, loc.rect, 2.2 * w, 4.5 * h) if sel(x[0]) and x not in exact]
        ex_txt = [x[0] for x in exact]
        fnd = lambda lst: ", ".join(f"{t} ({dx:+.0f},{dy:+.0f} pt)" for t, _, dx, dy in lst) or "none"
        base = {"mapped_rect": [round(v, 1) for v in loc.rect], "local_score": round(loc.score, 2), "shift": [round(v, 1) for v in loc.shift],
                "exact_words": ex_txt, "near_words": [x[0] for x in near], "tag_verification_v2": True}
        found = f"At the mapped location: {fnd(exact)}. Nearby (not at the location): {fnd(near)}."
        # AJ79: COUNT BEFORE AND AFTER. The same tag text is common on a sheet (many MT-201s), so "MT-201 is somewhere near" proves
        # AJ79b: nothing. But one MORE MT-201 near the marked spot than in the original (and, for a replace, one FEWER old tag) shows
        # AJ79c: the tag was placed there, just not exactly on the marked spot.
        old_near = ctx.words_near(ctx.m_words, rect, 2.2 * w, 4.5 * h)
        count = lambda words, value: sum(1 for x in words if x[0] == value)
        base["near_count_requested"] = [count(old_near, want), count(exact + near, want)]
        base["near_count_old"] = {o: [count(old_near, o), count(exact + near, o)] for o in origs if o != want}

        # AJ74: LOCATION FIRST, LEADER AS A GUARD. A leader check that VERIFIES an answer (the arrow of the requested or the old tag
        # AJ75: lands on the original target) wins. Otherwise the printed text at the mapped place decides when it is definite
        # AJ76: (requested tag there and old one gone = GREEN; old tag still there = RED), unless that word's own arrow now lands far
        # AJ77: from the original target (it may describe another room). Leaders are often re-drawn when panels move, so an arrow
        # AJ78: that moved a few points must not turn a correct tag into "Needs human review".
        position = self._position(req, ctx, kind, want, origs, orig_txt, rect, loc, exact, near, ex_txt, base, found, V)
        if kind == "label_remove":
            return position
        lead = leader_tags.evaluate(req, marks, ctx, loc, exact, near, base, found, interp, self.name)
        if lead is not None and lead.status in ("GREEN", "RED"):
            return lead
        if position.status in ("GREEN", "RED"):
            word = want if position.status == "GREEN" else next((t for t in ex_txt if t in origs and t != want), None)
            shift = self._arrow_shift(ctx, base, exact if word in ex_txt else near, word, loc.shift)
            # a RED from "the spot is still blank" (no word) is ink-based, so it does not override a leader that is in doubt;
            # a GREEN does not override it either while an OLD tag's arrow still lands on the original target (two tags claim it)
            contested = position.status == "GREEN" and self._old_tag_points_at_target(ctx, base, [o for o in origs if o != want], loc.shift)
            base["old_tag_still_points_at_target"] = contested
            if lead is None or (word and not contested and (shift is None or shift <= ARROW_TOLERANCE)):
                base["leader_check"] = "text_at_location" if lead is not None else base.get("leader_check", "no_leader")
                if shift is not None:
                    base["leader_shift_pt"] = round(shift, 1)
                    if shift > 16:
                        note = f" Its leader arrow ends {shift:.0f} pt from the original target (the drawing was redrawn there), within the {ARROW_TOLERANCE} pt tolerance."
                        position.evidence = (position.evidence or "") + note
                return position
        return lead if lead is not None else position

    @staticmethod
    def _old_tag_points_at_target(ctx, base, old_values, local_shift, reach=16.0):
        """True when a printed old tag anywhere near still has an arrow ending on the original target."""
        expected = base.get("leader_expected_tip")
        if not expected or not old_values:
            return False
        targets = [expected, (expected[0] + local_shift[0], expected[1] + local_shift[1])]
        for w in ctx.u_words:
            if w[4] in old_values and dist(((w[0] + w[2]) / 2, (w[1] + w[3]) / 2), expected) <= 360:
                if any(dist(tip, t) <= reach for tip in ctx.updated_leaders.for_rect(w[:4]) for t in targets):
                    return True
        return False

    @staticmethod
    def _arrow_shift(ctx, base, words, word, local_shift):
        """Distance from the projected original arrow tip (page alignment, or page alignment plus the local shift of this part of
        the drawing) to the nearest arrow tip of `word` at the mapped location. None = unknown."""
        expected = base.get("leader_expected_tip")
        boxes = [box for text, box, _, _ in words if text == word]
        if not expected or not boxes:
            return None
        tips = [tip for box in boxes for tip in ctx.updated_leaders.for_rect(box)]
        targets = [expected, (expected[0] + local_shift[0], expected[1] + local_shift[1])]
        return min((dist(tip, t) for tip in tips for t in targets), default=None)

    @staticmethod
    def _position(req, ctx, kind, want, origs, orig_txt, rect, loc, exact, near, ex_txt, base, found, V):
        if kind in ("tag_remove", "label_remove"):
            gone_words = origs if kind == "tag_remove" else orig_txt.split()
            still = [t for t in ex_txt if t in gone_words]
            label = [t for t in _tokens(orig_txt) if t not in req.findings.get("replacement_words", ())]
            if kind == "label_remove" and len(_tokens(orig_txt)) >= 3:
                # 14 Dec 2026: a long label shares little words (AND, W/, 5") with whatever replaced it; what counts is whether the
                # label's own wording, minus the words of the client's typed replacement, is still printed there in order.
                order = sorted(exact, key=lambda x: (round(x[1][1] / 4), x[1][0]))   # reading order: line, then left to right
                share = _share(label, [(0, 0, 0, 0, t) for t, _, _, _ in order])[0] if label else 0.0
                base["label_share_still_printed"] = round(share, 2)
                if 0.34 <= share < 0.6:
                    return V("YELLOW", found=found, updated_rect=loc.rect, findings=base,
                             reason=f"Part of the crossed-out wording ({share:.0%}) is still printed at that place; it may have been reworded, so a person should look.")
                still = still if share >= 0.6 else []
                around = sorted(exact + near, key=lambda x: (round(x[1][1] / 4), x[1][0]))
                if label and not still and _share(label, [(0, 0, 0, 0, t) for t, _, _, _ in around])[0] == 0 and len(label) >= 3:
                    # none of the label's own wording is printed at the place or around it: removed, even where the notes
                    # around it were re-laid out (so the local match is weak)
                    return V("GREEN", found=found, updated_rect=loc.rect, findings=base,
                             evidence=f"None of the crossed-out wording '{orig_txt}' is printed at the mapped location or around it"
                                      + (" (only the client's typed replacement words are)." if req.findings.get("replacement_words") else "."),
                             explanation=f"The crossed-out '{orig_txt}' has been removed in the updated drawing.")
            if still:
                return V("RED", found=found, updated_rect=loc.rect, findings=base,
                         evidence=f"The crossed-out text '{orig_txt}' is still printed at the mapped location in the updated drawing.",
                         explanation=f"The client crossed out '{orig_txt}', but it is still there in the updated drawing.")
            if loc.local_ok:
                return V("GREEN", found=found, updated_rect=loc.rect, findings=base,
                         evidence=f"'{orig_txt}' is absent at the mapped location, and the surrounding drawing matches the original there (match score {loc.score:.2f}), so the position is reliable.",
                         explanation=f"The crossed-out '{orig_txt}' has been removed in the updated drawing.")
            return V("YELLOW", found=found, updated_rect=loc.rect, findings=base,
                     reason=f"'{orig_txt}' is not found at the mapped location, but the surrounding area was redrawn or is too empty (match score {loc.score:.2f}) so removal cannot be told apart from a layout change.")

        others = [o for o in origs if o != want] if kind == "tag_replace" else []  # AJ69: for a confirm request the other words under the box are just neighbours.
        if kind == "tag_confirm" or kind == "tag_replace":
            if want in ex_txt and not [o for o in others if o in ex_txt]:
                return V("GREEN", found=found, updated_rect=loc.rect, findings=base,
                         evidence=("The original already showed this tag, so no change was required; " if kind == "tag_confirm" else "") +
                                  f"Tag {want} is printed at the mapped location (word within {abs(exact[ex_txt.index(want)][2]):.0f} pt horizontally and {abs(exact[ex_txt.index(want)][3]):.0f} pt vertically)" +
                                  (f" and the old tag {orig_txt} is no longer there." if others else "."),
                         explanation=f"Tag {want} is shown at the requested place in the updated drawing.")
            if [o for o in others if o in ex_txt] and want not in ex_txt:
                return V("RED", found=found, updated_rect=loc.rect, findings=base,
                         evidence=f"The old tag {', '.join(o for o in others if o in ex_txt)} is still at the mapped location and {want} is not.",
                         explanation=f"The client wanted {want}, but the old tag is still in the updated drawing at that place.")
            if want in ex_txt:
                return V("YELLOW", found=found, updated_rect=loc.rect, findings=base,
                         reason=f"Both {want} and the old tag are printed at the mapped location; one of them may be overlapping.")
            if ex_txt:
                return V("YELLOW", found=found, updated_rect=loc.rect, findings=base,
                         reason=f"A different tag ({', '.join(ex_txt)}) is at the mapped location - neither the old nor the requested tag.")
            wn = [x for x in near if x[0] == want]
            before, after = base["near_count_requested"]
            old_gone = all(b > a for b, a in base["near_count_old"].values()) if base["near_count_old"] else kind == "tag_confirm"
            placed = [x for x in wn if abs(x[2]) + abs(x[3]) <= NEAR_PLACEMENT]
            if placed and after > before and old_gone and loc.local_ok:
                return V("GREEN", found=found, updated_rect=placed[0][1], findings=base,
                         evidence=f"The old tag {orig_txt} is gone from the marked place and one more {want} is printed next to it than in the original "
                                  f"({before} -> {after} within the nearby area); the tag was placed {min(abs(x[2]) + abs(x[3]) for x in placed):.0f} pt from the marked spot.",
                         explanation=f"Tag {want} was added next to the requested place in the updated drawing.")
            if wn:
                return V("YELLOW", found=found, updated_rect=loc.rect, findings=base,
                         reason=f"{want} exists only {min(abs(x[2]) + abs(x[3]) for x in wn):.0f} pt away from the marked spot, not at it. The tag may have been moved or re-leadered; that is not accepted as a resolved result.")
            return V("YELLOW", found=found, updated_rect=loc.rect, findings=base,
                     reason=f"No tag text is printed at the mapped location and {want} is not close by; the tag may have been relocated or restyled in the update (an unrelated {want} elsewhere on the sheet is ignored).")

        # AJ70: tag_add - the original was blank at this spot, so we look for the requested tag, and for ANY new ink.
        if want in ex_txt:
            return V("GREEN", found=found, updated_rect=loc.rect, findings=base,
                     evidence=f"Tag {want} is printed at the mapped location, which was blank in the original.",
                     explanation=f"The requested tag {want} was added at the blank location.")
        wn = [x for x in near if x[0] == want]
        before, after = base["near_count_requested"]
        placed = [x for x in wn if abs(x[2]) + abs(x[3]) <= NEAR_PLACEMENT]
        if placed and after > before and loc.local_ok:
            return V("GREEN", found=found, updated_rect=placed[0][1], findings=base,
                     evidence=f"One more {want} is printed close to the marked blank place than in the original ({before} -> {after} within the nearby area); "
                              f"it was placed {min(abs(x[2]) + abs(x[3]) for x in placed):.0f} pt from the marked spot.",
                     explanation=f"The requested tag {want} was added next to the marked location.")
        if wn:
            return V("YELLOW", found=found, updated_rect=loc.rect, findings=base,
                     reason=f"{want} appears near but not at the marked blank location; it may have been placed differently.")
        ch = ctx.change(rect, loc.shift)
        base["added_ink_px"], base["added_light_px"] = ch["added"], ch["added_light"]
        drawn = ch["added"] >= 25 or ch["added_light"] >= 40
        # AJ71: WHY RED NEEDS local_ok: "nothing is there" only proves the request was ignored if the surroundings still match
        # AJ72: the original (local_ok). If the area was redrawn, the blank spot may simply no longer correspond to the marked spot.
        trusted = (loc.local_ok and loc.score >= 0.7) or (loc.blank and ctx.aln.score >= 0.7)  # AJ73: an empty neighbourhood cannot be matched locally; fall back to the strong whole-page alignment.
        if not drawn and not ex_txt and trusted:
            return V("RED", found=found, updated_rect=loc.rect, findings=base,
                     evidence=f"The location is still blank in the updated drawing (only {ch['added']} new ink pixels) and no {want} tag is nearby.",
                     explanation=f"The client asked for {want} here, but nothing was added at that spot. (The update might identify this item with a leader tag elsewhere; a reviewer may wish to confirm.)")
        why = (f"Something was drawn at the location ({ch['added']} new ink pixels, {ch['added_light']} including light hatch lines / text: "
               f"{', '.join(ex_txt) or 'no tag text'}) but it is not {want}; the change may show the item another way (for example a new hatch)."
               if (drawn or ex_txt) else
               f"No {want} tag is printed at the mapped location, but the surrounding drawing was redrawn (match score {loc.score:.2f}), so the marked spot may no longer correspond to this place.")
        return V("YELLOW", found=found, updated_rect=loc.rect if trusted else [], findings=base, reason=why)
