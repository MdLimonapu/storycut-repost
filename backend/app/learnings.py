"""Append-only post history and the Monday learning pass that rewrites HOT.md."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config

log = logging.getLogger("storycut.learn")
BERLIN = ZoneInfo("Europe/Berlin")
SOAK_DAYS = 7
MAX_AGE_DAYS = 90
MIN_SIDE = 5


def learn_dir():
    folder = config.data_dir() / "social" / "learnings"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def hot_path():
    return learn_dir() / "HOT.md"


def post_history_path():
    return learn_dir() / "post-history.jsonl"


def candidate_history_path():
    return learn_dir() / "candidate-history.jsonl"


def metrics_path():
    return learn_dir() / "metrics.jsonl"


def _append(path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _read(path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def record_candidates(project: dict) -> None:
    """Every generated short, so later we can see what was posted and what was not."""
    source = ((project.get("source") or {}).get("filename")) or project.get("title") or ""
    for index, short in enumerate(project.get("shorts") or []):
        _append(
            candidate_history_path(),
            {
                "at": datetime.now(timezone.utc).isoformat(),
                "projectId": project.get("id"),
                "index": index,
                "shortId": short.get("id"),
                "source": source,
                "hook": short.get("hook") or "",
                "title": short.get("text") or "",
                "score": short.get("score"),
                "reason": short.get("reason") or "",
                "duration": short.get("duration"),
                "posted": False,
            },
        )


def record_success(project: dict, index: int, post: dict) -> bool:
    """Append one successful post. The same platform post id is not written twice."""
    url = str(post.get("url") or "")
    post_id = str(post.get("id") or post.get("jobId") or url)
    if not post_id:
        return False
    key = (str(post.get("platform") or ""), post_id)
    for row in _read(post_history_path()):
        if (str(row.get("platform") or ""), str(row.get("post_id") or "")) == key:
            return False
    short = ((project.get("shorts") or [None])[index] if index < len(project.get("shorts") or []) else None) or {}
    source = ((project.get("source") or {}).get("filename")) or project.get("title") or ""
    _append(
        post_history_path(),
        {
            "platform": post.get("platform"),
            "post_id": post_id,
            "url": url,
            "posted_at": datetime.now(timezone.utc).isoformat(),
            "source": source,
            "hook": short.get("hook") or "",
            "title": short.get("text") or "",
            "score": short.get("score"),
            "reason": short.get("reason") or "",
            "duration": short.get("duration"),
            "projectId": project.get("id"),
            "index": index,
        },
    )
    _append(
        candidate_history_path(),
        {
            "at": datetime.now(timezone.utc).isoformat(),
            "projectId": project.get("id"),
            "index": index,
            "shortId": short.get("id"),
            "source": source,
            "hook": short.get("hook") or "",
            "title": short.get("text") or "",
            "score": short.get("score"),
            "posted": True,
            "platform": post.get("platform"),
        },
    )
    return True


def sync_successes() -> int:
    """Walk saved shorts and record social jobs that have finished successfully."""
    from .social_post import post_status
    from .storage import read_json

    written = 0
    root = config.data_dir() / "projects"
    if not root.exists():
        return 0
    for path in root.glob("*/project.json"):
        try:
            project = read_json(path)
        except (OSError, ValueError):
            continue
        for index, short in enumerate(project.get("shorts") or []):
            for post in short.get("posts") or []:
                status = post_status(str(post.get("jobId") or "")) or post
                if status.get("state") != "done":
                    continue
                if record_success(project, index, status):
                    written += 1
    return written


def _parse(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _eligible(now: datetime) -> list[dict]:
    rows = []
    for row in _read(post_history_path()):
        posted = _parse(str(row.get("posted_at") or ""))
        if posted is None:
            continue
        age = (now - posted).total_seconds()
        if SOAK_DAYS * 86400 <= age <= MAX_AGE_DAYS * 86400:
            rows.append(row)
    return rows


def _normalize(values: list[float]) -> list[float]:
    if not values:
        return []
    low, high = min(values), max(values)
    if high == low:
        return [0.0] * len(values)
    return [(value - low) / (high - low) for value in values]


def _approved_note() -> str:
    candidates = _read(candidate_history_path())
    if not candidates:
        return ""
    latest: dict[str, dict] = {}
    for row in candidates:
        key = str(row.get("shortId") or f"{row.get('projectId')}:{row.get('index')}")
        latest[key] = row
    posted = sum(1 for row in latest.values() if row.get("posted"))
    skipped = len(latest) - posted
    return f"Approved-vs-not-posted: {posted} posted, {skipped} generated but not posted."


def _not_enough(current: datetime, audit, count: int, extra: str = "") -> dict:
    note = (
        f"not enough data yet ({count} posts in the {SOAK_DAYS}–{MAX_AGE_DAYS} day window; "
        f"need at least {MIN_SIDE} winners and {MIN_SIDE} losers)."
    )
    if extra:
        note = note + " " + extra
    audit.write_text(f"# Learn run\n\n{note}\n\n{_approved_note()}\n", encoding="utf-8")
    _remember(current, note, False)
    return {"ok": False, "note": note, "tracked": len(_read(post_history_path()))}


def _metrics_for(row: dict) -> dict:
    existing = row.get("metrics") or {}
    if isinstance(existing.get("views"), (int, float)):
        return {
            "views": existing.get("views") or 0,
            "likes": existing.get("likes") or 0,
            "comments": existing.get("comments") or 0,
        }
    platform = str(row.get("platform") or "")
    try:
        if platform in {"youtube", "youtube_video"}:
            return _youtube_metrics(row)
        if platform == "instagram":
            return _instagram_metrics(row)
        if platform == "x":
            return _x_metrics(row)
    except Exception as exc:
        return {"hint": f"{platform} stats unavailable: {exc.__class__.__name__}"}
    return {}


def attach_metrics(rows: list[dict]) -> list[str]:
    hints: list[str] = []
    for row in rows:
        snap = _metrics_for(row)
        hint = str(snap.pop("hint", "") or "")
        if hint and hint not in hints:
            hints.append(hint)
        row["metrics"] = {key: snap.get(key) for key in ("views", "likes", "comments") if key in snap}
        _append(
            metrics_path(),
            {
                "at": datetime.now(timezone.utc).isoformat(),
                "platform": row.get("platform"),
                "post_id": row.get("post_id"),
                "hint": hint,
                **row["metrics"],
            },
        )
    if hints:
        (learn_dir() / "permission-hints.json").write_text(json.dumps(hints), encoding="utf-8")
    return hints


def _youtube_metrics(row: dict) -> dict:
    from .social.platforms import youtube

    if not youtube.connected():
        return {}
    if not youtube.has_readonly_scope():
        return {"hint": "Reconnect YouTube to enable stats"}
    video_id = _youtube_id(row)
    if not video_id:
        return {}
    creds = youtube.credentials()
    from googleapiclient.discovery import build

    api = build("youtube", "v3", credentials=creds, cache_discovery=False)
    response = api.videos().list(part="statistics", id=video_id).execute()
    items = response.get("items") or []
    stats = (items[0].get("statistics") if items else {}) or {}
    return {
        "views": int(stats.get("viewCount") or 0),
        "likes": int(stats.get("likeCount") or 0),
        "comments": int(stats.get("commentCount") or 0),
    }


def _youtube_id(row: dict) -> str:
    import re

    url = str(row.get("url") or "")
    match = re.search(r"(?:shorts/|watch\?v=|youtu\.be/|embed/)([A-Za-z0-9_-]{11})", url)
    if match:
        return match.group(1)
    post_id = str(row.get("post_id") or "")
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", post_id):
        return post_id
    return ""


def _instagram_metrics(row: dict) -> dict:
    import requests

    from .social.platforms.instagram import access_token, connected

    if not connected():
        return {}
    media_id = str(row.get("post_id") or "")
    token, _user = access_token()
    response = requests.get(
        f"https://graph.instagram.com/{media_id}",
        params={"fields": "like_count,comments_count,play_count,view_count", "access_token": token},
        timeout=30,
    )
    data = response.json()
    if data.get("error"):
        message = (data["error"] or {}).get("message") or "missing permission"
        return {"hint": f"Instagram insights unavailable: {message}"}
    views = data.get("play_count")
    if views is None:
        views = data.get("view_count")
    if views is None:
        return {"hint": "Instagram insights unavailable: plays and views were not returned"}
    return {
        "views": int(views or 0),
        "likes": int(data.get("like_count") or 0),
        "comments": int(data.get("comments_count") or 0),
    }


def _x_metrics(row: dict) -> dict:
    import requests

    from .social.config import load_token
    from .social.platforms.x import connected

    if not connected():
        return {}
    token = (load_token("x") or {}).get("access_token")
    post_id = str(row.get("post_id") or "")
    if not token or not post_id:
        return {}
    response = requests.get(
        f"https://api.x.com/2/tweets/{post_id}",
        params={"tweet.fields": "public_metrics"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    data = response.json()
    if response.status_code >= 400 or data.get("errors"):
        return {"hint": "X stats unavailable with the current token"}
    metrics = ((data.get("data") or {}).get("public_metrics")) or {}
    if "impression_count" not in metrics and "like_count" not in metrics:
        return {"hint": "X stats unavailable with the current token"}
    return {
        "views": int(metrics.get("impression_count") or 0),
        "likes": int(metrics.get("like_count") or 0),
        "comments": int(metrics.get("reply_count") or 0),
    }


def run_learn(*, now: datetime | None = None, gemini=None) -> dict:
    """Weekly pass. With fewer than 5 winners and 5 losers, write a note and leave HOT.md."""
    current = now or datetime.now(timezone.utc)
    sync_successes()
    eligible = _eligible(current)
    runs = learn_dir() / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    stamp = current.astimezone(BERLIN).strftime("%Y-%m-%d-%H%M")
    audit = runs / f"learn-{stamp}.md"
    if len(eligible) < MIN_SIDE * 2:
        return _not_enough(current, audit, len(eligible))
    hints = attach_metrics(eligible)
    eligible = [row for row in eligible if isinstance((row.get("metrics") or {}).get("views"), (int, float))]
    if len(eligible) < MIN_SIDE * 2:
        return _not_enough(current, audit, len(eligible), " ".join(hints))
    views = [float((row.get("metrics") or {}).get("views") or 0) for row in eligible]
    rates = []
    for row, views_n in zip(eligible, _normalize(views)):
        metrics = row.get("metrics") or {}
        views_count = float(metrics.get("views") or 0)
        engagement = float(metrics.get("likes") or 0) + float(metrics.get("comments") or 0)
        rate = engagement / views_count if views_count else 0.0
        rates.append(rate)
        row["composite"] = 0.6 * views_n + 0.4 * rate
    ranked = sorted(eligible, key=lambda row: row.get("composite") or 0, reverse=True)
    count = len(ranked)
    side = max(MIN_SIDE, int(count * 0.2))
    if side * 2 > count:
        note = f"not enough data yet ({count} scored posts; need at least {MIN_SIDE} winners and {MIN_SIDE} losers)."
        audit.write_text(f"# Learn run\n\n{note}\n", encoding="utf-8")
        _remember(current, note, False)
        return {"ok": False, "note": note, "tracked": len(_read(post_history_path()))}
    winners, losers = ranked[:side], ranked[-side:]
    previous = hot_path().read_text(encoding="utf-8") if hot_path().is_file() else ""
    prompt = (
        "Update HOT.md from these winners and losers. Max 80 lines. "
        "If evidence is thin, keep the old file and add one bullet that evidence is still thin.\n\n"
        f"CURRENT HOT.md\n{previous or '(empty)'}\n\nWINNERS\n{json.dumps(winners, ensure_ascii=False)}\n\n"
        f"LOSERS\n{json.dumps(losers, ensure_ascii=False)}\n\n{_approved_note()}"
    )
    try:
        if gemini is None:
            from .hooks import _gemini_json

            text = str(
                _gemini_json(prompt + '\n\nReturn JSON {"hot": "<markdown, max 80 lines>"}.').get("hot") or ""
            )
        else:
            text = gemini(prompt)
    except Exception as exc:
        note = f"Gemini did not update HOT.md ({exc.__class__.__name__})."
        audit.write_text(f"# Learn run\n\n{note}\n\n{prompt}\n", encoding="utf-8")
        _remember(current, note, False)
        return {"ok": False, "note": note, "tracked": len(_read(post_history_path()))}
    text = (text or "").strip()
    lines = text.splitlines()
    if len(lines) > 80:
        text = "\n".join(lines[:80])
    if hot_path().is_file():
        backup = learn_dir() / f"HOT.{current.astimezone(BERLIN).strftime('%Y%m%d-%H%M%S')}.md.bak"
        backup.write_text(hot_path().read_text(encoding="utf-8"), encoding="utf-8")
    hot_path().write_text(text + "\n", encoding="utf-8")
    note = f"Updated HOT.md from {len(winners)} winners and {len(losers)} losers."
    audit.write_text(f"# Learn run\n\n{note}\n\n{text}\n", encoding="utf-8")
    _remember(current, note, True)
    return {"ok": True, "note": note, "tracked": len(_read(post_history_path()))}


def _remember(now: datetime, note: str, ok: bool) -> None:
    (learn_dir() / "last-run.json").write_text(
        json.dumps({"at": now.isoformat(), "note": note, "ok": ok}, ensure_ascii=False),
        encoding="utf-8",
    )


def status() -> dict:
    last = {}
    path = learn_dir() / "last-run.json"
    if path.is_file():
        try:
            last = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            last = {}
    hot = hot_path().read_text(encoding="utf-8") if hot_path().is_file() else ""
    from .social.platforms import youtube

    hints: list[str] = []
    if youtube.connected() and not youtube.has_readonly_scope():
        hints.append("Reconnect YouTube to enable stats")
    hint_path = learn_dir() / "permission-hints.json"
    if hint_path.is_file():
        try:
            for item in json.loads(hint_path.read_text(encoding="utf-8")):
                if item and item not in hints:
                    hints.append(str(item))
        except ValueError:
            pass
    return {
        "hot": hot,
        "lastRun": last.get("at"),
        "lastNote": last.get("note") or "",
        "tracked": len(_read(post_history_path())),
        "youtubeReadonly": youtube.has_readonly_scope(),
        "hints": hints,
        "hookTextDefault": hook_default(),
    }


def hook_default() -> bool:
    path = config.data_dir() / "social" / "app-settings.json"
    if not path.is_file():
        return True
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return True
    return bool(data.get("hookText", True))


def set_hook_default(enabled: bool) -> None:
    folder = config.data_dir() / "social"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "app-settings.json"
    data = {}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            data = {}
    data["hookText"] = bool(enabled)
    path.write_text(json.dumps(data), encoding="utf-8")


def maybe_weekly(now: datetime | None = None) -> dict | None:
    """Mondays at 09:00 Europe/Berlin, once that morning."""
    current = (now or datetime.now(timezone.utc)).astimezone(BERLIN)
    if current.weekday() != 0 or current.hour != 9:
        return None
    last = status().get("lastRun")
    if last:
        try:
            previous = datetime.fromisoformat(last).astimezone(BERLIN)
        except ValueError:
            previous = None
        if previous and previous.date() == current.date():
            return None
    return run_learn(now=current.astimezone(timezone.utc))
