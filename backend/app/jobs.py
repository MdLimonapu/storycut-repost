"""One shorts job at a time. Shorts are made only by OpenShorts."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .media import RenderCancelled, output_size, probe, run_ffmpeg, write_poster
from .names import source_title
from .storage import (
    job_path,
    load_job,
    load_project,
    new_id,
    project_dir,
    read_json,
    save_project,
    update_job,
    update_project,
    write_json,
)

log = logging.getLogger("storycut")
_EXECUTOR: ThreadPoolExecutor | None = None


def _pool() -> ThreadPoolExecutor:
    global _EXECUTOR
    if _EXECUTOR is None or _EXECUTOR._shutdown:  # type: ignore[attr-defined]
        _EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="storycut")
    return _EXECUTOR


_STAGE_SPAN = {
    "ingest": (0.0, 0.22),
    "probe": (0.22, 0.28),
    "shorts": (0.28, 0.98),
    "done": (1.0, 1.0),
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def shutdown() -> None:
    global _EXECUTOR
    if _EXECUTOR is not None:
        _EXECUTOR.shutdown(wait=False, cancel_futures=True)
        _EXECUTOR = None


def recover() -> None:
    folder = config.data_dir() / "jobs"
    for path in folder.glob("*.json"):
        try:
            job = read_json(path)
        except (OSError, ValueError):
            continue
        if job.get("status") in {"queued", "running"}:
            job["status"] = "error"
            job["stage"] = "done"
            job["error"] = (
                "The server restarted before this job finished. "
                "On a free Space the disk may also have been wiped. Start again."
            )
            job["message"] = job["error"]
            write_json(path, job)


def _touch(job_id: str, stage: str, inner: float, message: str) -> None:
    start, end = _STAGE_SPAN.get(stage, (0, 1))
    progress = start + (end - start) * max(0.0, min(1.0, inner))

    def mutate(job: dict) -> None:
        if job.get("cancelRequested"):
            raise RenderCancelled()
        job["status"] = "running"
        job["stage"] = stage
        job["progress"] = round(progress, 4)
        job["message"] = message
        logs = job.setdefault("logs", [])
        if not logs or logs[-1].get("m") != message:
            logs.append({"t": now(), "m": message})
        job["logs"] = logs[-200:]

    update_job(job_id, mutate)


def cancelled(job_id: str) -> bool:
    try:
        return bool(load_job(job_id).get("cancelRequested"))
    except OSError:
        return False


def _source_path(project: dict) -> Path:
    name = (project.get("source") or {}).get("media") or "source.mp4"
    return project_dir(project["id"]) / name


_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}


def _host(url: str) -> str:
    return urllib.parse.urlparse(url.strip()).netloc.lower().split(":")[0]


def is_twitch(url: str) -> bool:
    host = _host(url)
    return host == "twitch.tv" or host.endswith(".twitch.tv")


def validate_source_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    host = _host(url)
    if parsed.scheme not in {"http", "https"} or not (host in _YOUTUBE_HOSTS or is_twitch(url)):
        raise ValueError("Paste a YouTube or Twitch link to a video you have the rights to use.")
    return url.strip()


def validate_youtube(url: str) -> str:
    """YouTube and Twitch. The old name stays so existing callers keep working."""
    return validate_source_url(url)


def _parse_number(value: str) -> float | None:
    text = value.strip()
    if text.lower() in {"", "na", "none", "null"}:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if number < 0:
        return None
    return number


def _ytdlp_argv(url: str, *extra: str, live_from_start: bool = False, playlist: bool = False) -> list[str]:
    """YouTube keeps /etc/yt-dlp.conf. Twitch skips cookies and PO-token settings in that file."""
    cmd = [sys.executable, "-m", "yt_dlp", "--newline"]
    if not playlist:
        cmd.append("--no-playlist")
    cmd.append("--live-from-start" if live_from_start else "--no-live-from-start")
    if is_twitch(url):
        cmd.append("--ignore-config")
    cmd.extend(extra)
    cmd.append(url)
    return cmd


def _video_downloads(folder: Path) -> list[Path]:
    """yt-dlp also writes .info.json, .part, and .ytdl next to the video."""
    sidecars = (".json", ".part", ".ytdl")
    return sorted(path for path in folder.glob("incoming.*") if not path.name.lower().endswith(sidecars))


def _run_ytdlp(cmd: list[str], dest: Path, job_id: str) -> str:
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail: list[str] = []
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if cancelled(job_id):
                proc.terminate()
                raise RenderCancelled()
            text = line.strip()
            if not text:
                continue
            tail.append(text)
            tail = tail[-12:]
            if "%" in text or text.startswith("[download]"):
                _touch(job_id, "ingest", 0.5, text[-180:])
        code = proc.wait()
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if code != 0:
        detail = " ".join(tail)[-500:]
        raise RuntimeError("Download failed. " + detail)
    incoming = _video_downloads(dest.parent)
    if not incoming:
        raise RuntimeError("Download finished without a video file.")
    downloaded = incoming[0]
    if downloaded.suffix.lower() != dest.suffix.lower():
        run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(downloaded),
                "-c",
                "copy",
                str(dest),
            ]
        )
        downloaded.unlink(missing_ok=True)
    else:
        downloaded.replace(dest)
    info_files = sorted(dest.parent.glob("incoming*.info.json"))
    title = ""
    for info_path in info_files:
        try:
            title = str(read_json(info_path).get("title") or "") or title
        except (OSError, ValueError):
            title = title
        info_path.unlink(missing_ok=True)
    return title


def source_format(max_side: int) -> str:
    """Prefer a side at most max_side. Width covers vertical video; height covers landscape."""
    return (
        f"bv*[height<={max_side}][ext=mp4]+ba[ext=m4a]/"
        f"bv*[width<={max_side}][ext=mp4]+ba[ext=m4a]/"
        f"b[height<={max_side}][ext=mp4]/b[width<={max_side}][ext=mp4]/b/bv*+ba/best"
    )


def _download_youtube(url: str, dest: Path, job_id: str) -> str:
    height = config.yt_max_height()
    template = str(dest.parent / "incoming.%(ext)s")
    _touch(job_id, "ingest", 0.15, "Downloading the video")
    cmd = _ytdlp_argv(
        url,
        "-f",
        source_format(height),
        "--merge-output-format",
        "mp4",
        "--write-info-json",
        "-o",
        template,
    )
    return _run_ytdlp(cmd, dest, job_id)


def _probe_remote(url: str) -> dict:
    cmd = _ytdlp_argv(
        url,
        "--skip-download",
        "--no-warnings",
        "--print",
        "is_live:%(is_live)s",
        "--print",
        "live_status:%(live_status)s",
        "--print",
        "title:%(title)s",
        "--print",
        "duration:%(duration)s",
    )
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Timed out asking whether this stream is live.") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError("Could not read that link. " + detail[-500:])
    is_live = False
    status = ""
    title = ""
    duration = None
    for line in (result.stdout or "").splitlines():
        if line.startswith("is_live:"):
            is_live = line.split(":", 1)[1].strip().lower() == "true"
        elif line.startswith("live_status:"):
            status = line.split(":", 1)[1].strip()
        elif line.startswith("title:"):
            title = line.split(":", 1)[1].strip()
        elif line.startswith("duration:"):
            duration = _parse_number(line.split(":", 1)[1])
    if status == "is_live":
        is_live = True
    return {"is_live": is_live, "live_status": status, "title": title, "duration": duration}


def _acquire_remote(url: str, dest: Path, job_id: str, request: dict) -> tuple[str, list[str]]:
    del request
    _touch(job_id, "ingest", 0.05, "Checking the link")
    meta = _probe_remote(url)
    title = str(meta.get("title") or "")
    if meta.get("is_live"):
        raise RuntimeError(
            "Live streams are not supported. Paste a finished YouTube or Twitch video, or upload a file."
        )
    downloaded = _download_youtube(url, dest, job_id)
    return downloaded or title, []


def _take_upload(upload_id: str, dest: Path) -> str:
    root = config.data_dir() / "uploads" / upload_id
    meta_path = root / "meta.json"
    if not meta_path.exists():
        raise RuntimeError("That upload is missing. Send the file again.")
    meta = read_json(meta_path)
    ready = root / "file"
    if not ready.exists():
        raise RuntimeError("That upload is not finished.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(ready), dest)
    shutil.rmtree(root, ignore_errors=True)
    return str(meta.get("filename") or dest.name)


def _stub_project(project_id: str, title: str, filename: str, media: str, request: dict, info: dict) -> dict:
    stamp = now()
    max_shorts = int(request.get("maxShorts") or 0)
    return {
        "version": 1,
        "id": project_id,
        "title": title[:120] or "Untitled",
        "createdAt": stamp,
        "updatedAt": stamp,
        "source": {
            "filename": filename,
            "media": media,
            "duration": info["duration"],
            "width": info["width"],
            "height": info["height"],
            "hasAudio": info["hasAudio"],
        },
        "settings": {
            "resolution": request["resolution"],
            "captionsEnabled": bool(request.get("captions")),
            "hookText": bool(request.get("hookText", True)),
            "maxShorts": max_shorts,
            "autoPost": bool(request.get("autoPost")),
        },
        "shorts": [],
        "renders": {},
        "notes": [],
    }


def _link_project(job_id: str, project_id: str) -> None:
    def mutate(job: dict) -> None:
        job["projectId"] = project_id

    update_job(job_id, mutate)


def _prepare_source(job_id: str, request: dict, folder: Path) -> tuple[Path, str, str, list[str]]:
    dest = folder / "source.mp4"
    if request["kind"] == "youtube":
        remote_title, notes = _acquire_remote(request["youtubeUrl"], dest, job_id, request)
        title = source_title("video.mp4", remote_title)
        return dest, f"{title}.mp4", title, notes
    filename = _take_upload(request["uploadId"], dest)
    title = source_title(filename)
    return dest, filename, title, []


def _fit_short(path: Path, width: int, height: int) -> None:
    info = probe(path)
    if int(info["width"]) == width and int(info["height"]) == height:
        return
    fitted = path.with_suffix(".fit.mp4")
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
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(fitted),
        ]
    )
    fitted.replace(path)


def _export_size(project: dict) -> tuple[int, int]:
    source = _source_path(project)
    info = probe(source)
    preset = (project.get("settings") or {}).get("resolution") or "720p"
    return output_size(preset, int(info["width"]), int(info["height"]), vertical=True)


def _render_shorts(project: dict, job_id: str) -> None:
    from .openshorts_shorts import gemini_key, openshorts_available

    if not openshorts_available():
        raise RuntimeError("OpenShorts is not installed in this image.")
    if not gemini_key():
        raise RuntimeError("OpenShorts needs GEMINI_API_KEY to choose clips. None is set.")
    settings = project.get("settings") or {}
    max_shorts = int(settings.get("maxShorts") or 0) or None
    captions = bool(settings.get("captionsEnabled"))
    hook_text = bool(settings.get("hookText", True))
    _render_shorts_openshorts(project, job_id, max_shorts, captions, hook_text)
    if settings.get("autoPost"):
        from .social_post import auto_post

        try:
            auto_post(project, job_id)
        except Exception as exc:
            project.setdefault("notes", []).append("Auto-post failed: " + (str(exc).strip() or exc.__class__.__name__)[:300])
            project["notes"] = project["notes"][-12:]
            save_project(project)


def _render_shorts_openshorts(project: dict, job_id: str, max_shorts: int | None, captions: bool, hook_text: bool = True) -> None:
    from .hooks import burn_hook, fill_missing_hooks, trim_hook
    from .learnings import record_candidates
    from .openshorts_shorts import run_openshorts

    source = _source_path(project)
    work = project_dir(project["id"]) / "openshorts"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    _touch(job_id, "shorts", 0.05, "OpenShorts is choosing and framing shorts")

    def on_line(text: str) -> None:
        if cancelled(job_id):
            raise RenderCancelled()
        _touch(job_id, "shorts", 0.45, "OpenShorts · " + text[-160:])

    clips, metas = run_openshorts(
        source,
        work,
        max_shorts=max_shorts,
        captions=captions,
        on_line=on_line,
    )
    if max_shorts:
        clips = clips[:max_shorts]
        metas = metas[:max_shorts]
    if not clips:
        raise RuntimeError("OpenShorts finished without a vertical clip.")
    width, height = _export_size(project)
    renders = project_dir(project["id"]) / "renders"
    renders.mkdir(parents=True, exist_ok=True)
    metas = list(metas)
    hooks = fill_missing_hooks(metas) if hook_text else [""] * len(clips)
    items = []
    for index, clip in enumerate(clips):
        if cancelled(job_id):
            raise RenderCancelled()
        clean = renders / f"short-{index}.clean.mp4"
        target = renders / f"short-{index}.mp4"
        shutil.copy2(clip, clean)
        _touch(job_id, "shorts", 0.7 + 0.25 * (index / len(clips)), f"Fitting short {index + 1} to {width}×{height}")
        _fit_short(clean, width, height)
        hook = trim_hook(hooks[index] if index < len(hooks) else "")
        if hook_text and hook:
            burn_hook(clean, target, hook)
        else:
            shutil.copy2(clean, target)
        try:
            write_poster(target, renders / f"short-{index}.jpg")
        except Exception:
            log.exception("poster failed for short %s", index)
        duration = 0.0
        try:
            duration = float(probe(target).get("duration") or 0)
        except Exception:
            log.exception("probe failed for short %s", index)
        meta = metas[index] if index < len(metas) else {}
        title = str(meta.get("video_title_for_youtube_short") or clip.stem)
        items.append(
            {
                "id": new_id(),
                "text": title,
                "engine": "openshorts",
                "score": meta.get("predicted_score"),
                "reason": str(meta.get("why") or meta.get("reason") or ""),
                "hook": hook,
                "duration": duration,
                "titles": {
                    "youtube": str(meta.get("video_title_for_youtube_short") or title),
                    "tiktok": str(meta.get("video_description_for_tiktok") or ""),
                    "instagram": str(meta.get("video_description_for_instagram") or ""),
                },
                "posts": [],
            }
        )
    notes = list(project.get("notes") or [])
    notes.append(f"Shorts were made by OpenShorts ({len(items)} vertical clips).")
    project["shorts"] = items
    project["notes"] = notes[-12:]
    project["updatedAt"] = now()
    save_project(project)
    try:
        record_candidates(project)
    except Exception:
        log.exception("candidate history failed")
    _touch(job_id, "shorts", 1, f"OpenShorts finished {len(items)} short{'s' if len(items) != 1 else ''}.")


def _reopen_project(job_id: str, request: dict) -> dict:
    """Retry uses the source file already saved for this project."""
    project_id = str(request.get("projectId") or "")
    project = load_project(project_id)
    source = _source_path(project)
    if not source.is_file() or source.stat().st_size <= 0:
        raise RuntimeError("The video file is gone, so this job cannot be retried without downloading again.")
    _touch(job_id, "probe", 1, "Using the video already on disk")
    renders = project_dir(project_id) / "renders"
    if renders.exists():
        for path in list(renders.glob("short-*.mp4")) + list(renders.glob("short-*.jpg")):
            path.unlink(missing_ok=True)
    kept = []
    for note in project.get("notes") or []:
        if note.startswith("OpenShorts") or "local cutter" in note or note.startswith("Shorts were made"):
            continue
        kept.append(note)
    project["notes"] = kept
    project["shorts"] = []
    project["updatedAt"] = now()
    save_project(project)
    _link_project(job_id, project_id)
    return project


def execute(job_id: str) -> None:
    job = load_job(job_id)
    request = job["request"]
    try:
        if request.get("kind") == "retry":
            project = _reopen_project(job_id, request)
        else:
            project_id = new_id()
            folder = project_dir(project_id)
            folder.mkdir(parents=True, exist_ok=True)
            source, filename, title, source_notes = _prepare_source(job_id, request, folder)
            _touch(job_id, "probe", 0.4, "Reading duration and picture size")
            info = probe(source)
            project = _stub_project(project_id, title, Path(filename).name, source.name, request, info)
            if source_notes:
                project["notes"] = [note for note in source_notes if note]
            save_project(project)
            _link_project(job_id, project_id)
            update_job(job_id, lambda current: current.update(title=title))
        _render_shorts(project, job_id)
        project_id = project["id"]
        fresh = update_project(project_id, lambda current: current)
        count = len(fresh.get("shorts") or [])
        _touch(job_id, "done", 1, f"Ready. {count} short{'s' if count != 1 else ''} from OpenShorts.")
        update_job(
            job_id,
            lambda current: current.update(status="done", progress=1, stage="done", error=None),
        )
    except RenderCancelled:
        update_job(
            job_id,
            lambda current: current.update(status="cancelled", message="Cancelled", error=None),
        )
    except Exception as exc:
        log.exception("job %s failed", job_id)
        message = str(exc).strip() or exc.__class__.__name__
        update_job(
            job_id,
            lambda current: current.update(status="error", message=message[:800], error=message[:800]),
        )


def list_stored_jobs() -> list[dict]:
    folder = config.data_dir() / "jobs"
    found = []
    for path in folder.glob("*.json"):
        try:
            found.append(read_json(path))
        except (OSError, ValueError):
            continue
    return found


def queue_ahead_map(stored: list[dict] | None = None) -> dict[str, int]:
    """How many active jobs are in front of each queued or running job."""
    jobs = list_stored_jobs() if stored is None else stored
    active = [job for job in jobs if job.get("status") in {"queued", "running"}]
    active.sort(key=lambda job: (job.get("createdAt") or "", job.get("id") or ""))
    return {job["id"]: index for index, job in enumerate(active)}


def enqueue(job: dict) -> dict:
    path = job_path(job["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, job)
    _pool().submit(_safe, job["id"])
    return job


def _safe(job_id: str) -> None:
    try:
        execute(job_id)
    except Exception:
        log.exception("unhandled job failure %s", job_id)


def new_job(request: dict, title: str) -> dict:
    job = {
        "id": new_id(),
        "status": "queued",
        "stage": "ingest",
        "progress": 0,
        "message": "Queued",
        "logs": [{"t": now(), "m": "Queued"}],
        "projectId": request.get("projectId"),
        "error": None,
        "cancelRequested": False,
        "createdAt": now(),
        "title": title[:120],
        "request": request,
    }
    return enqueue(job)


def delete_job(job_id: str) -> None:
    """Cancel a running job, then remove its files and the row."""
    path = job_path(job_id)
    if not path.exists():
        raise FileNotFoundError(job_id)
    job = load_job(job_id)
    if job.get("status") in {"queued", "running"}:
        try:
            request_cancel(job_id)
        except OSError:
            pass
    project_id = job.get("projectId")
    if project_id:
        shutil.rmtree(project_dir(str(project_id)), ignore_errors=True)
    path.unlink(missing_ok=True)
    from .schedule import _write_mirror

    _write_mirror()


def delete_project(project_id: str) -> None:
    folder = project_dir(project_id)
    if not folder.exists():
        raise FileNotFoundError(project_id)
    for job in list_stored_jobs():
        if str(job.get("projectId") or "") != project_id:
            continue
        if job.get("status") in {"queued", "running"} and job.get("id"):
            try:
                request_cancel(str(job["id"]))
            except OSError:
                pass
        job_path(str(job["id"])).unlink(missing_ok=True)
    shutil.rmtree(folder, ignore_errors=True)
    from .schedule import _write_mirror

    _write_mirror()


def retry_job(job_id: str) -> dict:
    """Queue the same job again. The source file stays where the first run saved it."""
    path = job_path(job_id)
    if not path.exists():
        raise FileNotFoundError(job_id)
    job = load_job(job_id)
    if job.get("status") != "error":
        raise ValueError("Only a failed job can be retried.")
    project_id = job.get("projectId")
    if not project_id:
        raise ValueError("This job failed before the video was saved. Start it again.")
    project = load_project(str(project_id))
    source = project_dir(str(project_id)) / ((project.get("source") or {}).get("media") or "source.mp4")
    if not source.is_file() or source.stat().st_size <= 0:
        raise ValueError("The video file is gone, so this job cannot be retried without downloading again.")
    request = dict(job.get("request") or {})
    request["kind"] = "retry"
    request["projectId"] = project_id
    job["request"] = request
    job["status"] = "queued"
    job["stage"] = "shorts"
    job["progress"] = 0
    job["message"] = "Retrying with the video already on disk"
    job["error"] = None
    job["cancelRequested"] = False
    logs = job.setdefault("logs", [])
    logs.append({"t": now(), "m": "Retrying with the video already on disk"})
    job["logs"] = logs[-200:]
    return enqueue(job)


def request_cancel(job_id: str) -> dict:
    def mutate(job: dict) -> None:
        if job.get("status") in {"done", "error", "cancelled"}:
            return
        job["cancelRequested"] = True
        job["message"] = "Cancelling…"

    return update_job(job_id, mutate)
