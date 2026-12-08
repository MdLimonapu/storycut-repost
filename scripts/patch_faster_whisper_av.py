"""Make faster-whisper 1.2.1 open files with PyAV 15+.

1.2.1 is the newest release on PyPI. It calls av.open(..., metadata_errors="ignore").
PyAV 15 and later removed that keyword, and av<15 has no linux/arm64 wheel.
"""

from pathlib import Path

import faster_whisper.audio as audio

NEEDLE = ', metadata_errors="ignore"'


def main() -> None:
    path = Path(audio.__file__)
    text = path.read_text(encoding="utf-8")
    if NEEDLE in text:
        path.write_text(text.replace(NEEDLE, "", 1), encoding="utf-8")
        print(f"patched {path}")
        return
    if "metadata_errors" in text:
        raise SystemExit(f"unexpected metadata_errors usage in {path}")
    print(f"already compatible: {path}")


if __name__ == "__main__":
    main()
