"""Small Boosty client for one's own blog: exactly the requests the Boosty web app sends, nothing else.

Safety rules kept here:
- requests go only to https://api.boosty.to and https://upload.boosty.to (with the token), and to the
  video upload address Boosty itself hands out, only on the domains in settings.video_upload_hosts
  (without the token: that host is OK's, not Boosty's);
- redirects are not followed, every request has a timeout;
- errors carry the step name, the HTTP status and Boosty's short error code, never headers or tokens;
- there is no method for deleting, money, payouts, messages or subscribers.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, urlsplit

from . import blocks
from .config import Settings
from .token_store import Tokens, load_tokens, redact, register_secret, save_tokens

log = logging.getLogger("boosty_mcp")

API = "https://api.boosty.to"
UPLOAD = "https://upload.boosty.to"
TOKEN_HOSTS = frozenset({"api.boosty.to", "upload.boosty.to"})
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
)
BASE_HEADERS = {"X-App": "web", "X-Locale": "ru_RU", "X-Currency": "RUB", "User-Agent": USER_AGENT}

FILE_PART = 5 * 1024 * 1024  # upload.boosty.to parts, as in the verified web-editor traffic
VIDEO_PART = 10 * 1024 * 1024  # video host parts: the web app's default chunk size

IMAGE_TYPES = {".png": b"\x89PNG", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff", ".webp": b"RIFF", ".gif": b"GIF8"}
VIDEO_TYPES = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
IMAGE_LIMIT = 15 * 1024 * 1024  # the blog editor's own limit
VIDEO_LIMIT = 16 * 1024 * 1024 * 1024


class BoostyError(Exception):
    """A failed step. The message is safe to show: it has gone through redact()."""

    def __init__(self, message: str):
        super().__init__(redact(message))


@dataclass
class Response:
    status: int
    body: bytes

    def json(self) -> object:
        if not self.body:
            return {}
        try:
            return json.loads(self.body)
        except ValueError:
            return {}


class Transport(Protocol):
    def send(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: dict | None = None,
        form: dict | None = None,
        json_body: object = None,
        content: bytes | None = None,
        timeout: float = 60,
    ) -> Response: ...


class HttpxTransport:
    def __init__(self) -> None:
        import httpx

        self._httpx = httpx
        self._client = httpx.Client(follow_redirects=False)

    def send(self, method, url, *, headers, params=None, form=None, json_body=None, content=None, timeout=60):
        httpx = self._httpx
        kwargs: dict = {"headers": headers, "params": params}
        if form is not None:
            kwargs["data"] = form
        elif json_body is not None:
            kwargs["json"] = json_body
        elif content is not None:
            kwargs["content"] = content
        try:
            resp = self._client.request(
                method, url, timeout=httpx.Timeout(timeout, connect=15.0, pool=15.0), **kwargs
            )
        except httpx.TimeoutException:
            raise BoostyError(f"нет ответа от {urlsplit(url).hostname} за {int(timeout)} с") from None
        except httpx.HTTPError as exc:
            raise BoostyError(f"сеть: {type(exc).__name__} при запросе к {urlsplit(url).hostname}") from None
        return Response(resp.status_code, resp.content)


def _short_error(resp: Response) -> str:
    body = resp.json()
    if isinstance(body, dict):
        parts = [str(body.get(k))[:200] for k in ("error", "error_description", "message") if body.get(k)]
        if parts:
            return " — ".join(parts)
    return ""


def check_media(path: str, kind: str, settings: Settings) -> Path:
    """A local file that may be uploaded: exists, is under media_roots, has a known type and size."""
    p = Path(path).expanduser()
    try:
        p = p.resolve(strict=True)
    except OSError:
        raise BoostyError(f"файл не найден: {path}") from None
    if not p.is_file():
        raise BoostyError(f"это не файл: {p}")
    if settings.media_roots:
        roots = [r.resolve() for r in settings.media_roots]
        if not any(p == r or r in p.parents for r in roots):
            allowed = "; ".join(str(r) for r in roots)
            raise BoostyError(f"файл вне разрешённых папок ({allowed}): {p}. Папки задаёт BOOSTY_MEDIA_ROOTS.")
    ext = p.suffix.lower()
    size = p.stat().st_size
    with p.open("rb") as fh:
        head = fh.read(16)
    if kind == "video":
        if ext not in VIDEO_TYPES:
            raise BoostyError(f"видео должно быть {', '.join(sorted(VIDEO_TYPES))}: {p.name}")
        if not (head[4:8] == b"ftyp" or head[:4] == b"\x1aE\xdf\xa3"):
            raise BoostyError(f"файл не похож на видео (mp4/mov/webm/mkv): {p.name}")
        if size > VIDEO_LIMIT:
            raise BoostyError(f"видео больше {VIDEO_LIMIT // 1024**3} ГБ: {p.name}")
    else:
        magic = IMAGE_TYPES.get(ext)
        if magic is None:
            raise BoostyError(f"картинка должна быть {', '.join(sorted(IMAGE_TYPES))}: {p.name}")
        if not head.startswith(magic) or (ext == ".webp" and head[8:12] != b"WEBP"):
            raise BoostyError(f"содержимое файла не совпадает с расширением {ext}: {p.name}")
        if size > IMAGE_LIMIT:
            raise BoostyError(f"картинка больше {IMAGE_LIMIT // 1024**2} МБ: {p.name}")
    if size == 0:
        raise BoostyError(f"пустой файл: {p.name}")
    return p


class BoostyClient:
    def __init__(self, settings: Settings, transport: Transport, tokens: Tokens | None = None):
        self.settings = settings
        self.transport = transport
        self._tokens = tokens  # given in dry run; otherwise read from the file on first use
        self._tokens_stamp: tuple[int, int] | None = None
        self._lock = threading.RLock()

    # ---------- addresses and tokens ----------

    @property
    def blog(self) -> str:
        return self.settings.blog

    def _token_allowed(self, url: str) -> bool:
        """True for Boosty's own hosts, False for an allowed video upload host; anything else is refused."""
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not host or parts.username or parts.password or parts.port not in (None, 443):
            raise BoostyError(f"адрес отклонён (нужен https без порта и логина): {parts.scheme}://{host}")
        if host in TOKEN_HOSTS:
            return True
        if any(host == d or host.endswith("." + d) for d in self.settings.video_upload_hosts):
            return False
        raise BoostyError(
            f"хост {host} не в списке разрешённых. Если это новый адрес видеохостинга Boosty, "
            "добавьте домен в BOOSTY_VIDEO_UPLOAD_HOSTS."
        )

    def _file_stamp(self) -> tuple[int, int] | None:
        try:
            st = self.settings.auth_file.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def _current_tokens(self) -> Tokens:
        with self._lock:
            if self.settings.dry_run:
                if self._tokens is None:
                    self._tokens = Tokens("dry-run-access-token", "dry-run-refresh-token", 0, "dry-run-device")
                return self._tokens
            stamp = self._file_stamp()
            if self._tokens is None or stamp != self._tokens_stamp:
                # A new import-token while the server runs is picked up without a restart.
                self._tokens = load_tokens(self.settings.auth_file)
                self._tokens_stamp = stamp
            return self._tokens

    def token_info(self) -> dict:
        """Where the token is and until when it is valid; never the token itself."""
        info: dict = {"auth_file": str(self.settings.auth_file), "dry_run": self.settings.dry_run}
        if self.settings.dry_run:
            return info
        try:
            tokens = self._current_tokens()
        except Exception as exc:  # noqa: BLE001 - the message is what the user needs
            info["token"] = redact(exc)
            return info
        info["token"] = "есть"
        if tokens.expires_at:
            info["access_expires"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(tokens.expires_at))
        return info

    def refresh(self) -> None:
        """Swap the refresh token for a new pair (Boosty rotates it: the old one dies) and save both."""
        with self._lock:
            tokens = self._current_tokens()
            resp = self.transport.send(
                "POST",
                f"{API}/oauth/token/",
                headers=dict(BASE_HEADERS),
                form={
                    "device_id": tokens.device_id,
                    "device_os": "web",
                    "grant_type": "refresh_token",
                    "refresh_token": tokens.refresh_token,
                },
                timeout=30,
            )
            if resp.status >= 400:
                raise BoostyError(
                    f"Boosty не обновил токен (HTTP {resp.status} {_short_error(resp)}). "
                    "Войдите на boosty.to и импортируйте токен заново (README, «Токен»)."
                )
            body = resp.json()
            data = body.get("data", body) if isinstance(body, dict) else {}
            try:
                new = Tokens(
                    access_token=str(data["access_token"]),
                    refresh_token=str(data["refresh_token"]),
                    expires_at=int(time.time()) + int(data.get("expires_in") or 0) if data.get("expires_in") else 0,
                    device_id=tokens.device_id,
                )
            except (KeyError, TypeError, ValueError):
                raise BoostyError("ответ на обновление токена без access_token/refresh_token") from None
            self._tokens = new
            if not self.settings.dry_run:
                save_tokens(self.settings.auth_file, new)
                self._tokens_stamp = self._file_stamp()
            log.info("Boosty token refreshed")

    # ---------- requests ----------

    def request(
        self,
        what: str,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        form: dict | None = None,
        json_body: object = None,
        content: bytes | None = None,
        headers: dict | None = None,
        timeout: float = 60,
    ) -> Response:
        with_token = self._token_allowed(url)

        def send() -> Response:
            hdrs = dict(BASE_HEADERS)
            if with_token:
                hdrs["Authorization"] = f"Bearer {self._current_tokens().access_token}"
            hdrs.update(headers or {})
            return self.transport.send(
                method, url, headers=hdrs, params=params, form=form, json_body=json_body, content=content, timeout=timeout
            )

        if with_token:
            tokens = self._current_tokens()
            if tokens.expires_soon():
                self.refresh()
        resp = send()
        if resp.status == 401 and with_token:
            self.refresh()
            resp = send()
        if resp.status == 401:
            raise BoostyError(f"{what}: Boosty не принял токен (401). Импортируйте токен заново (README).")
        if resp.status == 403:
            raise BoostyError(f"{what}: нет прав (403) — токен не от владельца блога {self.blog}? {_short_error(resp)}")
        if resp.status >= 400:
            raise BoostyError(f"{what}: HTTP {resp.status} {_short_error(resp)}".rstrip())
        return resp

    def api(self, what: str, method: str, path: str, **kwargs) -> dict:
        resp = self.request(what, method, f"{API}{path}", **kwargs)
        body = resp.json()
        return body if isinstance(body, dict) else {"data": body}

    # ---------- reading ----------

    def get_blog(self) -> dict:
        return self.api("чтение блога", "GET", f"/v1/blog/{quote(self.blog)}")

    def list_posts(self, limit: int) -> list[dict]:
        body = self.api("список постов", "GET", f"/v1/blog/{quote(self.blog)}/post/", params={"limit": limit})
        data = body.get("data")
        return data if isinstance(data, list) else []

    def list_levels(self) -> list[dict]:
        body = self.api(
            "уровни подписки",
            "GET",
            f"/v1/blog/{quote(self.blog)}/subscription_level/",
            params={"show_free_level": "true"},
        )
        data = body.get("data")
        return data if isinstance(data, list) else []

    def get_draft(self) -> dict | None:
        """The blog's one editor draft (Boosty keeps a single draft per blog), or None."""
        body = self.api("чтение черновика", "GET", f"/v1/blog/{quote(self.blog)}/post_draft")
        data = body.get("data")
        draft = data.get("postDraft") if isinstance(data, dict) else None
        return draft if isinstance(draft, dict) else None

    # ---------- writing ----------

    def save_draft(self, form: dict[str, str]) -> None:
        self.api("сохранение черновика", "PUT", f"/v1/blog/{quote(self.blog)}/post_draft", form=form)

    def publish_draft(self, publish_time: int | None) -> dict:
        form = {"is_showcase_visible": "true"}
        if publish_time:
            form["publish_time"] = str(publish_time)
        body = self.api("публикация черновика", "POST", f"/v1/blog/{quote(self.blog)}/post_draft/publish/", form=form)
        data = body.get("data")
        post = data.get("post") if isinstance(data, dict) else None
        return post if isinstance(post, dict) else body

    def update_blog(self, title: str, about_blocks: list[dict]) -> None:
        self.api(
            "изменение профиля блога",
            "PUT",
            f"/v1/blog/{quote(self.blog)}",
            form={"title": title, "data": json.dumps(about_blocks, ensure_ascii=False)},
        )

    def upload_file(self, kind: str, path: Path) -> tuple[str, str | None]:
        """upload.boosty.to in three steps (start → parts → complete). kind: image, cover, avatar."""
        if kind not in ("image", "cover", "avatar"):
            raise BoostyError(f"неизвестный вид загрузки: {kind}")
        headers = {"Content-Type": "application/json"}
        if kind == "image":
            headers["X-Blog"] = self.blog
        start = self.request(f"загрузка {kind}: начало", "POST", f"{UPLOAD}/{kind}", json_body={}, headers=headers).json()
        file_id = start.get("fileId") if isinstance(start, dict) else None
        if not file_id or not isinstance(file_id, str) or "/" in file_id:
            raise BoostyError(f"загрузка {kind}: Boosty не выдал fileId")
        size = path.stat().st_size
        with path.open("rb") as fh:
            part = 0
            while True:
                chunk = fh.read(FILE_PART)
                if not chunk:
                    break
                part += 1
                self.request(
                    f"загрузка {kind}: часть {part}",
                    "POST",
                    f"{UPLOAD}/upload/{quote(file_id)}",
                    content=chunk,
                    headers={"Content-Type": "application/octet-stream", "X-PartNumber": str(part)},
                    timeout=300,
                )
        self.request(f"загрузка {kind}: завершение", "POST", f"{UPLOAD}/upload/{quote(file_id)}/complete", timeout=120)
        log.info("uploaded %s (%d bytes) as %s", path.name, size, kind)
        url = start.get("url") if isinstance(start.get("url"), str) else None
        return file_id, url

    def upload_video(self, path: Path, title: str) -> dict:
        """Video into a post: Boosty gives an upload address on its video host, the file goes there
        in parts with Content-Range, then Boosty is told it is done. Returns the post's ok_video block."""
        size = path.stat().st_size
        container = self.api(
            "видео: адрес загрузки", "GET", "/v1/media_data/video/upload_url", params={"file_name": path.name}
        )
        container = container.get("data", container) if isinstance(container.get("data"), dict) else container
        video_id, upload_url = container.get("id"), container.get("uploadUrl")
        if not video_id or not isinstance(upload_url, str):
            raise BoostyError("видео: Boosty не выдал адрес загрузки")
        register_secret(upload_url)  # a signed address: never shown
        register_secret(urlsplit(upload_url).query)
        if self._token_allowed(upload_url):
            raise BoostyError("видео: неожиданный адрес загрузки на хосте Boosty")
        disposition = f'attachment; filename="{quote(path.name)}"'

        def send_range(start: int, end: int) -> Response:
            with path.open("rb") as fh:
                fh.seek(start)
                chunk = fh.read(end - start)
            return self.request(
                f"видео: байты {start}-{end - 1}",
                "POST",
                upload_url,
                content=chunk,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Disposition": disposition,
                    "Content-Range": f"bytes {start}-{end - 1}/{size}",
                    "X-Uploading-Mode": "parallel",
                },
                timeout=600,
            )

        ranges = [(s, min(s + VIDEO_PART, size)) for s in range(0, size, VIDEO_PART)]
        for attempt in range(4):
            last = None
            for start, end in ranges:
                last = send_range(start, end)
            # 201 on the last part: the host lists the byte ranges it HAS; the gaps are sent again.
            if last is None or last.status != 201:
                break
            ranges = _missing_ranges(last.body.decode("ascii", "replace"), size)
            if not ranges:
                break
            log.warning("video host asked again for %d ranges (attempt %d)", len(ranges), attempt + 1)
        else:
            raise BoostyError("видео: хостинг так и не принял файл целиком (4 попытки)")
        finish = self.api("видео: завершение", "POST", f"/v1/media_data/video/{quote(str(video_id))}/finish", timeout=120)
        finish = finish.get("data", finish) if isinstance(finish.get("data"), dict) else finish
        status = str(finish.get("status") or "")
        if status in ("fail", "empty"):
            raise BoostyError(f"видео: Boosty отметил загрузку как {status}")
        log.info("uploaded video %s (%d bytes), status %s", path.name, size, status)
        return blocks.video_block(finish, title, size)


def _missing_ranges(received: str, size: int) -> list[tuple[int, int]]:
    """'0-999/5000,2000-4999/5000' (received ranges, inclusive) → [(1000, 2000)] (to send, end exclusive)."""
    have: list[tuple[int, int]] = []
    for item in received.strip().split(","):
        span = item.split("/")[0].strip()
        if "-" in span:
            a, _, b = span.partition("-")
            if a.isdigit() and b.isdigit():
                have.append((int(a), int(b) + 1))
    have.sort()
    gaps: list[tuple[int, int]] = []
    pos = 0
    for a, b in have:
        if a > pos:
            gaps.append((pos, a))
        pos = max(pos, b)
    if pos < size:
        gaps.append((pos, size))
    out: list[tuple[int, int]] = []
    for a, b in gaps:
        out.extend((s, min(s + VIDEO_PART, b)) for s in range(a, b, VIDEO_PART))
    return out


