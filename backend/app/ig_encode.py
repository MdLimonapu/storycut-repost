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
    return {
        "width": int(video.get("width") or 0),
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
