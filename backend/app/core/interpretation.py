# AJ163: This file turns raw markup into MEANING: what shape did the client draw (X, tick...) and what does a comment ask for.
import re
import numpy as np
import cv2  # AJ164: approxPolyDP simplifies a hand-drawn stroke so we can count its corners.

# AJ165: Keyword families, tested in this order (a comment like "remove and re-add" is classed as the first match, "remove").
ACTIONS = [
    ("remove", r"\b(remove|delete|omit|take out|eliminate|get rid|cancel)\b"),
    ("add", r"\b(add|provide|include|insert|introduce|install|create|continue)\b"),
    ("move", r"\b(move|shift|relocate|push|pull|slide|offset|align|centre|center|swap|rotate|flip|symmetrical)\b"),
    ("resize", r"\b(increase|decrease|reduce|enlarge|widen|narrow|extend|shorten|lengthen|wider|deeper|bigger|smaller|equal|make|flush|full width)\b"),
    ("fix", r"\b(fix|adjust|correct|revise|update|change|replace|apply|ensure|coordinate)\b"),
]
# AJ165b: What KIND of thing the comment names, when it is one the program can measure; for fills also which way it should go.
OBJECTS = [("curve", r"\b(curve[sd]?|arcs?|radius|radii|rounded|fillets?|circular)\b"),
           ("fill", r"\b(poche|fill(ed|ing)?|hatch(ed|ing)?|shad(e|ed|ing)|tone)\b")]
FILL_LESS = r"\b(lighter|lighten|remove|delete|omit)\b"
FILL_MORE = r"\b(darker|darken|apply|add|fill|provide|extend|continue|throughout)\b"
ACTION_LABEL = {"remove": "remove something", "add": "add something", "move": "move / re-align something",
                "resize": "change a size or proportion", "fix": "correct or adjust something", "comment": "act on a note"}


def is_readable(text):
    # AJ166: A comment is "readable" if it has at least two letters/digits and they make up most of the characters.
    # AJ167: Punctuation-only content such as ".", "-" or "*" (typical for ink strokes) is NOT readable text.
    t = (text or "").strip()
    alnum = sum(c.isalnum() for c in t)
    return alnum >= 2 and alnum / max(len(t.replace(" ", "")), 1) >= 0.5


def classify_text(text):
    # AJ168: Understands a written instruction: the action family, whether it demands a visible change, and any printed
    # AJ169: dimensions (e.g. 500mm, 900MM) that can later be searched for in the updated drawing.
    low = (text or "").lower()
    action = "comment"
    for name, rx in ACTIONS:
        if re.search(rx, low):
            action = name
            break
    dims = re.findall(r"\b(\d{3,4})\s*(?:mm|MM)\b", text or "")
    obj = next((name for name, rx in OBJECTS if re.search(rx, low)), None)
    direction = None
    if obj == "fill":
        direction = "less" if re.search(FILL_LESS, low) else "more" if re.search(FILL_MORE, low) else None
    return {"action": action, "requires_change": action != "comment", "dims": dims, "object": obj, "fill_direction": direction}


def interpret_text(text):
    # AJ170: A plain-language restatement. It quotes the comment instead of inventing details the client did not give.
    c = classify_text(text)
    one = re.sub(r"\s+", " ", text).strip()
    return f"The client asks to {ACTION_LABEL[c['action']]}: \"{one}\""


def _seg_cross(p1, p2, p3, p4):
    # AJ171: True when segment p1-p2 properly crosses segment p3-p4 (used to detect the crossing strokes of an X).
    def o(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    return o(p1, p2, p3) * o(p1, p2, p4) < 0 and o(p3, p4, p1) * o(p3, p4, p2) < 0


def classify_ink(strokes, content=""):
    # AJ172: Classifies a pen mark as "x" (cross-out), "tick", "line" or "scribble". The PDF "content" of an ink annotation
    # AJ173: is only a weak hint (often a single recognised character), so geometry decides; "x" content is accepted as extra support.
    pts = np.array([p for s in strokes for p in s], dtype=np.float32)
    if len(pts) < 2:
        return "scribble"
    w, h = np.ptp(pts[:, 0]) + 1e-3, np.ptp(pts[:, 1]) + 1e-3
    diag = float(np.hypot(w, h))
    segs = [(s[i], s[i + 1], si, i) for si, s in enumerate(strokes) for i in range(len(s) - 1)]
    crossings = sum(1 for a in range(len(segs)) for b in range(a + 1, len(segs))
                    if (segs[a][2] != segs[b][2] or abs(segs[a][3] - segs[b][3]) > 1)
                    and _seg_cross(segs[a][0], segs[a][1], segs[b][0], segs[b][1]))
    c = content.strip().lower()
    handwritten_char = c.isalnum() and c != "x"  # AJ174: a recognised digit/letter such as "4" has crossing strokes too, but it is NOT a cross-out.
    if not handwritten_char and ((crossings >= 1 and diag < 220 and 0.25 <= w / h <= 4) or (c == "x" and diag < 220)):
        return "x"
    if len(strokes) == 1:
        ap = cv2.approxPolyDP(pts.reshape(-1, 1, 2), 0.15 * diag, False).reshape(-1, 2)
        if len(ap) == 2:
            return "line"
        if len(ap) == 3 and diag < 150:
            a, b, c = ap[0] - ap[1], ap[2] - ap[1], None
            cosang = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-6))
            if cosang > -0.3:  # AJ175: sharp bend (< ~110 degrees) at the middle corner = a tick / check mark.
                return "tick"
    return "scribble"
