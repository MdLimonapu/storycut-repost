"""Hook overlay, post history, and the weekly learning short-circuit."""

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image


def _color_clip(path: Path, seconds: int = 4) -> None:
    subprocess.check_call(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=blue:s=720x1280:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ]
    )


def _frame(video: Path, dest: Path, at: str) -> None:
    subprocess.check_call(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            at,
            "-i",
            str(video),
            "-frames:v",
            "1",
            str(dest),
        ]
    )


def test_hook_overlay_is_a_valid_mp4_and_only_covers_the_opening(tmp_path):
    from app.hooks import burn_hook
    from app.media import probe

    source = tmp_path / "clean.mp4"
    _color_clip(source)
    dest = tmp_path / "hooked.mp4"
    burn_hook(source, dest, "Größe überraschend")
    info = probe(dest)
    assert info["width"] == 720
    assert info["height"] == 1280
    assert float(info["duration"]) > 3
    assert info["hasAudio"]
    early = tmp_path / "early.png"
    late = tmp_path / "late.png"
    _frame(dest, early, "1")
    _frame(dest, late, "3.5")
    early_px = Image.open(early).convert("RGB")
    late_px = Image.open(late).convert("RGB")
    # The pill sits near the top. A late frame is the plain blue plate.
    assert early_px.getpixel((360, 140)) != late_px.getpixel((360, 140))
    assert late_px.getpixel((360, 140))[2] > 180


def test_post_history_records_success_and_survives_start_fresh(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.learnings import post_history_path, record_success
    from app.retention import reset_workspace

    project = {
        "id": "abc",
        "title": "Talk",
        "source": {"filename": "talk.mp4"},
        "shorts": [
            {
                "id": "short-1",
                "text": "A title",
                "hook": "Hör mal kurz zu",
                "score": 0.8,
                "reason": "sharp claim",
                "duration": 21.5,
            }
        ],
    }
    post = {"platform": "youtube", "id": "dQw4w9Wgxcq", "url": "https://youtube.com/shorts/dQw4w9Wgxcq", "state": "done"}
    assert record_success(project, 0, post) is True
    assert record_success(project, 0, post) is False
    rows = [json.loads(line) for line in post_history_path().read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["platform"] == "youtube"
    assert rows[0]["hook"] == "Hör mal kurz zu"
    assert rows[0]["score"] == 0.8
    assert rows[0]["duration"] == 21.5
    reset_workspace()
    assert post_history_path().is_file()
    assert "dQw4w9Wgxcq" in post_history_path().read_text(encoding="utf-8")


def test_learn_writes_a_note_when_there_are_not_enough_posts(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.learnings import hot_path, post_history_path, run_learn

    hot_path().write_text("keep this\n", encoding="utf-8")
    now = datetime(2026, 6, 15, 12, tzinfo=timezone.utc)
    posted = (now - timedelta(days=10)).isoformat()
    lines = [
        json.dumps({"platform": "youtube", "post_id": str(index), "posted_at": posted, "hook": "h", "title": "t"})
        for index in range(3)
    ]
    post_history_path().write_text("\n".join(lines) + "\n", encoding="utf-8")

    def refuse(_prompt: str) -> str:
        raise AssertionError("Gemini should not run without 5 winners and 5 losers")

    result = run_learn(now=now, gemini=refuse)
    assert result["ok"] is False
    assert "not enough data yet" in result["note"]
    assert hot_path().read_text(encoding="utf-8") == "keep this\n"
    audits = list((tmp_path / "social" / "learnings" / "runs").glob("*.md"))
    assert audits and "not enough data yet" in audits[0].read_text(encoding="utf-8")


def test_hot_md_is_injected_into_the_prompt(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.hooks import PRIORS_HEADER, with_priors
    from app.learnings import hot_path
    from app.openshorts_shorts import openshorts_env

    assert with_priors("PROMPT", "") == "PROMPT"
    injected = with_priors("PROMPT", "hooks with a number win")
    assert injected.startswith(PRIORS_HEADER.strip())
    assert "hooks with a number win" in injected
    assert injected.endswith("PROMPT")
    hot_path().write_text("short questions win\n", encoding="utf-8")
    env = openshorts_env(max_shorts=None, captions=False)
    assert env["AUTO_HOOK"] == "0"
    assert "short questions win" in env["STORYCUT_HOT"]
    patch = Path(__file__).resolve().parents[2] / "scripts" / "patch_openshorts_gemini.py"
    assert "PRIOR LEARNINGS" in patch.read_text(encoding="utf-8")
