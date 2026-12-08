"""Scheduled posts for finished shorts. Stored beside the short and mirrored under social/."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import config
from .storage import load_project, project_dir, read_json, save_project

log = logging.getLogger("storycut.schedule")
BERLIN = ZoneInfo("Europe/Berlin")
LOCK = threading.Lock()
GALLERY_PLATFORMS = ("youtube", "instagram", "x", "tiktok", "facebook")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def parse_instant(value: str) -> datetime:
    text = (value or "").strip()
    if not text:
        raise ValueError("Pick a date and time.")
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=BERLIN)
    return parsed.astimezone(timezone.utc)


def format_when(value: str) -> str:
    local = parse_instant(value).astimezone(BERLIN)
    return f"{local.strftime('%a')} {local.day} {local.strftime('%b')}, {local.strftime('%H:%M')} (Berlin)"


def _mirror_path():
    folder = config.data_dir() / "social"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "schedules.json"


def _write_mirror() -> None:
    """A copy under social/ so a restart can see every pending post."""
    rows = []
    root = config.data_dir() / "projects"
    if root.exists():
        for path in root.glob("*/project.json"):
            try:
                project = read_json(path)
            except (OSError, ValueError):
                continue
            for index, short in enumerate(project.get("shorts") or []):
                schedule = short.get("schedule")
                if not schedule or schedule.get("status") not in {"pending", "posting"}:
                    continue
                rows.append({"projectId": project["id"], "index": index, **schedule})
    from .storage import write_json

    write_json(_mirror_path(), {"schedules": rows})


def _platforms(values: list[str]) -> list[str]:
    chosen = []
    for name in values:
        if name not in GALLERY_PLATFORMS:
            raise ValueError(f"Unknown platform {name}.")
        if name not in chosen:
            chosen.append(name)
    if not chosen:
        raise ValueError("Choose at least one platform.")
    return chosen


def save_schedule(project_id: str, index: int, run_at: str, platforms: list[str], *, now: datetime | None = None) -> dict:
    when = parse_instant(run_at)
    current = now or _now()
    if when <= current:
        raise ValueError("That time is in the past.")
    chosen = _platforms(platforms)
    with LOCK:
        project = load_project(project_id)
        shorts = project.get("shorts") or []
        if index < 0 or index >= len(shorts):
            raise ValueError("That short is not in this project.")
        video = project_dir(project_id) / "renders" / f"short-{index}.mp4"
        if not video.is_file():
            raise ValueError("That short file is gone.")
        existing = shorts[index].get("schedule") or {}
        if existing.get("status") == "posting":
            raise ValueError("This short is already being posted.")
        schedule = {
            "runAt": when.isoformat(),
            "timezone": "Europe/Berlin",
            "platforms": chosen,
            "status": "pending",
        }
        shorts[index]["schedule"] = schedule
        project["shorts"] = shorts
        save_project(project)
        _write_mirror()
        return {**schedule, "label": format_when(schedule["runAt"])}


def cancel_schedule(project_id: str, index: int) -> dict:
    with LOCK:
        project = load_project(project_id)
        shorts = project.get("shorts") or []
        if index < 0 or index >= len(shorts):
            raise ValueError("That short is not in this project.")
        schedule = shorts[index].get("schedule") or {}
        if schedule.get("status") == "posting":
            raise ValueError("This short is already being posted.")
        shorts[index]["schedule"] = None
        project["shorts"] = shorts
        save_project(project)
        _write_mirror()
        return {"ok": True}


def note_manual_post(project_id: str, index: int, platforms: list[str]) -> None:
    """A manual Post owns these platforms so a due schedule does not post them again."""
    with LOCK:
        project = load_project(project_id)
        shorts = project.get("shorts") or []
        if index < 0 or index >= len(shorts):
            return
        schedule = shorts[index].get("schedule") or {}
        if schedule.get("status") == "posting":
            raise RuntimeError("This short is already being posted.")
        if schedule.get("status") != "pending":
            return
        left = [name for name in schedule.get("platforms") or [] if name not in platforms]
        if left:
            schedule["platforms"] = left
            shorts[index]["schedule"] = schedule
        else:
            shorts[index]["schedule"] = None
        project["shorts"] = shorts
        save_project(project)
        _write_mirror()


def claim_due(now: datetime | None = None) -> list[dict]:
    """Mark every pending schedule whose time has arrived as posting. One claim per short."""
    current = now or _now()
    claimed: list[dict] = []
    with LOCK:
        root = config.data_dir() / "projects"
        if not root.exists():
            return []
        for path in root.glob("*/project.json"):
            try:
                project = read_json(path)
            except (OSError, ValueError):
                continue
            changed = False
            for index, short in enumerate(project.get("shorts") or []):
                schedule = short.get("schedule") or {}
                if schedule.get("status") != "pending":
                    continue
                try:
                    when = parse_instant(str(schedule.get("runAt") or ""))
                except ValueError:
                    continue
                if when > current:
                    continue
                schedule["status"] = "posting"
                short["schedule"] = schedule
                changed = True
                claimed.append(
                    {
                        "projectId": project["id"],
                        "index": index,
                        "platforms": list(schedule.get("platforms") or []),
                        "runAt": schedule.get("runAt"),
                    }
                )
            if changed:
                save_project(project)
        if claimed:
            _write_mirror()
    return claimed


def finish_claim(project_id: str, index: int, *, posts: list[dict] | None, error: str | None, posted_at: datetime | None = None) -> None:
    with LOCK:
        try:
            project = load_project(project_id)
        except (OSError, ValueError):
            return
        shorts = project.get("shorts") or []
        if index < 0 or index >= len(shorts):
            return
        schedule = shorts[index].get("schedule") or {}
        if error:
            schedule["status"] = "failed"
            schedule["error"] = error[:300]
        else:
            schedule["status"] = "posted"
            schedule["postedAt"] = (posted_at or _now()).isoformat()
            shorts[index]["posts"] = list(shorts[index].get("posts") or []) + list(posts or [])
        shorts[index]["schedule"] = schedule
        project["shorts"] = shorts
        save_project(project)
        _write_mirror()


def fire_due(now: datetime | None = None) -> list[str]:
    """Post every due schedule once. Safe to call again while a claim is in progress."""
    from .social_post import enqueue

    current = now or _now()
    fired = []
    for item in claim_due(current):
        project_id = item["projectId"]
        index = int(item["index"])
        try:
            project = load_project(project_id)
            short = (project.get("shorts") or [])[index]
            path = project_dir(project_id) / "renders" / f"short-{index}.mp4"
            if not path.is_file():
                raise RuntimeError("The short file is gone.")
            posts = enqueue(path, short, item["platforms"], visibility="public", run_at=None)
            finish_claim(project_id, index, posts=posts, error=None, posted_at=current)
            fired.append(f"{project_id}:{index}")
        except Exception as exc:
            log.exception("scheduled post failed for %s short %s", project_id, index)
            finish_claim(project_id, index, posts=None, error=str(exc).strip() or exc.__class__.__name__)
            fired.append(f"{project_id}:{index}:failed")
    return fired


def has_pending(project: dict) -> bool:
    for short in project.get("shorts") or []:
        status = (short.get("schedule") or {}).get("status")
        if status in {"pending", "posting"}:
            return True
    return False


def retention_anchor(project: dict) -> datetime | None | str:
    """'keep' while a schedule is still waiting. Otherwise the later of updatedAt and a finished runAt."""
    if has_pending(project):
        return "keep"
    stamps = []
    for key in ("updatedAt", "createdAt"):
        stamp = _parse(project.get(key))
        if stamp:
            stamps.append(stamp)
            break
    for short in project.get("shorts") or []:
        schedule = short.get("schedule") or {}
        if schedule.get("status") in {"posted", "failed"}:
            stamp = _parse(schedule.get("postedAt") or schedule.get("runAt"))
            if stamp:
                stamps.append(stamp)
    if not stamps:
        return None
    return max(stamps)


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return parse_instant(str(value))
    except ValueError:
        return None


def loop(stop: threading.Event, interval: float = 45) -> None:
    while not stop.is_set():
        try:
            fire_due()
            from .learnings import maybe_weekly, sync_successes

            sync_successes()
            maybe_weekly()
        except Exception:
            log.exception("schedule loop failed")
        stop.wait(interval)


def protected_project_ids() -> set[str]:
    found = set()
    root = config.data_dir() / "projects"
    if not root.exists():
        return found
    for path in root.glob("*/project.json"):
        try:
            project = read_json(path)
        except (OSError, ValueError):
            continue
        if has_pending(project):
            found.add(str(project.get("id") or path.parent.name))
    return found
