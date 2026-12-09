"""OpenShorts is the only shorts generator."""

import json

from app.openshorts_shorts import to_openshorts_transcript


def test_transcript_uses_openshorts_word_shape():
    payload = to_openshorts_transcript(
        {
            "language": "en",
            "segments": [
                {
                    "start": 0,
                    "end": 1.2,
                    "text": "Hello there",
                    "words": [
                        {"start": 0, "end": 0.4, "text": "Hello"},
                        {"start": 0.5, "end": 1.2, "text": "there"},
                    ],
                }
            ],
        }
    )
    assert payload["segments"][0]["words"][0]["word"] == " Hello"
    json.dumps(payload)


def test_missing_openshorts_is_an_error(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENSHORTS_ROOT", str(tmp_path / "missing"))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.openshorts_shorts import run_openshorts

    try:
        run_openshorts(tmp_path / "in.mp4", tmp_path / "out", max_shorts=None, captions=False, on_line=lambda _t: None)
    except RuntimeError as exc:
        assert "not installed" in str(exc)
    else:
        raise AssertionError("expected a missing-install error")


def test_clip_count_and_captions_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CLIP_TARGET_MAX", "99")
    from app.openshorts_shorts import openshorts_env

    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    auto = openshorts_env(max_shorts=None, captions=False)
    assert auto["AUTO_CAPTIONS"] == "0"
    assert auto["AUTO_HOOK"] == "0"
    assert auto["CLIP_TARGET_MIN"] == "1"
    assert auto["CLIP_TARGET_MAX"] == "6"
    assert auto["CLIP_MAX_PER_JOB"] == "6"
    assert auto["GEMINI_MODEL"] == "gemini-3.5-flash"
    assert auto["AUTO_LAYOUT"] == "1"
    assert auto["SCENE_ENGINE"] == "pyscenedetect"
    assert auto["SCENE_MIN_SEC"] == "3"
    assert auto["MPLCONFIGDIR"]
    assert auto["YOLO_CONFIG_DIR"]
    capped = openshorts_env(max_shorts=4, captions=True)
    assert capped["CLIP_TARGET_MAX"] == "4"
    assert capped["CLIP_TARGET_MIN"] == "1"
    assert capped["AUTO_CAPTIONS"] == "1"


def test_failure_text_drops_the_traceback():
    from app.openshorts_shorts import readable_failure

    text = readable_failure(
        [
            "Traceback (most recent call last):",
            '  File "/opt/openshorts/main.py", line 3924, in process',
            "    raise RuntimeError(",
            "RuntimeError: Clip detection failed — the AI model did not return usable clips for this video.",
            "^^^^",
        ]
    )
    assert text.startswith("RuntimeError: Clip detection failed")
    assert "^^^^" not in text
    assert "File " not in text


def test_metadata_keeps_score_hook_and_titles(tmp_path):
    from app.openshorts_shorts import clip_metadata

    (tmp_path / "Talk_metadata.json").write_text(
        json.dumps(
            {
                "shorts": [
                    {
                        "predicted_score": 91,
                        "viral_hook_text": "Stop scrolling 😳",
                        "video_title_for_youtube_short": "The line that landed",
                        "video_description_for_tiktok": "Watch this.",
                        "video_description_for_instagram": "Save this.",
                    }
                ]
            }
        )
    )
    found = clip_metadata(tmp_path)
    assert found[0]["predicted_score"] == 91
    assert found[0]["viral_hook_text"].startswith("Stop")
    assert "landed" in found[0]["video_title_for_youtube_short"]
