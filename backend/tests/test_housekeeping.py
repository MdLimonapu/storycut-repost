"""File-handle cleanup, 48-hour deletion, reset, and silence-based cuts."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.media import run_ffmpeg
from app.retention import cleanup_expired, deletes_in_hours


def _fd_count() -> int:
    return len(list(Path("/proc/self/fd").iterdir()))


def test_ffmpeg_runs_do_not_leak_log_fds(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    before = _fd_count()
    for _ in range(12):
        run_ffmpeg(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=16x16:d=0.05",
                "-f",
                "null",
                "-",
            ]
        )
    assert _fd_count() <= before + 3


def test_cleanup_skips_a_project_with_a_running_job(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    root = tmp_path
    old = (datetime.now(timezone.utc) - timedelta(hours=72)).isoformat()
    busy = root / "projects" / "busy"
    stale = root / "projects" / "stale"
    busy.mkdir(parents=True)
    stale.mkdir(parents=True)
    (busy / "project.json").write_text('{"id":"busy","updatedAt":"%s"}' % old)
    (stale / "project.json").write_text('{"id":"stale","updatedAt":"%s"}' % old)
    jobs = root / "jobs"
    jobs.mkdir()
    (jobs / "run.json").write_text('{"id":"run","status":"running","projectId":"busy","createdAt":"%s"}' % old)
    (jobs / "done.json").write_text('{"id":"done","status":"done","projectId":"stale","createdAt":"%s"}' % old)
    removed = cleanup_expired()
    assert (busy / "project.json").exists()
    assert not stale.exists()
    assert not (jobs / "done.json").exists()
    assert (jobs / "run.json").exists()
    assert removed >= 2
    assert deletes_in_hours(datetime.now(timezone.utc).isoformat()) == 48


def test_reset_and_off_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "reset"))
    monkeypatch.setenv("APP_PASSWORD", "")
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        refused = client.post("/api/jobs", json={"youtubeUrl": "https://example.com/x", "captions": False})
        assert refused.status_code == 400
        wiped = client.post("/api/reset")
        assert wiped.status_code == 200
        assert client.get("/api/home").json()["items"] == []
        assert client.get("/api/projects").json()["projects"] == []
