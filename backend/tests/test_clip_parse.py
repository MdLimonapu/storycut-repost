"""Messy model replies still become clips, and an empty reply still yields segments."""

from app.clip_parse import alternate_model, fallback_segments, normalize_clips, parse_model_payload, rescue


def test_parse_fences_array_and_alternate_times():
    text = """Here you go:
```json
[{"start_time": "1:30", "end_time": "2:05", "title": "The turn"}]
```
"""
    payload = parse_model_payload(text)
    clips = normalize_clips(payload, 3600, min_secs=30, max_secs=60, limit=6)
    assert len(clips) == 1
    assert clips[0]["start"] == 90
    assert clips[0]["end"] == 125
    assert clips[0]["video_title_for_youtube_short"] == "The turn"


def test_parse_repairs_order_range_and_length():
    payload = {
        "moments": [
            {"start": 500, "end": 90, "hook": "Late"},
            {"from": "10s", "to": "12s", "title": "Too short"},
            {"begin": 0, "finish": 400, "text": "Too long"},
        ]
    }
    clips = normalize_clips(payload, 120, min_secs=30, max_secs=60, limit=6)
    assert clips
    for clip in clips:
        assert 0 <= clip["start"] < clip["end"] <= 120
        assert 30 <= clip["end"] - clip["start"] <= 60.01


def test_rescue_uses_the_other_model_then_falls_back():
    assert alternate_model("gemini-3.5-flash") == "gemini-3.5-flash-lite"
    assert alternate_model("gemini-3.5-flash-lite") == "gemini-3.5-flash"
    seen = []

    def generate(model, prompt):
        seen.append(model)
        return "no json here"

    clips = rescue({"segments": [{"start": 0, "end": 10, "text": "hello"}]}, 180, model="gemini-3.5-flash", generate=generate, max_shorts=3)
    assert seen == ["gemini-3.5-flash-lite"]
    assert 1 <= len(clips) <= 3
    assert clips[0]["end"] > clips[0]["start"]


def test_fallback_covers_a_long_video_without_a_model():
    clips = fallback_segments(600, 4, {"segments": [{"start": 400, "end": 450, "text": "word " * 40}]})
    assert len(clips) >= 1
    assert all(clip["end"] - clip["start"] <= 60.01 for clip in clips)
    assert max(clip["start"] for clip in clips) >= 300
