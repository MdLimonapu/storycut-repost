"""ffmpeg helpers: probe, encode, zoom, captions, music, vertical reframe."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from . import config

_ENCODER_LOCK = threading.Lock()
_ENCODER: tuple[str, list[str]] | None = None

PRESETS = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "4k": (3840, 2160),
}


class RenderCancelled(Exception):
    pass


def even(value: float) -> int:
    number = int(math.floor(float(value)))
    number = max(2, number - (number % 2))
    return number


def output_size(preset: str, src_w: int, src_h: int, *, vertical: bool = False) -> tuple[int, int]:
    tw, th = PRESETS.get(preset, PRESETS["720p"])
    if vertical:
        tw, th = min(tw, th), max(tw, th)
        long_src = max(src_w or 0, src_h or 0)
        long_out = max(tw, th)
        if long_src and long_out > long_src:
            scale = long_src / long_out
            tw, th = even(tw * scale), even(th * scale)
        return even(tw), even(th)
    if src_w and src_h and (tw > src_w or th > src_h):
        scale = min(src_w / tw, src_h / th)
        tw, th = even(tw * scale), even(th * scale)
    return even(tw), even(th)


def output_fps(src_fps: float) -> int:
    if not src_fps or not math.isfinite(src_fps) or src_fps < 1:
        return 30
    return int(max(15, min(30, round(src_fps))))


def media_duration(path: Path) -> float:
    raw = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ],
        text=True,
    )
    return float(raw.strip() or 0)


def probe(path: Path) -> dict:
    raw = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        text=True,
    )
    data = json.loads(raw)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if video is None:
        raise RuntimeError("That file has no video stream.")
    duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0)
    rate = str(video.get("avg_frame_rate") or video.get("r_frame_rate") or "30/1")
    fps = 30.0
    if "/" in rate:
        num, den = rate.split("/", 1)
        if float(den) != 0:
            fps = float(num) / float(den)
    elif rate:
        fps = float(rate)
    return {
        "duration": duration,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": fps if math.isfinite(fps) and fps > 0 else 30.0,
        "hasAudio": audio is not None,
    }


def _encoder_args(codec: str) -> list[str]:
    if codec == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p1", "-rc", "vbr", "-cq", "28", "-pix_fmt", "yuv420p"]
    if codec == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "28"]
    if codec == "h264_videotoolbox":
        return ["-c:v", "h264_videotoolbox", "-q:v", "60", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p"]


def _encoder_works(codec: str) -> bool:
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=64x64:d=0.15",
        *_encoder_args(codec),
        "-f",
        "null",
        "-",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return result.returncode == 0


def video_encoder() -> tuple[str, list[str]]:
    global _ENCODER
    with _ENCODER_LOCK:
        if _ENCODER is not None:
            return _ENCODER
        forced = os.environ.get("FFMPEG_ENCODER", "auto").strip() or "auto"
        listed = subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-encoders"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        order = [forced] if forced != "auto" else ["h264_nvenc", "h264_qsv", "h264_videotoolbox", "libx264"]
        chosen = "libx264"
        for codec in order:
            if codec not in listed and codec != "libx264":
                continue
            if _encoder_works(codec):
                chosen = codec
                break
        _ENCODER = (chosen, _encoder_args(chosen))
        return _ENCODER


def parse_ffmpeg_time(value: str) -> float:
    raw = value.strip()
    hours, minutes, seconds = raw.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def run_ffmpeg(
    cmd: list[str],
    *,
    total: float | None = None,
    on_progress=None,
    poll_cancel=None,
) -> None:
    fd, name = tempfile.mkstemp(prefix="ffmpeg-", suffix=".log", dir=config.data_dir() / "tmp")
    os.close(fd)
    log_path = Path(name)
    log_file = log_path.open("w", encoding="utf-8", errors="replace")
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log_file, text=True)
        assert proc.stdout is not None
        for line in proc.stdout:
            if poll_cancel and poll_cancel():
                proc.terminate()
                raise RenderCancelled()
            if on_progress and total and line.startswith("out_time="):
                try:
                    current = parse_ffmpeg_time(line.split("=", 1)[1])
                    on_progress(max(0.0, min(1.0, current / total)))
                except ValueError:
                    pass
        code = proc.wait()
        if code != 0:
            log_file.flush()
            detail = log_path.read_text(encoding="utf-8", errors="replace")[-1800:]
            raise RuntimeError(detail.strip() or f"ffmpeg exited {code}")
    finally:
        if proc is not None:
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        log_file.close()
        log_path.unlink(missing_ok=True)


def write_poster(source: Path, dest: Path) -> None:
    """One JPEG about one second into the short. Cached next to the mp4."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part.jpg")
    last: Exception | None = None
    for seek in ("1", "0"):
        try:
            run_ffmpeg(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    seek,
                    "-i",
                    str(source),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "3",
                    str(tmp),
                ]
            )
        except Exception as exc:
            last = exc
            tmp.unlink(missing_ok=True)
            continue
        if tmp.is_file() and tmp.stat().st_size > 0:
            tmp.replace(dest)
            return
    raise RuntimeError(str(last) if last else "Could not write a poster.")


def extract_wav(source: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(dest),
        ]
    )


