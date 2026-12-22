# AJ53: This file checks "X over a line/object": find the line under the X in the ORIGINAL drawing, then test whether that
# AJ54: same line is still drawn at the corresponding place in the UPDATE.
import numpy as np
import cv2
from .base import Rule, Verdict, register


def _dist_to_segments(segs, cx, cy):
    # AJ55: Distance from point (cx,cy) to each segment, vectorised with numpy for speed on tens of thousands of segments.
    x0, y0, x1, y1 = segs[:, 0], segs[:, 1], segs[:, 2], segs[:, 3]
    dx, dy = x1 - x0, y1 - y0
    L2 = np.maximum(dx * dx + dy * dy, 1e-6)
    t = np.clip(((cx - x0) * dx + (cy - y0) * dy) / L2, 0, 1)
    return np.hypot(x0 + t * dx - cx, y0 + t * dy - cy)


def candidate_objects(segs, rect):
    # AJ56: Lines that pass through the middle of the X, merged into "objects": segments with the same direction and the
    # AJ57: same offset are one object (a dashed or split line). Returns (objects, curve_count).
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    half = max(rect[2] - rect[0], rect[3] - rect[1]) / 2
    if len(segs) == 0:
        return [], 0
    d = _dist_to_segments(segs, cx, cy)
    length = np.hypot(segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1])
    near = (d <= max(3.0, 0.3 * half)) & (length >= 0.8 * half)  # AJ58: must pass close to the X centre and be long enough to be "the line".
    curves = int(((segs[:, 4] < 0) & near).sum())
    objs = {}
    for s in segs[near & (segs[:, 4] > 0)]:
        ang = (np.degrees(np.arctan2(s[3] - s[1], s[2] - s[0])) % 180)
        nx, ny = -np.sin(np.radians(ang)), np.cos(np.radians(ang))
        off = (s[0] - cx) * nx + (s[1] - cy) * ny
        objs.setdefault((round(ang / 3), round(off / 2.0)), []).append(s)
    out = []
    for segl in objs.values():
        arr = np.array(segl)
        out.append({"ang": float(np.degrees(np.arctan2(arr[0, 3] - arr[0, 1], arr[0, 2] - arr[0, 0])) % 180),
                    "segs": arr, "width": float(abs(arr[:, 4]).mean())})
    return out, curves


def _coverage(gray, pts):
    # AJ59: Fraction of sample points that sit on (or within ~1.5 px of) dark ink in the image.
    dark = cv2.erode(gray, np.ones((3, 3), np.uint8)) < 150
    h, w = gray.shape
    xs, ys = np.round(pts[:, 0]).astype(int), np.round(pts[:, 1]).astype(int)
    ok = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
    return float(dark[ys[ok], xs[ok]].mean()) if ok.any() else 0.0


@register
class ObjectRemovalRule(Rule):
    name = "object_removal v3 (solid lines under X; removed, not moved)"
    kinds = ("object_remove",)

    def evaluate(self, req, marks, ctx):
        interp = "Remove the line/object that the client crossed out with an X"
        V = lambda status, **kw: Verdict(status, interpreted=interp, method=self.name, **kw)
        rect = req.target_rect
        if not ctx.aln.ok:
            return V("YELLOW", reason=f"The marked and updated drawings could not be aligned with confidence ({ctx.aln.note}), so the location cannot be mapped.")
        objs, curves = candidate_objects(ctx.segments(), rect)
        loc = ctx.locate([rect[0] - 40, rect[1] - 40, rect[2] + 40, rect[3] + 40], pad=110)
        base = {"x_rect": [round(v, 1) for v in rect], "candidate_objects": len(objs), "curve_candidates": curves,
                "mapped_rect": [round(v, 1) for v in loc.rect], "local_score": round(loc.score, 2)}
        if curves or not objs:
            what = ((f"{len(objs)} different straight lines and " if objs else "") + f"{curves} curved segments" if curves else
                    "no single straight drawn line (it may be hatching, an image, or a symbol)")
            return V("YELLOW", updated_rect=loc.rect, findings=base,
                     found="Target object could not be identified uniquely.",
                     reason=f"The X is over {what}, so which object the client wants removed is ambiguous.")
        covs = [self._coverages(o, rect, loc, ctx) for o in objs]
        base.update({"coverage_old": [round(c[0], 2) for c in covs], "coverage_new": [round(c[1], 2) for c in covs]})
        if len(objs) == 1:
            base["line_angle_deg"] = round(objs[0]["ang"], 1)
            base["coverage_old"], base["coverage_new"] = base["coverage_old"][0], base["coverage_new"][0]
        # AJ60: Only SOLID lines count (>= 80 % ink along the sampled length in the original). Faint hatch or thin lines that
        # AJ61: also cross the X are background, not the object the client crossed out.
        solid = [(o, c) for o, c in zip(objs, covs) if c[0] >= 0.8]
        found = ("Line under the X found in the original (ink coverage {0:.0%}); at the mapped location in the update the same line has ink coverage {1:.0%}.".format(*covs[0])
                 if len(objs) == 1 else
                 f"{len(objs)} lines pass under the X ({len(solid)} solid); at the mapped location in the update their ink coverage is "
                 + ", ".join(f"{c[1]:.0%}" for c in covs) + ".")
        if not solid:
            return V("YELLOW", updated_rect=loc.rect, findings=base, found=found,
                     reason="The line under the X could not be confirmed as solid ink in the original drawing, so presence/absence in the update cannot be judged.")
        gone = all(c[1] <= 0.1 for _, c in solid)
        what = "The line" if len(solid) == 1 else f"All {len(solid)} solid lines under the X"
        if gone:
            # AJ62: WHY "NOT MOVED" COUNTS: when the surroundings were redrawn (no local match), an absent line could simply have been
            # AJ62b: moved. If the update has no more parallel lines next to that place than the original had, nothing took its place.
            moved = [] if loc.local_ok else [self._parallel_gain(o, rect, loc, ctx) for o, _ in solid]
            base["parallel_lines_gained"] = moved
            if loc.local_ok or (ctx.aln.score >= 0.7 and not any(moved)):
                how = (f"the surrounding drawing matches the original there (score {loc.score:.2f}), so the position is reliable" if loc.local_ok else
                       f"the area was redrawn, but the whole sheet aligns well (score {ctx.aln.score:.2f}) and no new parallel line appears within 40 pt, so it was removed, not moved")
                return V("GREEN", updated_rect=loc.rect, findings=base, found=found,
                         evidence=f"{what} existed in the original and {'is' if len(solid) == 1 else 'are'} absent at the mapped location; {how}.",
                         explanation="What the client crossed out has been removed in the updated drawing.")
            return V("YELLOW", updated_rect=loc.rect, findings=base, found=found,
                     reason=f"{what} seem{'s' if len(solid) == 1 else ''} absent, but the area was redrawn (score {loc.score:.2f}) and a new parallel line appears nearby, so it may have been moved rather than removed.")
        if len(objs) == 1 and covs[0][1] >= 0.7:
            return V("RED", updated_rect=loc.rect, findings=base, found=found,
                     evidence=f"The same line (angle {objs[0]['ang']:.0f} deg) is still drawn at the mapped location ({covs[0][1]:.0%} of its length has ink).",
                     explanation="The client crossed out this line, but the line is still in the updated drawing.")
        if len(objs) > 1:
            # AJ63: Lines still there stay YELLOW: an X over a double wall line may mean something other than "delete both lines".
            return V("YELLOW", updated_rect=loc.rect, findings=base, found=found,
                     reason=f"The X is over {len(objs)} different straight lines and not all of them were removed, so which object the client wants removed is ambiguous.")
        return V("YELLOW", updated_rect=loc.rect, findings=base, found=found,
                 reason=f"The line is only partly present in the update ({covs[0][1]:.0%}); it may have been shortened or moved.")

    @staticmethod
    def _parallel_gain(o, rect, loc, ctx, reach=40.0):
        """How many more lines parallel to `o` lie within `reach` pt of it (and overlap the sampled stretch) in the update than in
        the original, not counting the line itself. More than zero = something may have taken its place (moved, not removed)."""
        a = np.radians(o["ang"])
        dirv, nrm = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
        cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        half = max(25.0, 0.8 * max(rect[2] - rect[0], rect[3] - rect[1]))

        def count(segs, centre, exclude_self):
            if len(segs) == 0:
                return 0
            straight = segs[segs[:, 4] > 0]
            d = straight[:, 2:4] - straight[:, 0:2]
            ang = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 180
            diff = np.minimum(abs(ang - o["ang"]), 180 - abs(ang - o["ang"]))
            mid = (straight[:, 0:2] + straight[:, 2:4]) / 2 - centre
            off, along = mid @ nrm, mid @ dirv
            keep = (diff <= 3) & (abs(off) <= reach) & (abs(along) <= half + np.hypot(d[:, 0], d[:, 1]) / 2)
            if exclude_self:
                keep &= abs(off) > 1.5
            return len({round(v / 2.0) for v in off[keep]})   # distinct parallel lines (a dashed line counts once)
        before = count(ctx.segments(), np.array([cx, cy]), True)
        after = count(ctx.u_segments, np.array(ctx.point(cx, cy, loc.shift)), False)
        return max(0, after - before)

    @staticmethod
    def _coverages(o, rect, loc, ctx):
        """Ink coverage of one line under the X: (in the original, at the mapped place in the update)."""
        arr = o["segs"]
        cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        a = np.radians(o["ang"])
        dirv = np.array([np.cos(a), np.sin(a)])
        p0 = arr[0, :2]
        proj = p0 + dirv * ((cx - p0[0]) * dirv[0] + (cy - p0[1]) * dirv[1])  # AJ62: point on the line closest to the X centre
        R = max(25.0, 0.8 * max(rect[2] - rect[0], rect[3] - rect[1]))
        old_pts = proj[None, :] + np.linspace(-R, R, 60)[:, None] * dirv[None, :]
        new_pts = np.array([ctx.aln.point(x, y) for x, y in old_pts]) + np.array(loc.shift)
        return _coverage(ctx.m_gray, old_pts), _coverage(ctx.u_gray, new_pts)
