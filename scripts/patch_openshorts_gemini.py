"""Ask Gemini 2.5 for JSON instead of a hidden thinking trace.

OpenShorts calls Gemini in-process with a response schema and no thinking
budget. On gemini-2.5-flash the default thinking budget consumes the reply,
`parsed` stays empty, and main.py raises "Clip detection failed". A budget
of 0 is the switch that model understands. Newer Gemini 3 models are left
on their own default.
"""

from pathlib import Path
import os

ROOT = Path(os.environ.get("OPENSHORTS_ROOT", "/opt/openshorts"))
TARGET = ROOT / "main.py"
OLD = """    config = None if use_local else genai_types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=schema,
    )"""
NEW = """    thinking = None
    if not use_local and "2.5" in (model_name or ""):
        # gemini-2.5-flash thinks by default and then returns an empty JSON body.
        thinking = genai_types.ThinkingConfig(thinking_budget=0)
    config = None if use_local else genai_types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=schema,
        thinking_config=thinking,
    )"""


def main() -> None:
    text = TARGET.read_text(encoding="utf-8")
    if "thinking_budget=0" in text and "2.5" in text:
        print(f"already patched {TARGET}")
    elif OLD not in text:
        raise SystemExit(f"OpenShorts Gemini call site not found in {TARGET}")
    else:
        TARGET.write_text(text.replace(OLD, NEW, 1), encoding="utf-8")
        print(f"patched {TARGET}")
    _inject_hot(TARGET)
    _inject_track(TARGET)
    _inject_scene_min(ROOT / "scene_detection.py")
    _inject_parse(ROOT / "gemini_worker.py")
    _inject_rescue(TARGET)


HOT_OLD = """                return gemini_worker.DETAIL_PROMPT_TEMPLATE.format(
                    video_duration=video_duration, language=language,
                    min_clips=lo, max_clips=hi,
                    min_secs=min_secs, max_secs=max_secs,
                    windows_json=json.dumps(_payload(ws), ensure_ascii=False))"""
HOT_NEW = """                body = gemini_worker.DETAIL_PROMPT_TEMPLATE.format(
                    video_duration=video_duration, language=language,
                    min_clips=lo, max_clips=hi,
                    min_secs=min_secs, max_secs=max_secs,
                    windows_json=json.dumps(_payload(ws), ensure_ascii=False))
                hot = os.environ.get("STORYCUT_HOT", "").strip()
                if hot:
                    body = (
                        "PRIOR LEARNINGS - apply when selecting clips and writing hooks\\n"
                        + hot + "\\n\\n" + body
                    )
                return body"""


TRACK_OLD = """            if avg_faces > 1.2 or avg_faces < 0.5:
                strategies.append('GENERAL')"""
TRACK_NEW = """            # A small facecam averages under 0.5 faces. 0.2 still tracks it.
            if avg_faces > 1.2 or avg_faces < 0.2:
                strategies.append('GENERAL')"""


def _inject_track(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if "avg_faces < 0.2" in text:
        print(f"track threshold already patched in {path}")
        return
    if TRACK_OLD not in text:
        raise SystemExit(f"OpenShorts scene strategy site not found in {path}")
    path.write_text(text.replace(TRACK_OLD, TRACK_NEW, 1), encoding="utf-8")
    print(f"lowered track threshold in {path}")


SCENE_OLD = """    scene_list = scene_manager.get_scene_list()
    fps = video.frame_rate
    return scene_list, fps"""
SCENE_NEW = """    scene_list = scene_manager.get_scene_list()
    fps = video.frame_rate
    min_sec = float(os.environ.get("SCENE_MIN_SEC", "3"))
    if scene_list and min_sec > 0:
        bounds = [(s.get_frames(), e.get_frames()) for s, e in scene_list]
        bounds = _merge_short_scenes(bounds, fps, min_sec)
        scene_list = [(FrameTimecode(s, fps), FrameTimecode(e, fps)) for s, e in bounds]
    return scene_list, fps"""


def _inject_scene_min(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    body = text.split("def _detect_pyscenedetect", 1)[-1].split("def _get_tn2_model", 1)[0]
    if "SCENE_MIN_SEC" in body:
        print(f"scene minimum already patched in {path}")
        return
    if SCENE_OLD not in text:
        raise SystemExit(f"PySceneDetect return site not found in {path}")
    path.write_text(text.replace(SCENE_OLD, SCENE_NEW, 1), encoding="utf-8")
    print(f"merged short scenes in {path}")


PARSE_OLD = '''def _parse_json_response_text(text: str) -> dict:
    if not text:'''
PARSE_NEW = '''def _parse_json_response_text(text: str) -> dict:
    try:
        import storycut_clips
        return storycut_clips.parse_model_payload(text)
    except Exception as storycut_parse_error:
        print("storycut parse failed: " + str(storycut_parse_error)[:200])
    if not text:'''

RESCUE_OLD = '''        if not shorts:
            print("⚠️ 2-pass returned no clips.")
            return None'''
RESCUE_NEW = '''        if not shorts:
            print("⚠️ 2-pass returned no clips.")
            try:
                import storycut_clips
                def _ask(model, prompt):
                    response = client.models.generate_content(model=model, contents=prompt)
                    return gemini_worker._get_response_text(response)
                shorts = storycut_clips.rescue(
                    transcript_result, video_duration, model=model_name, generate=_ask)
            except Exception as rescue_error:
                print("⚠️ rescue failed: " + str(rescue_error)[:300])
                shorts = []
            if not shorts:
                return None'''

FAIL_OLD = '''        if not clips_data or 'shorts' not in clips_data:
            # Deliberately fail instead of reframing the whole video: that path
            # wrote no metadata.json, so app.py marked the job failed anyway
            # (app.py:1087) after burning GPU on a render nobody could see.
            raise RuntimeError(
                "Clip detection failed — the AI model did not return usable clips for this video.")'''
FAIL_NEW = '''        if not clips_data or not (clips_data.get('shorts') if isinstance(clips_data, dict) else None):
            import storycut_clips
            limit = int(os.environ.get("CLIP_MAX_PER_JOB") or "6")
            print("⚠️ Clip detection empty; using fallback segments.")
            clips_data = {"shorts": storycut_clips.fallback_segments(duration, limit, transcript)}'''


def _inject_parse(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if "storycut_clips.parse_model_payload" in text:
        print(f"parser already tolerant in {path}")
        return
    if PARSE_OLD not in text:
        raise SystemExit(f"JSON parser site not found in {path}")
    path.write_text(text.replace(PARSE_OLD, PARSE_NEW, 1), encoding="utf-8")
    print(f"tolerant parser wired in {path}")


def _inject_rescue(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if "storycut_clips.rescue" not in text:
        if RESCUE_OLD not in text:
            raise SystemExit(f"empty-shorts site not found in {path}")
        text = text.replace(RESCUE_OLD, RESCUE_NEW, 1)
    if "storycut_clips.fallback_segments" not in text:
        if FAIL_OLD not in text:
            raise SystemExit(f"clip-detection failure site not found in {path}")
        text = text.replace(FAIL_OLD, FAIL_NEW, 1)
    path.write_text(text, encoding="utf-8")
    print(f"clip rescue wired in {path}")


def _inject_hot(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if "STORYCUT_HOT" in text:
        print(f"priors already wired in {path}")
        return
    if HOT_OLD not in text:
        raise SystemExit(f"OpenShorts detail prompt site not found in {path}")
    path.write_text(text.replace(HOT_OLD, HOT_NEW, 1), encoding="utf-8")
    print(f"wired priors into {path}")


if __name__ == "__main__":
    main()
