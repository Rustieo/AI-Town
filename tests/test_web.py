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
    assert '<html lang="zh-CN">' in response.text
    assets = re.findall(r'(?:src|href)="(/static/[^"]+)"', response.text)
    assert len(assets) >= 3
    for asset in [*assets, "/static/map.js", "/static/model.mjs", "/static/motion.mjs"]:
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
