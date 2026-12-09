"""A YouTube job must not revoke the token Instagram is still fetching."""

import threading

from app.social import core


def _token(url: str) -> str:
    return url.split("/media/")[1].split("/")[0]


def test_release_drops_only_this_threads_token_and_survives_a_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://cdn.example")
    core.PUBLIC_FILES.clear()
    path = tmp_path / "short.mp4"
    path.write_bytes(b"video")
    holder: dict[str, str] = {}

    def register(name: str) -> None:
        holder[name] = core._public_url(path)

    first = threading.Thread(target=register, args=("ig",))
    first.start()
    first.join()

    def register_and_release() -> None:
        holder["yt"] = core._public_url(path)
        core.release_issued()

    second = threading.Thread(target=register_and_release)
    second.start()
    second.join()

    ig = _token(holder["ig"])
    yt = _token(holder["yt"])
    assert core.resolve_public(ig) == path
    assert core.resolve_public(yt) is None
    core.PUBLIC_FILES.clear()
    assert core.resolve_public(ig) == path
