"""The Boosty tokens: the file they live in, reading them from what the user pastes, and redaction.

The tokens never leave this module except as the Authorization header built in client.py. Every
secret string that passes through here is registered with `redact`, which every error message,
tool result and log line goes through, so a token that slips into a message comes out as [скрыто].
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

_secrets: set[str] = set()
_secrets_lock = threading.Lock()
MASK = "[скрыто]"


def register_secret(value: str | None) -> None:
    """Remember a string that must never be shown (tokens, signed upload addresses)."""
    if value and len(value) >= 8:
        with _secrets_lock:
            _secrets.add(value)


def redact(text: object) -> str:
    out = str(text)
    with _secrets_lock:
        secrets = sorted(_secrets, key=len, reverse=True)
    for secret in secrets:
        if secret in out:
            out = out.replace(secret, MASK)
    # Belt and braces: anything that looks like a bearer header or a JWT-like blob.
    out = re.sub(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{12,}", f"Bearer {MASK}", out)
    return out


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


@dataclass
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: int  # unix seconds; 0 when unknown
    device_id: str

    def __post_init__(self) -> None:
        register_secret(self.access_token)
        register_secret(self.refresh_token)

    def __repr__(self) -> str:  # never print the values, not even by accident
        return f"Tokens(expires_at={self.expires_at}, access_token={MASK}, refresh_token={MASK})"

    __str__ = __repr__

    def expires_soon(self, margin_s: int = 600) -> bool:
        return bool(self.expires_at) and self.expires_at - time.time() < margin_s


class TokenFileError(Exception):
    pass


def load_tokens(path: Path) -> Tokens:
    if not path.is_file():
        raise TokenFileError(
            f"Нет файла с токеном Boosty: {path}. Запустите в терминале `import-token` (см. README)."
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Tokens(
            access_token=str(raw["access_token"]),
            refresh_token=str(raw["refresh_token"]),
            expires_at=int(raw.get("expires_at") or 0),
            device_id=str(raw.get("device_id") or ""),
        )
    except (ValueError, KeyError, TypeError) as exc:
        # The parse error could quote the file: only its type goes out.
        raise TokenFileError(f"Файл {path} повреждён ({type(exc).__name__}); импортируйте токен заново.") from None


def save_tokens(path: Path, tokens: Tokens) -> None:
    """Atomic write: a crash mid-write must not lose the (rotating, one-time) refresh token."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "access_token": tokens.access_token,
            "refresh_token": tokens.refresh_token,
            "expires_at": tokens.expires_at,
            "device_id": tokens.device_id,
        },
        indent=2,
    )
    fd, tmp = tempfile.mkstemp(prefix=".auth-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _expires_to_unix(value: object) -> int:
    """`expiresAt` in the cookie is unix seconds or milliseconds."""
    try:
        number = int(float(str(value)))
    except ValueError:
        return 0
    return number // 1000 if number > 10**11 else number


def parse_pasted(text: str) -> Tokens:
    """Tokens from what the user pastes: the whole `document.cookie` string of boosty.to
    (`...; auth=%7B...%7D; _clientId=...`), or the `auth` value alone plus the client id after a space.

    Only the `auth` and `_clientId` cookies are read; everything else in the paste is dropped.
    """
    text = text.strip().strip('"').strip("'")
    cookies: dict[str, str] = {}
    for part in re.split(r";\s*", text):
        if "=" in part:
            name, _, value = part.partition("=")
            cookies[name.strip()] = value.strip()
    auth_raw = cookies.get("auth")
    device_id = cookies.get("_clientId", "")
    if auth_raw is None:
        # Not a cookie string: maybe the decoded or encoded `auth` value itself, then the client id.
        pieces = text.split()
        auth_raw = pieces[0] if pieces else ""
        if len(pieces) > 1:
            device_id = pieces[1]
    try:
        auth = json.loads(unquote(auth_raw))
        access, refresh = auth["accessToken"], auth["refreshToken"]
    except (ValueError, KeyError, TypeError):
        raise TokenFileError(
            "Не нашёл куку `auth` с accessToken/refreshToken. Скопируйте строку из консоли boosty.to "
            "командой из README (copy(document.cookie)) и вставьте целиком."
        ) from None
    if not device_id:
        raise TokenFileError("В строке нет куки `_clientId` — без неё Boosty не обновит токен. Скопируйте document.cookie целиком.")
    return Tokens(
        access_token=str(access),
        refresh_token=str(refresh),
        expires_at=_expires_to_unix(auth.get("expiresAt", 0)),
        device_id=unquote(device_id),
    )
