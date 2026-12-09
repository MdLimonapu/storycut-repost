from app.jobs import _video_downloads, queue_ahead_map
from app.names import clean_title, download_name, source_title


def test_titles_and_download_names_are_safe():
    assert source_title("My Talk.mp4") == "My Talk"
    assert source_title("ignored.mp4", "Cabin: the long cut?") == "Cabin the long cut"
    assert clean_title("a" * 180) == "a" * 100
    assert download_name('Road "notes" / final', "short", 2) == "Road notes final - short 2.mp4"
    assert download_name("Cabin", "short", 1) == "Cabin - short 1.mp4"
    assert ":" not in download_name("A:B", "short", 1)


def test_youtube_download_skips_info_json(tmp_path):
    (tmp_path / "incoming.info.json").write_text("{}")
    (tmp_path / "incoming.mp4.part").write_text("")
    (tmp_path / "incoming.mp4.ytdl").write_text("")
    video = tmp_path / "incoming.mp4"
    video.write_bytes(b"video")
    assert _video_downloads(tmp_path) == [video]


def test_queue_ahead_counts_only_waiting_jobs():
    jobs = [
        {"id": "done", "status": "done", "createdAt": "2026-01-01T00:00:00"},
        {"id": "run", "status": "running", "createdAt": "2026-01-01T00:01:00"},
        {"id": "next", "status": "queued", "createdAt": "2026-01-01T00:02:00"},
        {"id": "later", "status": "queued", "createdAt": "2026-01-01T00:03:00"},
    ]
    ahead = queue_ahead_map(jobs)
    assert ahead["run"] == 0
    assert ahead["next"] == 1
    assert ahead["later"] == 2
    assert "done" not in ahead
