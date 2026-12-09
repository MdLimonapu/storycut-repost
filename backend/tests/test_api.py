"""HTTP checks: password gate, job validation, and a shorts zip."""

import json
from datetime import datetime, timezone
from urllib.parse import unquote

from fastapi.testclient import TestClient

from app.main import app
from app.storage import new_id


def test_password_gate(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "gate"))
    monkeypatch.setenv("APP_PASSWORD", "cabin-key")
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["passwordRequired"] is True
        assert "openshorts" in health
        assert client.get("/api/projects").status_code == 401
        assert client.post("/api/login", json={"password": "nope"}).status_code == 401
        assert client.post("/api/login", json={"password": "cabin-key"}).status_code == 200
        assert client.get("/api/projects").status_code == 200
        refused = client.post("/api/jobs", json={"youtubeUrl": "https://example.com/watch?v=1"})
        assert refused.status_code == 400
        too_many = client.post(
            "/api/jobs",
            json={"youtubeUrl": "https://www.youtube.com/watch?v=abc", "maxShorts": 40},
        )
        assert too_many.status_code == 400


def test_shorts_zip_uses_title_names(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "zip"))
    monkeypatch.setenv("APP_PASSWORD", "")
    project_id = new_id()
    folder = tmp_path / "zip" / "projects" / project_id
    renders = folder / "renders"
    renders.mkdir(parents=True)
    (renders / "short-0.mp4").write_bytes(b"one")
    (renders / "short-1.mp4").write_bytes(b"two")
    (folder / "project.json").write_text(
        json.dumps(
            {
                "id": project_id,
                "title": 'Cabin: "notes"',
                "shorts": [{"id": "a"}, {"id": "b"}],
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
        )
    )
    with TestClient(app) as client:
        home = client.get("/api/home").json()["items"]
        ready = next(item for item in home if item["id"] == project_id)
        assert ready["state"] == "ready"
        assert len(ready["shorts"]) == 2
        assert ready["deletesInHours"] is not None
        packed = client.get(f"/api/projects/{project_id}/renders/shorts.zip")
        assert packed.status_code == 200
        assert "shorts.zip" in packed.headers["content-disposition"]
        inline = client.get(f"/api/projects/{project_id}/renders/shorts/0")
        assert inline.status_code == 200
        assert "attachment" not in (inline.headers.get("content-disposition") or "").lower()
        single = client.get(f"/api/projects/{project_id}/renders/shorts/0?download=1")
        assert single.status_code == 200
        disposition = unquote(single.headers["content-disposition"])
        assert "Cabin notes - short 1.mp4" in disposition
