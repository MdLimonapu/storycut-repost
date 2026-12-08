"""Build-time check: faster-whisper can decode a wav with the installed PyAV."""

import subprocess
import sys
from pathlib import Path

WAV = Path("/tmp/storycut-decode-smoke.wav")


def main() -> None:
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
            "sine=frequency=440:duration=0.5",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(WAV),
        ]
    )
    from faster_whisper.audio import decode_audio

    samples = decode_audio(str(WAV))
    WAV.unlink(missing_ok=True)
    if len(samples) < 1000:
        raise SystemExit(f"decode_audio returned {len(samples)} samples")
    print("decode_audio", len(samples))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"decode_audio smoke failed: {exc}", file=sys.stderr)
        raise
