"""Post a finished OpenShorts clip through the vendored social uploader."""

from __future__ import annotations

from pathlib import Path

from .social import core
from .storage import project_dir, save_project

PLATFORMS = ["youtube", "youtube_video", "tiktok", "instagram", "facebook", "x"]
AUTO_PLATFORMS = ["youtube", "tiktok", "instagram", "facebook", "x"]


def copy_for(platform: str, short: dict) -> tuple[str, str]:
    titles = short.get("titles") or {}
    hook = str(short.get("hook") or "")
    title = str(titles.get("youtube") or short.get("text") or "Short")[:100]
    if platform == "instagram":
        return title, str(titles.get("instagram") or hook)
    if platform == "tiktok":
        return title, str(titles.get("tiktok") or hook)
    if platform == "x":
        return title, hook or str(titles.get("tiktok") or "")
    if platform == "facebook":
        return title, hook or str(titles.get("instagram") or "")
    return title, hook


def connected(platforms: list[str] | None = None) -> list[str]:
    state = core.status()
    wanted = platforms or AUTO_PLATFORMS
    return [name for name in wanted if (state.get(name) or {}).get("connected")]


def enqueue(path: Path, short: dict, platforms: list[str], *, visibility: str | None, run_at: float | None, copies: dict | None = None) -> list[dict]:
    posted = []
    for platform in platforms:
        if platform not in PLATFORMS:
            continue
        override = (copies or {}).get(platform) or {}
        title, caption = copy_for(platform, short)
        if override.get("title"):
            title = str(override["title"])[:100]
        if override.get("caption") is not None and str(override.get("caption")) != "":
            caption = str(override["caption"])
        job_id = core.create_job(
            path,
            title,
            caption,
            [platform],
            run_at=run_at,
            yt_privacy=visibility if platform.startswith("youtube") else None,
            start=run_at is None,
        )
        posted.append({"platform": platform, "jobId": job_id})
    return posted


def post_status(job_id: str) -> dict | None:
    job = core.JOBS.get(job_id)
    if not job:
        return None
    results = job.get("results") or {}
    platform = (job.get("platforms") or [""])[0]
    result = results.get(platform) or {}
    return {
        "platform": platform,
        "jobId": job_id,
        "state": result.get("state") or job.get("state"),
        "url": result.get("url"),
        "error": result.get("error"),
        "visibility": result.get("visibility"),
    }


def auto_post(project: dict, job_id: str) -> None:
    del job_id
    platforms = connected(AUTO_PLATFORMS)
    notes = list(project.get("notes") or [])
    if not platforms:
        notes.append("Auto-post was on, but no social account is connected.")
        project["notes"] = notes[-12:]
        save_project(project)
        return
    renders = project_dir(project["id"]) / "renders"
    for index, short in enumerate(project.get("shorts") or []):
        path = renders / f"short-{index}.mp4"
        if not path.is_file():
            continue
        short["posts"] = enqueue(path, short, platforms, visibility=None, run_at=None)
    notes.append("Auto-post queued " + ", ".join(platforms) + ".")
    project["notes"] = notes[-12:]
    save_project(project)
