"""Make a file Instagram will accept, and only re-encode when it would not.

Reels want H.264 Main or High, yuv420p, at most 30 fps and 1080 wide, AAC at
44.1 or 48 kHz. The encode preset is veryfast because this host is an ARM CPU.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from .media import run_ffmpeg

log = logging.getLogger("storycut.ig")


def probe_facts(path: Path) -> dict:
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)],
        text=True,
    )
    data = json.loads(raw)
    video = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"), {})
    audio = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "audio"), {})
    rate = str(video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/1")
    fps = 0.0
    if "/" in rate:
        num, den = rate.split("/", 1)
        if float(den or 0):
            fps = float(num) / float(den)
    elif rate:
        fps = float(rate)
    rotation = 0
    for side in video.get("side_data_list") or []:
        if "rotation" in side:
            try:
                rotation = int(float(side["rotation"]))
            except (TypeError, ValueError):
                rotation = 0
    if not rotation:
        try:
            rotation = int(float((video.get("tags") or {}).get("rotate") or 0))
        except (TypeError, ValueError):
            rotation = 0
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    if abs(rotation) % 180 == 90:
        width, height = height, width
    return {
        "width": width,
        "height": height,
        "rotation": rotation,
        "vcodec": str(video.get("codec_name") or ""),
        "profile": str(video.get("profile") or ""),
        "fps": fps,
        "acodec": str(audio.get("codec_name") or ""),
        "sample_rate": int(audio.get("sample_rate") or 0),
        "hasAudio": bool(audio),
    }


def needs_ig_encode(facts: dict) -> bool:
    profile = facts.get("profile", "").lower()
    if facts.get("vcodec") != "h264" or profile not in {"main", "high"}:
        return True
    if facts.get("width", 0) > 1080 or facts.get("fps", 0) > 30.5:
        return True
    if facts.get("hasAudio"):
        if facts.get("acodec") != "aac" or facts.get("sample_rate") not in {44100, 48000}:
            return True
    return False


def ensure_ig_codecs(path: Path) -> Path:
    try:
        facts = probe_facts(path)
    except Exception:
        log.warning("could not read codecs for %s; leaving the file as it is", path)
        return path
    if not needs_ig_encode(facts):
        return path
    dest = path.with_name(path.stem + "-ig.mp4")
    log.info(
        "re-encoding %s for Instagram (%s %s %.1ffps %sw, audio %s@%s)",
        path.name,
        facts["vcodec"],
        facts["profile"],
        facts["fps"],
        facts["width"],
        facts["acodec"] or "none",
        facts["sample_rate"],
    )
    video_filter = "fps=30"
    if facts["width"] > 1080:
        video_filter = "scale=1080:-2,fps=30"
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-vf",
            video_filter,
            "-c:v",
            "libx264",
            "-profile:v",
            "main",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(dest),
        ]
    )
    return dest


SHORTS_WIDTH = 1080
SHORTS_HEIGHT = 1920
# 9:16 is 0.5625. Anything wider than 0.6 (4:5, square, landscape) is not Shorts-shaped.
NON_VERTICAL_RATIO = 0.6


def is_non_vertical(width: int, height: int) -> bool:
    """True when the frame is not 9:16-ish (width/height > 0.6)."""
    if width <= 0 or height <= 0:
        return False
    return width / height > NON_VERTICAL_RATIO


def shorts_filter() -> str:
    """Fast scale-and-pad to 1080x1920, no blurred background.

    The old blurred-background filter split the video, scaled and
    box-blurred a full 1080x1920 copy, then overlaid the original on
    top. On Render free's shared CPU that made a 10 s landscape clip
    take ~11 s to encode (2.5x slower than this filter, ~4.5 s).
    Black bars are accepted by YouTube Shorts and Instagram Reels.
    """
    return (
        f"scale={SHORTS_WIDTH}:{SHORTS_HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={SHORTS_WIDTH}:{SHORTS_HEIGHT}:(ow-iw)/2:(oh-ih)/2,"
        f"setsar=1,format=yuv420p"
    )


def to_shorts_format(path: Path) -> Path:
    """Return a 1080x1920 copy of a non-vertical video, or the file itself when it is already vertical."""
    try:
        facts = probe_facts(path)
    except Exception:
        log.warning("could not probe %s for orientation", path)
        return path
    if not is_non_vertical(facts.get("width", 0), facts.get("height", 0)):
        return path
    dest = path.with_name(path.stem + "-shorts.mp4")
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    log.info("converting %s (%sx%s) to 1080x1920 Shorts format", path.name, facts.get("width"), facts.get("height"))
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "2",
            "-i",
            str(path),
            "-vf",
            shorts_filter(),
            "-map",
            "0:v",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-profile:v",
            "main",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-threads",
            "2",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(dest),
        ]
    )
    return dest
