"""Storycut HTTP API and the built frontend."""

from __future__ import annotations

import io
import logging
import re
import shutil
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth, config, jobs
from .names import clean_title, download_name
from .media import probe, video_encoder, write_poster
from .openshorts_shorts import gemini_key, openshorts_available
from .retention import cleanup_expired, deletes_in_hours, reset_workspace
from . import schedule as post_schedule
from .social import core as social_core
from .social.platforms import instagram, meta, tiktok, x, youtube
from .social_post import enqueue as enqueue_post
from .social_post import post_status
from .storage import load_project, new_id, project_dir, project_path, read_json, write_json

log = logging.getLogger("storycut")
ID_RE = re.compile(r"^[a-f0-9]{32}$")
PUBLIC_API = {"/api/health", "/api/login"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _check_id(value: str) -> str:
    if not ID_RE.fullmatch(value or ""):
        raise HTTPException(404, "Not found")
    return value


def _source_file(project: dict) -> Path:
    name = (project.get("source") or {}).get("media") or "source.mp4"
    return project_dir(project["id"]) / name


class LoginBody(BaseModel):
    password: str = ""


class UploadInit(BaseModel):
    filename: str
    size: int = Field(ge=1)
    totalChunks: int = Field(ge=1, le=20000)


class JobBody(BaseModel):
    uploadId: str | None = None
    youtubeUrl: str | None = None
    sourceUrl: str | None = None
    captions: bool = False
    resolution: str | None = None
    maxShorts: int = 0
    autoPost: bool = False
    hookText: bool = True
    title: str | None = None


def _validate(body: JobBody) -> dict:
    if body.maxShorts != 0 and not 1 <= body.maxShorts <= 12:
        raise HTTPException(400, "Max shorts must be automatic, or between 1 and 12.")
    resolution = body.resolution or config.default_resolution()
    if resolution not in config.RESOLUTIONS:
        raise HTTPException(400, "Resolution must be 720p, 1080p, or 4k.")
    return {
        "captions": bool(body.captions),
        "resolution": resolution,
        "maxShorts": int(body.maxShorts or 0),
        "autoPost": bool(body.autoPost),
        "hookText": bool(body.hookText),
        "title": (body.title or "").strip()[:120],
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    config.data_dir()
    jobs.recover()
    stop_cleanup = threading.Event()

    def _cleanup_loop() -> None:
        while not stop_cleanup.is_set():
            try:
                cleanup_expired()
            except Exception:
                logging.getLogger("storycut").exception("cleanup failed")
            stop_cleanup.wait(3600)

    threading.Thread(target=_cleanup_loop, name="storycut-cleanup", daemon=True).start()
    social_core.load_jobs()
    stop_social = threading.Event()
    threading.Thread(target=social_core.scheduler_loop, args=(stop_social,), name="storycut-social", daemon=True).start()
    stop_gallery = threading.Event()
    threading.Thread(target=post_schedule.loop, args=(stop_gallery, 45), name="storycut-gallery-schedule", daemon=True).start()
    from .repost import recover as recover_reposts

    recover_reposts()
    yield
    stop_gallery.set()
    stop_social.set()
    stop_cleanup.set()
    jobs.shutdown()


app = FastAPI(title="Storycut", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:4178",
        "http://localhost:4178",
        "http://127.0.0.1:7860",
        "http://localhost:7860",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def password_gate(request: Request, call_next):
    if not auth.required() or not request.url.path.startswith("/api"):
        return await call_next(request)
    if request.url.path in PUBLIC_API:
        return await call_next(request)
    token = request.cookies.get(auth.COOKIE)
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        token = header.split(" ", 1)[1].strip()
    token = token or request.query_params.get("access_token")
    if not auth.token_ok(token):
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    return await call_next(request)


@app.get("/api/health")
def health():
    try:
        encoder = video_encoder()[0]
    except Exception:
        encoder = "libx264"
    return {
        "ok": True,
        "passwordRequired": auth.required(),
        "defaultResolution": config.default_resolution(),
        "ephemeralDisk": config.ephemeral_disk(),
        "encoder": encoder,
        "ytMaxHeight": config.yt_max_height(),
        "openshorts": openshorts_available(),
        "gemini": bool(gemini_key()),
    }


@app.get("/api/session")
def session():
    return {"ok": True}


@app.post("/api/login")
def login(body: LoginBody):
    if auth.required() and not auth.password_ok(body.password):
        raise HTTPException(401, "Wrong password.")
    response = JSONResponse({"ok": True})
    if auth.required():
        response.set_cookie(
            auth.COOKIE,
            auth.issue_token(),
            httponly=True,
            samesite="lax",
            max_age=14 * 24 * 3600,
            path="/",
        )
    return response


@app.post("/api/logout")
def logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.COOKIE, path="/")
    return response


@app.post("/api/uploads")
def start_upload(body: UploadInit):
    upload_id = new_id()
    folder = config.data_dir() / "uploads" / upload_id
    (folder / "chunks").mkdir(parents=True)
    write_json(
        folder / "meta.json",
        {
            "id": upload_id,
            "filename": Path(body.filename).name[:180] or "video.mp4",
            "size": body.size,
            "totalChunks": body.totalChunks,
            "createdAt": _now(),
        },
    )
    return {"id": upload_id}


@app.put("/api/uploads/{upload_id}/chunks/{index}")
async def upload_chunk(upload_id: str, index: int, request: Request):
    _check_id(upload_id)
    folder = config.data_dir() / "uploads" / upload_id
    meta_path = folder / "meta.json"
    if not meta_path.exists():
        raise HTTPException(404, "Upload not found")
    meta = read_json(meta_path)
    if index < 0 or index >= int(meta["totalChunks"]):
        raise HTTPException(400, "Chunk index is out of range.")
    dest = folder / "chunks" / f"{index:06d}.part"
    written = 0
    with dest.open("wb") as handle:
        async for chunk in request.stream():
            written += len(chunk)
            if written > 16 * 1024 * 1024:
                handle.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, "Chunk is larger than 16 MB.")
            handle.write(chunk)
    if written == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "Empty chunk.")
    return {"ok": True, "bytes": written}


@app.post("/api/uploads/{upload_id}/complete")
def complete_upload(upload_id: str):
    _check_id(upload_id)
    folder = config.data_dir() / "uploads" / upload_id
    meta_path = folder / "meta.json"
    if not meta_path.exists():
        raise HTTPException(404, "Upload not found")
    meta = read_json(meta_path)
    target = folder / "file"
    with target.open("wb") as output:
        for index in range(int(meta["totalChunks"])):
            part = folder / "chunks" / f"{index:06d}.part"
            if not part.exists():
                raise HTTPException(400, f"Missing chunk {index}.")
            with part.open("rb") as incoming:
                shutil.copyfileobj(incoming, output, length=1024 * 1024)
    shutil.rmtree(folder / "chunks", ignore_errors=True)
    meta["status"] = "complete"
    meta["stored"] = target.stat().st_size
    write_json(meta_path, meta)
    return {"id": upload_id, "size": meta["stored"], "filename": meta["filename"]}


@app.post("/api/jobs")
def create_job(body: JobBody):
    fields = _validate(body)
    raw_url = (body.sourceUrl or body.youtubeUrl or "").strip()
    has_upload = bool(body.uploadId)
    has_url = bool(raw_url)
    if has_upload == has_url:
        raise HTTPException(400, "Send a video file or a YouTube or Twitch link.")
    if has_upload:
        _check_id(body.uploadId or "")
        request = {"kind": "upload", "uploadId": body.uploadId, **fields}
        title = fields["title"] or "Upload"
    else:
        try:
            url = jobs.validate_youtube(raw_url)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        request = {"kind": "youtube", "youtubeUrl": url, **fields}
        title = fields["title"] or "YouTube video"
    job = jobs.new_job(request, title)
    return {"jobId": job["id"]}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    _check_id(job_id)
    path = config.data_dir() / "jobs" / f"{job_id}.json"
    if not path.exists():
        raise HTTPException(404, "Job not found")
    job = read_json(path)
    job.pop("request", None)
    ahead = jobs.queue_ahead_map()
    job["queueAhead"] = ahead.get(job_id) if job.get("status") == "queued" else None
    return job


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    _check_id(job_id)
    path = config.data_dir() / "jobs" / f"{job_id}.json"
    if not path.exists():
        raise HTTPException(404, "Job not found")
    return jobs.request_cancel(job_id)


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str):
    _check_id(job_id)
    try:
        job = jobs.retry_job(job_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Job not found") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"jobId": job["id"]}


@app.post("/api/reset")
def reset_app():
    reset_workspace()
    return {"ok": True}


def _short_files(project: dict) -> list[tuple[int, Path]]:
    folder = project_dir(project["id"]) / "renders"
    found = []
    for index in range(len(project.get("shorts") or [])):
        path = folder / f"short-{index}.mp4"
        if path.exists():
            found.append((index, path))
    return found


@app.get("/api/home")
def home_feed():
    stored = jobs.list_stored_jobs()
    ahead = jobs.queue_ahead_map(stored)
    items = []
    for job in stored:
        status = job.get("status")
        if status not in {"queued", "running", "error", "cancelled"}:
            continue
        state = {"running": "processing", "queued": "queued", "error": "failed", "cancelled": "cancelled"}[status]
        items.append(
            {
                "kind": "job",
                "id": job["id"],
                "title": job.get("title") or "Shorts",
                "state": state,
                "stage": job.get("stage") or "",
                "progress": float(job.get("progress") or 0),
                "queueAhead": ahead.get(job["id"]) if status == "queued" else None,
                "message": job.get("message") or "",
                "error": job.get("error") if job.get("error") != job.get("message") else job.get("error"),
                "notes": [],
                "shorts": [],
                "projectId": job.get("projectId"),
                "updatedAt": job.get("createdAt") or "",
                "deletesInHours": None
                if status in {"queued", "running"}
                else deletes_in_hours(job.get("createdAt")),
            }
        )
    root = config.data_dir() / "projects"
    for path in root.glob("*/project.json"):
        try:
            project = read_json(path)
        except (OSError, ValueError):
            continue
        shorts = []
        stored_shorts = project.get("shorts") or []
        for index, _file in _short_files(project):
            meta = stored_shorts[index] if index < len(stored_shorts) else {}
            posts = []
            for post in meta.get("posts") or []:
                status = post_status(str(post.get("jobId") or ""))
                posts.append(status or post)
            shorts.append(
                {
                    "index": index,
                    "score": meta.get("score"),
                    "hook": meta.get("hook") or "",
                    "text": meta.get("text") or "",
                    "titles": meta.get("titles") or {},
                    "posts": posts,
                }
            )
        items.append(
            {
                "kind": "project",
                "id": project["id"],
                "title": project.get("title") or "Untitled",
                "state": "ready",
                "stage": "done",
                "progress": 1,
                "queueAhead": None,
                "message": "",
                "error": None,
                "notes": list(project.get("notes") or [])[-4:],
                "shorts": shorts,
                "updatedAt": project.get("updatedAt") or project.get("createdAt") or "",
                "deletesInHours": deletes_in_hours(project.get("updatedAt") or project.get("createdAt")),
            }
        )
    order = {"processing": 0, "queued": 1, "failed": 2, "cancelled": 3, "ready": 4}
    ready = [item for item in items if item["state"] == "ready"]
    rest = [item for item in items if item["state"] != "ready"]
    ready.sort(key=lambda item: item.get("updatedAt") or "", reverse=True)
    rest.sort(key=lambda item: (order.get(item["state"], 9), item.get("queueAhead") if item.get("queueAhead") is not None else 0))
    return {"items": rest + ready}


@app.get("/api/projects")
def list_projects():
    items = []
    root = config.data_dir() / "projects"
    for path in root.glob("*/project.json"):
        try:
            project = read_json(path)
        except (OSError, ValueError):
            continue
        items.append(
            {
                "id": project["id"],
                "title": project.get("title") or "Untitled",
                "updatedAt": project.get("updatedAt"),
                "createdAt": project.get("createdAt"),
                "shorts": len(_short_files(project)),
            }
        )
    items.sort(key=lambda item: item.get("updatedAt") or "", reverse=True)
    return {"projects": items}


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: str):
    _check_id(project_id)
    try:
        jobs.delete_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Project not found") from exc
    return {"ok": True}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    _check_id(job_id)
    try:
        jobs.delete_job(job_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Job not found") from exc
    return {"ok": True}


def _file(path: Path, download_name: str | None = None, media_type: str | None = None) -> FileResponse:
    if not path.exists():
        raise HTTPException(404, "File not found")
    return FileResponse(path, media_type=media_type, filename=download_name)


def _poster_status(posts: list[dict], schedule: dict | None) -> str:
    if schedule and schedule.get("status") in {"pending", "posting"}:
        return "SCHEDULED"
    states = [str(item.get("state") or "") for item in posts]
    if any(state == "done" for state in states):
        return "POSTED"
    if any(state == "error" for state in states):
        return "FAILED"
    return "NEW"


def _caption_for(short: dict) -> str:
    titles = short.get("titles") or {}
    return str(
        short.get("hook")
        or titles.get("instagram")
        or titles.get("tiktok")
        or short.get("text")
        or ""
    )


@app.get("/api/gallery")
def gallery():
    """Finished shorts still on disk, newest first."""
    items = []
    root = config.data_dir() / "projects"
    for path in root.glob("*/project.json"):
        try:
            project = read_json(path)
        except (OSError, ValueError):
            continue
        source_name = ((project.get("source") or {}).get("filename")) or project.get("title") or "video"
        stamp = project.get("updatedAt") or project.get("createdAt") or ""
        stored = project.get("shorts") or []
        changed = False
        for index, _file in _short_files(project):
            meta = stored[index] if index < len(stored) else {}
            video = project_dir(project["id"]) / "renders" / f"short-{index}.mp4"
            duration = float(meta.get("duration") or 0)
            if duration <= 0:
                try:
                    duration = float(probe(video).get("duration") or 0)
                except Exception:
                    duration = 0
                if duration and index < len(stored):
                    stored[index]["duration"] = duration
                    changed = True
            posts = []
            for post in meta.get("posts") or []:
                status = post_status(str(post.get("jobId") or ""))
                posts.append(status or post)
            schedule = meta.get("schedule") if isinstance(meta.get("schedule"), dict) else None
            if schedule and schedule.get("status") == "failed" and not any(item.get("state") == "error" for item in posts):
                posts.append(
                    {
                        "platform": "schedule",
                        "state": "error",
                        "error": schedule.get("error") or "Scheduled post failed.",
                    }
                )
            schedule_view = None
            if schedule and schedule.get("status") in {"pending", "posting"}:
                try:
                    label = post_schedule.format_when(str(schedule.get("runAt") or ""))
                except ValueError:
                    label = str(schedule.get("runAt") or "")
                schedule_view = {
                    "runAt": schedule.get("runAt"),
                    "timezone": "Europe/Berlin",
                    "platforms": list(schedule.get("platforms") or []),
                    "status": schedule.get("status"),
                    "label": label,
                }
            items.append(
                {
                    "projectId": project["id"],
                    "index": index,
                    "title": meta.get("text") or project.get("title") or f"Short {index + 1}",
                    "hook": str(meta.get("hook") or ""),
                    "caption": _caption_for(meta),
                    "duration": duration,
                    "sourceName": source_name,
                    "updatedAt": stamp,
                    "status": _poster_status(posts, schedule),
                    "posts": posts,
                    "schedule": schedule_view,
                }
            )
        if changed:
            project["shorts"] = stored
            from .storage import save_project

            save_project(project)
    items.sort(key=lambda item: (item.get("updatedAt") or "", int(item["index"])), reverse=True)
    try:
        from .learnings import sync_successes

        sync_successes()
    except Exception:
        logging.getLogger("storycut").exception("post history sync failed")
    return {"count": len(items), "shorts": items}


@app.get("/api/projects/{project_id}/renders/shorts/{index}/poster")
def short_poster(project_id: str, index: int):
    _check_id(project_id)
    video = project_dir(project_id) / "renders" / f"short-{index}.mp4"
    poster = video.with_suffix(".jpg")
    if not video.is_file():
        raise HTTPException(404, "File not found")
    if not poster.is_file() or poster.stat().st_size == 0:
        try:
            write_poster(video, poster)
        except Exception as exc:
            raise HTTPException(500, "Could not make a thumbnail.") from exc
    return FileResponse(poster, media_type="image/jpeg")


class HookBody(BaseModel):
    text: str = ""


@app.post("/api/projects/{project_id}/shorts/{index}/hook")
def rerender_hook(project_id: str, index: int, body: HookBody):
    """Burn a new hook onto the clean short and refresh the poster."""
    from .hooks import burn_hook, trim_hook
    from .storage import save_project

    _check_id(project_id)
    text = trim_hook(body.text)
    if not text:
        raise HTTPException(400, "Hook text is empty.")
    project = load_project(project_id)
    shorts = project.get("shorts") or []
    if index < 0 or index >= len(shorts):
        raise HTTPException(404, "Short not found")
    renders = project_dir(project_id) / "renders"
    clean = renders / f"short-{index}.clean.mp4"
    target = renders / f"short-{index}.mp4"
    if not clean.is_file():
        if not target.is_file():
            raise HTTPException(404, "File not found")
        shutil.copy2(target, clean)
    try:
        burn_hook(clean, target, text)
        write_poster(target, renders / f"short-{index}.jpg")
    except Exception as exc:
        raise HTTPException(500, "Could not re-render the hook.") from exc
    shorts[index]["hook"] = text
    project["shorts"] = shorts
    project["updatedAt"] = _now()
    save_project(project)
    return {"ok": True, "hook": text}


class HookDefaultBody(BaseModel):
    enabled: bool = True


@app.get("/api/learnings")
def learnings_status():
    from .learnings import status

    return status()


@app.post("/api/learnings/run")
def learnings_run():
    from .learnings import run_learn

    try:
        return run_learn()
    except Exception as exc:
        raise HTTPException(500, str(exc)[:300]) from exc


class RepostBody(BaseModel):
    url: str
    platforms: list[str] | None = None


class RepostRetryBody(BaseModel):
    platform: str | None = None


@app.get("/api/repost")
def repost_list():
    from .repost import list_jobs

    return {"jobs": list_jobs()}


@app.post("/api/repost")
def repost_create(body: RepostBody):
    from .repost import create

    try:
        job = create(body.url, body.platforms)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return job


@app.post("/api/repost/{job_id}/retry")
def repost_retry(job_id: str, body: RepostRetryBody):
    from .repost import retry

    try:
        return retry(job_id, body.platform)
    except KeyError as exc:
        raise HTTPException(404, "Repost not found") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/settings/hook")
def save_hook_default(body: HookDefaultBody):
    from .learnings import set_hook_default

    set_hook_default(body.enabled)
    return {"ok": True, "hookText": body.enabled}


@app.get("/api/projects/{project_id}/renders/shorts/{index}")
def download_short(project_id: str, index: int, download: int = 0):
    _check_id(project_id)
    path = project_dir(project_id) / "renders" / f"short-{index}.mp4"
    project = load_project(project_id)
    name = download_name(project.get("title"), "short", index + 1) if download else None
    return _file(path, download_name=name, media_type="video/mp4")


@app.get("/api/projects/{project_id}/renders/shorts.zip")
def download_all_shorts(project_id: str):
    _check_id(project_id)
    if not project_path(project_id).exists():
        raise HTTPException(404, "Project not found")
    project = load_project(project_id)
    files = _short_files(project)
    if not files:
        raise HTTPException(404, "No shorts to download.")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for index, path in files:
            archive.write(path, download_name(project.get("title"), "short", index + 1))
    buffer.seek(0)
    base = clean_title(project.get("title")) or "storycut"
    filename = f"{base} - shorts.zip"
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class SettingsBody(BaseModel):
    values: dict[str, str] = {}


class PostCopy(BaseModel):
    platform: str
    title: str = ""
    caption: str = ""


class PostBody(BaseModel):
    copies: list[PostCopy] = []
    visibility: str = "public"
    runAt: str | None = None


def _signed_in(request: Request) -> None:
    if not auth.required():
        return
    token = request.cookies.get(auth.COOKIE) or ""
    if not auth.token_ok(token):
        raise HTTPException(401, "Sign in required.")


@app.get("/api/social/status")
def social_status():
    return {"platforms": social_core.status()}


@app.get("/api/social/settings")
def social_settings():
    from .social import settings_store

    current = settings_store.current()
    fields = []
    for key, label, secret, group in settings_store.FIELDS:
        fields.append(
            {
                "key": key,
                "label": label,
                "secret": secret,
                "group": group,
                "value": "" if secret else current.get(key, ""),
                "mask": settings_store.mask(current.get(key, "")) if secret and current.get(key) else "",
            }
        )
    redirects = {
        "youtube": youtube.REDIRECT,
        "tiktok": tiktok.REDIRECT,
        "meta": meta.REDIRECT,
        "instagram": instagram.redirect_uri(),
        "x": x.redirect_uri(),
    }
    return {"fields": fields, "platforms": social_core.status(), "redirects": redirects}


@app.post("/api/social/settings")
def social_settings_save(body: SettingsBody):
    from .social import settings_store
    from .social.config import BASE_URL

    try:
        changed = settings_store.save(body.values, BASE_URL)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "changed": changed}


@app.get("/connect/{name}")
def social_connect(name: str, request: Request):
    _signed_in(request)
    try:
        url = {
            "instagram": instagram.auth_url,
            "youtube": youtube.auth_url,
            "tiktok": tiktok.auth_url,
            "meta": meta.auth_url,
            "x": x.auth_url,
        }[name]()
    except KeyError as exc:
        raise HTTPException(404, "Unknown platform") from exc
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    from fastapi.responses import RedirectResponse

    return RedirectResponse(url)


@app.get("/oauth/{name}/callback")
def social_oauth(name: str, request: Request, code: str = "", state: str = "", error: str = ""):
    from fastapi.responses import RedirectResponse

    try:
        if error:
            raise RuntimeError(error)
        if name == "youtube":
            youtube.callback(str(request.url))
        elif name == "tiktok":
            tiktok.callback(code, state)
        elif name == "meta":
            meta.callback(code, state)
        elif name == "instagram":
            instagram.callback(code, state)
        elif name == "x":
            x.callback(code, state)
        else:
            raise RuntimeError("Unknown platform")
    except Exception as exc:
        from urllib.parse import quote

        return RedirectResponse(f"/settings?error={quote(str(exc)[:300])}")
    return RedirectResponse("/settings?connected=1")


@app.get("/media/{token}/{name}")
def social_media(token: str, name: str):
    del name
    path = social_core.resolve_public(token)
    if not path or not Path(path).exists():
        raise HTTPException(404, "Not found")
    return FileResponse(path, media_type="video/mp4")


def _queue_posts(project_id: str, indexes: list[int], body: PostBody) -> dict:
    _check_id(project_id)
    if not project_path(project_id).exists():
        raise HTTPException(404, "Project not found")
    project = load_project(project_id)
    if body.visibility not in youtube.VISIBILITY:
        raise HTTPException(400, "Visibility must be public, unlisted, or private.")
    run_at = None
    if body.runAt:
        try:
            run_at = social_core.parse_local(body.runAt)
        except ValueError as exc:
            raise HTTPException(400, "Pick a valid date and time.") from exc
        if run_at <= time.time():
            raise HTTPException(400, "That time is in the past.")
    copies = {item.platform: {"title": item.title, "caption": item.caption} for item in body.copies}
    platforms = [item.platform for item in body.copies]
    if not platforms:
        raise HTTPException(400, "Choose at least one platform.")
    for index in indexes:
        try:
            post_schedule.note_manual_post(project_id, index, platforms)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (OSError, ValueError):
            pass
    project = load_project(project_id)
    renders = project_dir(project_id) / "renders"
    queued = []
    for index in indexes:
        path = renders / f"short-{index}.mp4"
        if not path.is_file():
            raise HTTPException(404, f"Short {index + 1} is not ready.")
        short = (project.get("shorts") or [{}])[index] if index < len(project.get("shorts") or []) else {}
        posts = enqueue_post(path, short, platforms, visibility=body.visibility, run_at=run_at, copies=copies)
        short["posts"] = list(short.get("posts") or []) + posts
        if index < len(project.get("shorts") or []):
            project["shorts"][index] = short
        queued.extend(posts)
    from .storage import save_project

    save_project(project)
    return {"ok": True, "posts": queued}


@app.post("/api/projects/{project_id}/shorts/{index}/post")
def post_short(project_id: str, index: int, body: PostBody):
    return _queue_posts(project_id, [index], body)


@app.post("/api/projects/{project_id}/post")
def post_all_shorts(project_id: str, body: PostBody):
    _check_id(project_id)
    project = load_project(project_id)
    indexes = list(range(len(project.get("shorts") or [])))
    if not indexes:
        raise HTTPException(400, "This job has no shorts to post.")
    return _queue_posts(project_id, indexes, body)


class ScheduleBody(BaseModel):
    runAt: str
    platforms: list[str] = []


@app.put("/api/projects/{project_id}/shorts/{index}/schedule")
def upsert_schedule(project_id: str, index: int, body: ScheduleBody):
    _check_id(project_id)
    if not project_path(project_id).exists():
        raise HTTPException(404, "Project not found")
    try:
        schedule = post_schedule.save_schedule(project_id, index, body.runAt, body.platforms)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"schedule": schedule}


@app.delete("/api/projects/{project_id}/shorts/{index}/schedule")
def delete_schedule(project_id: str, index: int):
    _check_id(project_id)
    try:
        return post_schedule.cancel_schedule(project_id, index)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _mount_frontend() -> None:
    dist = config.frontend_dist()
    assets = dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        if full_path.startswith("api"):
            raise HTTPException(404, "Not found")
        if not dist.exists():
            return JSONResponse(
                {"detail": "Frontend is not built yet. Run scripts/run.sh or npm run build in frontend/."},
                status_code=503,
            )
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_file() and dist.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")


_mount_frontend()
