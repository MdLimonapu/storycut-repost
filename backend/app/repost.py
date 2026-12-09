"""Download an Instagram or X video and post it to YouTube and Instagram.

The queue is its own thread. It does not use the shorts job pool.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config
from .ig_encode import probe_facts
log = logging.getLogger("storycut.repost")

PLATFORMS = ("youtube", "instagram")
# Cap the short side. height<=1080 rejects 720x1280 and 1080x1920 reels.
YTDLP_FORMAT = (
    "bv*[vcodec^=avc1][ext=mp4][width<=1080]+ba[acodec^=mp4a]/b[vcodec^=avc1][ext=mp4][width<=1080]/"
    "bv*[ext=mp4][width<=1080]+ba[ext=m4a]/b[ext=mp4][width<=1080]/"
    "bv*[width<=1080]+ba/b[width<=1080]/b/bv*+ba/best"
)
_HOSTS = ("instagram.com", "x.com", "twitter.com")
_TRACKING = re.compile(r"([?&])(?:utm_[^=&\s]+|igshid|igsh|fbclid|si)=[^&\s]*", re.I)
_TCO_TAIL = re.compile(r"(?:[\s|·•]*https?://t\.co/\S+)+\s*$", re.I)
_SHORTS = re.compile(r"(?i)(?<!\w)#shorts\b")
_MENTION = re.compile(r"@[\w.]+")
_OTHER_HASH = re.compile(r"(?i)#(?!shorts\b)\w+")
_EDGE_EMOJI = re.compile(
    r"^(?:[\s\ufe0f\u200d\u2764\u2665\u2763\U0001F1E6-\U0001F1FF\U0001F300-\U0001FAFF\u2600-\u27BF]+)"
    r"|(?:[\s\ufe0f\u200d\u2764\u2665\u2763\U0001F1E6-\U0001F1FF\U0001F300-\U0001FAFF\u2600-\u27BF]+)$"
)
_PROMOS = (
    re.compile(r"(?i)\bfollow\s*(?:\(\s*(?:us|me)\s*\))?(?:\s+@[\w.]+)+(?:\s+for\s+more\b)?"),
    re.compile(r"(?i)\bfollow\s*(?:\(\s*(?:us|me)\s*\)|\b(?:me|us)\b)(?:\s+@[\w.]+)?(?:\s+for\s+more\b)?"),
    re.compile(r"(?i)\bfollow\b(?:\s*\([^)]{0,40}\))?(?:\s+@[\w.]+)*\s+for\s+more\b"),
    re.compile(r"(?i)\bsubscribe\b(?:\s+for\s+more\b)?"),
    re.compile(r"(?i)\blike\s*,?\s*(?:and\s+)?share(?:\s+and\s+subscribe)?\b"),
    re.compile(r"(?i)\bdm\s+for\s+credit\b"),
    re.compile(r"(?i)\bcredits?\b"),
    re.compile(r"(?i)(?:\(|^|\s)cr\s*[:@\-]\s*@?[\w.]*"),
    re.compile(r"(?i)\blink\s+in\s+bio\b"),
    re.compile(r"(?i)\btag\s+a\s+friend\b"),
)
_LOGIN = ("login", "sign in", "cookie", "authentication", "private video", "log in")

_lock = threading.RLock()
_queue: list[str] = []
_wake = threading.Event()
_started = False


def validate_repost_url(url: str) -> str:
    text = (url or "").strip()
    parsed = urllib.parse.urlparse(text)
    host = parsed.netloc.lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    allowed = host in _HOSTS or any(host.endswith("." + name) for name in _HOSTS)
    if parsed.scheme not in {"http", "https"} or not allowed:
        raise ValueError("Paste an Instagram, X, or Twitter video link.")
    if not parsed.path.strip("/"):
        raise ValueError("Paste a link to a specific Instagram or X video.")
    return text


def clean_caption(text: str) -> str:
    raw = (text or "").replace("\r\n", "\n").strip()

    def scrub(match: re.Match[str]) -> str:
        cleaned = _TRACKING.sub(lambda item: "?" if item.group(1) == "?" else "", match.group(0))
        return cleaned.replace("?&", "?").rstrip("?&")

    raw = re.sub(r"https?://\S+", scrub, raw)
    raw = _TCO_TAIL.sub("", raw)
    return re.sub(r"\n{3,}", "\n\n", raw).strip()


def _meaningful(text: str) -> bool:
    body = _SHORTS.sub("", text or "")
    body = re.sub(r"[^\w]+", "", body, flags=re.UNICODE)
    return len(body) >= 3


def clean_title(text: str) -> str:
    """Keep the real sentence. Drop follow/handle promos, @mentions, and extra hashtags."""
    raw = clean_caption(text or "")
    for pattern in _PROMOS:
        raw = pattern.sub(" ", raw)
    raw = _MENTION.sub(" ", raw)
    raw = _OTHER_HASH.sub(" ", raw)
    raw = re.sub(r"[ \t]+", " ", raw)
    raw = re.sub(r" *\n *", "\n", raw)
    lines = []
    for line in raw.splitlines():
        trimmed = line.strip(" \t-–—|•·")
        while True:
            nxt = _EDGE_EMOJI.sub("", trimmed).strip(" \t-–—|•·")
            if nxt == trimmed:
                break
            trimmed = nxt
        if trimmed:
            lines.append(trimmed)
    cleaned = "\n".join(lines).strip()
    if _SHORTS.search(cleaned):
        cleaned = _SHORTS.sub("", cleaned)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
        cleaned = f"{cleaned} #Shorts".strip()
    return cleaned


def build_caption(description: str | None, title: str | None) -> str:
    """The post text, reduced to the actual title. Empty when nothing meaningful remains."""
    for raw in (description, title):
        cleaned = clean_title(raw or "")
        if _meaningful(cleaned):
            return cleaned
    return ""


def repost_caption(description: str | None, title: str | None, generated: str = "") -> str:
    """Use the cleaned source title, or a cleaned Gemini line when the source is only promo."""
    cleaned = build_caption(description, title)
    if _meaningful(cleaned):
        return cleaned
    return clean_title(generated)


def youtube_title(caption: str) -> str:
    cleaned = clean_title(caption)
    line = ""
    for part in cleaned.splitlines():
        if _meaningful(part):
            line = part.strip()
            break
    if not line:
        line = "Repost"
    if _SHORTS.search(line):
        return line[:100]
    suffix = " #Shorts"
    return line[: 100 - len(suffix)].rstrip() + suffix


def _store_path() -> Path:
    folder = config.data_dir() / "social"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "reposts.json"


def _files_dir() -> Path:
    folder = config.data_dir() / "social" / "reposts" / "files"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _cookies_for(url: str) -> Path | None:
    host = urllib.parse.urlparse(url).netloc.lower()
    name = "instagram.txt" if "instagram" in host else "x.txt"
    path = config.data_dir() / "social" / "cookies" / name
    if path.is_file() and path.stat().st_size > 0:
        return path
    return None


def _read() -> list[dict]:
    path = _store_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _write(rows: list[dict]) -> None:
    path = _store_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def list_jobs() -> list[dict]:
    with _lock:
        rows = _read()
    rows.sort(key=lambda row: row.get("createdAt") or "", reverse=True)
    return rows


def _update(job_id: str, mutate) -> dict | None:
    with _lock:
        rows = _read()
        found = None
        for row in rows:
            if row.get("id") == job_id:
                mutate(row)
                found = row
                break
        if found is not None:
            _write(rows)
        return found


def create(url: str, platforms: list[str] | None = None) -> dict:
    from .social_post import connected

    clean = validate_repost_url(url)
    wanted = [name for name in (platforms or list(PLATFORMS)) if name in PLATFORMS]
    if not wanted:
        raise ValueError("Pick YouTube or Instagram.")
    live = set(connected(wanted))
    slots = []
    for name in wanted:
        if name in live:
            slots.append({"platform": name, "state": "queued", "url": "", "error": "", "id": ""})
        else:
            label = "YouTube" if name == "youtube" else "Instagram"
            slots.append({"platform": name, "state": "skipped", "url": "", "error": f"{label} is not connected.", "id": ""})
    job = {
        "id": uuid.uuid4().hex[:12],
        "url": clean,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "phase": "queued" if any(slot["state"] == "queued" for slot in slots) else "done",
        "error": "",
        "warning": "",
        "file": "",
        "caption": "",
        "title": "",
        "platforms": slots,
    }
    with _lock:
        rows = _read()
        rows.append(job)
        _write(rows)
    if job["phase"] == "queued":
        _enqueue(job["id"])
    return job


def retry(job_id: str, platform: str | None = None) -> dict:
    with _lock:
        rows = _read()
        job = next((row for row in rows if row.get("id") == job_id), None)
        if job is None:
            raise KeyError(job_id)
        names = [platform] if platform else [slot["platform"] for slot in job["platforms"] if slot["state"] == "error"]
        if platform and platform not in PLATFORMS:
            raise ValueError("Retry YouTube or Instagram.")
        touched = False
        for slot in job["platforms"]:
            if slot["state"] == "skipped":
                continue
            if names and slot["platform"] not in names and slot["state"] != "error":
                continue
            if platform and slot["platform"] != platform:
                continue
            if slot["state"] in {"error", "queued"} or (not platform and job.get("error")):
                slot["state"] = "queued"
                slot["error"] = ""
                touched = True
        if job.get("error") and not platform:
            job["error"] = ""
            touched = True
            for slot in job["platforms"]:
                if slot["state"] != "skipped":
                    slot["state"] = "queued"
                    slot["error"] = ""
        if not touched:
            raise ValueError("Nothing failed on that repost.")
        job["phase"] = "queued"
        _write(rows)
    _enqueue(job_id)
    return job


def _enqueue(job_id: str) -> None:
    ensure_worker()
    with _lock:
        if job_id not in _queue:
            _queue.append(job_id)
    _wake.set()


def ensure_worker() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="storycut-repost", daemon=True).start()


def recover() -> None:
    """Queued jobs start again. A job stopped mid-download or mid-upload is marked failed."""
    with _lock:
        rows = _read()
        changed = False
        resume: list[str] = []
        for row in rows:
            phase = row.get("phase")
            if phase == "queued":
                resume.append(row["id"])
            elif phase in {"downloading", "uploading"}:
                row["phase"] = "failed"
                row["error"] = row.get("error") or "interrupted (app restarted)"
                for slot in row.get("platforms") or []:
                    if slot.get("state") in {"queued", "downloading", "uploading"}:
                        slot["state"] = "error"
                        slot["error"] = slot.get("error") or "interrupted (app restarted)"
                changed = True
        if changed:
            _write(rows)
    for job_id in resume:
        _enqueue(job_id)


def _loop() -> None:
    while True:
        _wake.wait(timeout=2)
        _wake.clear()
        while True:
            with _lock:
                if not _queue:
                    break
                job_id = _queue.pop(0)
            try:
                _process(job_id)
            except Exception:
                log.exception("repost %s failed", job_id)


def _process(job_id: str) -> None:
    with _lock:
        job = next((row for row in _read() if row.get("id") == job_id), None)
    if not job or job.get("phase") not in {"queued", "downloading", "uploading"}:
        return
    path = Path(job["file"]) if job.get("file") else None
    try:
        if path is None or not path.is_file():
            _update(job_id, lambda row: row.update(phase="downloading", error="", step="Downloading video"))
            t_dl = time.monotonic()
            path, info = _download(job["url"], job_id)
            log.info("repost %s: downloaded in %.1fs", job_id, time.monotonic() - t_dl)
            caption = build_caption(info.get("description"), info.get("title"))
            if not _meaningful(caption):
                caption = clean_title(_generate_caption(job["url"]))
            title = youtube_title(caption)
            saved = str(path)

            def _remember(row: dict) -> None:
                row["file"] = saved
                row["caption"] = caption
                row["title"] = title

            _update(job_id, _remember)
        else:
            caption = job.get("caption") or ""
            title = job.get("title") or youtube_title(caption)
        warning = _note_shape(path)
        _step(job_id, "Preparing video")
        t0 = time.monotonic()
        prepared, encoded = _prepare(path)
        if encoded:
            log.info("repost %s: prepared video in %.1fs", job_id, time.monotonic() - t0)
            path = prepared
            try:
                f = probe_facts(path)
                note = f"Prepared {f['width']}x{f['height']} Shorts/Reels file."
            except Exception:
                note = "Prepared the video for Shorts/Reels."
            warning = f"{note} {warning}".strip()
        if warning:
            log.info("repost %s: %s", job_id, warning)
        _update(job_id, lambda row, w=warning, f=str(path): row.update(warning=w, file=f))
        _upload(job_id, path, title, caption)
    except Exception as exc:
        message = (str(exc).strip() or exc.__class__.__name__)[:500]

        def fail(row: dict) -> None:
            row["phase"] = "failed"
            row["error"] = message
            for slot in row.get("platforms") or []:
                if slot.get("state") in {"queued", "downloading", "uploading"}:
                    slot["state"] = "error"
                    slot["error"] = message

        _update(job_id, fail)


def _download(url: str, job_id: str) -> tuple[Path, dict]:
    folder = _files_dir() / job_id
    if folder.exists():
        for child in folder.iterdir():
            child.unlink(missing_ok=True)
    else:
        folder.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--newline",
        "--ignore-config",
        "--no-playlist",
        "--no-live-from-start",
        "-f",
        YTDLP_FORMAT,
        "--merge-output-format",
        "mp4",
        "--write-info-json",
        "-o",
        str(folder / "video.%(ext)s"),
    ]
    cookies = _cookies_for(url)
    if cookies:
        cmd.extend(["--cookies", str(cookies)])
    cmd.append(url)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail: list[str] = []
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            text = line.strip()
            if text:
                tail.append(text)
                tail = tail[-20:]
        code = proc.wait()
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    output = " ".join(tail)
    if code != 0:
        raise RuntimeError(_download_error(url, output))
    videos = [path for path in folder.glob("video.*") if path.suffix.lower() == ".mp4"]
    if not videos:
        videos = [path for path in folder.iterdir() if path.suffix.lower() not in {".json", ".part", ".ytdl"}]
    if not videos:
        raise RuntimeError(_download_error(url, output or "Download finished without a video file."))
    info: dict = {}
    sidecar = folder / "video.info.json"
    if sidecar.is_file():
        try:
            info = json.loads(sidecar.read_text(encoding="utf-8"))
        except ValueError:
            info = {}
        sidecar.unlink(missing_ok=True)
    return videos[0], info


def _download_error(url: str, output: str) -> str:
    low = output.lower()
    host = urllib.parse.urlparse(url).netloc.lower()
    if any(hint in low for hint in _LOGIN):
        kind = "instagram" if "instagram" in host else "x"
        path = config.data_dir() / "social" / "cookies" / f"{kind}.txt"
        return f"A login is required to download this {kind} video. Add a Netscape cookies file at {path} and retry."
    detail = output[-400:].strip()
    return "Download failed. " + detail if detail else "Download failed."


def _generate_caption(url: str) -> str:
    import os

    if not os.environ.get("GEMINI_API_KEY", "").strip():
        log.warning("repost caption empty and GEMINI_API_KEY is not set")
        return ""
    try:
        from .hooks import _gemini_json

        payload = _gemini_json(
            "Write one short title for this reposted video. "
            "Do not include follow prompts, @handles, subscribe, like and share, credit lines, or link in bio. "
            "No hashtags except #Shorts. "
            'Return JSON {"caption":"..."}.\n' + url
        )
    except Exception:
        log.exception("repost caption generation failed")
        return ""
    return clean_title(str(payload.get("caption") or ""))


def _facts(path: Path) -> dict:
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        text=True,
    )
    data = json.loads(raw)
    video = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"), {})
    audio = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "audio"), {})
    return {
        "duration": float((data.get("format") or {}).get("duration") or video.get("duration") or 0),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "vcodec": str(video.get("codec_name") or ""),
        "acodec": str(audio.get("codec_name") or ""),
        "hasAudio": bool(audio),
    }


def _note_shape(path: Path) -> str:
    """Only the length is a warning now: non-vertical videos are converted to 1080x1920 before upload."""
    try:
        facts = _facts(path)
    except Exception as exc:
        log.warning("could not probe repost video: %s", exc)
        return ""
    if facts["duration"] > 180.5:
        return f"Note: {facts['duration']:.0f}s long, over 3 minutes, so YouTube may treat it as a normal video."
    return ""


def _to_shorts_format(path: Path) -> tuple[Path, bool]:
    """Convert a non-vertical video to 1080x1920. Returns (path, converted)."""
    from .ig_encode import to_shorts_format

    out = to_shorts_format(path)
    return out, out != path


def _step(job_id: str, text: str) -> None:
    _update(job_id, lambda row: row.update(step=text))




def _prepare(path: Path) -> tuple[Path, bool]:
    """One ffmpeg pass at most: vertical Shorts canvas + Instagram-compatible codecs, shared by both platforms."""
    from .ig_encode import prepare_for_post

    return prepare_for_post(path)


def _ensure_ig_codecs(path: Path) -> Path:
    from .ig_encode import ensure_ig_codecs

    return ensure_ig_codecs(path)


def _upload(job_id: str, path: Path, title: str, caption: str) -> None:
    from .learnings import record_success
    from .social.core import release_issued, upload_one
    from .social.platforms.shorts import check_short

    _update(job_id, lambda row: row.update(phase="uploading"))
    with _lock:
        job = next((row for row in _read() if row.get("id") == job_id), None) or {}
    duration = 0.0
    try:
        duration = float(_facts(path).get("duration") or 0)
    except Exception:
        duration = 0.0
    short_ok, short_msg = check_short(path)
    def post_one(name: str) -> None:
        started = time.monotonic()
        _update(job_id, lambda row, platform=name: _slot(row, platform).update(state="uploading", error=""))
        try:
            if name == "youtube":
                from .social.platforms import youtube

                result = youtube.upload(path, title, caption, shorts=bool(short_ok))
                if not short_ok:
                    log.warning("repost %s youtube: %s", job_id, short_msg)
            else:
                result = upload_one(name, path, title, caption, "")
            url = str(result.get("url") or "")
            post_id = str(result.get("id") or url)
            _update(
                job_id,
                lambda row, platform=name, post_url=url, posted=post_id: _slot(row, platform).update(
                    state="done", url=post_url, id=posted, error=""
                ),
            )
            record_success(
                {
                    "id": job_id,
                    "title": title,
                    "source": {"filename": job.get("url") or path.name},
                    "shorts": [{"id": job_id, "text": title, "hook": "", "duration": duration, "score": None, "reason": "repost"}],
                },
                0,
                {"platform": name, "id": post_id, "url": url, "state": "done"},
            )
        except Exception as exc:
            message = str(exc).strip() or exc.__class__.__name__
            _update(
                job_id,
                lambda row, platform=name, message=message[:500]: _slot(row, platform).update(state="error", error=message),
            )
        release_issued()
        log.info("repost %s %s finished in %.1fs", job_id, name, time.monotonic() - started)

    todo = [slot["platform"] for slot in job.get("platforms") or [] if slot.get("state") not in {"skipped", "done"}]
    _step(job_id, "Uploading to " + " and ".join({"youtube": "YouTube", "instagram": "Instagram"}.get(n, n) for n in todo))
    if len(todo) > 1:
        # YouTube and Instagram upload at the same time; each thread releases only its own public links.
        workers = [threading.Thread(target=post_one, args=(n,), name=f"repost-{n}", daemon=True) for n in todo]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
    else:
        for n in todo:
            post_one(n)
    release_issued()
    with _lock:
        rows = _read()
        current = next((row for row in rows if row.get("id") == job_id), None)
        if current is None:
            return
        states = [slot["state"] for slot in current["platforms"] if slot["state"] != "skipped"]
        if states and all(state == "done" for state in states):
            _delete_file(current)
            current["phase"] = "done"
            current["error"] = ""
        elif any(state == "done" for state in states):
            current["phase"] = "done"
        else:
            current["phase"] = "failed"
            if not current.get("error"):
                current["error"] = next((slot["error"] for slot in current["platforms"] if slot.get("error")), "Upload failed.")
        _write(rows)


def _slot(row: dict, platform: str) -> dict:
    for slot in row.get("platforms") or []:
        if slot.get("platform") == platform:
            return slot
    raise KeyError(platform)


def _delete_file(row: dict) -> None:
    raw = row.get("file") or ""
    row["file"] = ""
    if not raw:
        return
    path = Path(raw)
    path.unlink(missing_ok=True)
    if path.parent.name == row.get("id") and path.parent.is_dir():
        for child in path.parent.iterdir():
            child.unlink(missing_ok=True)
        path.parent.rmdir()


def cleanup_old_files(now: datetime | None = None) -> int:
    """Drop downloaded videos older than 48 hours. The job list stays."""
    current = now or datetime.now(timezone.utc)
    cutoff = current - timedelta(hours=48)
    removed = 0
    folder = config.data_dir() / "social" / "reposts" / "files"
    if folder.is_dir():
        for path in folder.iterdir():
            try:
                modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            except OSError:
                continue
            if modified >= cutoff:
                continue
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
            removed += 1
    with _lock:
        rows = _read()
        changed = False
        for row in rows:
            raw = row.get("file") or ""
            if raw and not Path(raw).is_file():
                row["file"] = ""
                changed = True
        if changed:
            _write(rows)
    if removed:
        log.info("removed %s expired repost download(s)", removed)
    return removed
