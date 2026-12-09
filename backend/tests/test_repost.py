"""Caption cleaning and repost URL checks. No downloads and no uploads."""

import pytest

from app.jobs import source_format
from app.repost import (
    YTDLP_FORMAT,
    build_caption,
    clean_caption,
    clean_title,
    repost_caption,
    validate_repost_url,
    youtube_title,
)


def test_url_accepts_instagram_x_and_twitter_only():
    assert validate_repost_url("https://www.instagram.com/reel/ABC123/") == "https://www.instagram.com/reel/ABC123/"
    assert validate_repost_url("https://instagram.com/p/ABC123/") == "https://instagram.com/p/ABC123/"
    assert "x.com" in validate_repost_url("https://x.com/someone/status/123")
    assert "twitter.com" in validate_repost_url("https://twitter.com/someone/status/123")
    assert "twitter.com" in validate_repost_url("https://mobile.twitter.com/someone/status/9")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not a url",
        "https://www.youtube.com/watch?v=abc",
        "https://youtu.be/abc",
        "https://tiktok.com/@a/video/1",
        "https://evilinstagram.com/reel/ABC",
        "https://instagram.com.evil.com/reel/ABC",
        "https://instagram.com/",
        "ftp://instagram.com/reel/ABC",
    ],
)
def test_url_rejects_other_hosts(url):
    with pytest.raises(ValueError):
        validate_repost_url(url)


def test_caption_uses_description_and_strips_tracking_and_tco():
    text = build_caption(
        "Watch this https://example.com/a?utm_source=ig&id=1 https://t.co/abc123",
        "ignored title",
    )
    assert "utm_source" not in text
    assert "t.co" not in text
    assert "example.com/a" in text
    assert "id=1" in text
    assert text == build_caption("  Watch this https://example.com/a?utm_source=ig&id=1 https://t.co/abc123  ", "")


def test_caption_falls_back_to_title_and_can_be_empty():
    assert build_caption("", "A title with https://t.co/zzzz") == "A title with"
    assert build_caption("   ", None) == ""
    assert clean_caption("Line\n\nhttps://t.co/abc") == "Line"


def test_repost_format_caps_width_and_falls_back():
    assert "height<=" not in YTDLP_FORMAT
    assert "[width<=1080]" in YTDLP_FORMAT
    assert YTDLP_FORMAT.endswith("/b/bv*+ba/best")
    assert "--merge-output-format" not in YTDLP_FORMAT
    landed = source_format(1080)
    assert "bv*[width<=1080]" in landed
    assert landed.endswith("/b/bv*+ba/best")


def test_clean_title_drops_promo_and_keeps_the_sentence():
    source = "Follow (US) @MEMEZAR for more ❤️ That kid was genuinely trying to figure out what he was wat #Shorts"
    want = "That kid was genuinely trying to figure out what he was wat #Shorts"
    assert clean_title(source) == want
    assert build_caption(source, "ignored promo") == want
    assert youtube_title(source) == want


def test_clean_title_strips_handles_promos_and_extra_hashtags():
    text = clean_title("Subscribe. Like and share. Link in bio. Tag a friend. @pal DM for credit #funny Real moment #viral #Shorts")
    assert "subscribe" not in text.lower()
    assert "@" not in text
    assert "#funny" not in text.lower()
    assert "#viral" not in text.lower()
    assert text.endswith("#Shorts")
    assert "Real moment" in text
    assert repost_caption("Follow me for more ❤️", "", "A kid figures it out") == "A kid figures it out"


def test_youtube_title_is_the_first_line_with_shorts_and_at_most_100_chars():
    title = youtube_title("First line is the hook\nSecond line stays in the description")
    assert title.endswith("#Shorts")
    assert len(title) <= 100
    assert "Second" not in title
    long = youtube_title("word " * 40)
    assert len(long) <= 100
    assert long.endswith("#Shorts")
    assert youtube_title("Already #Shorts here") == "Already here #Shorts"
