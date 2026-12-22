# AJ#: Exercise real PDF rendering, all takeoff quantities, sheet calibration and persistence.
import uuid
import pymupdf
from fastapi.testclient import TestClient
import pytest

from app.main import app


def _document():
    with pymupdf.open() as doc:
        for index in range(2):
            page = doc.new_page(width=800, height=600)
            page.draw_rect(pymupdf.Rect(50, 50, 450, 350))
            page.insert_text((50, 450), f"Test sheet {index + 1}")
        doc[1].set_rotation(90)
        return doc.tobytes()


def _measurement(kind, points, **options):
    return {"id": kind, "name": kind, "page": 0, "kind": kind, "points": points,
            "scale_id": None if kind == "count" else "plan", **options}


def test_takeoff_quantities_render_and_restore_saved_drawing():
    with TestClient(app) as client:
        response = client.post("/api/takeoff/jobs", files={"drawing": ("plan.pdf", _document(), "application/pdf")})
        assert response.status_code == 201, response.text
        job = response.json()
        assert [(p["width"], p["height"]) for p in job["pages"]] == [(800, 600), (600, 800)]
        base = "/api/takeoff/jobs/" + job["id"]
        assert client.get("/api/jobs/" + job["id"]).status_code == 404
        assert client.get("/api/overlay/jobs/" + job["id"]).status_code == 404
        thumbnail = client.get(base + "/pages/1.png?thumbnail=true")
        thumb_image = pymupdf.Pixmap(thumbnail.content)
        assert thumb_image.height == 190 and thumb_image.width < 190
        assert client.get(base + "/pages/2.png").status_code == 404
        detail = client.get(base + "/detail/1.png", params=dict(left=10, top=10, right=110, bottom=90, scale=4))
        assert pymupdf.Pixmap(detail.content).width == 400

        points = [[50, 50], [450, 50], [450, 350], [50, 350]]
        scale = dict(id="plan", name="Main plan", page=0, points=points[:2], distance=8000, unit="mm")
        second_scale = dict(scale, id="detail", name="Detail", distance=4, unit="m")
        data = {
            "revision": 0,
            "scales": [scale, second_scale],
            "items": [_measurement("length", points[:3]), _measurement("area", points),
                      _measurement("perimeter", points), _measurement("volume", points, depth=150, depth_unit="mm"),
                      _measurement("count", points[:3])],
        }
        data["items"].append(dict(_measurement("length",points[:2]), id="detail-length", scale_id="detail"))
        saved = client.put(base, json=data)
        assert saved.status_code == 200, saved.text
        assert {r["id"]: r["value"] for r in saved.json()["items"]} == pytest.approx(
            {"length": 14, "area": 48, "perimeter": 28, "volume": 7.2, "count": 3, "detail-length": 4}
        )
        assert client.get(base).json() == saved.json()
        assert client.put(base, json=data).status_code == 409


def test_takeoff_validates_units_geometry_and_page_scale():
    with TestClient(app) as client:
        job = client.post("/api/takeoff/jobs", files={"drawing": ("plan.pdf", _document(), "application/pdf")}).json()
        base = "/api/takeoff/jobs/" + job["id"]
        scale = dict(id="plan", name="Main plan", page=0, points=[[10, 10], [110, 10]], distance=10, unit="ft")
        count = _measurement("count", [[20, 20]])
        assert client.put(base, json=dict(revision=0, scales=[], items=[count])).status_code == 200

        bad = [
            _measurement("area", [[10, 10], [110, 110], [110, 10], [10, 110]]),
            _measurement("volume", [[10, 10], [110, 10], [110, 110]]),
            dict(_measurement("length", [[10, 10], [110, 10]]), page=1),
            _measurement("length", [[10, 10], [900, 10]]),
        ]
        for item in bad:
            result = client.put(base, json=dict(revision=1, scales=[scale], items=[item]))
            assert result.status_code == 422, result.text
        assert client.get(base).json()["revision"] == 1
        good = client.put(base, json=dict(revision=1, scales=[scale], items=[_measurement("length",[[10,10],[110,10]])]))
        assert good.json()["items"][0]["value"] == pytest.approx(3.048)


def test_drawing_ribbon_units_regions_and_vector_snap():
    with TestClient(app) as client:
        upload = client.post("/api/takeoff/jobs", files={"drawing": ("plan.pdf", _document(), "application/pdf")})
        assert upload.status_code == 201
        base = "/api/takeoff/jobs/" + upload.json()["id"]
        points = {(x, y): mask for x, y, mask in client.get(base + "/snap/0").json()}
        assert points[(50, 50)] & 1 and points[(50, 50)] & 16
        assert points[(250, 50)] & 2 and points[(250, 200)] & 4
        rotated = {(x, y) for x, y, mask in client.get(base + "/snap/1").json() if mask & 1}
        assert (550, 50) in rotated
        scale = dict(id="plan", name="Detail", page=0, points=[[50,50],[450,50]], distance=8,
                     unit="m", region=[[45,45],[460,360]])
        shapes = [
            _measurement("dimension", [[50,50],[450,50]]),
            _measurement("angular", [[50,50],[450,50],[450,350]]),
            _measurement("radius", [[50,50],[250,50]]),
            _measurement("diameter", [[50,50],[450,50]]),
            _measurement("coordinate", [[100,100]]),
            _measurement("leader", [[200,100],[250,100],[300,150]]),
            _measurement("cloud", [[50,50],[450,350]]),
        ]
        response = client.put(base, json=dict(revision=0, scales=[scale], items=shapes))
        assert response.status_code == 200, response.text
        result = {item["kind"]:(item["value"], item["unit"]) for item in response.json()["items"]}
        assert result == {"dimension":(8,"m"), "angular":(90,"°"), "radius":(4,"m"), "diameter":(8,"m"),
                          "coordinate":(0,"pt"), "leader":(0,""), "cloud":(0,"")}
        shapes[0]["points"][0] = [10,10]
        assert client.put(base, json=dict(revision=1, scales=[scale], items=shapes)).status_code == 422
        assert client.get(base).json()["revision"] == 1


def test_shared_drawing_keeps_source_and_saved_items_separate(tmp_path):
    from app import db

    path = tmp_path / "source.pdf"
    original = _document()
    path.write_bytes(original)
    pages = [{"page":0,"width":800,"height":600}, {"page":1,"width":600,"height":800}]
    with TestClient(app) as client:
        for kind, side in [(None,"marked"),("overlay","revised")]:
            source_id = f"ribbon-test-{side}-{uuid.uuid4().hex[:8]}"  # unique: the derived drawing job persists in storage
            source = {"id":source_id, "state":"done", "tool":kind, f"{side}_path":str(path),
                      f"{side}_name":path.name, f"{side}_{'pages' if kind else 'info'}":pages}
            db.save_job(source_id,source)
            loader = f"/api/takeoff/jobs/source/{source_id}/{side}"
            first = client.post(loader)
            assert first.status_code == 200, first.text
            base = "/api/takeoff/jobs/" + first.json()["id"]
            saved = client.put(base, json=dict(revision=0, scales=[], items=[_measurement("count",[[50,50]])]))
            assert saved.status_code == 200, saved.text
            assert client.post(loader).json() == saved.json()
            assert client.get(base + "/pages/1.png").status_code == 200
            assert client.post(f"/api/takeoff/jobs/source/{source_id}/{'marked' if kind else 'earlier'}").status_code == 404
            assert db.get_job(source_id) == source
        assert path.read_bytes() == original


def test_review_workspace_presets_styles_intersections_and_exports():
    with TestClient(app) as client:
        upload = client.post("/api/takeoff/jobs", files={"drawing": ("plan.pdf", _document(), "application/pdf")})
        job = upload.json()
        assert job["user"]
        base = "/api/takeoff/jobs/" + job["id"]
        # A 1/4" = 1'-0" sheet is 48 real inches per paper inch; 72 PDF points are one paper inch.
        quarter = dict(id="quarter", name='1/4" = 1\'-0"', page=0, ratio=48)
        metric = dict(id="hundred", name="1:100", page=0, ratio=100)
        styled = dict(_measurement("polylength", [[0, 0], [72, 0], [72, 72]]), scale_id="quarter",
                      style={"color": "#ff0000", "width": 2, "opacity": .5}, status="In Review",
                      author="A. Reviewer", comment="Check skirting", created=1_700_000_000)
        cloud = dict(_measurement("highlight", [[10, 10], [60, 40]]), scale_id=None, status="Resolved")
        side = dict(_measurement("length", [[0, 0], [72, 0]]), id="metric", scale_id="hundred")
        saved = client.put(base, json=dict(revision=0, scales=[quarter, metric], items=[styled, cloud, side]))
        assert saved.status_code == 200, saved.text
        values = {item["id"]: item for item in saved.json()["items"]}
        assert values["polylength"]["value"] == pytest.approx(2 * 48 * .0254)
        assert values["metric"]["value"] == pytest.approx(2.54)
        assert values["polylength"]["style"]["color"] == "#ff0000" and values["highlight"]["status"] == "Resolved"

        bad_style = dict(styled, style={"color": "red"})
        assert client.put(base, json=dict(revision=1, scales=[quarter], items=[bad_style])).status_code == 422
        assert client.put(base, json=dict(revision=1, scales=[dict(quarter, ratio=None)], items=[])).status_code == 422

        csv = client.get(base + "/export.csv", params={"units": "imperial"})
        assert csv.status_code == 200 and csv.content.startswith(b"\xef\xbb\xbf")
        text = csv.content.decode("utf-8-sig")
        assert "Check skirting" in text and "In Review" in text and ",8.0,ft," in text
        xlsx = client.get(base + "/export.xlsx", params={"units": "metric-mm"})
        from openpyxl import load_workbook
        import io
        book = load_workbook(io.BytesIO(xlsx.content))
        assert book["Markups"]["E2"].value == pytest.approx(2438.4) and book["Markups"]["F2"].value == "mm"
        assert book["Totals"].max_row == 3
        assert client.get(base + "/export.csv", params={"units": "parsecs"}).status_code == 422

        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=400)
            page.draw_line((50, 100), (350, 100))
            page.draw_line((200, 20), (200, 380))
            crossing = client.post("/api/takeoff/jobs", files={"drawing": ("x.pdf", doc.tobytes(), "application/pdf")})
        snap = client.get("/api/takeoff/jobs/" + crossing.json()["id"] + "/snap/0").json()
        assert any(x == 200 and y == 100 and mask & 32 for x, y, mask in snap)
