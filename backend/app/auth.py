"""Optional password gate. Open when APP_PASSWORD is unset."""

from __future__ import annotations

import hashlib
import hmac
import time

from . import config

COOKIE = "storycut_session"


def required() -> bool:
    return bool(config.app_password())


def issue_token() -> str:
    expires = int(time.time()) + 14 * 24 * 3600
    secret = config.app_password().encode()
    signature = hmac.new(secret, str(expires).encode(), hashlib.sha256).hexdigest()
    return f"{expires}.{signature}"


def token_ok(token: str | None) -> bool:
    if not required():
        return True
    if not token or "." not in token:
        return False
    expires_raw, signature = token.split(".", 1)
    try:
        expires = int(expires_raw)
    except ValueError:
        return False
    if expires < time.time():
        return False
    expected = hmac.new(
        config.app_password().encode(),
        str(expires).encode(),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature, expected)


def password_ok(password: str) -> bool:
    expected = config.app_password()
    if not expected:
        return True
    return hmac.compare_digest(password, expected)
