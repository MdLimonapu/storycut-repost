"""Run pinned OpenShorts. It is the only shorts generator."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# MIT-licensed OpenShorts (everything outside cloud/). Pinned so the image is reproducible.
OPENSHORTS_COMMIT = "ef99346820be1e72b29b35e3be23406a7e9bc015"
# Optional keys OpenShorts can use but Storycut does not require:
# ELEVENLABS_API_KEY (dubbing), FAL_KEY (AI actors), TWITCH_CLIENT_ID (viewer-clip hints).


def openshorts_root() -> Path:
    return Path(os.environ.get("OPENSHORTS_ROOT", "/opt/openshorts"))


def openshorts_available() -> bool:
    return (openshorts_root() / "main.py").is_file()


def gemini_key() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip()


def to_openshorts_transcript(transcript: dict) -> dict:
    segments = []
    full = []
    for segment in transcript.get("segments") or []:
        words = []
        for word in segment.get("words") or []:
            text = str(word.get("text") or word.get("word") or "").strip()
            if not text:
                continue
            words.append(
                {
                    "word": " " + text,
                    "start": float(word["start"]),
                    "end": float(word["end"]),
                }
            )
            full.append(text)
        segments.append(
            {
                "start": float(segment["start"]),
                "end": float(segment["end"]),
                "text": str(segment.get("text") or ""),
                "words": words,
            }
        )
    return {
        "text": " ".join(full),
        "language": transcript.get("language") or "en",
        "segments": segments,
    }


def transnet_ready() -> bool:
    """True only when the package and a weights file are already in the image."""
    import importlib.util

    if importlib.util.find_spec("transnetv2_pytorch") is None:
        return False
    root = openshorts_root()
    return any(root.glob("**/*transnet*.pth")) or any(root.glob("**/*transnet*.pt"))


def openshorts_env(*, max_shorts: int | None, captions: bool) -> dict[str, str]:
    """CPU settings for the OpenShorts subprocess.

    An unset max is 6 clips. That pins the count and turns off the one-clip-per-
    five-minutes floor. Captions follow AUTO_CAPTIONS.
    OpenShorts transcribes with faster-whisper itself (tiny, int8, CPU).
    """
    from . import config

    env = os.environ.copy()
    env["GEMINI_API_KEY"] = gemini_key()
    env["GEMINI_MODEL"] = os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash"
    env["TRANSCRIBE_BACKEND"] = "whisper"
    env["WHISPER_DEVICE"] = "cpu"
    env["WHISPER_COMPUTE"] = os.environ.get("WHISPER_COMPUTE_TYPE") or "int8"
    env["WHISPER_MODEL"] = os.environ.get("WHISPER_MODEL") or "tiny"
    env["AUTO_LAYOUT"] = "1"
    if transnet_ready():
        env["SCENE_ENGINE"] = "transnetv2"
    else:
        env["SCENE_ENGINE"] = "pyscenedetect"
        env["SCENE_MIN_SEC"] = os.environ.get("SCENE_MIN_SEC") or "3"
    # Storycut burns its own hook pills and keeps the clean file. OpenShorts still
    # writes viral_hook_text; it must not burn a second overlay.
    env["AUTO_HOOK"] = "0"
    from .hooks import hot_text

    hot = hot_text()
    if hot:
        env["STORYCUT_HOT"] = hot[:4000]
    env["AUTO_CAPTIONS"] = "1" if captions else "0"
    # Gemini 2.5 spends the reply on hidden thinking unless this is 0, and
    # then clip detection returns an empty body. The image also patches
    # OpenShorts' in-process call, which does not read this variable.
    env["GEMINI_THINKING_SCORE"] = "0"
    for name in ("CLIP_TARGET_MIN", "CLIP_TARGET_MAX", "CLIP_MAX_PER_JOB"):
        env.pop(name, None)
    count = int(max_shorts) if max_shorts and int(max_shorts) > 0 else 6
    env["CLIP_TARGET_MIN"] = "1"
    env["CLIP_TARGET_MAX"] = str(count)
    env["CLIP_MAX_PER_JOB"] = str(count)
    model = env.get("YOLO_MODEL_PATH") or str(openshorts_root() / "models" / "yolov8n.pt")
    if Path(model).is_file():
        env["YOLO_MODEL_PATH"] = model
    mpl = Path(env.get("MPLCONFIGDIR") or config.data_dir() / "mpl")
    yolo_dir = Path(env.get("YOLO_CONFIG_DIR") or config.data_dir() / "ultralytics")
    mpl.mkdir(parents=True, exist_ok=True)
    yolo_dir.mkdir(parents=True, exist_ok=True)
    env["MPLCONFIGDIR"] = str(mpl)
    env["YOLO_CONFIG_DIR"] = str(yolo_dir)
    env["PYTHONPATH"] = str(openshorts_root()) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def readable_failure(tail: list[str]) -> str:
    """Last meaningful OpenShorts line, without traceback carets or frames."""
    kept: list[str] = []
    for line in tail:
        text = line.strip()
        if not text or set(text) <= {"^"}:
            continue
        if text.startswith("Traceback") or text.startswith("File ") or text.startswith("During handling"):
            continue
        kept.append(text)
    for text in reversed(kept):
        if any(token in text for token in ("Error", "error", "failed", "Failed", "Exception", "❌")):
            return text[-500:]
    if kept:
        return kept[-1][-500:]
    return "OpenShorts failed."


def clip_metadata(output_dir: Path) -> list[dict]:
    files = sorted(output_dir.glob("*_metadata.json"))
    if not files:
        return []
    try:
        data = json.loads(files[-1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    shorts = data.get("shorts")
    return list(shorts) if isinstance(shorts, list) else []


def run_openshorts(
    source: Path,
    output_dir: Path,
    *,
    max_shorts: int | None,
    captions: bool,
    on_line,
    transcript: dict | None = None,
) -> tuple[list[Path], list[dict]]:
    """Run OpenShorts main.py. Raises RuntimeError with a short reason on failure."""
    if not openshorts_available():
        raise RuntimeError("OpenShorts is not installed in this image (OPENSHORTS_ROOT).")
    if not gemini_key():
        raise RuntimeError("OpenShorts needs GEMINI_API_KEY to choose clips.")
    output_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(openshorts_root() / "main.py"),
        "-i",
        str(source),
        "-o",
        str(output_dir),
        "--format",
        "vertical",
    ]
    if transcript and (transcript.get("segments") or []):
        path = output_dir / "storycut-transcript.json"
        path.write_text(json.dumps(to_openshorts_transcript(transcript)))
        cmd.extend(["--transcript", str(path)])
    proc = subprocess.Popen(
        cmd,
        cwd=str(openshorts_root()),
        env=openshorts_env(max_shorts=max_shorts, captions=captions),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    tail: list[str] = []
    ready: dict[int, Path] = {}
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            text = line.rstrip()
            if not text:
                continue
            tail.append(text)
            tail = tail[-80:]
            if text.startswith("CLIP_READY "):
                parts = text.split(maxsplit=2)
                if len(parts) == 3 and parts[1].isdigit():
                    ready[int(parts[1])] = output_dir / parts[2]
            on_line(text[-180:])
        code = proc.wait()
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if code != 0:
        raise RuntimeError(readable_failure(tail))
    if ready:
        clips = [ready[index] for index in sorted(ready) if ready[index].is_file()]
    else:
        clips = _fallback_clips(output_dir)
    if not clips:
        raise RuntimeError(readable_failure(tail) if tail else "OpenShorts finished without a vertical clip.")
    return clips, clip_metadata(output_dir)


def _fallback_clips(output_dir: Path) -> list[Path]:
    """Prefer the captioned or hooked file OpenShorts serves over the clean reframe."""
    groups: dict[str, list[Path]] = {}
    for path in output_dir.glob("*_clip_*.mp4"):
        if not path.is_file() or "temp_" in path.name:
            continue
        marker = "_clip_"
        number = path.name.rsplit(marker, 1)[-1].split(".", 1)[0]
        groups.setdefault(number, []).append(path)
    chosen = []
    for number in sorted(groups, key=lambda value: int(value) if value.isdigit() else 0):
        paths = groups[number]
        served = [path for path in paths if path.name.startswith(("subtitled_", "hooked_"))]
        chosen.append(served[-1] if served else sorted(paths)[0])
    return chosen
