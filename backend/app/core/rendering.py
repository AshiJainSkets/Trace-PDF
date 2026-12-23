# AJ219: This file turns PDF pages into pictures (numpy arrays or PNG bytes), with or without the client's annotations.
from functools import lru_cache
from . import isolated  # AJ220: the actual PyMuPDF rendering happens in a worker process (see isolated.py); annots=False gives the clean baseline drawing.
import numpy as np  # AJ221: numpy arrays are the common format that OpenCV and the comparison code work on.
import cv2    # AJ222: OpenCV is used here only to colour-convert images.


def render_gray(path, pno, scale=1.0, annots=False):
    # AJ223: Grey image (0=black, 255=white) used for alignment and line/ink comparisons.
    _, w, h, n, data = isolated.call(isolated.w_render, str(path), pno, scale, annots, None, True, False)
    return np.frombuffer(data, dtype=np.uint8).reshape(h, w).copy()


def render_bgr(path, pno, scale=1.0, annots=True, clip=None):
    # AJ224: Colour image in OpenCV's BGR order, used for colour-based detection of flattened markups and for OCR crops.
    _, w, h, n, data = isolated.call(isolated.w_render, str(path), pno, scale, annots, clip, False, False)
    return cv2.cvtColor(np.frombuffer(data, dtype=np.uint8).reshape(h, w, 3), cv2.COLOR_RGB2BGR)


def render_png(path, pno, scale=1.0, annots=True, clip=None, *, gray=False, raw=False, clear=False, thin=False, marks=None):
    # AJ225: PNG bytes for the browser viewer, crops and Excel images. clip is in VISIBLE page coordinates, like annotations and words.
    # raw=True (9 December 2026): (width, height, channels, pixels) instead. The page viewers use it: packing a PNG in the
    # worker and unpacking it in the window took up to half of every zoom's wait (84 + 12 ms of 164 on a JHC sheet).
    # clear (21 Dec 2026): a page viewer's picture; round the sheet of a page with markups outside it, see-through (isolated.w_render)
    # thin (22 Dec 2026): Line weights off, every line 1 px wide (isolated._thin_lines); the page viewers only
    # marks (22 Dec 2026): annotations of the PDF moved or taken away in the app (isolated.place_marks)
    result = isolated.call(isolated.w_render, str(path), pno, scale, annots, clip, gray, not raw, clear, thin, marks)
    return result[1:] if raw else result[1]


def thumbnail_png(path, page, info, *, annots, px=190, marks=None):
    # px: the long edge in pixels (190 for the usual page rail; more when the rail is dragged wider, 7 December 2026)
    edge = max(info["width"], info["height"])
    # up to 4 px per point (8 December 2026): the old 1.0 cap held an A4 page at 842 px, soft in a wide rail or the Watermark preview
    marks = tuple(sorted((ref, move and tuple(move)) for ref, move in (marks or {}).items()))   # a key for the cache
    return _thumbnail(str(path), page, min(4.0, px / edge), annots, marks)


@lru_cache(maxsize=160)
def _thumbnail(path, page, scale, annots, marks=()):
    return render_png(path, page, scale, annots=annots, marks=dict(marks))


def crop_scale(clip, target_px=560, max_scale=3.0):
    # AJ226: Picks a render scale so that a small crop is sharp but a big one does not become huge.
    w = max(clip[2] - clip[0], 1.0)
    return max(0.3, min(max_scale, target_px / w))
