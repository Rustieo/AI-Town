"""The built-in browser client must ship with the API, including installed wheels."""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from ai_town.api import create_app
from ai_town.settings import Settings


def test_browser_entry_point_and_local_assets(tmp_path):
    client = TestClient(create_app(Settings(database=str(tmp_path / "web.db"))))
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"
    assert '<html lang="zh-CN">' in response.text
    assets = re.findall(r'(?:src|href)="(/static/[^"]+)"', response.text)
    assert len(assets) >= 3
    for asset in [
        *assets,
        "/static/map.js",
        "/static/model.mjs",
        "/static/motion.mjs",
        "/static/memory.mjs",
    ]:
        result = client.get(asset)
        assert result.status_code == 200, asset
        if asset.endswith((".js", ".mjs")):
            assert "javascript" in result.headers["content-type"]
    assert client.get("/static/not-found.js").status_code == 404
    assert client.get("/health").json()["status"] == "ok"
    assert "/runs" in client.get("/openapi.json").json()["paths"]
    # Opening the UI must not silently create or advance an experiment.
    assert client.get("/runs").json() == []


def test_browser_lifecycle_retains_historical_state(tmp_path):
    client = TestClient(create_app(Settings(database=str(tmp_path / "town.db"))))
    run = client.post(
        "/runs",
        json={"name": "像素小镇测试", "strategy": "rules", "weeks": 8, "decision_interval": 1},
    ).json()
    prefix = f"/runs/{run['id']}"
    assert client.get("/runs").json()[0]["name"] == "像素小镇测试"
    assert client.post(f"{prefix}/step", json={"steps": 3}).status_code == 200
    first_snapshot = client.get(f"{prefix}/state?week=1").json()
    client.post(f"{prefix}/pause")
    assert client.post(f"{prefix}/step", json={"steps": 1}).status_code == 409
    client.post(f"{prefix}/resume")
    client.post(f"{prefix}/step", json={"steps": 5})
    latest = client.get(f"{prefix}/state").json()
    assert latest["week"] == 8
    assert client.get(f"{prefix}/state?week=1").json() == first_snapshot
    assert client.get(f"{prefix}/state?week=0").json()["products"] == {}
    first_page = client.get(f"{prefix}/events?limit=3").json()
    second_page = client.get(f"{prefix}/events?after={first_page[-1]['sequence']}").json()
    assert second_page[0]["sequence"] > first_page[-1]["sequence"]
    assert client.get(f"{prefix}/export").json()["state"] == latest


def test_packaged_web_files_exist():
    from ai_town import api

    root = Path(api.__file__).parent / "web"
    assert {"index.html", "styles.css", "app.js", "map.js", "model.mjs", "favicon.svg"} <= {
        p.name for p in root.iterdir()
    }


def test_imported_town_assets_and_animation_frames_are_self_contained(tmp_path):
    """The transplanted map must work offline, with no missing or out-of-bounds sprites."""
    import struct

    client = TestClient(create_app(Settings(database=str(tmp_path / "assets.db"))))
    base = "/static/assets/ai-town/"
    data = client.get(base + "town.json").json()

    def png_size(name):
        response = client.get(base + name)
        assert response.status_code == 200, name
        assert response.content[:8] == b"\x89PNG\r\n\x1a\n"
        return struct.unpack(">II", response.content[16:24])

    width, height = png_size("gentle-obj.png")
    size = data["tileSize"]
    assert data["columns"] == width // size
    columns, rows = len(data["layers"][0]), len(data["layers"][0][0])
    for layer in data["layers"]:
        assert len(layer) == columns
        for column in layer:
            assert len(column) == rows
            assert all(-1 <= tile < (width // size) * (height // size) for tile in column)
    assert png_size("32x32folk.png") == (384, 256)
    for sheet in data["sheets"].values():
        width, height = png_size(sheet["image"])
        assert sheet["frames"]
        for frame in sheet["frames"]:
            assert 0 <= frame["x"] < frame["x"] + frame["w"] <= width
            assert 0 <= frame["y"] < frame["y"] + frame["h"] <= height
    for sprite in data["animations"]:
        assert sprite["sheet"] in data["sheets"]
    for name in ["background.webp", "frame.svg", "upheaval_pro.ttf", "LICENSE", "NOTICE.txt"]:
        assert client.get(base + name).status_code == 200, name
    assert client.get("/static/camera.mjs").status_code == 200


def test_journal_pages_committed_company_and_forum_inputs(tmp_path):
    client = TestClient(create_app(Settings(database=str(tmp_path / "journal.db"))))
    assert client.get("/journal").status_code == 200
    assert client.get("/runs").json() == []
    run = client.post(
        "/runs",
        json={
            "weeks": 3,
            "strategy": "rules",
            "organizations": [{"company_id": "A"}],
            "forum": {"enabled": True, "interval_weeks": 2},
        },
    ).json()
    url = f"/runs/{run['id']}"
    assert client.get(url + "/journal?company=A").json()["events"] == []
    assert client.post(url + "/step", json={"steps": 3}).is_success
    params = {"company": "A", "week": 2, "limit": 1}
    steps = []
    while True:
        page = client.get(url + "/journal", params=params).json()
        assert page["latest_week"] == 3
        steps.extend(page["events"])
        if page["next_after"] is None:
            break
        assert page["next_after"] > params.get("after", 0)
        params["after"] = page["next_after"]
    assert any(s["role"] == "A:ceo" for s in steps)
    for step in steps:
        assert step["week"] == step["view"]["week"] == 2
        assert step["view"]["company"]["id"] == "A"
        assert "rule_draws" not in step["view"]
        assert step["messages"] is None
        if step["role"] == "engineering":
            assert "cash" not in step["view"]["company"]
    single = client.get(url + "/journal?company=B&week=2").json()["events"]
    assert any(s["role"] == "B:agent" for s in single)
    assert all(s["view"]["company"]["id"] == "B" for s in single)
    assert client.get(url + "/journal?company=unknown").status_code == 404


def test_older_role_record_without_view_and_model_review():
    from ai_town.journal import journal_step

    old = {"week": 4, "kind": "role_call", "data": {"role": "ceo", "output": {"reason": "通过"}}}
    assert journal_step(old, {})["view"] is None
    review = {
        "week": 26,
        "kind": "product_memory_reflected",
        "data": {
            "observation": {"week": 26, "memories": []},
            "lessons": [],
            "audit": {"model": "m", "source_check_failed": True, "model_request": "older"},
        },
    }
    step = journal_step(review, {})
    assert step["source_check_failed"] and step["output"] == []
    assert step["messages"] is None
