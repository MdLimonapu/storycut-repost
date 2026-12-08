"""TikTok-style hook pills, burned onto the first seconds of a vertical short.

Adapted from the MIT-licensed Upload-Post autoshorts hook command: one rounded
black pill per line, white bold text, black stroke, top safe area.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

from .media import probe, run_ffmpeg

FONT = Path(__file__).resolve().parent / "fonts" / "DejaVuSans-Bold.ttf"
HOOK_SECONDS = 3.0
PRIORS_HEADER = "PRIOR LEARNINGS - apply when selecting clips and writing hooks\n"


def trim_hook(text: str, max_words: int = 8) -> str:
    words = [part for part in (text or "").replace("\n", " ").split() if part]
    return " ".join(words[:max_words])


def hot_text() -> str:
    from .learnings import hot_path

    path = hot_path()
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8").strip()


def with_priors(prompt: str, hot: str | None = None) -> str:
    body = (hot if hot is not None else hot_text()).strip()
    if not body:
        return prompt
    return PRIORS_HEADER + body + "\n\n" + prompt


def render_hook_png(text: str, png_path: Path, video_w: int, font_path: Path | None = None) -> None:
    """Transparent PNG of wrapped hook pills, sized to the video width."""
    from PIL import Image, ImageDraw, ImageFont

    font_path = font_path or FONT
    max_ratio = 0.86
    font_size = max(28, int(video_w * 0.062))
    font = ImageFont.truetype(str(font_path), font_size)
    max_w = int(video_w * max_ratio)
    plate_pad_x = max(16, int(video_w * 0.03))
    plate_pad_y = max(8, int(font_size * 0.22))
    line_gap = max(8, int(font_size * 0.16))
    text_max_w = max_w - plate_pad_x * 2
    words = trim_hook(text, 8).split() or ["…"]
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join(current + [word])
        bbox = font.getbbox(candidate)
        if (bbox[2] - bbox[0]) > text_max_w and current:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    while True:
        too_wide = False
        for line in lines:
            bbox = font.getbbox(line)
            if (bbox[2] - bbox[0]) + plate_pad_x * 2 > video_w - 8:
                too_wide = True
                break
        if not too_wide or font_size <= 22:
            break
        font_size -= 4
        font = ImageFont.truetype(str(font_path), font_size)
        plate_pad_y = max(8, int(font_size * 0.22))
    ascent, descent = font.getmetrics()
    line_h = ascent + descent
    pill_h = line_h + plate_pad_y * 2
    canvas_pad = 12
    total_h = pill_h * len(lines) + line_gap * (len(lines) - 1) + canvas_pad * 2
    image = Image.new("RGBA", (video_w, total_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    plate = (0, 0, 0, 200)
    for index, line in enumerate(lines):
        bbox = font.getbbox(line)
        line_w = bbox[2] - bbox[0]
        text_x = max(plate_pad_x, (video_w - line_w) // 2)
        pill_top = canvas_pad + index * (pill_h + line_gap)
        text_y = pill_top + plate_pad_y - bbox[1]
        plate_x0 = max(4, text_x - plate_pad_x)
        plate_x1 = min(video_w - 4, text_x + line_w + plate_pad_x)
        radius = min(24, pill_h // 3)
        draw.rounded_rectangle((plate_x0, pill_top, plate_x1, pill_top + pill_h), radius=radius, fill=plate)
        draw.text((text_x, text_y), line, font=font, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
    png_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(png_path, "PNG")


def burn_hook(source: Path, dest: Path, text: str, *, seconds: float = HOOK_SECONDS) -> None:
    """Overlay the hook on the top of `source` for the first `seconds`, using the fd-safe ffmpeg runner."""
    info = probe(source)
    width = int(info["width"] or 720)
    png = dest.with_suffix(".hook.png")
    render_hook_png(text, png, width)
    try:
        run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-i",
                str(png),
                "-filter_complex",
                f"[0:v][1:v]overlay=0:H*0.08:enable='lte(t,{seconds})'",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "20",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(dest),
            ]
        )
    finally:
        png.unlink(missing_ok=True)


def fill_missing_hooks(clips: list[dict]) -> list[str]:
    """Use OpenShorts' viral_hook_text when it is already there. One Gemini call fills the rest."""
    hooks = [trim_hook(str(clip.get("viral_hook_text") or clip.get("hook") or "")) for clip in clips]
    missing = [index for index, hook in enumerate(hooks) if not hook]
    if not missing or not os.environ.get("GEMINI_API_KEY", "").strip():
        return hooks
    lines = []
    for index in missing:
        clip = clips[index]
        title = clip.get("video_title_for_youtube_short") or clip.get("text") or f"clip {index + 1}"
        lines.append(f"{index}: {title}")
    prompt = with_priors(
        "Write one hook per clip, max 8 words, in the SAME language as the title, not translated. "
        "Return JSON {\"hooks\":[{\"index\":0,\"hook\":\"...\"}]}.\n" + "\n".join(lines)
    )
    try:
        payload = _gemini_json(prompt)
    except Exception:
        return hooks
    for item in payload.get("hooks") or []:
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if 0 <= index < len(hooks) and not hooks[index]:
            hooks[index] = trim_hook(str(item.get("hook") or ""))
    return hooks


def _gemini_json(prompt: str) -> dict:
    model = os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite"
    key = os.environ["GEMINI_API_KEY"].strip()
    body = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "thinkingConfig": {"thinkingBudget": 0}},
        }
    ).encode()
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        payload = json.loads(response.read().decode())
    text = payload["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)
