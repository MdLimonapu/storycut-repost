"""Non-vertical repost videos are converted to 1080x1920 Shorts before upload."""

import shutil
import subprocess
from pathlib import Path

import pytest

from app.ig_encode import is_non_vertical, prepare_for_post, probe_facts, shorts_filter, to_shorts_format
from app.repost import youtube_title

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _clip(path: Path, size: str, seconds: int = 2, audio: bool = True) -> Path:
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
    cmd += ["-t", str(seconds), "-c:v", "libx264", "-profile:v", "main", "-preset", "superfast", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd.append(str(path))
    subprocess.run(cmd, check=True)
    return path


def test_ratio_rule_width_over_height_above_0_6():
    assert is_non_vertical(640, 360)
    assert is_non_vertical(1080, 1080)
    assert is_non_vertical(1080, 1350)  # 4:5 = 0.8
    assert not is_non_vertical(1080, 1920)  # 9:16 = 0.5625
    assert not is_non_vertical(720, 1280)
    assert not is_non_vertical(0, 0)


def test_filter_is_blur_background_with_centred_foreground():
    f = shorts_filter()
    assert "boxblur" in f and "overlay=(W-w)/2:(H-h)/2" in f and "scale=1080:-2" in f


def test_wide_clip_becomes_1080x1920_and_keeps_audio(tmp_path):
    src = _clip(tmp_path / "wide.mp4", "640x360")
    out = to_shorts_format(src)
    assert out != src
    facts = probe_facts(out)
    assert (facts["width"], facts["height"]) == (720, 1280)
    assert facts["vcodec"] == "h264"
    assert facts["hasAudio"] and facts["acodec"] == "aac"


def test_wide_1080_source_gets_1080x1920(tmp_path):
    src = _clip(tmp_path / "hd.mp4", "1920x1080", seconds=1)
    out = to_shorts_format(src)
    facts = probe_facts(out)
    assert (facts["width"], facts["height"]) == (1080, 1920)


def test_vertical_clip_is_left_alone(tmp_path):
    src = _clip(tmp_path / "tall.mp4", "720x1280")
    assert to_shorts_format(src) == src


def test_clip_without_audio_still_converts(tmp_path):
    src = _clip(tmp_path / "silent.mp4", "640x360", audio=False)
    out = to_shorts_format(src)
    facts = probe_facts(out)
    assert (facts["width"], facts["height"]) == (720, 1280)
    assert not facts["hasAudio"]


def test_youtube_title_keeps_shorts_tag():
    assert youtube_title("That kid was genuinely trying").endswith("#Shorts")


def test_vertical_baseline_is_reencoded_for_instagram_but_stays_vertical(tmp_path):
    src = tmp_path / "base.mp4"
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=720x1280:rate=30",
                    "-t", "1", "-c:v", "libx264", "-profile:v", "baseline", "-pix_fmt", "yuv420p", str(src)], check=True)
    out, encoded = prepare_for_post(src)
    assert encoded
    facts = probe_facts(out)
    assert (facts["width"], facts["height"]) == (720, 1280)
    assert facts["profile"].lower() in {"main", "high"}
