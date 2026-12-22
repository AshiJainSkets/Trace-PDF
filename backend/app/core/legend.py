# 14 December 2026: the client's MARKUP LEGEND. Some reviewers put a small key on the first sheet that says what each markup
# style means, for example (client CPM set, top left of A-604.1):
#     [orange box]  CHANGE TEXT OR DIMENSION TO RED
#     blue text     INSTRUCTIONAL NOTE
#     red text      NOTE TO ADD DIRECTLY TO DRAWING
# Without reading it, every orange box looked like a shape with no words and every red note like an instruction, and the
# comparison could only say "needs human review". read_legend finds such a key; grouping.py and colour_rules.py use it.
import re

COLOURS = {"red": (1, 0, 0), "blue": (0, 0, 1), "green": (0, 0.6, 0), "magenta": (1, 0, 1), "orange": (1, 0.5, 0),
           "yellow": (1, 1, 0), "cyan": (0, 1, 1), "black": (0, 0, 0)}
_COLOUR = r"(red|blue|green|magenta|orange|yellow|cyan|black)"
# "change text to red", "make it red", "should be red", "updated to blue", "to be a red line"
COLOUR_ASK = re.compile(r"\b(?:to|be|make|makes)\b(?:\s+(?!to\b|be\b)[\w./\"'-]+){0,3}?\s+" + _COLOUR + r"\b", re.I)
ADD_NOTE = re.compile(r"\badd(?:ed)?\b.*\bdrawings?\b|\bnote\s+to\s+add\b", re.I)
INSTRUCTION = re.compile(r"\binstruction(?:al|s)?\b", re.I)


def colour_asked(text):
    """The colour a comment asks for ("MAKE THE FLASHING RED" -> "red"), or None."""
    hit = COLOUR_ASK.search(text or "")
    return hit.group(1).lower() if hit else None


def style_key(rgb):
    return tuple(round(float(v) * 10) for v in rgb[:3]) if rgb else None


def text_key(m):
    """A FreeText's look: its words' colour and its background (none = white). A yellow box of red text is not the legend's
    plain red text, so it keeps its own meaning."""
    return (style_key(m.text_color), style_key(m.fill or [1, 1, 1])) if m.text_color else None


def _meaning(text):
    if colour_asked(text):
        return ("colour", colour_asked(text))
    if ADD_NOTE.search(text):
        return ("add_note", None)
    if INSTRUCTION.search(text):
        return ("instruction", None)
    return None


def _overlap(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    return inter / max(1e-6, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


def read_legend(marks):
    """Returns {"entries": {freetext id: sample id or None}, "boxes": {fill key: colour name},
    "texts": {text colour key: meaning}} or None. A legend is at least two short FreeText entries with a known meaning,
    stacked in one column (left edges within 30 pt, gaps under 40 pt); an entry's sample is a box with no words that
    covers it (its fill colour carries the meaning), else the entry's own text colour does."""
    cands = []
    for m in marks:
        if m.kind != "freetext" or len(m.text) > 60 or len(m.text.split()) > 8:
            continue
        meaning = _meaning(m.text)
        if meaning:
            cands.append((m, meaning))
    cands.sort(key=lambda c: c[0].rect[1])
    column = []
    for c in cands:   # ponytail: the first stacked run only; a sheet with two separate legends keeps the first
        if column and (abs(c[0].rect[0] - column[-1][0].rect[0]) > 30 or c[0].rect[1] - column[-1][0].rect[3] > 40):
            if len(column) >= 2:
                break
            column = []
        column.append(c)
    if len(column) < 2:
        return None
    boxes = [m for m in marks if m.kind == "region" and not m.text.strip() and m.fill]
    legend = {"entries": {}, "boxes": {}, "texts": {}}
    for m, (what, colour) in column:
        sample = next((b for b in boxes if _overlap(b.rect, m.rect) >= 0.6), None)
        legend["entries"][m.id] = sample.id if sample else None
        if sample and what == "colour":
            legend["boxes"][style_key(sample.fill)] = colour
        elif not sample and m.text_color:
            legend["texts"][text_key(m)] = what
    return legend if legend["boxes"] or legend["texts"] else None


TOKEN = re.compile(r"[A-Z0-9]+(?:[./'\"-][A-Z0-9]+)*\"?")


def tokens(text):
    """Upper-case words of a note for wording comparisons: 'Min. 18" from' -> ['MIN', '18"', 'FROM']."""
    return TOKEN.findall((text or "").upper())
