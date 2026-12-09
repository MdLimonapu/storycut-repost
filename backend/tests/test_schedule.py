"""Scheduled gallery posts: due, missed, no duplicates, and the 48-hour hold."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.retention import cleanup_expired
from app.schedule import cancel_schedule, fire_due, note_manual_post, save_schedule
from app.storage import new_id


def _project(root, project_id: str, stamp: str, schedule: dict | None, posts: list | None = None) -> None:
    folder = root / "projects" / project_id
    renders = folder / "renders"
    renders.mkdir(parents=True)
    (renders / "short-0.mp4").write_bytes(b"video")
    (folder / "project.json").write_text(
        json.dumps(
            {
                "id": project_id,
                "title": "Talk",
                "updatedAt": stamp,
                "createdAt": stamp,
                "source": {"filename": "talk.mp4", "media": "source.mp4"},
                "shorts": [
                    {
                        "text": "Talk",
                        "hook": "Stop scrolling",
                        "posts": posts or [],
                        "schedule": schedule,
                    }
                ],
            }
        )
    )


def test_due_and_missed_schedules_post_once(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    calls = []

    def fake_enqueue(path, short, platforms, **kwargs):
        calls.append(list(platforms))
        return [{"platform": platforms[0], "jobId": "job-1", "state": "queued"}]

    monkeypatch.setattr("app.social_post.enqueue", fake_enqueue)
    project_id = new_id()
    run_at = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    _project(
        tmp_path,
        project_id,
        (datetime.now(timezone.utc) - timedelta(hours=80)).isoformat(),
        {"runAt": run_at, "timezone": "Europe/Berlin", "platforms": ["youtube"], "status": "pending"},
    )
    assert fire_due() == [f"{project_id}:0"]
    saved = json.loads((tmp_path / "projects" / project_id / "project.json").read_text())
    assert saved["shorts"][0]["schedule"]["status"] == "posted"
    assert saved["shorts"][0]["posts"][0]["jobId"] == "job-1"
    assert fire_due() == []
    assert calls == [["youtube"]]
    mirror = json.loads((tmp_path / "social" / "schedules.json").read_text())
    assert mirror["schedules"] == []


def test_manual_post_does_not_double_with_the_scheduler(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr("app.social_post.enqueue", lambda *args, **kwargs: calls.append(args) or [])
    project_id = new_id()
    run_at = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    _project(
        tmp_path,
        project_id,
        datetime.now(timezone.utc).isoformat(),
        {"runAt": run_at, "timezone": "Europe/Berlin", "platforms": ["youtube", "instagram"], "status": "pending"},
    )
    note_manual_post(project_id, 0, ["youtube"])
    saved = json.loads((tmp_path / "projects" / project_id / "project.json").read_text())
    assert saved["shorts"][0]["schedule"]["platforms"] == ["instagram"]
    note_manual_post(project_id, 0, ["instagram"])
    saved = json.loads((tmp_path / "projects" / project_id / "project.json").read_text())
    assert saved["shorts"][0]["schedule"] is None
    assert fire_due() == []
    assert calls == []


def test_in_progress_schedule_is_not_claimed_twice(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    project_id = new_id()
    run_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    _project(
        tmp_path,
        project_id,
        datetime.now(timezone.utc).isoformat(),
        {"runAt": run_at, "timezone": "Europe/Berlin", "platforms": ["x"], "status": "posting"},
    )
    with pytest.raises(RuntimeError, match="already being posted"):
        note_manual_post(project_id, 0, ["x"])
    monkeypatch.setattr("app.social_post.enqueue", lambda *args, **kwargs: [])
    assert fire_due() == []


def test_past_time_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    project_id = new_id()
    _project(tmp_path, project_id, datetime.now(timezone.utc).isoformat(), None)
    with pytest.raises(ValueError, match="past"):
        save_schedule(project_id, 0, (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(), ["youtube"])


def test_cancel_and_update_round_trip(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    project_id = new_id()
    _project(tmp_path, project_id, datetime.now(timezone.utc).isoformat(), None)
    future = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
    saved = save_schedule(project_id, 0, future, ["youtube", "instagram"])
    assert saved["status"] == "pending"
    assert "Berlin" in saved["label"]
    later = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
    updated = save_schedule(project_id, 0, later, ["x"])
    assert updated["platforms"] == ["x"]
    assert cancel_schedule(project_id, 0) == {"ok": True}
    project = json.loads((tmp_path / "projects" / project_id / "project.json").read_text())
    assert project["shorts"][0]["schedule"] is None


def test_cleanup_holds_a_pending_schedule_and_releases_after_post(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    old = (datetime.now(timezone.utc) - timedelta(hours=80)).isoformat()
    pending_id = "pendingproj"
    posted_id = "postedproj"
    fresh_id = "freshproj"
    future = (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat()
    past = (datetime.now(timezone.utc) - timedelta(hours=72)).isoformat()
    recent = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    _project(tmp_path, pending_id, old, {"runAt": future, "timezone": "Europe/Berlin", "platforms": ["youtube"], "status": "pending"})
    _project(
        tmp_path,
        posted_id,
        old,
        {"runAt": past, "postedAt": past, "timezone": "Europe/Berlin", "platforms": ["youtube"], "status": "posted"},
    )
    _project(
        tmp_path,
        fresh_id,
        old,
        {"runAt": past, "postedAt": recent, "timezone": "Europe/Berlin", "platforms": ["youtube"], "status": "posted"},
    )
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    (jobs / "keep.json").write_text(json.dumps({"id": "keep", "status": "done", "projectId": pending_id, "createdAt": old}))
    (jobs / "drop.json").write_text(json.dumps({"id": "drop", "status": "done", "projectId": posted_id, "createdAt": old}))
    removed = cleanup_expired()
    assert (tmp_path / "projects" / pending_id / "project.json").exists()
    assert (tmp_path / "projects" / fresh_id / "project.json").exists()
    assert not (tmp_path / "projects" / posted_id).exists()
    assert (jobs / "keep.json").exists()
    assert not (jobs / "drop.json").exists()
    assert removed >= 2
