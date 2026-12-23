# AJ#: Overlay jobs reuse clean page matching and alignment while keeping markup review results separate.
from collections import Counter
from functools import lru_cache
from math import ceil, floor

from .. import db
from . import extraction, isolated
from .alignment import align_pages
from .page_matching import match_pages
from .rendering import render_gray, render_png

MAX_PAGES = 500   # pages per PDF (200 until 3 Dec 2026, then 2000, then 500 later that day by request); matching by drawing number reads every page, typed pages only their sizes
MAX_LAYER_EDGE = 2600
MAX_DETAIL_SCALE = 24  # any render scale up to this; the viewers ask for exactly the screen's pixels per point
MAX_DETAIL_EDGE = 4096
MAX_DETAIL_PIXELS = 12_000_000


def prepare_job(job_id):
    db.update_job(job_id, state="running", message="Reading the earlier PDF…")
    try:
        result = isolated.invoke("app.core.overlay:_match_revisions", job_id)
    except Exception as exc:
        db.update_job(job_id, state="error", message=f"Could not match the revisions: {exc}")
    else:
        db.update_job(job_id, state="done", message="Revisions ready", **result)


def _match_revisions(job_id):
    job = db.get_job(job_id)
    earlier, revised = job["earlier_path"], job["revised_path"]
    if job.get("pages"):   # pages typed on the start screen (as in Bluebeam): paired in the order typed, no page text is read
        return _chosen_pairs(earlier, revised, *job["pages"])
    earlier_pages =[extraction.page_info(earlier, i) for i in range(extraction.page_count(earlier))]
    db.update_job(job_id, message="Reading the revised PDF…")
    revised_pages = [extraction.page_info(revised, i) for i in range(extraction.page_count(revised))]
    db.update_job(job_id, message="Matching sheets…")
    pairs, unmatched_earlier, unmatched_revised = _match_sheets(earlier, revised, earlier_pages, revised_pages)
    return {
        "earlier_pages": [_public_page(page) for page in earlier_pages],
        "revised_pages": [_public_page(page) for page in revised_pages],
        "matches": [
            {
                "earlier_page": pair["marked_page"], "revised_page": pair["updated_page"],
                "score": pair["score"], "by_number": pair.get("by_number", False),
            }
            for pair in pairs
        ],
        "unmatched_earlier": unmatched_earlier,
        "unmatched_revised": unmatched_revised,
    }


def _page_sizes(path):
    import pymupdf
    with pymupdf.open(path) as doc:
        return [{"page": p.number, "width": p.rect.width, "height": p.rect.height, "drawing_number": "", "title": ""} for p in doc]


def _chosen_pairs(earlier, revised, earlier_chosen, revised_chosen):
    """Pages chosen by hand (0-based lists, same length): the 1st earlier page pairs with the 1st revised page, and so on.
    Only page sizes are read, so this is quick and does not depend on drawing numbers."""
    earlier_pages, revised_pages = _page_sizes(earlier), _page_sizes(revised)
    for name, chosen, pages in (("earlier", earlier_chosen, earlier_pages), ("revised", revised_chosen, revised_pages)):
        bad = [p + 1 for p in chosen if not 0 <= p < len(pages)]
        if bad:
            raise ValueError(f"page {bad[0]} is not in the {name} PDF, which has {len(pages)} pages")
    if not earlier_chosen or len(earlier_chosen) != len(revised_chosen):
        raise ValueError(f"choose the same number of pages in both PDFs ({len(earlier_chosen)} earlier, {len(revised_chosen)} revised)")
    return {
        "earlier_pages": earlier_pages, "revised_pages": revised_pages,
        "matches": [{"earlier_page": e, "revised_page": r, "score": 1.0, "by_number": False}
                    for e, r in zip(earlier_chosen, revised_chosen)],
        "unmatched_earlier": [], "unmatched_revised": [],
    }


def _match_sheets(earlier, revised, old_pages, new_pages):
    # Drawing numbers that are unique on both sides are matched without rendering thumbnails.
    old_counts = Counter(p["drawing_number"] for p in old_pages)
    new_counts = Counter(p["drawing_number"] for p in new_pages)
    revised_by_number = {p["drawing_number"]: p["page"] for p in new_pages}
    exact = {
        p["page"]: revised_by_number[number]
        for p in old_pages
        if (number := p["drawing_number"]) and old_counts[number] == new_counts[number] == 1
    }
    used_revised = set(exact.values())
    remaining_old = [p for p in old_pages if p["page"] not in exact]
    remaining_new = [p for p in new_pages if p["page"] not in used_revised]
    pairs = [
        {"marked_page": old, "updated_page": new, "score": 1.0, "by_number": True}
        for old, new in exact.items()
    ]
    if remaining_old and remaining_new:
        fallback, unmatched_old, unmatched_new = match_pages(
            earlier, revised, remaining_old, remaining_new, reject_conflicting_numbers=True, batch_visual=True
        )
        pairs.extend(fallback)
    else:
        unmatched_old = [p["page"] for p in remaining_old]
        unmatched_new = [p["page"] for p in remaining_new]
    return sorted(pairs, key=lambda pair: pair["marked_page"]), unmatched_old, unmatched_new


def _public_page(page):
    return {key: page[key] for key in ("page", "width", "height", "drawing_number", "title")}


def _scale(*pages):
    return min(1.0, MAX_LAYER_EDGE / max(max(p["width"], p["height"]) for p in pages))


def layer_png(path, page, raw=False, thin=False):
    return render_png(path, page["page"], _scale(page), annots=False, gray=True, raw=raw, thin=thin)


def detail_png(path, page, box, scale, *, annots=False, gray=True, raw=False, clear=False, thin=False, marks=None):
    left, top, right, bottom = box
    width, height = (right - left) * scale, (bottom - top) * scale
    # the sheet, or the sheet with the markups round it (workspace, 21 Dec 2026)
    x0, y0, x1, y1 = page.get("workspace") or (0, 0, page["width"], page["height"])
    if (
        not 0 < scale <= MAX_DETAIL_SCALE
        or not floor(x0) <= left < right <= ceil(x1)
        or not floor(y0) <= top < bottom <= ceil(y1)
        or max(width, height) > MAX_DETAIL_EDGE
        or width * height > MAX_DETAIL_PIXELS
    ):
        raise ValueError("Detail region is outside the sheet or exceeds the render limit.")
    return render_png(path, page["page"], scale, annots=annots, clip=box, gray=gray, raw=raw, clear=clear, thin=thin, marks=marks)


def alignment(job, earlier_page, revised_page):
    old = job["earlier_pages"][earlier_page]
    new = job["revised_pages"][revised_page]
    return _alignment(job["earlier_path"], job["revised_path"], earlier_page, revised_page, _scale(old, new))


@lru_cache(maxsize=128)
def _alignment(earlier, revised, earlier_page, revised_page, scale):
    return isolated.invoke(
        "app.core.overlay:_align_revisions", earlier, revised, earlier_page, revised_page, scale
    )


def _align_revisions(earlier, revised, earlier_page, revised_page, scale):
    # AJ#: Render at one common scale and return translations in visible PDF points.
    old = render_gray(earlier, earlier_page, scale, annots=False)
    new = render_gray(revised, revised_page, scale, annots=False)
    result = align_pages(old, new).to_dict()
    for row in result["matrix"]:
        row[2] /= scale
    return result
