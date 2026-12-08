"""Turn a messy model reply into clips, and always leave at least one span.

OpenShorts calls `parse_model_payload` and `rescue`. Both stay free of the
Gemini client so tests can drive them with plain strings.
"""

from __future__ import annotations

import json
import re

_FENCE = re.compile(r"```(?:json)?", re.I)
_TIME_KEYS = (
    ("start", "end"),
    ("start_time", "end_time"),
    ("startTime", "endTime"),
    ("from", "to"),
    ("begin", "finish"),
)


def excerpt(text: str, limit: int = 800) -> str:
    raw = (text or "").replace("\n", " ").strip()
    if len(raw) <= limit:
        return raw
    return raw[:limit] + "…"


def alternate_model(name: str) -> str:
    current = (name or "").strip() or "gemini-3.5-flash"
    if "lite" in current:
        return "gemini-3.5-flash"
    return "gemini-3.5-flash-lite"


def _strip_fences(text: str) -> str:
    return _FENCE.sub("", text or "").replace("```", "").strip()


def _extract_json(text: str):
    raw = _strip_fences(text)
    decoder = json.JSONDecoder()
    for index, char in enumerate(raw):
        if char not in "[{":
            continue
        try:
            value, _end = decoder.raw_decode(raw[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, (dict, list)):
            return value
    raise ValueError("no JSON in model response")


def _as_object(value) -> dict:
    if isinstance(value, list):
        return {"shorts": value}
    if not isinstance(value, dict):
        raise ValueError("model JSON was not an object or array")
    for key in ("shorts", "clips", "segments", "results", "data", "moments"):
        if isinstance(value.get(key), list):
            if key != "shorts":
                value = dict(value)
                value["shorts"] = value[key]
            return value
    if _span(value) != (None, None):
        return {"shorts": [value]}
    return value


def parse_model_payload(text: str) -> dict:
    """Accept fenced JSON, a bare array, or an object buried in prose."""
    raw = text or ""
    stripped = _strip_fences(raw)
    try:
        value = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        print("model response: " + excerpt(raw), flush=True)
        value = _extract_json(raw)
    return _as_object(value)


def _seconds(value, duration: float) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower()
    if text.endswith("s") and text[:-1].replace(".", "", 1).isdigit():
        text = text[:-1]
    if ":" in text:
        parts = text.split(":")
        try:
            nums = [float(part) for part in parts]
        except ValueError:
            return None
        if len(nums) == 2:
            return nums[0] * 60 + nums[1]
        if len(nums) == 3:
            return nums[0] * 3600 + nums[1] * 60 + nums[2]
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _span(item: dict) -> tuple[float | None, float | None]:
    if not isinstance(item, dict):
        return None, None
    for start_key, end_key in _TIME_KEYS:
        if start_key in item or end_key in item:
            return _seconds(item.get(start_key), 0), _seconds(item.get(end_key), 0)
    stamp = item.get("timestamp") or item.get("time")
    if stamp is not None:
        start = _seconds(stamp, 0)
        return start, None
    return None, None


def _title(item: dict, index: int) -> str:
    for key in ("video_title_for_youtube_short", "title", "hook", "text", "viral_hook_text"):
        value = str(item.get(key) or "").strip()
        if value:
            return value[:100]
    return f"Clip {index + 1}"


def normalize_clips(payload, duration: float, *, min_secs: float = 30, max_secs: float = 60, limit: int = 6) -> list[dict]:
    """Repair times instead of dropping clips that a strict parser would reject."""
    if isinstance(payload, str):
        payload = parse_model_payload(payload)
    data = payload if isinstance(payload, dict) else {"shorts": payload or []}
    items = []
    for key in ("shorts", "clips", "segments", "results", "data", "moments"):
        if isinstance(data.get(key), list):
            items = data[key]
            break
    duration = max(0.0, float(duration or 0))
    lo = max(1.0, float(min_secs))
    hi = max(lo, float(max_secs))
    repaired = []
    for item in items:
        if not isinstance(item, dict):
            continue
        start, end = _span(item)
        if start is None and end is None:
            continue
        start = 0.0 if start is None else start
        end = start + lo if end is None else end
        if duration:
            start = min(max(0.0, start), duration)
            end = min(max(0.0, end), duration)
        else:
            start = max(0.0, start)
            end = max(0.0, end)
        if start > end:
            start, end = end, start
        if end <= start:
            end = start + min(lo, duration - start if duration else lo)
        if duration and end > duration:
            end = duration
        length = end - start
        if length < lo:
            end = start + lo
            if duration and end > duration:
                end = duration
                start = max(0.0, end - lo)
        elif length > hi:
            end = start + hi
        if end <= start:
            continue
        title = _title(item, len(repaired))
        repaired.append(
            {
                "start": round(start, 3),
                "end": round(end, 3),
                "video_title_for_youtube_short": title,
                "viral_hook_text": str(item.get("viral_hook_text") or title)[:80],
                "predicted_score": item.get("predicted_score") or item.get("score"),
                "why": str(item.get("why") or item.get("reason") or "repaired model clip"),
            }
        )
    repaired.sort(key=lambda clip: clip["start"])
    merged: list[dict] = []
    for clip in repaired:
        if merged and clip["start"] < merged[-1]["end"]:
            merged[-1]["end"] = min(merged[-1]["start"] + hi, max(merged[-1]["end"], clip["end"]))
            continue
        merged.append(clip)
    return merged[: max(1, int(limit or 6))]


def _words(transcript: dict | None) -> list[tuple[float, float]]:
    spans = []
    for segment in (transcript or {}).get("segments") or []:
        words = segment.get("words") or []
        if words:
            for word in words:
                try:
                    spans.append((float(word.get("start") or word.get("s") or 0), 1.0))
                except (TypeError, ValueError):
                    continue
        else:
            text = str(segment.get("text") or "")
            count = len(text.split())
            try:
                start = float(segment.get("start") or 0)
            except (TypeError, ValueError):
                start = 0.0
            if count:
                spans.append((start, float(count)))
    return spans


def fallback_segments(duration: float, max_n: int = 6, transcript: dict | None = None, *, lo: float = 30, hi: float = 60) -> list[dict]:
    """Up to max_n clips of about 45s, from the busiest transcript stretches or evenly."""
    duration = max(0.0, float(duration or 0))
    count = max(1, int(max_n or 6))
    length = min(hi, max(lo, 45.0))
    if duration <= 0:
        return [_made(0, length, 0)]
    if duration <= length:
        return [_made(0, duration, 0)]
    words = _words(transcript)
    picks: list[tuple[float, float]] = []
    if words:
        step = 15.0
        ranked = []
        start = 0.0
        while start + lo <= duration + 0.01:
            end = min(duration, start + length)
            score = sum(weight for at, weight in words if start <= at < end)
            ranked.append((score, start))
            start += step
        for _score, begin in sorted(ranked, key=lambda item: item[0], reverse=True):
            end = min(duration, begin + length)
            if any(not (end <= have_s or begin >= have_e) for have_s, have_e in picks):
                continue
            picks.append((begin, end))
            if len(picks) >= count:
                break
    if not picks:
        span = duration / count
        length = min(length, max(lo, span))
        if count * length > duration:
            length = duration / count
        for index in range(count):
            begin = min(duration - length, index * (duration - length) / max(1, count - 1) if count > 1 else 0)
            if count == 1:
                begin = max(0.0, (duration - length) / 2)
            picks.append((max(0.0, begin), min(duration, max(0.0, begin) + length)))
    picks.sort()
    return [_made(start, end, index) for index, (start, end) in enumerate(picks[:count]) if end > start]


def _made(start: float, end: float, index: int) -> dict:
    title = f"Clip {index + 1}"
    return {
        "start": round(start, 3),
        "end": round(max(end, start + 0.5), 3),
        "video_title_for_youtube_short": title,
        "viral_hook_text": title,
        "predicted_score": None,
        "why": "fallback segment",
    }


def chunk_transcript(transcript: dict | None, max_chars: int = 8000) -> list[dict]:
    segments = list((transcript or {}).get("segments") or [])
    if not segments:
        return [transcript or {"segments": []}]
    chunks: list[dict] = []
    current: list[dict] = []
    size = 0
    for segment in segments:
        text = str(segment.get("text") or "")
        if current and size + len(text) > max_chars:
            chunks.append({"language": (transcript or {}).get("language"), "segments": current})
            current = []
            size = 0
        current.append(segment)
        size += len(text)
    if current:
        chunks.append({"language": (transcript or {}).get("language"), "segments": current})
    return chunks or [transcript or {"segments": []}]


def _transcript_text(transcript: dict | None) -> str:
    return "\n".join(str(segment.get("text") or "") for segment in (transcript or {}).get("segments") or [])


def rescue(transcript, duration: float, *, model: str = "", generate=None, max_shorts: int = 6, min_secs: float = 30, max_secs: float = 60) -> list[dict]:
    """One simpler call on the other model, chunked if the transcript is long, else spaced segments."""
    if generate is not None:
        chunks = chunk_transcript(transcript) if len(_transcript_text(transcript)) > 8000 else [transcript or {}]
        alt = alternate_model(model)
        found: list[dict] = []
        for chunk in chunks:
            prompt = (
                f"Pick up to {max_shorts} clips, each {int(min_secs)}-{int(max_secs)} seconds, from this transcript. "
                "No follow prompts or @handles. Return JSON "
                '{"shorts":[{"start":0,"end":45,"video_title_for_youtube_short":"...","viral_hook_text":"..."}]}\n'
                + _transcript_text(chunk)[:8000]
            )
            try:
                text = generate(alt, prompt)
            except Exception as exc:
                message = str(exc).lower()
                if any(token in message for token in ("token", "length", "too long", "context")):
                    for smaller in chunk_transcript(chunk, 3000):
                        try:
                            text = generate(alt, prompt[:200] + "\n" + _transcript_text(smaller)[:3000])
                        except Exception:
                            continue
                        found.extend(normalize_clips(text, duration, min_secs=min_secs, max_secs=max_secs, limit=max_shorts))
                    continue
                print("model retry failed: " + excerpt(str(exc), 300), flush=True)
                continue
            try:
                found.extend(normalize_clips(text, duration, min_secs=min_secs, max_secs=max_secs, limit=max_shorts))
            except (ValueError, json.JSONDecodeError):
                print("model response: " + excerpt(str(text)), flush=True)
        if found:
            return normalize_clips({"shorts": found}, duration, min_secs=min_secs, max_secs=max_secs, limit=max_shorts)
    return fallback_segments(duration, max_shorts, transcript, lo=min_secs, hi=max_secs)
