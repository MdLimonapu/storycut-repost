"""The post gallery lists finished shorts and caches a poster frame."""

import json
import subprocess
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import app
from app.storage import new_id


def _plant(root, project_id: str, title: str, stamp: str, posts: list | None = None) -> None:
    folder = root / project_id / "renders"
    folder.mkdir(parents=True)
    video = folder / "short-0.mp4"
    subprocess.check_call(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=72x128:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-shortest",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ]
    )
    (root / project_id / "project.json").write_text(
        json.dumps(
            {
                "id": project_id,
                "title": title,
                "updatedAt": stamp,
                "source": {"filename": f"{title}.mp4"},
                "shorts": [
                    {
                        "text": title,
                        "hook": "Stop scrolling",
                        "duration": 2,
                        "posts": posts or [],
                    }
                ],
            }
        )
    )


def test_gallery_orders_shorts_and_caches_a_poster(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_PASSWORD", "")
    root = tmp_path / "data" / "projects"
    now = datetime.now(timezone.utc)
    older = new_id()
    newer = new_id()
    posted = new_id()
    _plant(root, older, "Older", (now - timedelta(hours=3)).isoformat())
    _plant(root, newer, "Newer", now.isoformat())
    _plant(
        root,
        posted,
        "Posted",
        (now - timedelta(hours=1)).isoformat(),
        posts=[{"platform": "youtube", "state": "done", "url": "https://youtube.com/shorts/abc"}],
    )
    with TestClient(app) as client:
        locked = client.get("/api/gallery")
        body = locked.json()
        assert body["count"] == 3
        assert [item["title"] for item in body["shorts"]] == ["Newer", "Posted", "Older"]
        assert body["shorts"][0]["status"] == "NEW"
        assert body["shorts"][0]["caption"] == "Stop scrolling"
        assert body["shorts"][0]["sourceName"] == "Newer.mp4"
        assert body["shorts"][1]["status"] == "POSTED"
        poster = client.get(f"/api/projects/{newer}/renders/shorts/0/poster")
        assert poster.status_code == 200
        assert poster.content[:2] == b"\xff\xd8"
        cached = (root / newer / "renders" / "short-0.jpg").stat().st_mtime_ns
        again = client.get(f"/api/projects/{newer}/renders/shorts/0/poster")
        assert again.status_code == 200
        assert (root / newer / "renders" / "short-0.jpg").stat().st_mtime_ns == cached


def test_gallery_requires_login(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "gate"))
    monkeypatch.setenv("APP_PASSWORD", "cabin-key")
    with TestClient(app) as client:
        assert client.get("/api/gallery").status_code == 401
