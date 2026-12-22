# AJ12: This file defines the PairContext (everything a rule needs about one marked/updated page pair), the Verdict a rule
# AJ13: returns, and the rule registry. To add a new comparison rule you only write a class and decorate it with @register.
from dataclasses import dataclass, field
from functools import cached_property
import numpy as np
from ..config import COMPARE_SCALE
from ..core import extraction as ex, leaders
from ..core.alignment import align_pages, local_refine, region_change
from ..core.rendering import render_gray
import pymupdf as fitz

assert COMPARE_SCALE == 1.0, "comparison code treats 1 pixel == 1 PDF point"  # AJ14: keeps pixel and point coordinates identical.


@dataclass
class Verdict:
    """AJ15: What a rule decided. status is one of GREEN / RED / YELLOW / BLUE (see models.STATUS_LABELS)."""
    status: str
    interpreted: str = ""        # AJ16: left blank only for BLUE.
    found: str = ""
    explanation: str = ""
    evidence: str = ""           # AJ17: for GREEN/RED
    reason: str = ""             # AJ18: for YELLOW/BLUE
    method: str = ""
    updated_rect: list = field(default_factory=list)
    findings: dict = field(default_factory=dict)


@dataclass
class Loc:
    """AJ19: A marked rectangle mapped into the updated drawing, with the confidence of that mapping."""
    rect: list            # AJ20: best estimate of the location in the update (global mapping + local shift if trusted)
    global_rect: list
    local_ok: bool        # AJ21: the clean old surroundings were found again nearby (score >= 0.6) -> mapping is trustworthy
    score: float
    blank: bool           # AJ22: the old surroundings contain almost no ink, so local matching is impossible
    shift: tuple


class PairContext:
    """AJ23: Built once per page pair: renders both clean pages, aligns them, and offers mapping/lookup helpers."""

    def __init__(self, mpath, upath, mpno, upno, ocr):
        self.mpath, self.upath, self.mpno, self.upno, self.ocr = mpath, upath, mpno, upno, ocr
        self.m_gray = render_gray(mpath, mpno, COMPARE_SCALE, annots=False)  # AJ24: annots=False -> the ORIGINAL drawing without client marks.
        self.u_gray = render_gray(upath, upno, COMPARE_SCALE, annots=False)
        self.aln = align_pages(self.m_gray, self.u_gray)
        self.m_words, self.u_words = ex.page_words(mpath, mpno), ex.page_words(upath, upno)
        self._segs = None

    @cached_property
    def marked_leaders(self):
        return leaders.load(self.mpath, self.mpno)

    @cached_property
    def updated_leaders(self):
        return leaders.load(self.upath, self.upno)

    @cached_property
    def m_spans(self):
        """Coloured text pieces of the marked page's own drawing (14 Dec 2026; extraction.page_spans)."""
        return ex.page_spans(self.mpath, self.mpno)

    @cached_property
    def u_spans(self):
        return ex.page_spans(self.upath, self.upno)

    def segments(self):
        # AJ25: Line segments of the marked page's underlying drawing, computed on first use (can take a second on big sheets).
        if self._segs is None:
            self._segs = ex.page_segments(self.mpath, self.mpno)
        return self._segs

    @cached_property
    def u_segments(self):
        """Line segments of the UPDATED page (same format as segments()); used to tell "removed" from "moved"."""
        return ex.page_segments(self.upath, self.upno)

    def point(self, x, y, shift=(0.0, 0.0)):
        """A marked-page point mapped onto the updated page (page alignment plus a local shift)."""
        px, py = self.aln.point(x, y)
        return px + shift[0], py + shift[1]

    def locate(self, rect, pad=90):
        # AJ26: Maps a marked-page rectangle to the updated page. The global transform gives a first guess; local_refine
        # AJ27: corrects small shifts and reports whether the neighbourhood matches the old one (local_ok).
        g = self.aln.rect(rect)
        ref = local_refine(self.m_gray, self.u_gray, self.aln, rect, pad=pad)
        ok = (not ref["blank"]) and ref["score"] >= 0.6
        sh = (ref["dx"], ref["dy"]) if ok else (0.0, 0.0)
        return Loc([g[0] + sh[0], g[1] + sh[1], g[2] + sh[0], g[3] + sh[1]], g, ok, ref["score"], ref["blank"], sh)

    def change(self, rect, shift=(0.0, 0.0)):
        return region_change(self.m_gray, self.u_gray, self.aln, rect, shift)

    @staticmethod
    def words_near(words, rect, tx, ty):
        # AJ28: Words whose centre lies within a tx x ty tolerance of the rectangle's centre; returns (text, rect, dx, dy).
        cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        out = []
        for w in words:
            dx, dy = (w[0] + w[2]) / 2 - cx, (w[1] + w[3]) / 2 - cy
            if abs(dx) <= tx and abs(dy) <= ty:
                out.append((w[4], list(w[:4]), dx, dy))
        return out


class Rule:
    """AJ29: Base class. A rule declares which request kinds it handles and implements evaluate(req, marks, ctx)."""
    name = "rule"
    kinds = ()

    def evaluate(self, req, marks, ctx):
        raise NotImplementedError


RULES = []  # AJ30: registry filled by @register at import time (see comparison/__init__.py).


def register(cls):
    RULES.append(cls())
    return cls


def evaluate_request(req, marks, ctx):
    # AJ31: Finds the first rule that handles the request kind. Unknown kinds fall back to a YELLOW verdict, never to GREEN/RED.
    for rule in RULES:
        if req.kind in rule.kinds:
            return rule.evaluate(req, marks, ctx)
    return Verdict("YELLOW", interpreted=req.comment_text, reason=f"No comparison rule exists for request kind '{req.kind}'.", method="no-rule")
