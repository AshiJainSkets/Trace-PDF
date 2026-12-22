# AJ#: Exercise the Overlay Pages API on actual PDFs and verify revision-coordinate alignment.
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.main import app
from .helpers import make_marked, make_updated


def test_overlay_job_aligns_clean_sheets_and_is_separate_from_markup(tmp_path):
    earlier = tmp_path / "earlier.pdf"
    revised = tmp_path / "revised.pdf"
    make_marked(earlier)
    make_updated(revised, dx=14, dy=-9)

    with TestClient(app) as client:
        response = client.post("/api/overlay/jobs", files={
            "earlier": ("earlier.pdf", earlier.read_bytes(), "application/pdf"),
            "revised": ("revised.pdf", revised.read_bytes(), "application/pdf"),
        })
        assert response.status_code == 202
        job_id = response.json()["job_id"]
        base = f"/api/overlay/jobs/{job_id}"

        job = client.get(base).json()
        assert job["state"] == "done", job["message"]
        assert job["earlier_pages"][0]["drawing_number"] == "ABC-DEF-GHI-JKL-001"
        assert job["matches"][0]["revised_page"] == 0
        assert job["unmatched_earlier"] == job["unmatched_revised"] == []
        assert "earlier_path" not in job
        assert client.get(f"/api/jobs/{job_id}").status_code == 404
        assert client.get(base + "/layers/revised/1.png").status_code == 404

        image = client.get(base + "/layers/earlier/0.png")
        assert image.headers["content-type"] == "image/png"
        assert image.content.startswith(b"\x89PNG\r\n\x1a\n")
        detail = base + "/detail/earlier/0.png"
        region = {"left": 40, "top": 50, "right": 160, "bottom": 120, "scale": 8}
        crop = client.get(detail, params=region)
        assert crop.status_code == 200
        assert pymupdf.Pixmap(crop.content).width == 960
        assert pymupdf.Pixmap(crop.content).height == 560
        assert client.get(detail, params={**region, "left": -1}).status_code == 422
        assert client.get(detail, params={**region, "right": 800, "scale": 24}).status_code == 422
        alignment = client.get(base + "/alignment/0/0").json()
        assert alignment["ok"]
        assert alignment["matrix"][0][2] == pytest.approx(14, abs=4)
        assert alignment["matrix"][1][2] == pytest.approx(-9, abs=4)


def test_overlay_upload_names_the_invalid_revision():
    with TestClient(app) as client:
        response = client.post("/api/overlay/jobs", files={
            "earlier": ("invalid.pdf", b"invalid PDF", "application/pdf"),
            "revised": ("unused.pdf", b"unused", "application/pdf"),
        })
    assert response.status_code == 400
    assert "Earlier PDF" in response.json()["detail"]


def test_overlay_matches_reordered_pages_and_allows_an_unmatched_sheet(tmp_path):
    def make_revision(path, sheets):
        with pymupdf.open() as doc:
            for index in sheets:
                page = doc.new_page(width=600, height=400)
                if index is not None:
                    page.draw_rect(pymupdf.Rect(30 + index * 110, 40, 110 + index * 110, 260))
                    page.insert_text((40, 360), f"DOC-REV-TEST-SHEET-{index:03}")
            doc.save(str(path))

    earlier = tmp_path / "two-sheets.pdf"
    revised = tmp_path / "reordered-with-a-blank.pdf"
    make_revision(earlier, [1, 2])
    make_revision(revised, [2, 1, None])

    with TestClient(app) as client:
        response = client.post("/api/overlay/jobs", files={
            "earlier": (earlier.name, earlier.read_bytes(), "application/pdf"),
            "revised": (revised.name, revised.read_bytes(), "application/pdf"),
        })
        assert response.status_code == 202
        base = "/api/overlay/jobs/" + response.json()["job_id"]
        job = client.get(base).json()
        assert job["state"] == "done", job["message"]
        assert [(p["earlier_page"], p["revised_page"]) for p in job["matches"]] == [(0, 1), (1, 0)]
        assert job["unmatched_revised"] == [2]
        assert client.get(base + "/layers/revised/2.png").status_code == 200
        manual = client.get(base + "/alignment/0/2")
        assert manual.status_code == 200
        assert not manual.json()["ok"]


def test_overlay_detail_renders_at_the_screen_scale(tmp_path):
    # The viewers ask for the visible area at exactly the screen's pixels per point (2.54 at 254 %), with the box snapped
    # to whole pixels of that scale, so the picture covers exactly the box and is copied 1:1 onto the screen.
    from app.core import overlay
    path = tmp_path / "sheet.pdf"
    make_marked(path)
    with pymupdf.open(path) as doc:
        info = {"page": 0, "width": doc[0].rect.width, "height": doc[0].rect.height}
    scale = 2.54
    png = overlay.detail_png(path, info, (100 / scale, 127 / scale, 405 / scale, 381 / scale), scale)
    assert (pymupdf.Pixmap(png).width, pymupdf.Pixmap(png).height) == (305, 254)
    for bad in (0, 25):
        with pytest.raises(ValueError):
            overlay.detail_png(path, info, (10, 10, 50, 50), bad)


def test_overlay_pages_chosen_by_hand_pair_in_order_without_reading_text(tmp_path):
    from app.core import overlay
    earlier, revised = tmp_path / "earlier.pdf", tmp_path / "revised.pdf"
    for path, count in ((earlier, 3), (revised, 5)):
        with pymupdf.open() as doc:
            for _ in range(count):
                doc.new_page(width=600, height=400)
            doc.save(str(path))
    result = overlay._chosen_pairs(str(earlier), str(revised), [2, 0], [4, 1])
    assert [(m["earlier_page"], m["revised_page"]) for m in result["matches"]] == [(2, 4), (0, 1)]
    assert len(result["earlier_pages"]) == 3 and len(result["revised_pages"]) == 5
    assert result["revised_pages"][4] == {"page": 4, "width": 600, "height": 400, "drawing_number": "", "title": ""}
    with pytest.raises(ValueError, match="page 6 is not in the revised PDF"):
        overlay._chosen_pairs(str(earlier), str(revised), [0], [5])
    with pytest.raises(ValueError, match="same number of pages"):
        overlay._chosen_pairs(str(earlier), str(revised), [0, 1], [1])
