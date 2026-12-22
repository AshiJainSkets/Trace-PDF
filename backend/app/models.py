# AJ257: This file defines the data shapes (Mark, Request) and the four status labels used by every other module.
from dataclasses import dataclass, field, asdict, fields  # AJ258: dataclasses give typed records that convert to JSON dicts easily.

# AJ259: The four result types. Keys are the exact colour names the UI, PDF and reports must use.
STATUS_LABELS = {
    "GREEN": "Verified resolved",
    "RED": "Verified unresolved",
    "YELLOW": "Needs human review",
    "BLUE": "Unreadable / cannot interpret",
}
# AJ260: RGB (0..1) used for boxes in the annotated PDF; the web UI uses matching CSS colours.
STATUS_RGB = {"GREEN": (0.0, 0.65, 0.2), "RED": (0.9, 0.1, 0.1), "YELLOW": (0.95, 0.75, 0.0), "BLUE": (0.1, 0.35, 0.95)}
# Sheet-wide difference clouds (core/differences.py, 4 December 2026): magenta, so they never read as a result colour.
DIFF_RGB = (0.8, 0.1, 0.6)


CHANGE_LABELS = {"DELETED": "Deleted", "MODIFIED": "Modified", "ADDED": "Added", "UNCLASSIFIED": "Unverified / other"}
CHANGE_RGB = {
    "DELETED": STATUS_RGB["RED"], "MODIFIED": STATUS_RGB["YELLOW"], "ADDED": STATUS_RGB["GREEN"],
    "UNCLASSIFIED": (0.32, 0.39, 0.45),
}
REQUESTED_CHANGES = {
    "tag_remove": "DELETED", "label_remove": "DELETED", "object_remove": "DELETED",
    "tag_replace": "MODIFIED", "tag_add": "ADDED", "text_colour": "MODIFIED", "note_add": "ADDED",
}


@dataclass
class Mark:
    """AJ261: One piece of client markup (an annotation or a detected flattened mark)."""
    id: str
    page: int                      # AJ262: 0-based page index in the MARKED pdf.
    kind: str                      # AJ263: freetext, ink, line, region, polyline, stamp, note, strike, flattened ...
    subtype: str = ""              # AJ264: the raw PDF annotation type name, e.g. "FreeText".
    color: list = field(default_factory=list)
    rect: list = field(default_factory=list)      # AJ265: [x0,y0,x1,y1] in visible PDF points of the marked page.
    vertices: list = field(default_factory=list)  # AJ266: list of strokes, each a list of [x,y].
    text: str = ""
    author: str = ""
    xref: int = 0                  # AJ267: PDF object id of the annotation (identifier).
    shape: str = ""                # AJ268: for ink: x, tick, line, scribble.
    source: str = "annotation"     # AJ269: "annotation" or "flattened" (found by colour detection).
    fill: list = field(default_factory=list)        # 14 Dec 2026: inside colour of a box / circle / polygon (RGB 0..1), [] when none.
    text_color: list = field(default_factory=list)  # 14 Dec 2026: colour of the words typed in a FreeText (RGB 0..1), [] when unknown.


@dataclass
class Request:
    """AJ270: One review request = one or more related marks plus the verdict about them."""
    id: str = ""
    job_id: str = ""
    pair_index: int = -1           # AJ271: index of the matched page pair; -1 when the page could not be matched.
    marked_page: int = 0
    updated_page: int = -1
    mark_ids: list = field(default_factory=list)
    kind: str = "instruction"      # AJ272: tag_replace, tag_add, tag_confirm, tag_remove, label_remove, object_remove, instruction, approval, unreadable
    comment_text: str = ""         # AJ273: original comment or the reviewer's transcription.
    interpreted: str = ""          # AJ274: blank only for BLUE.
    original_value: str = ""
    requested_value: str = ""
    marked_rect: list = field(default_factory=list)
    target_rect: list = field(default_factory=list)   # AJ275: where the change should appear (marked coordinates).
    updated_rect: list = field(default_factory=list)  # AJ276: mapped location in the updated PDF; empty when mapping failed.
    location_mapped: bool = False
    status: str = "YELLOW"         # AJ277: the machine verdict.
    found: str = ""
    explanation: str = ""
    evidence: str = ""             # AJ278: used for GREEN/RED.
    reason: str = ""               # AJ279: used for YELLOW/BLUE.
    method: str = ""               # AJ280: the rule or model that produced the verdict.
    findings: dict = field(default_factory=dict)  # AJ281: raw numbers (offsets, scores, coordinates) kept for audit.
    ungrouped: bool = False
    transcription: str = ""        # AJ282: reviewer typed text for BLUE (or misread) comments.
    edited: dict = field(default_factory=dict)    # AJ283: reviewer edits to interpretation fields.
    override_status: str = ""      # AJ284: reviewer override; the machine verdict is kept alongside.
    reviewer_name: str = ""
    override_reason: str = ""
    review_date: str = ""
    crop_marked: str = ""          # AJ285: file names (inside the job's generated folder).
    crop_updated: str = ""

    @property
    def final_status(self):
        # AJ286: A reviewer override always wins for display, but the machine verdict stays stored for audit.
        return self.override_status or self.status

    @property
    def requested_change(self):
        return REQUESTED_CHANGES.get(self.kind, "UNCLASSIFIED")

    @property
    def drawing_change(self):
        # A manual override or an unverified result does not establish a drawing change.
        if self.status == self.final_status == "GREEN":
            if self.kind.startswith("tag_") and not self.findings.get("tag_verification_v2"):
                return "UNCLASSIFIED"
            return self.requested_change
        return "UNCLASSIFIED"

    def to_dict(self):
        d = asdict(self)
        d["final_status"] = self.final_status
        d["requested_change"] = self.requested_change
        d["drawing_change"] = self.drawing_change
        return d

    @classmethod
    def from_dict(cls, d):
        names = {f.name for f in fields(cls)}  # AJ287: ignore computed keys such as final_status when loading back.
        return cls(**{k: v for k, v in d.items() if k in names})
