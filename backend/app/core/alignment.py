# AJ87: This file lines up the OLD baseline drawing with the UPDATED drawing so a marked location can be mapped to the right
# AJ88: place in the update. If it cannot line them up with confidence it says so, and every request becomes YELLOW.
import cv2  # AJ89: OpenCV provides feature matching (ORB), phase correlation and template matching.
import numpy as np
from ..config import ALIGN_SCALE


def _ink(gray, thr=150):
    return (gray < thr).astype(np.uint8)


def _agreement(old_ink, new_ink, M):
    # AJ90: How much of the old drawing's ink lands on ink in the new drawing after applying transform M. 0..1.
    h, w = new_ink.shape
    warped = cv2.warpAffine(old_ink, M, (w, h), flags=cv2.INTER_NEAREST)
    n = int(warped.sum())
    if n < 50:
        return 0.0
    tol = cv2.dilate(new_ink, np.ones((5, 5), np.uint8))  # AJ91: a little tolerance for anti-aliasing differences.
    return float((warped & tol).sum()) / n


class Alignment:
    """AJ92: Holds the old->new affine transform in PDF points plus how trustworthy it is."""

    def __init__(self, M, method, score, ok, note=""):
        self.M = np.array(M, dtype=np.float64).reshape(2, 3)
        self.method, self.score, self.ok, self.note = method, float(score), bool(ok), note

    def point(self, x, y):
        return (self.M[0, 0] * x + self.M[0, 1] * y + self.M[0, 2], self.M[1, 0] * x + self.M[1, 1] * y + self.M[1, 2])

    def rect(self, r):
        # AJ93: Maps all four corners and returns their bounding box (handles small rotation).
        pts = [self.point(r[0], r[1]), self.point(r[2], r[1]), self.point(r[2], r[3]), self.point(r[0], r[3])]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return [min(xs), min(ys), max(xs), max(ys)]

    def to_dict(self):
        return {"matrix": self.M.tolist(), "method": self.method, "score": round(self.score, 3), "ok": self.ok, "note": self.note}


def align_pages(old_gray, new_gray):
    # AJ94: Tries several ways to find the transform and keeps the one that makes the drawings agree best:
    # AJ95:   identity (pages already coincide), ORB features + RANSAC (handles shift/scale/small rotation),
    # AJ96:   phase correlation (pure shift, robust on repetitive CAD lines).
    s = ALIGN_SCALE
    so = cv2.resize(old_gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    sn = cv2.resize(new_gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    oi, ni = _ink(so), _ink(sn)
    cands = {"identity": np.array([[1, 0, 0], [0, 1, 0]], np.float64)}

    try:  # AJ97: feature-based candidate
        orb = cv2.ORB_create(6000)
        k1, d1 = orb.detectAndCompute(so, None)
        k2, d2 = orb.detectAndCompute(sn, None)
        if d1 is not None and d2 is not None and len(k1) > 30 and len(k2) > 30:
            pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d1, d2, k=2)
            good = [m for m, n in (p for p in pairs if len(p) == 2) if m.distance < 0.75 * n.distance]
            if len(good) >= 20:
                src = np.float32([k1[m.queryIdx].pt for m in good])
                dst = np.float32([k2[m.trainIdx].pt for m in good])
                M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.0)
                if M is not None and inl is not None and int(inl.sum()) >= 15:
                    sc = float(np.hypot(M[0, 0], M[1, 0]))
                    if 0.9 < sc < 1.1:  # AJ98: a wildly different scale means a bad fit, not a real drawing change.
                        cands["orb"] = M
    except cv2.error:
        pass

    try:  # AJ99: phase-correlation candidates; both shift signs are scored so a sign mix-up cannot hurt.
        (dx, dy), _ = cv2.phaseCorrelate(np.float32(oi), np.float32(ni))
        if abs(dx) < so.shape[1] * 0.4 and abs(dy) < so.shape[0] * 0.4:
            cands["phase"] = np.array([[1, 0, dx], [0, 1, dy]], np.float64)
            cands["phase_neg"] = np.array([[1, 0, -dx], [0, 1, -dy]], np.float64)
    except cv2.error:
        pass

    scored = {k: _agreement(oi, ni, M) for k, M in cands.items()}
    best = max(scored, key=lambda k: (scored[k] - (0.02 if k != "identity" else 0.0)))  # AJ100: prefer identity on ties (fewer moving parts).
    M = cands[best].copy()
    M[:, 2] /= s  # AJ101: translation was measured in half-scale pixels; convert to PDF points (the linear part is scale-free).
    ok = scored[best] >= 0.55
    note = "; ".join(f"{k}={v:.2f}" for k, v in scored.items())
    if not ok:
        note += " - drawings could not be aligned with confidence"
    return Alignment(M, best, scored[best], ok, note)


def local_refine(old_gray, new_gray, aln, rect, pad=90, search=60):
    # AJ102: A second, LOCAL alignment: take the clean old picture around the marked rect and look for the best match near
    # AJ103: where the global transform says it should be. This catches small local shifts and tells us how much the
    # AJ104: surrounding drawing still resembles the original (a low score means "the area was redrawn", so absence of an
    # AJ105: item is NOT proof it was removed). Returns dict(dx, dy, score, blank).
    x0, y0, x1, y1 = rect
    ox0, oy0, ox1, oy1 = max(0, int(x0 - pad)), max(0, int(y0 - pad)), int(x1 + pad), int(y1 + pad)
    patch = old_gray[oy0:oy1, ox0:ox1]
    if patch.size == 0 or float((patch < 215).mean()) < 0.004:
        return {"dx": 0.0, "dy": 0.0, "score": 0.0, "blank": True}  # AJ106: nothing to match against; location cannot be verified locally.
    cx, cy = aln.point((ox0 + ox1) / 2, (oy0 + oy1) / 2)
    nx0, ny0 = int(cx - (ox1 - ox0) / 2), int(cy - (oy1 - oy0) / 2)
    sx0, sy0 = max(0, nx0 - search), max(0, ny0 - search)
    sx1, sy1 = min(new_gray.shape[1], nx0 + (ox1 - ox0) + search), min(new_gray.shape[0], ny0 + (oy1 - oy0) + search)
    win = new_gray[sy0:sy1, sx0:sx1]
    if win.shape[0] < patch.shape[0] or win.shape[1] < patch.shape[1]:
        return {"dx": 0.0, "dy": 0.0, "score": 0.0, "blank": False}
    f = lambda g: cv2.GaussianBlur(255 - g, (0, 0), 1.2)  # AJ107: blurred inverted ink tolerates hairline anti-aliasing differences.
    res = cv2.matchTemplate(f(win), f(patch), cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(res)
    # AJ108: shift relative to the globally-mapped position (new patch top-left minus where global mapping put it)
    return {"dx": float(sx0 + loc[0] - nx0), "dy": float(sy0 + loc[1] - ny0), "score": float(mx), "blank": False}


def region_change(old_gray, new_gray, aln, rect, shift=(0.0, 0.0)):
    # AJ109: Compares the clean old region with the corresponding new region (using global mapping + local shift).
    # AJ110: removed = old ink with no new ink nearby; added = new ink with no old ink nearby.
    nr = aln.rect(rect)
    nr = [nr[0] + shift[0], nr[1] + shift[1], nr[2] + shift[0], nr[3] + shift[1]]
    ow, oh = int(rect[2] - rect[0]), int(rect[3] - rect[1])
    if ow < 2 or oh < 2:
        return {"removed": 0, "added": 0, "added_light": 0, "old_ink": 0, "new_ink": 0, "changed_ratio": 0.0, "gray_diff": 0.0}
    ox0, oy0 = max(0, int(rect[0])), max(0, int(rect[1]))
    old = old_gray[oy0:oy0 + oh, ox0:ox0 + ow]
    nx0, ny0 = max(0, int(nr[0])), max(0, int(nr[1]))
    new = new_gray[ny0:ny0 + oh, nx0:nx0 + ow]
    h, w = min(old.shape[0], new.shape[0]), min(old.shape[1], new.shape[1])
    if h < 2 or w < 2:
        return {"removed": 0, "added": 0, "added_light": 0, "old_ink": 0, "new_ink": 0, "changed_ratio": 0.0, "gray_diff": 0.0}
    oi, ni = _ink(old[:h, :w], 215), _ink(new[:h, :w], 215)  # AJ111: threshold 215 also counts light-grey hatch/contour lines, so a re-hatched area is seen as changed.
    k = np.ones((5, 5), np.uint8)
    removed = int((oi & (1 - cv2.dilate(ni, k))).sum())
    added = int((ni & (1 - cv2.dilate(oi, k))).sum())
    tot = max(int(oi.sum() + ni.sum()), 1)
    # AJ112: gray_diff = average brightness difference. Solid fills such as a "poche" count as ink in BOTH pictures, so changing
    # AJ113: only a fill's darkness would leave the ink masks identical; the brightness difference catches that case.
    og, ng = cv2.GaussianBlur(old[:h, :w], (0, 0), 1.5).astype(np.float32), cv2.GaussianBlur(new[:h, :w], (0, 0), 1.5).astype(np.float32)
    # AJ114: added_light counts new ink down to grey 245: thin hatch lines render at 215-240 at 1 px per point, so a spot that was
    # AJ115: hatched (e.g. a panel given a material) is not reported as "still blank".
    ol, nl_ = _ink(old[:h, :w], 245), _ink(new[:h, :w], 245)
    added_light = int((nl_ & (1 - cv2.dilate(ol, k))).sum())
    return {"removed": removed, "added": added, "added_light": added_light, "old_ink": int(oi.sum()), "new_ink": int(ni.sum()),
            "changed_ratio": (removed + added) / tot, "gray_diff": float(np.abs(og - ng).mean())}
