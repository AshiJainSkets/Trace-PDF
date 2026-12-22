# AJ140: This file groups related marks into review requests (e.g. crossed-out old tag + new tag = ONE request) and
# AJ141: guarantees that every mark ends up in exactly one request, so no comment is silently omitted.
import math
from ..models import Request
from .extraction import is_tag
from .interpretation import classify_ink, is_readable
from .legend import style_key, text_key, tokens


def rect_dist(a, b):
    # AJ142: Gap between two rectangles (0 if they touch or overlap).
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return math.hypot(dx, dy)


def union(rects):
    return [min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)]


def _inside_frac(word, rect):
    # AJ143: Fraction of a word's box that lies inside a rectangle; decides which base text sits "under" a mark.
    x0, y0, x1, y1 = max(word[0], rect[0]), max(word[1], rect[1]), min(word[2], rect[2]), min(word[3], rect[3])
    area = max(word[2] - word[0], 1e-6) * max(word[3] - word[1], 1e-6)
    return max(0, x1 - x0) * max(0, y1 - y0) / area


def words_under(words, rect, min_frac=0.5):
    # AJ144: Base-drawing words covered by a mark's rectangle, best covered first.
    hits = [(w, _inside_frac(w, rect)) for w in words]
    return [w for w, f in sorted(hits, key=lambda t: -t[1]) if f >= min_frac]


def tip_of(mark):
    # AJ145: A FreeText callout stores its pointing end first; that point is what the client is pointing AT.
    if mark.kind == "freetext" and mark.vertices and len(mark.vertices[0]) >= 2:
        tip = mark.vertices[0][0]
        # a text box without a real arrow can still carry a /CL that starts at the page origin (PyMuPDF writes one); that is
        # not a pointing end, and using it would compare the page corner instead of the comment's own area
        if abs(tip[0]) > 1 or abs(tip[1]) > 1:
            return tip
    return None


def _components(marks, gap=40):
    # AJ146: Connected groups of shape marks that touch or nearly touch each other (e.g. the strokes of one hand-drawn sketch).
    parent = list(range(len(marks)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(marks)):
        for j in range(i + 1, len(marks)):
            if rect_dist(marks[i].rect, marks[j].rect) <= gap:
                parent[find(i)] = find(j)
    comps = {}
    for i, m in enumerate(marks):
        comps.setdefault(find(i), []).append(m)
    return list(comps.values())


def _line_crosses(marks, words):
    """14 Dec 2026: crossings drawn with LINE markups (Bluebeam has no pen X: reviewers draw two crossing lines, or one line
    through a note). Returns [(mark ids, rect)]: two lines of similar length crossing near both middles = an X; one level line
    that runs mostly over printed words = a strike-through of those words. A long line that only passes text is a leader."""
    lines = [m for m in marks if m.kind == "line" and not m.text.strip() and m.vertices and len(m.vertices[0]) >= 2]
    ends = {m.id: (m.vertices[0][0], m.vertices[0][-1]) for m in lines}
    out, taken = [], set()
    for i, a in enumerate(lines):
        if a.id in taken:
            continue
        p1, p2 = ends[a.id]
        for b in lines[i + 1:]:
            if b.id in taken:
                continue
            p3, p4 = ends[b.id]
            la, lb = math.dist(p1, p2), math.dist(p3, p4)
            if not (8 <= la <= 300 and 8 <= lb <= 300 and min(la, lb) >= 0.5 * max(la, lb)):
                continue
            d1, d2 = (p2[0] - p1[0], p2[1] - p1[1]), (p4[0] - p3[0], p4[1] - p3[1])
            den = d1[0] * d2[1] - d1[1] * d2[0]
            if abs(den) < math.sin(math.radians(15)) * la * lb:   # nearly parallel: a double line, not an X
                continue
            t = ((p3[0] - p1[0]) * d2[1] - (p3[1] - p1[1]) * d2[0]) / den
            u = ((p3[0] - p1[0]) * d1[1] - (p3[1] - p1[1]) * d1[0]) / den
            if 0.2 <= t <= 0.8 and 0.2 <= u <= 0.8:
                out.append(([a.id, b.id], union([a.rect, b.rect])))
                taken.update((a.id, b.id))
                break
    for a in lines:
        if a.id in taken:
            continue
        (x0, y0), (x1, y1) = ends[a.id]
        if abs(x1 - x0) < 15 or abs(y1 - y0) > 0.12 * abs(x1 - x0):
            continue
        y, (lo, hi) = (y0 + y1) / 2, sorted((x0, x1))
        hit = [w for w in words if w[1] + 0.2 * (w[3] - w[1]) <= y <= w[3] - 0.2 * (w[3] - w[1]) and w[0] < hi and w[2] > lo]
        if hit and sum(min(w[2], hi) - max(w[0], lo) for w in hit) >= 0.6 * (hi - lo):
            out.append(([a.id], [lo, min(w[1] for w in hit), hi, max(w[3] for w in hit)]))
            taken.add(a.id)
    return out


def build_requests(marks, words, job_id, pair_index, updated_page, leader_index=None, legend=None):
    """AJ147: Main grouping function. Inputs: all marks of ONE marked page and that page's base words (visible coords).
    AJ148: Output: a list of Request objects covering every mark exactly once.
    legend (14 Dec 2026): the client's markup key from core/legend.read_legend, or None."""
    for m in marks:  # AJ149: classify ink strokes first; later steps depend on knowing which strokes are X marks.
        if m.kind == "ink":
            m.shape = classify_ink(m.vertices[0:] if m.vertices else [], m.text)
    by_id = {m.id: m for m in marks}
    used, reqs = set(), []

    def new(kind, mids, **kw):
        rects = [by_id[i].rect for i in mids]
        r = Request(job_id=job_id, pair_index=pair_index, marked_page=marks[0].page, updated_page=updated_page,
                    mark_ids=list(mids), kind=kind, marked_rect=union(rects), **kw)
        used.update(mids)
        reqs.append(r)
        return r

    # STEP 0 (14 Dec 2026) - the client's legend: its entries are one request each (the key itself, not a change), and every box
    # drawn in a legend box style is its own request ("change the text in this box to red"), never lumped with a comment.
    if legend:
        for fid, sid in legend["entries"].items():
            if fid in by_id:
                ids = [fid] + ([sid] if sid in by_id else [])
                r = new("legend", ids, comment_text=by_id[fid].text)
                r.target_rect = union([by_id[i].rect for i in ids])
        for m in marks:
            colour = legend["boxes"].get(style_key(m.fill)) if m.kind == "region" and not m.text.strip() else None
            if colour and m.id not in used:
                txt = " ".join(w[4] for w in words_under(words, m.rect, 0.5))
                what = f'"{txt[:80]}"' if txt else "the drawing inside it"
                r = new("text_colour", [m.id], requested_value=colour, original_value=txt,
                        comment_text=f"Box over {what}: change it to {colour} (client legend)")
                r.target_rect = list(m.rect)

    tag_fts = [m for m in marks if m.kind == "freetext" and is_tag(m.text)]

    # AJ150: STEP 1 - crossed-out things (ink X marks and strike-throughs). What lies under the X decides the request type.
    # Since 14 Dec 2026 also X marks and strike-throughs drawn with line markups (_line_crosses).
    crossed = [([m.id], m.rect) for m in marks if m.shape == "x" or m.kind == "strike"]
    crossed += _line_crosses([m for m in marks if m.id not in used], words)
    for ids, rect in crossed:
        under = words_under(words, rect, 0.4)   # the whole X / strike decides what lies under it
        tagw = [w for w in under if is_tag(w[4])]
        if tagw:
            old = tagw[0]
            free = [t for t in tag_fts if t.id not in used and rect_dist(t.rect, rect) <= 250]
            if free:  # AJ151: a nearby coloured tag annotation is read as the replacement for the crossed-out tag.
                t = min(free, key=lambda t: rect_dist(t.rect, rect))
                r = new("tag_replace", ids + [t.id], original_value=old[4], requested_value=t.text.strip(),
                        comment_text=f"Tag {old[4]} crossed out; {t.text.strip()} written beside it")
                r.target_rect = list(old[:4])
            else:
                r = new("tag_remove", ids, original_value=old[4], comment_text=f"Tag {old[4]} crossed out")
                r.target_rect = list(old[:4])
        elif [w for w in under if len(w[4]) > 1]:
            txt = " ".join(w[4] for w in under)
            r = new("label_remove", ids, original_value=txt, comment_text=f"Label '{txt}' crossed out")
            r.target_rect = union([w[:4] for w in under])
            # 14 Dec 2026: text the client typed right beside a crossed-out label is its replacement; the label rule leaves those
            # words out when it checks whether the label is still printed
            r.findings["replacement_words"] = sorted({t for f in marks if f.kind == "freetext" and rect_dist(f.rect, rect) <= 120
                                                      for t in tokens(f.text)})
        else:  # AJ152: nothing readable underneath, so the X is aimed at a line or object of the drawing.
            r = new("object_remove", ids, comment_text="X drawn over a line or object")
            r.target_rect = list(rect)

    # AJ153: STEP 2 - tag annotations that were not paired with an X: replace / add / confirm decided by what is underneath.
    for t in tag_fts:
        if t.id in used:
            continue
        under = words_under(words, t.rect, 0.5)
        rooted = []
        anchor = tip_of(t)
        if leader_index and anchor and any(anchor):
            index = leader_index()
            rooted = [
                w for w in words if is_tag(w[4])
                and math.dist(anchor, ((w[0]+w[2])/2, (w[1]+w[3])/2)) <= 260
                and any(math.dist(anchor, endpoint) <= 8 for endpoint in index.for_rect(w[:4]))
            ]
            if len(rooted) == 1:
                under = rooted
        origs = []
        for w in under:
            if is_tag(w[4]) and w[4] not in origs:
                origs.append(w[4])
        req = t.text.strip()
        others = [o for o in origs if o != req]
        if not origs:
            kind = "tag_add"
        elif req in origs:  # AJ154: the requested tag is already printed under the mark (others are just neighbours caught by the box).
            kind = "tag_confirm"
        else:
            kind = "tag_replace"
        r = new(kind, [t.id], original_value=" / ".join(origs), requested_value=req, comment_text=req)
        r.target_rect = list(rooted[0][:4]) if len(rooted) == 1 else list(t.rect)

    # AJ155: STEP 3 - written comments become "seeds"; unreadable FreeText stays a loose shape for later handling.
    seeds = [m for m in marks if m.kind in ("freetext", "note") and m.id not in used and is_readable(m.text)]
    loose = [m for m in marks if m.id not in used and m not in seeds]
    groups = {s.id: [s] for s in seeds}

    # AJ156: STEP 4 - loose shape marks form connected components; each component joins the nearest comment whose pointer
    # AJ157: (or box) is close enough. A component that carries its own handwriting (alphanumeric ink over a stamp) is its own request.
    for comp in _components(loose):
        crect = union([c.rect for c in comp])
        own_text = [c.text for c in comp if c.kind == "ink" and c.shape == "scribble" and c.text.strip().isalnum()]
        small = (crect[2] - crect[0]) < 150 and (crect[3] - crect[1]) < 150
        if own_text and small and any(c.kind == "stamp" for c in comp):  # AJ158: a small white stamp with a handwritten character on it = a value written over a covered symbol.
            r = new("handwritten_value", [c.id for c in comp], comment_text=own_text[0], requested_value=own_text[0],
                    findings={"note": "handwriting read from annotation data only; no OCR confirmation"})
            r.target_rect = crect
            continue
        best, bd = None, 400
        for s in seeds:
            tip = tip_of(s)
            d = min(rect_dist(crect, [tip[0], tip[1], tip[0], tip[1]]) if tip else 1e9, rect_dist(crect, s.rect))
            if d < bd:
                best, bd = s, d
        if best is not None:
            groups[best.id].extend(comp)
        else:
            groups.setdefault(("loose", comp[0].id), []).extend(comp)

    for key, ms in groups.items():
        if isinstance(key, tuple):  # AJ159: no comment is near these shapes -> "ungrouped mark", still listed and checked.
            ms_ids = [m.id for m in ms]
            if len(ms) == 1 and ms[0].kind == "freetext":
                kind = "unreadable"
            elif any(m.shape == "tick" for m in ms):
                kind = "approval"
            elif any(m.text.strip() and is_readable(m.text) for m in ms):
                kind = "instruction"
            else:
                kind = "unreadable"
            texts = [m.text for m in ms if m.text.strip() and is_readable(m.text)]
            r = new(kind, ms_ids, comment_text=" | ".join(texts), ungrouped=True)
            r.target_rect = union([m.rect for m in ms])
            continue
        seed, rest = ms[0], ms[1:]
        # 14 Dec 2026: a note typed in the legend's "add to drawing" style asks for its own words to be printed there
        # ("ALL DETAILS:" followed by a list is a general instruction in that colour, not text to print)
        note = bool(legend) and legend["texts"].get(text_key(seed)) == "add_note" and not seed.text.split("\n")[0].rstrip().endswith(":")
        r = new("note_add" if note else "instruction", [m.id for m in ms], comment_text=seed.text)
        shapes = [m.rect for m in rest]
        tip = tip_of(seed)
        tgt = shapes[:]
        if tip:
            tgt.append([tip[0] - 60, tip[1] - 60, tip[0] + 60, tip[1] + 60])
        r.target_rect = union(tgt) if tgt else list(seed.rect)
        if tip:
            r.findings["tip"] = [round(tip[0], 1), round(tip[1], 1)]  # AJ160: the point the comment's arrow touches; used to keep the compared area small.
        side_text = sorted({m.text.strip() for m in rest if m.text.strip() and is_readable(m.text)})
        if side_text:
            r.findings["attached_mark_text"] = side_text

    # AJ161: STEP 5 - safety net: any mark that still belongs to no request becomes its own ungrouped request.
    for m in marks:
        if m.id not in used:
            r = new("unreadable" if not is_readable(m.text) else "instruction", [m.id], comment_text=m.text if is_readable(m.text) else "", ungrouped=True)
            r.target_rect = list(m.rect)

    reqs.sort(key=lambda r: (r.marked_rect[1] // 150, r.marked_rect[0]))  # AJ162: reading order: top-to-bottom bands, then left-to-right.
    return reqs
