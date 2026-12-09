"""YouTube and Twitch finished videos. Live streams are refused."""

import pytest

from app.jobs import _ytdlp_argv, is_twitch, validate_source_url


def test_finished_youtube_and_twitch_links():
    assert validate_source_url("https://www.youtube.com/watch?v=abc")
    assert validate_source_url("https://youtu.be/abc")
    assert validate_source_url("https://www.twitch.tv/videos/12345")
    assert validate_source_url("https://clips.twitch.tv/AmazingClip")
    assert is_twitch("https://www.twitch.tv/videos/12345")
    assert not is_twitch("https://www.youtube.com/watch?v=abc")
    with pytest.raises(ValueError):
        validate_source_url("https://example.com/watch?v=1")


def test_twitch_download_ignores_youtube_config():
    twitch = _ytdlp_argv("https://www.twitch.tv/videos/12345")
    youtube = _ytdlp_argv("https://www.youtube.com/watch?v=abc")
    assert "--ignore-config" in twitch
    assert "--ignore-config" not in youtube
    assert "--no-live-from-start" in twitch
    assert twitch[-1].endswith("/videos/12345")


def test_live_url_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr("app.jobs._touch", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "app.jobs._probe_remote",
        lambda url: {"is_live": True, "title": "Still going"},
    )
    monkeypatch.setattr(
        "app.jobs._download_youtube",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("download")),
    )
    from app.jobs import _acquire_remote

    with pytest.raises(RuntimeError, match="Live streams are not supported"):
        _acquire_remote("https://www.youtube.com/watch?v=live", tmp_path / "source.mp4", "job", {})
