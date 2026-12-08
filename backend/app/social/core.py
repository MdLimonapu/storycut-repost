"""Jobs (persistent history), scheduler and watch folder."""
import json, os, secrets, shutil, threading, time, uuid
from datetime import datetime
from pathlib import Path
from .config import ROOT, env, log, VIDEO_EXT
from .platforms import youtube, tiktok, meta, instagram, x

# "youtube" = YouTube Shorts (checked + #Shorts), "youtube_video" = normal long-form YouTube video (same Google login)
PLATFORMS = ["youtube", "youtube_video", "tiktok", "instagram", "facebook", "x"]
DB = ROOT / "data" / "jobs.json"
JOBS: dict = {}
PUBLIC_FILES: dict = {}
_issued = threading.local()
PUBLIC_TTL = 2 * 3600
_lock = threading.RLock()

def _public_store() -> Path:
    data = os.environ.get("DATA_DIR", "").strip()
    folder = (Path(data) if data else Path("/tmp/storycut")) / "social"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "public-files.json"

def _read_public() -> dict:
    path = _public_store()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}

def _write_public(rows: dict) -> None:
    path = _public_store()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows), encoding="utf-8")
    tmp.replace(path)

def remember_public(token: str, path: Path) -> None:
    """One token per registration. A later job must not drop this one."""
    PUBLIC_FILES[token] = path
    now = time.time()
    rows = {key: row for key, row in _read_public().items() if float((row or {}).get("expires") or 0) > now}
    rows[token] = {"path": str(path), "expires": now + PUBLIC_TTL}
    _write_public(rows)
    issued = getattr(_issued, "tokens", None)
    if issued is None:
        issued = []
        _issued.tokens = issued
    issued.append(token)

def resolve_public(token: str):
    """Memory first, then the data-volume record, until the 2-hour TTL."""
    found = PUBLIC_FILES.get(token)
    if found and Path(found).exists():
        return Path(found)
    row = _read_public().get(token) or {}
    if float(row.get("expires") or 0) <= time.time():
        return None
    path = Path(str(row.get("path") or ""))
    if path.is_file():
        PUBLIC_FILES[token] = path
        return path
    return None

def release_issued() -> None:
    """Drop only the tokens this thread registered, after its own upload has finished."""
    tokens = list(getattr(_issued, "tokens", []) or [])
    _issued.tokens = []
    if not tokens:
        return
    rows = _read_public()
    for token in tokens:
        PUBLIC_FILES.pop(token, None)
        rows.pop(token, None)
    _write_public(rows)

# ---------- persistence ----------
def save_jobs():
    with _lock:
        DB.parent.mkdir(exist_ok=True)
        tmp = DB.with_suffix(".tmp"); tmp.write_text(json.dumps(JOBS, indent=1)); tmp.replace(DB)

def load_jobs():
    with _lock:
        JOBS.clear()
        if DB.exists():
            try: JOBS.update(json.loads(DB.read_text()))
            except Exception: log.exception("could not read %s", DB)
        for j in JOBS.values():   # app was stopped mid-upload
            if j["state"] == "running":
                j["state"] = "finished"
                for r in j["results"].values():
                    if r["state"] in ("running", "queued"): r.update(state="error", error="interrupted (app restarted)")
        save_jobs()

def status():
    return {
        "youtube": {"configured": youtube.configured(), "connected": youtube.connected()},
        "youtube_video": {"configured": youtube.configured(), "connected": youtube.connected()},
        "tiktok": {"configured": tiktok.configured(), "connected": tiktok.connected()},
        "facebook": {"configured": meta.configured(), "connected": meta.fb_connected()},
        "instagram": {"configured": instagram.configured() or meta.configured(), "connected": instagram.connected() or meta.ig_connected(),
                      "public_url": bool(env("PUBLIC_BASE_URL")), "via": "instagram_login" if instagram.connected() else ("facebook_page" if meta.ig_connected() else "")},
        "x": {"configured": x.configured(), "connected": x.connected()},
    }

def _public_url(path: Path, override=""):
    if override: return override
    base = env("PUBLIC_BASE_URL").rstrip("/")
    if not base: return ""
    tok = secrets.token_urlsafe(24)
    remember_public(tok, Path(path))
    return f"{base}/media/{tok}/{Path(path).name}"

def upload_one(p, path, title, caption, public_url, yt_privacy=None, yt_tags=None):
    if p == "youtube": return youtube.upload(path, title, caption, yt_privacy)
    if p == "youtube_video": return youtube.upload(path, title, caption, yt_privacy, shorts=False, tags=yt_tags)
    if p == "tiktok": return tiktok.upload(path, title, caption)
    if p == "facebook": return meta.upload_facebook(path, title, caption)
    if p == "instagram":   # default: Instagram Login (no FB Page); fallback: FB-Page-linked IG account
        from ..ig_encode import ensure_ig_codecs
        path = ensure_ig_codecs(Path(path))
        if instagram.connected() or not meta.ig_connected(): return instagram.upload(path, title, caption, _public_url(path, public_url))
        return meta.upload_instagram(path, title, caption, _public_url(path, public_url))
    if p == "x": return x.upload(path, title, caption)
    raise RuntimeError("unknown platform")

def _move_after(j):
    """Watch-folder jobs: move files to done/ or failed/."""
    if not j.get("move_after"): return
    ok = any(r["state"] == "done" for r in j["results"].values())
    dest = ROOT / ("done" if ok else "failed")
    for f in [j["path"]] + ([j["caption_file"]] if j.get("caption_file") else []):
        f = Path(f)
        if f.exists(): shutil.move(str(f), dest / f.name)
    log.info("Moved %s to %s/", j["file"], dest.name)

def _cleanup(j):
    """DELETE_AFTER_POST=true (default): remove the uploaded copy in uploads/ once the job is done."""
    if env("DELETE_AFTER_POST", "true").lower() not in ("1", "true", "yes"): return
    p = Path(j["path"])
    try:
        if p.exists() and p.resolve().parent == (ROOT / "uploads").resolve():
            p.unlink(); j["deleted"] = True; save_jobs(); log.info("Deleted %s after posting", p.name)
    except OSError as e: log.warning("Could not delete %s: %s", p, e)

def run_job(jid):
    j = JOBS[jid]; path = Path(j["path"])
    _issued.tokens = []
    try:
        with _lock: j["state"] = "running"; j["started"] = time.strftime("%Y-%m-%d %H:%M:%S"); save_jobs()
        for p in j["platforms"]:
            j["results"][p] = {"state": "running"}; save_jobs()
            try:
                r = upload_one(p, path, j["title"], j["caption"], j.get("public_url", ""), j.get("yt_privacy"), j.get("yt_tags"))
                j["results"][p] = {"state": "done", **r}; log.info("[%s] %s OK %s", jid, p, r)
            except Exception as e:
                j["results"][p] = {"state": "error", "error": str(e)}; log.exception("[%s] %s failed", jid, p)
            save_jobs()
        with _lock: j["state"] = "finished"; save_jobs()
        _move_after(j)
        _cleanup(j)
    finally:
        # After this job's own uploads, including Instagram's publish poll.
        release_issued()

def create_job(path: Path, title, caption, platforms, public_url="", source="web", run_at: float | None = None,
               move_after=False, caption_file=None, start=True, yt_privacy=None, yt_tags=None):
    jid = uuid.uuid4().hex[:8]
    with _lock:
        JOBS[jid] = {"id": jid, "file": path.name, "path": str(path), "title": title, "caption": caption,
                     "platforms": platforms, "public_url": public_url, "source": source, "yt_privacy": yt_privacy,
                     "yt_tags": youtube.parse_tags(yt_tags) if yt_tags else [],
                     "state": "scheduled" if run_at else "queued", "run_at": run_at,
                     "created": time.strftime("%Y-%m-%d %H:%M:%S"), "move_after": move_after,
                     "caption_file": str(caption_file) if caption_file else None,
                     "results": {p: {"state": "queued"} for p in platforms}}
        save_jobs()
    if not run_at and start: threading.Thread(target=run_job, args=(jid,), daemon=True).start()
    return jid

# ---------- scheduler ----------
def parse_local(s: str) -> float:
    """'2026-10-25T18:30' or '2026-10-25 18:30' in the computer's local time -> epoch seconds."""
    return datetime.fromisoformat(s.strip().replace(" ", "T")).timestamp()

def fmt_local(ts) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else ""

def cancel(jid):
    with _lock:
        j = JOBS.get(jid)
        if not j or j["state"] != "scheduled": return False
        j["state"] = "cancelled"; save_jobs(); return True

def reschedule(jid, run_at: float):
    with _lock:
        j = JOBS.get(jid)
        if not j or j["state"] not in ("scheduled", "cancelled"): return False
        j["state"], j["run_at"] = "scheduled", run_at; save_jobs(); return True

def due_jobs(now=None):
    now = now or time.time()
    return [j["id"] for j in JOBS.values() if j["state"] == "scheduled" and j["run_at"] and j["run_at"] <= now]

def scheduler_tick(now=None, threaded=True):
    fired = []
    for jid in due_jobs(now):
        with _lock: JOBS[jid]["state"] = "queued"; save_jobs()
        log.info("Scheduler: posting job %s (%s)", jid, JOBS[jid]["file"])
        if threaded: threading.Thread(target=run_job, args=(jid,), daemon=True).start()
        else: run_job(jid)
        fired.append(jid)
    return fired

def scheduler_loop(stop: threading.Event):
    while not stop.is_set():
        try: scheduler_tick()
        except Exception: log.exception("scheduler")
        stop.wait(20)

# ---------- watch folder ----------
def _caption_for(video: Path):
    """.txt: line 1 = title, rest = caption. Optional lines 'schedule: YYYY-MM-DD HH:MM' and 'tags: a, b' (YouTube)."""
    title, cap, txt, run_at, _ = _caption_and_tags(video)
    return title, cap, txt, run_at

def _caption_and_tags(video: Path):
    txt = video.with_suffix(".txt"); run_at = None; tags = []
    if not txt.exists(): return video.stem, "", None, None, []
    lines = []
    for ln in txt.read_text(encoding="utf-8").strip().splitlines():
        if ln.lower().startswith("schedule:"):
            try: run_at = parse_local(ln.split(":", 1)[1])
            except ValueError: log.warning("bad schedule line in %s: %s", txt.name, ln)
        elif ln.lower().startswith("tags:"): tags = youtube.parse_tags(ln.split(":", 1)[1])
        else: lines.append(ln)
    title = lines[0] if lines else video.stem
    return title, ("\n".join(lines[1:]).strip() or title), txt, run_at, tags

def watch_loop(stop: threading.Event):
    inbox, seen, busy = ROOT / "inbox", {}, set()
    while not stop.is_set():
        plats = [p.strip() for p in env("WATCH_PLATFORMS", "youtube,tiktok,instagram,facebook").split(",") if p.strip() in PLATFORMS]
        for v in sorted(inbox.iterdir()):
            if v.suffix.lower() not in VIDEO_EXT or v in busy: continue
            size = v.stat().st_size
            if seen.get(v) != size: seen[v] = size; continue
            title, cap, txt, run_at, tags = _caption_and_tags(v); busy.add(v)
            if run_at and run_at > time.time():   # park the file in uploads/ until it's due
                nv = ROOT / "uploads" / f"{int(time.time())}_{v.name}"; shutil.move(str(v), nv)
                if txt: shutil.move(str(txt), ROOT / "done" / txt.name)
                create_job(nv, title, cap, plats, source="watch", run_at=run_at, yt_tags=tags)
                log.info("Watch: scheduled %s for %s", v.name, fmt_local(run_at))
            else:
                log.info("Watch: posting %s to %s", v.name, plats)
                create_job(v, title, cap, plats, source="watch", move_after=True, caption_file=txt, yt_tags=tags)
        stop.wait(int(env("WATCH_INTERVAL_SECONDS", "15") or 15))
