# AJ197: This file decides which updated page corresponds to which marked page. It never trusts page order alone.
import cv2
import numpy as np
from .rendering import render_gray


def _thumb(path, pno, w=320):
    # AJ198: A small greyscale picture of the clean drawing; used to compare overall page appearance.
    g = render_gray(path, pno, 0.12)
    h = int(g.shape[0] * w / g.shape[1])
    t = cv2.resize(g, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32)
    return 255 - t  # AJ199: invert so ink is "high" and blank paper is zero.


def _visual_sim(ta, tb):
    # AJ200: Normalised correlation of two thumbnails, forgiving small shifts by blurring first. 0 = unrelated, 1 = identical.
    if ta.shape != tb.shape:
        tb = cv2.resize(tb, (ta.shape[1], ta.shape[0]))
    a, b = cv2.GaussianBlur(ta, (0, 0), 3), cv2.GaussianBlur(tb, (0, 0), 3)
    a, b = a - a.mean(), b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den > 0 else 0.0


def score_pair(ia, ib, ta, tb, *, visual_score=None):
    # AJ201: Weighted blend of four independent clues: same drawing number, same page size, similar look, shared words.
    dn = 1.0 if ia["drawing_number"] and ia["drawing_number"] == ib["drawing_number"] else 0.0
    wa, wb = sorted((ia["width"], ia["height"])), sorted((ib["width"], ib["height"]))
    size = 1.0 if abs(wa[0] - wb[0]) / wa[0] < 0.03 and abs(wa[1] - wb[1]) / wa[1] < 0.03 else 0.0
    vis = max(0.0, _visual_sim(ta, tb) if visual_score is None else visual_score)
    union = len(ia["words"] | ib["words"]) or 1
    jac = len(ia["words"] & ib["words"]) / union
    score = 0.4 * dn + 0.1 * size + 0.3 * vis + 0.2 * jac
    why = f"drawing no {'same' if dn else 'differs/unknown'}, size {'same' if size else 'differs'}, visual {vis:.2f}, text overlap {jac:.2f}"
    return score, why


def _normalised_thumb(thumb):
    # Blur and normalise once so large fallback sets can be compared in a single matrix product.
    blurred = cv2.GaussianBlur(cv2.resize(thumb, (160, 120)), (0, 0), 1.5)
    flat = (blurred - blurred.mean()).ravel()
    norm = np.linalg.norm(flat)
    return flat / norm if norm else flat


def match_pages(
    marked_path, updated_path, minfos, uinfos, threshold=0.35, *,
    reject_conflicting_numbers=False, batch_visual=False,
):
    # AJ202: Greedy best-first matching. Returns (pairs, unmatched_marked_indexes, unmatched_updated_indexes).
    # AJ203: A pair below the threshold is NOT forced: an unmatched page is reported so the reviewer sees the problem.
    mt = [_thumb(marked_path, i["page"]) for i in minfos]
    ut = [_thumb(updated_path, i["page"]) for i in uinfos]
    similarities = None
    if batch_visual and mt and ut:
        left = np.stack([_normalised_thumb(thumb) for thumb in mt])
        right = np.stack([_normalised_thumb(thumb) for thumb in ut])
        similarities = left @ right.T
    cands = []
    for a, ia in enumerate(minfos):
        for b, ib in enumerate(uinfos):
            if reject_conflicting_numbers and ia["drawing_number"] and ib["drawing_number"] and ia["drawing_number"] != ib["drawing_number"]:
                continue
            visual = float(similarities[a, b]) if similarities is not None else None
            s, why = score_pair(ia, ib, mt[a], ut[b], visual_score=visual)
            cands.append((s, a, b, why))
    cands.sort(reverse=True)
    used_a, used_b, pairs = set(), set(), []
    for s, a, b, why in cands:
        if s < threshold or a in used_a or b in used_b:
            continue
        used_a.add(a), used_b.add(b)
        pairs.append({"marked_page": minfos[a]["page"], "updated_page": uinfos[b]["page"], "score": round(s, 3), "why": why,
                      "marked_drawing_number": minfos[a]["drawing_number"], "updated_drawing_number": uinfos[b]["drawing_number"]})
    pairs.sort(key=lambda p: p["marked_page"])
    for i, p in enumerate(pairs):
        p["index"] = i
    return pairs, [i["page"] for k, i in enumerate(minfos) if k not in used_a], [i["page"] for k, i in enumerate(uinfos) if k not in used_b]
