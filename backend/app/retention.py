"""Drop finished work after 48 hours, and wipe the workspace on request."""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config
from .jobs import list_stored_jobs, request_cancel
from .schedule import _write_mirror, has_pending, retention_anchor
from .storage import read_json

RETAIN_SECONDS = 48 * 3600


def _parse(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def deletes_in_hours(stamp: str | None, now: datetime | None = None) -> int | None:
    done = _parse(stamp)
    if done is None:
        return None
    current = now or datetime.now(timezone.utc)
    left = (done + timedelta(seconds=RETAIN_SECONDS) - current).total_seconds()
    if left <= 0:
        return 0
    return max(1, int((left + 3599) // 3600))


def _older_than(path: Path, cutoff: datetime) -> bool:
    modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    return modified < cutoff


def cleanup_expired(now: datetime | None = None) -> int:
    """Delete finished projects, jobs, uploads, and temp files older than 48 hours."""
    current = now or datetime.now(timezone.utc)
    cutoff = current - timedelta(seconds=RETAIN_SECONDS)
    removed = 0
    active: set[str] = set()
    for job in list_stored_jobs():
        if job.get("status") in {"queued", "running"} and job.get("projectId"):
            active.add(str(job["projectId"]))
    root = config.data_dir()
    projects = root / "projects"
    if projects.exists():
        for meta in projects.glob("*/project.json"):
            project_id = meta.parent.name
            if project_id in active:
                continue
            try:
                project = read_json(meta)
            except (OSError, ValueError):
                project = {}
            if has_pending(project):
                active.add(project_id)
                continue
            anchor = retention_anchor(project)
            if anchor == "keep":
                active.add(project_id)
                continue
            stamp = anchor if isinstance(anchor, datetime) else None
            if stamp is None:
                stamp = datetime.fromtimestamp(meta.stat().st_mtime, timezone.utc)
            if stamp < cutoff:
                shutil.rmtree(meta.parent, ignore_errors=True)
                removed += 1
            else:
                active.add(project_id)
    jobs = root / "jobs"
    if jobs.exists():
        for path in jobs.glob("*.json"):
            try:
                job = read_json(path)
            except (OSError, ValueError):
                continue
            if job.get("status") in {"queued", "running"}:
                continue
            if str(job.get("projectId") or "") in active:
                continue
            stamp = _parse(job.get("updatedAt") or job.get("createdAt"))
            if stamp is None:
                stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            if stamp < cutoff:
                path.unlink(missing_ok=True)
                removed += 1
    for name in ("uploads", "tmp"):
        folder = root / name
        if not folder.exists():
            continue
        for path in folder.iterdir():
            try:
                if _older_than(path, cutoff):
                    if path.is_dir():
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        path.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
    try:
        from .repost import cleanup_old_files

        removed += cleanup_old_files(current)
    except Exception:
        import logging

        logging.getLogger("storycut").exception("repost cleanup failed")
    return removed


def reset_workspace() -> None:
    """Cancel live jobs and delete projects, uploads, renders, and temp files."""
    for job in list_stored_jobs():
        if job.get("status") in {"queued", "running"} and job.get("id"):
            try:
                request_cancel(str(job["id"]))
            except OSError:
                pass
    root = config.data_dir()
    for name in ("uploads", "projects", "jobs", "tmp"):
        folder = root / name
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
    _write_mirror()
