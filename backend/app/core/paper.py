"""Paper size of a page (21 December 2026): its width x height as shown (after /Rotate and the CropBox, i.e. PyMuPDF's
page.rect) in mm, cm, in or pt, and the standard sizes it matches: ISO (A0-A10, B0-B10), ANSI (A-E) and ARCH (A-E, E1-E3).

A size matches a standard when both sides are within the ISO 216 tolerances (up to 150 mm: 1.5 mm; up to 600 mm: 2 mm;
above: 3 mm), in either orientation. Anything else is "Custom Size (Random Size)": a size is never given a standard it
does not have.

    python paper.py    (runs the self-check)"""

MM = 72 / 25.4   # PDF points per millimetre
CUSTOM = "Custom Size / Random Size"   # as the user wrote it inside the label: "500 × 700 mm (Custom Size / Random Size)"
SYSTEMS = ("ISO", "ANSI", "ARCH")
# unit: (points per unit, decimals shown, name)
UNITS = {"mm": (MM, 0, "mm"), "cm": (MM * 10, 1, "cm"), "in": (72.0, 2, "in"), "pt": (1.0, 0, "pt")}

_ISO_A = [(841, 1189), (594, 841), (420, 594), (297, 420), (210, 297), (148, 210), (105, 148), (74, 105), (52, 74), (37, 52), (26, 37)]
_ISO_B = [(1000, 1414), (707, 1000), (500, 707), (353, 500), (250, 353), (176, 250), (125, 176), (88, 125), (62, 88), (44, 62), (31, 44)]
# name, short side, long side, in millimetres (ANSI and ARCH are defined in inches: x 25.4)
STANDARDS = {
    "ISO": [(f"ISO A{i}", *s) for i, s in enumerate(_ISO_A)] + [(f"ISO B{i}", *s) for i, s in enumerate(_ISO_B)],
    "ANSI": [(name, a * 25.4, b * 25.4) for name, a, b in (
        ("ANSI A / Letter", 8.5, 11), ("ANSI B / Tabloid", 11, 17), ("ANSI C", 17, 22), ("ANSI D", 22, 34), ("ANSI E", 34, 44))],
    "ARCH": [(name, a * 25.4, b * 25.4) for name, a, b in (
        ("ARCH A", 9, 12), ("ARCH B", 12, 18), ("ARCH C", 18, 24), ("ARCH D", 24, 36), ("ARCH E", 36, 48),
        ("ARCH E1", 30, 42), ("ARCH E2", 26, 38), ("ARCH E3", 27, 39))],
}


def _tolerance(mm):
    return 1.5 if mm <= 150 else 2.0 if mm <= 600 else 3.0


def standards(width, height):
    """{system: [matching names]} for a page of width x height points (the orientation does not matter)."""
    short, long = sorted((width / MM, height / MM))
    return {system: [name for name, a, b in sizes if abs(short - a) <= _tolerance(a) and abs(long - b) <= _tolerance(b)]
            for system, sizes in STANDARDS.items()}


def classify(width, height, system="ISO"):
    """The page's standard name(s) in the chosen system ("ISO A4"; several joined with " / "). A size that is not one of
    that system's but is one of another's gets the other's name (an ANSI B sheet stays "ANSI B / Tabloid" while ISO is
    chosen: never a wrong ISO name, never "custom" for a real standard). No match anywhere: CUSTOM."""
    found = standards(width, height)
    for name in [system] + [s for s in SYSTEMS if s != system]:
        if found.get(name):
            return " / ".join(found[name])
    return CUSTOM


def number(value, decimals):
    text = f"{value:.{decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def dimensions(width, height, unit="mm"):
    """"210 × 297 mm": width x height as the page is shown, in `unit`."""
    per, decimals, name = UNITS.get(unit, UNITS["mm"])
    return f"{number(width / per, decimals)} × {number(height / per, decimals)} {name}"


def orientation(width, height):
    return "square" if abs(width - height) < 0.5 else "landscape" if width > height else "portrait"


def label(width, height, unit="mm", system="ISO"):
    """"210 × 297 mm (ISO A4)", "17 × 11 in (ANSI B / Tabloid)", "500 × 700 mm (Custom Size / Random Size)"."""
    return f"{dimensions(width, height, unit)} ({classify(width, height, system)})"


if __name__ == "__main__":
    pt = lambda w, h: (w * MM, h * MM)            # mm -> points
    inch = lambda w, h: (w * 72, h * 72)          # in -> points
    assert label(*pt(210, 297)) == "210 × 297 mm (ISO A4)", label(*pt(210, 297))
    assert label(*pt(297, 420)) == "297 × 420 mm (ISO A3)"
    assert label(*inch(17, 11), "in", "ANSI") == "17 × 11 in (ANSI B / Tabloid)", label(*inch(17, 11), "in", "ANSI")
    assert label(*inch(24, 36), "mm", "ARCH") == "610 × 914 mm (ARCH D)", label(*inch(24, 36), "mm", "ARCH")
    assert label(*pt(500, 700)) == "500 × 700 mm (Custom Size / Random Size)"       # near ISO B2 (500 x 707): not B2
    assert classify(*pt(420, 297)) == "ISO A3"                                      # landscape: same standard
    assert dimensions(*pt(420, 297)) == "420 × 297 mm" and orientation(*pt(420, 297)) == "landscape"
    assert classify(595, 842) == "ISO A4" and classify(842, 595) == "ISO A4"         # the usual PDF points for A4
    assert classify(*pt(211.5, 298.5)) == "ISO A4" and classify(*pt(214, 297)) == CUSTOM   # 1.5 mm in, 4 mm out
    assert classify(612, 792, "ISO") == "ANSI A / Letter"                           # not ISO: its own standard, not A4
    assert classify(612, 1008) == CUSTOM                                            # US Legal is no ISO / ANSI / ARCH size
    assert classify(*inch(30, 42), "ANSI") == "ARCH E1" and classify(*inch(34, 44), "ARCH") == "ANSI E"
    assert classify(*inch(36, 48)) == "ARCH E" and classify(1224, 792) == "ANSI B / Tabloid"
    assert dimensions(*inch(17, 11), "cm") == "43.2 × 27.9 cm" and dimensions(1224, 792, "pt") == "1224 × 792 pt"
    assert dimensions(*inch(8.5, 11), "in") == "8.5 × 11 in" and dimensions(*pt(841, 1189), "in") == "33.11 × 46.81 in"
    clashes = [(s, n) for s in SYSTEMS for n, a, b in STANDARDS[s] if sum(map(len, standards(a * MM, b * MM).values())) != 1]
    assert not clashes, clashes                                                     # every standard size matches only itself
    print("paper.py self-check passed")
