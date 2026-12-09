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
        "pix_fmt": str(video.get("pix_fmt") or ""),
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
    if _ig_compatible(facts):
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
            "superfast",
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
SMALL_WIDTH = 720
SMALL_HEIGHT = 1280
# 9:16 is 0.5625. Anything wider than 0.6 (4:5, square, landscape) is not Shorts-shaped.
NON_VERTICAL_RATIO = 0.6
# Render free is 0.1 CPU: superfast is faster (ultrafast drops to Baseline profile, which Reels reject) than veryfast for short clips.
PRESET = "superfast"
CRF = "26"


def is_non_vertical(width: int, height: int) -> bool:
    """True when the frame is not 9:16-ish (width/height > 0.6)."""
    if width <= 0 or height <= 0:
        return False
    return width / height > NON_VERTICAL_RATIO


def target_size(src_width: int) -> tuple[int, int]:
    """720x1280 is enough for Shorts/Reels and much faster when the source is below 1080 wide."""
    if 0 < src_width < SHORTS_WIDTH:
        return SMALL_WIDTH, SMALL_HEIGHT
    return SHORTS_WIDTH, SHORTS_HEIGHT


def shorts_filter(width: int = SHORTS_WIDTH, height: int = SHORTS_HEIGHT) -> str:
    """Blurred, scaled-and-cropped copy as background (built small, then enlarged); original fit to the width, centred."""
    return (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={width // 4}:{height // 4}:force_original_aspect_ratio=increase,"
        f"crop={width // 4}:{height // 4},boxblur=6:1,scale={width}:{height}[bg];"
        f"[fg]scale={width}:-2[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v]"
    )


def _ig_compatible(facts: dict) -> bool:
    return not needs_ig_encode(facts) and facts.get("pix_fmt", "yuv420p") in {"", "yuv420p"}


def prepare_for_post(path: Path) -> tuple[Path, bool]:
    """One ffmpeg pass at most, producing a file both YouTube Shorts and Instagram Reels accept.

    Returns (path, encoded). A vertical H.264/AAC file that Instagram accepts is returned unchanged
    (stream copy: nothing is re-encoded).
    """
    try:
        facts = probe_facts(path)
    except Exception:
        log.warning("could not probe %s; leaving the file as it is", path)
        return path, False
    non_vertical = is_non_vertical(facts.get("width", 0), facts.get("height", 0))
    if not non_vertical and _ig_compatible(facts):
        return path, False
    dest = path.with_name(path.stem + "-post.mp4")
    if dest.is_file() and dest.stat().st_size > 0:
        return dest, True
    width, height = target_size(facts.get("width", 0))
    log.info(
        "preparing %s (%sx%s %.0ffps %s) for posting: %s",
        path.name, facts.get("width"), facts.get("height"), facts.get("fps", 0), facts.get("vcodec"),
        f"convert to {width}x{height} Shorts format" if non_vertical else "re-encode for Instagram",
    )
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-threads", "1", "-filter_threads", "1",
           "-filter_complex_threads", "1", "-i", str(path)]
    if non_vertical:
        cmd += ["-filter_complex", shorts_filter(width, height), "-map", "[v]", "-map", "0:a?"]
    else:
        vf = "fps=30" if facts.get("fps", 0) > 30.5 else ""
        if facts.get("width", 0) > 1080:
            vf = "scale=1080:-2" + ("," + vf if vf else "")
        if vf:
            cmd += ["-vf", vf]
    if facts.get("fps", 0) > 30.5 and non_vertical:
        cmd += ["-r", "30"]
    cmd += ["-c:v", "libx264", "-profile:v", "main", "-pix_fmt", "yuv420p", "-preset", PRESET, "-crf", CRF,
            "-threads", "1", "-c:a", "aac", "-ar", "48000", "-b:a", "128k", "-movflags", "+faststart", str(dest)]
    run_ffmpeg(cmd)
    return dest, True


def to_shorts_format(path: Path) -> Path:
    """Kept for callers that only want the vertical conversion."""
    return prepare_for_post(path)[0]
