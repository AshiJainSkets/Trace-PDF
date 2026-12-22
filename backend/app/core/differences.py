"""Sheet-wide differences between two revisions, like the "Difference" clouds of Bluebeam Revu's Compare Documents.

The request rules (comparison/) judge each client markup only inside the area the client marked. This module looks at the
WHOLE sheet: the two clean drawings (client markups left out) are compared pixel by pixel at 1 px per pt, and every place
where ink was added or removed becomes one difference (one cloud), also where nobody made a comment: a new blank tag, a new
line, a changed fill or line weight, changed text. Added 4 December 2026 (team feedback point 2).

7 December 2026 (the user's test: "clouds in so many places where not needed"): ink that only MOVED is no difference. On the
sample sheet whole views and their titles had moved 4 to 69 pt, so every line of them looked changed and one cloud covered a
whole drawing; and font smoothing left a few pixels on unchanged words (KEY PLAN, the notes). Now (1) changed pixels inside a
word printed with the same text at the same place in both drawings are dropped, (2) each changed area gets its own alignment
(explain_moves): what one shift explains is dropped, so only the really added or removed ink inside a moved view is clouded,
and (3) a word printed in both drawings, only moved, makes no difference of its own.
"""
import cv2
import numpy as np

from . import isolated

VERSION = 3      # stored on the job as differences_version; a comparison found with an older version finds them again once
                 # when opened (1 = 4 December 2026, 2 = 7 December 2026: moved views, word specks, clouds per part,
                 # 3 = 21 December 2026: markups outside the sheet, outside_changes)
THRESHOLD = 32   # darkness steps (0-255): a pixel must be this much darker than anything within TOLERANCE px of the other drawing
TOLERANCE = 1    # px (1 px = 1 pt): anti-aliasing and sub-point shifts of re-exported lines are not differences
INK_GAIN = 12    # mean darkness steps over the 3 x 3 pixels around it: the ink there must really grow (or shrink), not only move
MERGE = 12       # px (1 px = 1 pt): every changed pixel grows by this much, so changes up to 2 x MERGE + 1 = 25 px apart
                 # form one difference (one cloud)
MIN_PX = 4       # changed pixels: a smaller group is a speck, not a difference
MIN_BLOB = 8     # changed pixels in ONE connected piece: a group made only of smaller specks is no difference (7 December 2026:
                 # hatch lines, line weights and logo edges drawn a little differently left 1-5 px specks; a new line, tag
                 # or symbol is one connected stroke)
MIN_SPECKS = 40  # changed pixels: a group of small pieces this large is kept all the same (a solid line made dashed leaves
                 # one 6 px gap per dash)
LIMIT = 400     # differences per sheet; above this the merge distance doubles (two sheets that differ almost everywhere)
PAD = 6          # pt of margin between the changed ink and its cloud
NEAR = 3.0       # pt: a word counts as unchanged when the same text is printed within this distance in the other drawing
EDGE = 2         # px: strips this wide along both pages' edges are not compared (a line drawn on the page border falls half off it)
SNAP = 0.1       # px: a measured shift this close to whole pixels is taken as whole pixels, so the marked page is drawn with
                 # the same pixel snapping as the updated one (7.015 instead of 7 pt moved one thin edge into the next pixel row)
CELL = 20        # pt: a difference larger than 2 x CELL is clouded in parts (parts): the changed 20 pt cells, joined into
                 # rectangles, each shrunk to its changed ink, so a moved wall line gets a thin cloud along it, not one box
                 # over the whole drawing
JOIN = 1.3       # touching parts become one cloud when it is at most this many times their two clouds' area
MOVE_MIN = 20    # changed pixels: a smaller area is not tested for a move (MIN_PX and the word mask deal with specks)
MOVE_MAX = 120   # pt: the farthest a view, a title or a tag may move and still count as moved, not changed
MOVE_PAD = 20    # px around a changed area that its own alignment looks at
MOVE_KEEP = 0.5  # a shift is taken when it leaves at most this share of the area's changed pixels
NUDGE = 2.5      # pt: a shift this small is always taken (a tag nudged 1.9 pt, CP-201 on the sample sheet)
BLOCK_PX = 2000  # changed pixels the shift must explain to count as a moved block (a view) when no word moved with it; a
                 # single line moved 3 pt (480 px) or a symbol drawn elsewhere is a change of the drawing and stays
IDENTITY = np.array([[1, 0, 0], [0, 1, 0]], np.float64)
KINDS = {"added": "Added", "removed": "Removed", "changed": "Changed"}


def changed_ink(old, new, threshold=THRESHOLD, tolerance=TOLERANCE, gain=INK_GAIN):
    """(added, removed) masks of two grey pictures in the same frame. A pixel is added ink when (1) it is more than `threshold`
    darkness steps darker than anything within `tolerance` px of the other drawing AND (2) the mean darkness of its 3 x 3
    neighbourhood grew by more than `gain`. Test 1 alone also fires where the same line is drawn half a pixel over (its ink
    spreads over two pixels instead of one); test 2 sees that the ink there did not grow. A thicker or darker line is added
    ink, a lighter one removed ink; a new hairline (darkness ~60 at 1 px/pt) passes both tests."""
    k = np.ones((2 * tolerance + 1, 2 * tolerance + 1), np.uint8)
    dark_old, dark_new = cv2.bitwise_not(old), cv2.bitwise_not(new)
    mean_old, mean_new = cv2.blur(dark_old, (3, 3)), cv2.blur(dark_new, (3, 3))
    added = (cv2.subtract(dark_new, cv2.dilate(dark_old, k)) > threshold) & (cv2.subtract(mean_new, mean_old) > gain)   # cv2.subtract stops at 0
    removed = (cv2.subtract(dark_old, cv2.dilate(dark_new, k)) > threshold) & (cv2.subtract(mean_old, mean_new) > gain)
    return added, removed


def group(added, removed, merge=None, min_px=MIN_PX, limit=LIMIT, min_blob=None):
    """Changed pixels up to 2 * merge + 1 px apart become one region (each grows into a square of that side; touching squares
    connect); a region whose biggest connected piece of changed pixels is under min_blob is dropped.
    Returns [(x0, y0, x1, y1, added_px, removed_px)], tight boxes."""
    merge = MERGE if merge is None else merge
    min_blob = MIN_BLOB if min_blob is None else min_blob
    mask = (added | removed).astype(np.uint8)
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return []
    _, pieces, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    piece_px = stats[pieces[ys, xs], cv2.CC_STAT_AREA]
    while True:
        grown = cv2.dilate(mask, np.ones((2 * merge + 1, 2 * merge + 1), np.uint8))
        n, labels = cv2.connectedComponents(grown, connectivity=8)
        lab = labels[ys, xs]
        add = np.bincount(lab, weights=added[ys, xs].astype(np.float64), minlength=n)
        rem = np.bincount(lab, weights=removed[ys, xs].astype(np.float64), minlength=n)
        biggest = np.zeros(n, np.int64)
        np.maximum.at(biggest, lab, piece_px)
        keep = ((add + rem) >= min_px) & ((biggest >= min_blob) | ((add + rem) >= MIN_SPECKS))
        keep[0] = False
        if keep.sum() <= limit or merge >= 192:
            break
        merge *= 2
    far = 1 << 30
    x0, y0, x1, y1 = np.full(n, far), np.full(n, far), np.full(n, -1), np.full(n, -1)
    np.minimum.at(x0, lab, xs)
    np.minimum.at(y0, lab, ys)
    np.maximum.at(x1, lab, xs)
    np.maximum.at(y1, lab, ys)
    return [(int(x0[i]), int(y0[i]), int(x1[i]) + 1, int(y1[i]) + 1, int(add[i]), int(rem[i])) for i in np.nonzero(keep)[0]]


def parts(mask, box, cell=CELL, min_px=MIN_BLOB):
    """The clouds of one difference: [box] when it is at most 2 x cell each way, otherwise one rectangle per run of changed
    cells (cell x cell px holding at least min_px changed pixels): runs of neighbouring cells in a row, joined with the same
    run in the rows below, each shrunk to the changed pixels inside it. A full-height line is one tall thin part, two
    crossing lines a cross of three parts, and the unchanged drawing between them gets no cloud (7 December 2026)."""
    x0, y0, x1, y1 = (int(v) for v in box)
    if x1 - x0 <= 2 * cell and y1 - y0 <= 2 * cell:
        return [[x0, y0, x1, y1]]
    sub = mask[y0:y1, x0:x1]
    rows, cols = -(-sub.shape[0] // cell), -(-sub.shape[1] // cell)
    padded = np.zeros((rows * cell, cols * cell), np.int32)
    padded[:sub.shape[0], :sub.shape[1]] = sub
    occupied = padded.reshape(rows, cell, cols, cell).sum(axis=(1, 3)) >= min_px
    started, blocks = {}, []   # started: (first col, end col) -> first row of the run's rectangle
    for r in range(rows + 1):
        runs, c = [], 0
        while r < rows and c < cols:
            if occupied[r, c]:
                s = c
                while c < cols and occupied[r, c]:
                    c += 1
                runs.append((s, c))
            c += 1
        blocks += [(first, r, run) for run, first in started.items() if run not in runs]
        started = {run: started.get(run, r) for run in runs}
    out = []
    for r0, r1, (c0, c1) in blocks:
        ys, xs = np.nonzero(sub[r0 * cell:r1 * cell, c0 * cell:c1 * cell])
        if len(xs):
            ox, oy = x0 + c0 * cell, y0 + r0 * cell
            out.append([ox + int(xs.min()), oy + int(ys.min()), ox + int(xs.max()) + 1, oy + int(ys.max()) + 1])
    return sorted(join_parts(out), key=lambda p: (p[1], p[0])) or [[x0, y0, x1, y1]]


def join_parts(rects, slack=JOIN):
    """Parts whose clouds touch become one when the joined cloud is at most `slack` times the two clouds' area (clouds are
    PAD larger than their parts): stacked pieces of one tag or one changed panel make one cloud, a thin cloud along a long
    line next to a tag stays thin. O(n^2) per difference; a difference has a few dozen parts at most."""
    area = lambda r: (r[2] - r[0] + 2 * PAD) * (r[3] - r[1] + 2 * PAD)
    rects = [list(r) for r in rects]
    joined = True
    while joined:
        joined = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a, b = rects[i], rects[j]
                if not _touch(a, b, 2 * PAD):
                    continue
                u = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                if area(u) <= slack * (area(a) + area(b)):
                    rects[i] = u
                    rects.pop(j)
                    joined = True
                    break
            if joined:
                break
    return rects


def _map(M, x, y):
    return M[0, 0] * x + M[0, 1] * y + M[0, 2], M[1, 0] * x + M[1, 1] * y + M[1, 2]


def map_rect(M, r):
    pts = [_map(M, r[0], r[1]), _map(M, r[2], r[1]), _map(M, r[2], r[3]), _map(M, r[0], r[3])]
    return [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]


def text_changes(old_words, new_words, M=IDENTITY):
    """Words printed in only one drawing, both in updated-page points: (added [(text, rect)], removed [(text, rect)]).
    Words are (x0, y0, x1, y1, text) in visible points; M maps old points to new ones."""
    def centres(words, mapper):
        out = {}
        for w in words:
            out.setdefault(w[4], []).append(mapper((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))
        return out

    old_at = centres(old_words, lambda x, y: _map(M, x, y))
    new_at = centres(new_words, lambda x, y: (x, y))
    near = lambda p, pts: any(abs(p[0] - q[0]) <= NEAR and abs(p[1] - q[1]) <= NEAR for q in pts)
    added = [(w[4], list(w[:4])) for w in new_words if not near(((w[0] + w[2]) / 2, (w[1] + w[3]) / 2), old_at.get(w[4], ()))]
    removed = []
    for w in old_words:
        r = map_rect(M, w[:4])
        if not near(((r[0] + r[2]) / 2, (r[1] + r[3]) / 2), new_at.get(w[4], ())):
            removed.append((w[4], r))
    return added, removed


def _render_onto(path, pno, matrix, width, height):
    """Worker side: the page drawn straight into another page's frame (affine `matrix`, visible points -> pixels at 1 px/pt),
    so both pictures are crisp in one pixel grid. Warping a finished picture would blur every line into a false difference."""
    import pymupdf
    a, b, c = matrix[0]
    d, e, f = matrix[1]
    with pymupdf.open(path) as doc:
        pix = doc[pno].get_pixmap(matrix=pymupdf.Matrix(a, d, b, e, c, f), colorspace=pymupdf.csGRAY, alpha=False, annots=False)
        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
        out = np.full((height, width), 255, np.uint8)
        x, y = pix.x, pix.y
        sx0, sy0, dx0, dy0 = max(0, -x), max(0, -y), max(0, x), max(0, y)
        w, h = min(pix.width - sx0, width - dx0), min(pix.height - sy0, height - dy0)
        if w > 0 and h > 0:
            out[dy0:dy0 + h, dx0:dx0 + w] = img[sy0:sy0 + h, sx0:sx0 + w]
        return out


def _fit(gray, shape):
    """A picture cropped or padded with white paper to `shape` (pages of slightly different size, identity alignment)."""
    h, w = shape
    out = np.full((h, w), 255, np.uint8)
    hh, ww = min(h, gray.shape[0]), min(w, gray.shape[1])
    out[:hh, :ww] = gray[:hh, :ww]
    return out


def _blur(pic):
    return cv2.GaussianBlur(np.float32(255 - pic), (0, 0), 1.0)


def _draw(ctx, m):
    """The marked page's clean drawing in the updated page's pixel grid with the old -> new matrix `m`."""
    shape = ctx.u_gray.shape
    if np.allclose(m, IDENTITY, atol=1e-9):
        return _fit(ctx.m_gray, shape)
    return isolated.call(_render_onto, str(ctx.mpath), ctx.mpno, np.asarray(m).tolist(), shape[1], shape[0])


def _window(pic, wy, wx, dx, dy, fill):
    """pic moved by whole pixels (dx, dy), cut to the window (wy, wx); what comes from outside the picture is `fill`."""
    h, w = pic.shape
    out = np.full((wy.stop - wy.start, wx.stop - wx.start), fill, pic.dtype)
    sy0, sy1, sx0, sx1 = wy.start - dy, wy.stop - dy, wx.start - dx, wx.stop - dx
    cy0, cy1, cx0, cx1 = max(0, sy0), min(h, sy1), max(0, sx0), min(w, sx1)
    if cy0 < cy1 and cx0 < cx1:
        out[cy0 - sy0:cy1 - sy0, cx0 - sx0:cx1 - sx0] = pic[cy0:cy1, cx0:cx1]
    return out


def _words_moved_by(dx, dy, box, words_added, words_removed):
    """Whether a word printed only in the old drawing, moved by (dx, dy), lands on the same word printed only in the new one,
    inside box: the area's text moved with the shift (a view title, a tag, a row of dimensions)."""
    inside = lambda r: box[0] <= (r[0] + r[2]) / 2 <= box[2] and box[1] <= (r[1] + r[3]) / 2 <= box[3]
    for text, r in words_removed:
        cx, cy = (r[0] + r[2]) / 2 + dx, (r[1] + r[3]) / 2 + dy
        if inside(r) and any(t == text and abs((q[0] + q[2]) / 2 - cx) <= NEAR and abs((q[1] + q[3]) / 2 - cy) <= NEAR
                             for t, q in words_added):
            return True
    return False


def explain_moves(ctx, M, old, added, removed, words_added=(), words_removed=()):
    """(added, removed) with the ink that only MOVED taken out (7 December 2026).

    Each changed area (a group) with at least MOVE_MIN pixels gets its own shift, measured with phase correlation on the area
    plus MOVE_PAD px. The old picture is moved by that shift in whole pixels (inside the area's window only; re-rendering the
    page per shift cost 4.4 s per 42 x 30 in sheet) and compared once more. A pixel stays added only
    when it is added under BOTH alignments, and removed only when it is removed under both (the page-wide removed mask is moved
    by the same shift first, because removed ink is seen where the old drawing puts it). So a view that moved keeps only its
    really new or missing ink, and ink beside it that did not move is not made a difference by the shift. The shift is kept
    when it leaves at most MOVE_KEEP of the area's changed pixels AND the area is a block that moved: the shift is a nudge
    (NUDGE), or a word moved with it, or it explains BLOCK_PX pixels or more. A single line or symbol moved by more than a
    nudge is a change of the drawing and stays. An area beside a block already taken (within MOVE_MAX) with the same shift
    (1 px) moved with it: the panel lines of a view lie farther apart than the merge distance, so a view is several areas.
    Biggest areas first; two rounds, because a view and its title can move apart."""
    new = ctx.u_gray
    h, w = new.shape
    blocks = []   # (shift, window) of every area taken as moved
    k = np.ones((3, 3), np.uint8)
    beside = lambda key, box: any(abs(key[0] - s[0]) <= 1 and abs(key[1] - s[1]) <= 1 and box[0] < b[2] + MOVE_MAX and
                                  box[2] > b[0] - MOVE_MAX and box[1] < b[3] + MOVE_MAX and box[3] > b[1] - MOVE_MAX for s, b in blocks)
    for _ in range(2):
        moved = False
        for x0, y0, x1, y1, add, rem in sorted(group(added, removed), key=lambda g: -(g[4] + g[5])):   # biggest first
            if add + rem < MOVE_MIN:
                continue
            ys, xs = slice(max(0, y0 - MOVE_PAD), min(h, y1 + MOVE_PAD)), slice(max(0, x0 - MOVE_PAD), min(w, x1 + MOVE_PAD))
            o, n = old[ys, xs], new[ys, xs]
            if min(o.shape) < 16:
                continue
            (dx, dy), _ = cv2.phaseCorrelate(_blur(o), _blur(n), cv2.createHanningWindow((o.shape[1], o.shape[0]), cv2.CV_32F))
            area = (xs.start, ys.start, xs.stop, ys.stop)
            # the shifts of moved blocks beside it first: phase correlation can lock onto the wrong one of several
            # repeated lines (panel lines 50 pt apart gave +42 instead of -8)
            # shifts in whole pixels: the old picture moved by slicing is exact (no re-render, no blur), and the half pixel
            # left over is within TOLERANCE and the INK_GAIN test (a line half a pixel over is no change)
            candidates = list(dict.fromkeys([s for s, b in blocks if beside(s, area)] + [(int(round(dx)), int(round(dy)))]))
            best = None   # (changed pixels left, key, window slices, still added, still removed)
            for key in candidates:
                if not 1 <= np.hypot(*key) <= MOVE_MAX:
                    continue
                ix, iy = key
                # the window grows by the shift, so ink the shift carries out of the area is still compared
                wy = slice(max(0, ys.start - abs(iy) - 1), min(h, ys.stop + abs(iy) + 1))
                wx = slice(max(0, xs.start - abs(ix) - 1), min(w, xs.stop + abs(ix) + 1))
                local_added, local_removed = changed_ink(_window(old, wy, wx, ix, iy, 255), new[wy, wx])
                still_added = added[wy, wx] & local_added
                moved_removed = _window(removed, slice(wy.start - 1, wy.stop + 1), slice(wx.start - 1, wx.stop + 1), ix, iy, False)
                still_removed = cv2.dilate(moved_removed.astype(np.uint8), k)[1:-1, 1:-1].astype(bool) & local_removed
                before = int(added[wy, wx].sum() + removed[wy, wx].sum())
                after = int(still_added.sum() + still_removed.sum())
                window = (wx.start, wy.start, wx.stop, wy.stop)
                block = np.hypot(*key) <= NUDGE or before - after >= BLOCK_PX or beside(key, window) or \
                    _words_moved_by(key[0], key[1], window, words_added, words_removed)
                if after <= MOVE_KEEP * before and block and (best is None or after < best[0]):
                    best = (after, key, wy, wx, still_added, still_removed)
            if best:   # the shift that leaves the least: a title moved 4.6 pt beside its view moved 4.1 pt takes its own
                _, key, wy, wx, still_added, still_removed = best
                added[wy, wx], removed[wy, wx] = still_added, still_removed
                blocks.append((key, (wx.start, wy.start, wx.stop, wy.stop)))
                moved = True
        if not moved:
            break
    return added, removed


def unchanged_words(m_words, u_words, M, shape):
    """True inside every word printed with the same text at the same place (NEAR) in both drawings: font smoothing leaves a
    few changed pixels on such words (KEY PLAN, the general notes on the sample sheet), which are no difference."""
    added, _ = text_changes(m_words, u_words, M)
    new_only = {(t, tuple(r)) for t, r in added}
    mask = np.zeros(shape, bool)
    for w in u_words:
        if (w[4], tuple(w[:4])) in new_only:
            continue
        x0, y0, x1, y1 = (int(v) for v in (np.floor(w[0]) - 1, np.floor(w[1]) - 1, np.ceil(w[2]) + 1, np.ceil(w[3]) + 1))
        mask[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = True
    return mask


def moved_word(text, rect, others):
    """A word whose text the other drawing prints within MOVE_MAX pt: moved, not changed."""
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    return any(t == text and abs((r[0] + r[2]) / 2 - cx) <= MOVE_MAX and abs((r[1] + r[3]) / 2 - cy) <= MOVE_MAX for t, r in others)


def old_in_new_frame(ctx):
    """The marked page's clean drawing in the updated page's pixel grid, plus the old -> new matrix used.

    The page alignment of the request rules is good to a point or two (enough to find a marked area). Here a shift of half a
    point already outlines every line as a false difference, so the remaining shift is measured with phase correlation on
    slightly blurred pictures (verified: phaseCorrelate(a, b) returns +d when b is a moved by d), the marked page is drawn again
    with the corrected matrix, and this repeats while the number of changed pixels goes down (at most three times).
    Identity alignment with no remaining shift (the usual case for two exports of one set) costs one phase correlation."""
    M = np.array(ctx.aln.M, np.float64)
    draw = lambda m: _draw(ctx, m)
    count = lambda pic: int(sum(mask.sum() for mask in changed_ink(pic, ctx.u_gray)))
    blur = _blur
    target = blur(ctx.u_gray)
    pic = draw(M)
    best = (count(pic), pic, M)
    for _ in range(3):
        (dx, dy), _ = cv2.phaseCorrelate(blur(best[1]), target)
        if not 0.02 <= np.hypot(dx, dy) <= 60:
            break
        m = best[2].copy()
        m[:, 2] += (dx, dy)
        whole = np.round(m[:, 2])
        m[:, 2] = np.where(np.abs(m[:, 2] - whole) < SNAP, whole, m[:, 2])
        pic = draw(m)
        score = count(pic)
        if score >= best[0]:
            break
        best = (score, pic, m)
    return best[1], best[2]


def edge_mask(shape, M, old_shape):
    """True on the strips along the updated page's edges and along the marked page's edges (mapped into the updated frame).
    A line drawn exactly on a page border is half off the page, so its ink depends on the page size to a fraction of a point:
    Markup 01 (3370.32 x 2384.16 pt) vs Update 01 (3370 x 2384 pt) gave one false 'added' strip along the whole bottom edge."""
    h, w = shape
    mask = np.zeros(shape, bool)
    mask[:EDGE], mask[h - EDGE:], mask[:, :EDGE], mask[:, w - EDGE:] = True, True, True, True
    x0, y0, x1, y1 = (int(round(v)) for v in map_rect(M, [0, 0, old_shape[1], old_shape[0]]))
    clip = lambda v, hi: min(max(v, 0), hi)
    for y in (y0, y1):
        mask[clip(y - EDGE, h):clip(y + EDGE, h), clip(x0 - EDGE, w):clip(x1 + EDGE, w)] = True
    for x in (x0, x1):
        mask[clip(y0 - EDGE, h):clip(y1 + EDGE, h), clip(x - EDGE, w):clip(x + EDGE, w)] = True
    return mask


def _touch(a, b, gap=2.0):
    return a[0] < b[2] + gap and a[2] > b[0] - gap and a[1] < b[3] + gap and a[3] > b[1] - gap


def _cluster(rects, gap=MERGE):
    """Rectangles closer than `gap` merged into their bounding boxes (used for changed words; there are few)."""
    boxes = [list(r) for r in rects]
    i = 0
    while i < len(boxes):
        j = next((j for j in range(i + 1, len(boxes)) if _touch(boxes[i], boxes[j], gap)), None)
        if j is None:
            i += 1
            continue
        a, b = boxes[i], boxes.pop(j)
        boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
    return boxes


def for_pair(ctx, pair_index=-1):
    """The differences of one matched page pair (a comparison PairContext): one dict per changed area, in updated-page points
    (rect, tight around the changed ink) with the same area on the marked page (marked_rect) and the words that changed there.
    A word whose text changed in place (6454 -> 6619) can keep almost the same ink, so changed words outside every ink
    difference become differences of their own."""
    old, M = old_in_new_frame(ctx)
    added, removed = changed_ink(old, ctx.u_gray)
    keep = ~(edge_mask(ctx.u_gray.shape, M, ctx.m_gray.shape) | unchanged_words(ctx.m_words, ctx.u_words, M, ctx.u_gray.shape))
    words_added, words_removed = text_changes(ctx.m_words, ctx.u_words, M)
    added, removed = explain_moves(ctx, M, old, added & keep, removed & keep, words_added, words_removed)
    regions = [list(r) for r in group(added, removed)]
    lone = [r for t, r in words_added if not moved_word(t, r, words_removed)] + \
           [r for t, r in words_removed if not moved_word(t, r, words_added)]
    lone = [r for r in lone if not any(_touch(r, g) for g in regions)]
    regions += [box + [0, 0] for box in _cluster(lone)]
    inverse = cv2.invertAffineTransform(M)
    changed = added | removed
    found = []
    for x0, y0, x1, y1, add, rem in sorted(regions, key=lambda r: (r[1] // 100, r[0])):
        rect = [round(float(v), 1) for v in (x0, y0, x1, y1)]
        pieces = parts(changed, (x0, y0, x1, y1)) if add or rem else [rect]
        text_added = list(dict.fromkeys(t for t, r in words_added if _touch(r, rect)))[:12]
        text_removed = list(dict.fromkeys(t for t, r in words_removed if _touch(r, rect)))[:12]
        rect = [round(float(v), 1) for v in (min(p[0] for p in pieces), min(p[1] for p in pieces),
                                             max(p[2] for p in pieces), max(p[3] for p in pieces))]   # the clouds' outline
        if add or rem:
            kind = "added" if rem <= 0.1 * add else "removed" if add <= 0.1 * rem else "changed"
        else:
            kind = "changed" if text_added and text_removed else "added" if text_added else "removed"
        found.append({"pair": pair_index, "marked_page": ctx.mpno, "updated_page": ctx.upno, "rect": rect,
                      "marked_rect": [round(float(v), 1) for v in map_rect(inverse, rect)], "kind": kind, "added": int(add), "removed": int(rem),
                      "text_added": text_added, "text_removed": text_removed,
                      "parts": [[round(float(v), 1) for v in p] for p in pieces],
                      "marked_parts": [[round(float(v), 1) for v in map_rect(inverse, p)] for p in pieces]})
    return found + outside_changes(ctx, M, pair_index)


OUTSIDE_NEAR = 6.0   # pt: an outside markup this close to its place in the other PDF (after the sheet alignment) did not move


def _outside_marks(path, pno):
    """The annotations of a page that lie wholly or partly OUTSIDE its sheet (Bluebeam's reference pictures, callouts,
    arrows... on the grey round the sheet): [(type, visible rect, look, words, ends, picture)]. `look` fingerprints what it shows, not
    where: its text, its shape relative to its own corner, its colour and the bytes of every picture in its appearance;
    `ends` are a line's (or a callout leader's) first and last points; `picture`: it shows a picture."""
    import hashlib
    import re
    import pymupdf
    out = []
    with pymupdf.open(path) as doc:
        page = doc[pno]
        w, h, rm = page.rect.width, page.rect.height, page.rotation_matrix
        for a in page.annots() or []:
            if a.type[1] in isolated.WORKSPACE_SKIP or a.flags & (pymupdf.PDF_ANNOT_IS_HIDDEN | pymupdf.PDF_ANNOT_IS_NO_VIEW):
                continue
            r = a.rect * rm
            if r.x0 >= -1 and r.y0 >= -1 and r.x1 <= w + 1 and r.y1 <= h + 1:
                continue
            look = hashlib.sha1(a.type[1].encode())
            words = (a.info.get("content") or "").replace("\r", "\n").strip()
            look.update(words.encode())
            look.update(repr(a.colors.get("stroke")).encode())
            vertices = [v for v in a.vertices or [] if v]   # a pen markup can hold an empty stroke
            flat = vertices[0] if vertices and isinstance(vertices[0][0], (list, tuple)) else vertices
            look.update(repr([(round(p.x - r.x0), round(p.y - r.y0)) for p in (pymupdf.Point(v) * rm for v in flat)]).encode())
            nums = [float(v) for v in re.findall(r"-?[\d.]+", doc.xref_get_key(a.xref, "CL")[1] or "")]   # a callout's leader
            leader = [pymupdf.Point(nums[i], nums[i + 1]) * page.transformation_matrix * rm for i in range(0, len(nums) - 1, 2)]
            look.update(repr([(round(p.x - r.x0), round(p.y - r.y0)) for p in leader]).encode())
            line = [pymupdf.Point(v) * rm for v in flat] or leader
            ends = [[round(p.x, 1), round(p.y, 1)] for p in (line[:1] + line[-1:])] if line else []
            pictures = _pictures(doc, a)
            for xref in pictures:
                look.update(doc.xref_stream_raw(xref) or b"")
            out.append((a.type[1], [round(v, 1) for v in (r.x0, r.y0, r.x1, r.y1)], look.hexdigest(), words[:80], ends,
                        bool(pictures)))
    return out


def _pictures(doc, annot):
    """xrefs of the pictures an annotation's appearance draws (a few XObject levels deep)."""
    import re
    found, seen, todo = [], set(), re.findall(r"(\d+) 0 R", doc.xref_get_key(annot.xref, "AP/N")[1] or "")
    while todo and len(seen) < 40:
        xref = int(todo.pop())
        if xref in seen or not 0 < xref < doc.xref_length():
            continue
        seen.add(xref)
        if doc.xref_get_key(xref, "Subtype")[1] == "/Image":
            found.append(xref)
            continue
        kind, value = doc.xref_get_key(xref, "Resources/XObject")
        if kind == "xref":
            value = doc.xref_object(int(value.split()[0]))
        todo += re.findall(r"(\d+) 0 R", value or "")
    return sorted(found)


NAMES = {"Square": "box", "Circle": "circle", "Stamp": "stamp", "FreeText": "callout", "Line": "arrow or line",
         "Polygon": "cloud or shape", "PolyLine": "polyline", "Ink": "pen mark", "Text": "note", "Highlight": "highlight"}


def _name(mark):
    kind, words, picture = mark[0], mark[3], mark[5]
    return ("picture" if picture else NAMES.get(kind, kind.lower())) + (f' "{words}"' if words else "")


def outside_changes(ctx, M, pair_index=-1):
    """21 Dec 2026: differences between the markups OUTSIDE the two sheets. The sheet comparison above reads the clean
    drawings (markups left out), so a reference picture swapped, moved, added or removed round the sheet was never seen.
    Each outside markup of the marked page is mapped onto the updated page with the sheet alignment M and matched by type
    and look: same look at the same place = unchanged; same look elsewhere = moved; same type at the same place with
    another look = changed (a new picture, other words, an arrow pointing elsewhere); the rest = removed / added.
    Only when the updated page has markups outside its sheet: a client's marked set against a clean revision (the usual
    Markup Comparison) would otherwise report every outside comment as removed."""
    new = isolated.call(_outside_marks, str(ctx.upath), ctx.upno)
    if not new:
        return []
    old = [(k, map_rect(M, r), look, words, [list(_map(M, *p)) for p in ends], picture)
           for k, r, look, words, ends, picture in isolated.call(_outside_marks, str(ctx.mpath), ctx.mpno)]
    # an arrow or leader that kept one end where it was (re-pointed, lengthened) is the same markup, changed
    kept_end = lambda a, b: any(max(abs(p[0] - q[0]), abs(p[1] - q[1])) <= OUTSIDE_NEAR for p in a for q in b)
    centre = lambda r: ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
    gap = lambda a, b: max(abs(centre(a)[0] - centre(b)[0]), abs(centre(a)[1] - centre(b)[1]))
    overlap = lambda a, b: max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1])) / max(
        1e-6, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))
    found, left_old, left_new = [], list(old), list(new)

    def take(test):
        pairs = []
        for o in list(left_old):
            hits = [n for n in left_new if test(o, n)]
            if hits:
                n = min(hits, key=lambda n: gap(o[1], n[1]))
                left_old.remove(o)
                left_new.remove(n)
                pairs.append((o, n))
        return pairs
    take(lambda o, n: o[0] == n[0] and o[2] == n[2] and gap(o[1], n[1]) <= OUTSIDE_NEAR)                   # unchanged
    for o, n in take(lambda o, n: o[0] == n[0] and o[2] == n[2]):                                        # moved
        dx, dy = centre(n[1])[0] - centre(o[1])[0], centre(n[1])[1] - centre(o[1])[1]
        found.append(("changed", n[1], o[1], f"{_name(n)} moved by {dx:.0f}, {dy:.0f} pt"))
    for o, n in take(lambda o, n: o[0] == n[0] and (overlap(o[1], n[1]) > .3 or gap(o[1], n[1]) <= OUTSIDE_NEAR
                                                     or kept_end(o[4], n[4]))):   # changed
        what = f'words "{o[3]}" -> "{n[3]}"' if o[3] != n[3] else "new picture" if o[5] or n[5] else \
            "points elsewhere" if n[0] in ("Line", "PolyLine", "Ink") else "drawn differently"
        found.append(("changed", n[1], o[1], f"{_name(n)} changed: {what}"))
    found += [("removed", o[1], o[1], f"{_name(o)} removed") for o in left_old]
    found += [("added", n[1], n[1], f"{_name(n)} added") for n in left_new]
    inverse = cv2.invertAffineTransform(M)
    out = []
    for kind, rect, _, what in found:
        rect = [round(float(v), 1) for v in rect]
        marked = [round(float(v), 1) for v in map_rect(inverse, rect)]
        out.append({"pair": pair_index, "marked_page": ctx.mpno, "updated_page": ctx.upno, "rect": rect, "marked_rect": marked,
                    "kind": kind, "added": 0, "removed": 0, "text_added": [], "text_removed": [], "parts": [rect],
                    "marked_parts": [marked], "outside": what})
    return sorted(out, key=lambda d: (d["rect"][1] // 100, d["rect"][0]))


def clouds(d, marked=False):
    """The rectangles one difference is clouded with (comparisons before 7 December 2026 have one, its rect)."""
    return d.get("marked_parts" if marked else "parts") or [d["marked_rect" if marked else "rect"]]


def number(found):
    """Review ids D001, D002 … in the order found (page pair, then top to bottom, left to right)."""
    for i, d in enumerate(found, 1):
        d["id"] = f"D{i:03d}"
    return found


def summary(d):
    """One line on what changed, e.g. 'Added: lines or shapes only, no text changed' or 'Changed: text added 35.0; text removed 30.0; text
    moved OFFICE 2' (a word in both lists of one difference is printed in both drawings, only not at the same place)."""
    if d.get("outside"):   # a markup outside the sheet (21 Dec 2026)
        return f"{KINDS[d['kind']]} outside the sheet: {d['outside']}"
    added, removed = d.get("text_added") or [], d.get("text_removed") or []
    moved = [t for t in added if t in removed]
    words = [f"text {label} " + " ".join(ts) for label, ts in (("added", [t for t in added if t not in moved]),
                                                                ("removed", [t for t in removed if t not in moved]), ("moved", moved)) if ts]
    return f"{KINDS[d['kind']]}: " + ("; ".join(words) if words else "lines or shapes only, no text changed")


def overlaps(d, rect, margin=PAD):
    return bool(rect) and d["rect"][0] - margin < rect[2] and d["rect"][2] + margin > rect[0] and \
        d["rect"][1] - margin < rect[3] and d["rect"][3] + margin > rect[1]


def requests_at(d, reqs):
    """Review ids of the requests whose box on the updated sheet overlaps this difference ([] = nobody commented here)."""
    return [r.id for r in reqs if r.updated_page == d["updated_page"] and overlaps(d, r.updated_rect or r.findings.get("mapped_rect"))]


def note(d, reqs):
    """The few lines an annotation, a report row or the detail panel shows for one difference."""
    here = requests_at(d, reqs)
    x0, y0, x1, y1 = d["rect"]
    return "\n".join([f"{d['id']} - Difference ({KINDS[d['kind']]})", f"What changed: {summary(d)}",
                      "Outside the sheet: a markup round it (picture, callout, arrow...), compared with the other PDF's"
                      if d.get("outside") else f"Changed ink: {d['added']} px added, {d['removed']} px removed (1 px = 1 pt)",
                      f"Area on updated page {d['updated_page'] + 1}: {x0:g}, {y0:g} to {x1:g}, {y1:g} pt",
                      "Client comment here: " + (", ".join(here) if here else "none (nobody commented on this change)")])


def find_for_job(job_id):
    """Differences of a comparison made before differences existed (4 December 2026), stored on the job; returns the count.
    One worker call per page pair, so the sheet pictures the screen asks for meanwhile can render between two pairs."""
    from .. import db
    job = db.get_job(job_id)
    if "differences" in job and job.get("differences_version", 1) < 3:   # before 21 Dec 2026: the pages get their workspace
        for side in ("marked", "updated"):
            try:
                job[f"{side}_info"] = isolated.invoke("app.core.differences:_workspaces", job[f"{side}_path"], job[f"{side}_info"])
            except Exception:   # the PDF is gone or unreadable: the sheets show as before
                pass
        db.update_job(job_id, marked_info=job["marked_info"], updated_info=job["updated_info"])
    found, failed = [], []
    for pair in job.get("pairs") or []:
        try:
            found += isolated.invoke("app.core.differences:_for_job_pair", job_id, pair["index"])
        except Exception:   # as in the comparison itself: one page that fails does not cost the others
            failed.append(pair["marked_page"] + 1)
    db.update_job(job_id, differences=number(found), differences_failed=failed, differences_version=VERSION)
    return len(found)


def _workspaces(path, infos):
    """infos with "workspace" added to each page that has markups round its sheet (a comparison made before 21 Dec 2026)."""
    import pymupdf
    with pymupdf.open(path) as doc:
        for info in infos:
            area = isolated.workspace(doc[info["page"]]) if info["page"] < len(doc) else None
            if area:
                info["workspace"] = area
    return infos


def outdated(job):
    """True when the job's differences were never found, or found by an older version of this file."""
    return "differences" not in job or job.get("differences_version", 1) < VERSION


def _for_job_pair(job_id, pair_index):
    from .. import db
    from .pipeline import get_context
    return for_pair(get_context(db.get_job(job_id), pair_index), pair_index)
