"""Dynamic Fill, 15 December 2026 (evening): label letters are not walls, stamps go to the middle, a unit is not a name."""
import numpy as np

from app.core import aec


def test_clear_text_clears_letters_but_not_a_wall_through_the_word():
    gray = np.full((100, 200), 255, np.uint8)
    gray[40:50, 60:70] = 0          # a letter inside the word box
    gray[53, 0:200] = 0             # a wall line running through the word box (not touching the letter) and beyond
    gray[80:90, 150:160] = 0        # ink outside any word: a column, stays
    out = aec._clear_text(gray, 1.0, [[55, 35, 100, 55]])
    assert out[42, 62] == 255
    assert out[53, 10] == 0 and out[53, 64] == 0 and out[53, 190] == 0 and out[85, 155] == 0
    assert aec._clear_text(gray, 1.0, None) is gray


def test_letter_blob_is_cleared():
    gray = np.full((100, 200), 255, np.uint8)
    gray[40:50, 60:70] = 0
    assert aec._clear_text(gray, 1.0, [[55, 35, 100, 55]])[44, 64] == 255


def test_label_point_is_near_the_middle_where_the_block_fits():
    room = [(0, 0), (400, 0), (400, 200), (0, 200)]
    desk = [(180, 60), (220, 60), (220, 100), (180, 100)]
    x, y = aec.label_point(room, [desk])
    assert not (180 <= x <= 220 and 60 <= y <= 100)
    assert abs(x - 200) < 70 and abs(y - 100) < 70   # the roomiest spot would be far off in a corner


def test_a_bare_unit_is_not_a_room_name():
    for unit in ("m2", "m²", "M2", "sf", "ft²"):
        assert aec.UNIT_ONLY_RE.match(unit)
    assert not aec.UNIT_ONLY_RE.match("OFFICE 2")
