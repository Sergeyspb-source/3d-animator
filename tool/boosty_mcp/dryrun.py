"""Dry run: a fake Boosty in memory. Nothing goes to the network; every request is recorded
(without its headers) so tests and the user can see exactly what would have been sent."""

from __future__ import annotations

import json
import re
import time
import uuid
from urllib.parse import urlsplit

from .client import Response

_LEVELS = [
    {"id": 4207006, "name": "Follower", "price": 0, "isArchived": False, "isHidden": False, "data": []},
    {"id": 4207133, "name": "Low-poly", "price": 200, "isArchived": False, "isHidden": False, "data": []},
    {"id": 4207135, "name": "High-poly", "price": 500, "isArchived": False, "isHidden": False, "data": []},
]


def _ok(body: object, status: int = 200) -> Response:
    return Response(status, json.dumps(body, ensure_ascii=False).encode("utf-8"))


class FakeBoosty:
    def __init__(self, blog: str = "neuropoligon"):
        self.blog = blog
        self.calls: list[dict] = []
        self.draft: dict | None = None
        self.posts: list[dict] = []
        self.title = ""
        self.about: list = []
        self.uploads: dict[str, int] = {}
        self.video_parts: list[str] = []
        # Tests can make the video host report a gap once: {"once": "0-9/30"}.
        self.video_gap: dict | None = None
        self.fail_next_auth = False  # tests: next authorized request answers 401

    def send(self, method, url, *, headers, params=None, form=None, json_body=None, content=None, timeout=60):
        parts = urlsplit(url)
        path = parts.path
        call = {"method": method, "host": parts.hostname, "path": path, "params": params, "form": form,
                "json": json_body, "bytes": len(content) if content else 0,
                "authorized": "Authorization" in headers,
                "headers": sorted(k for k in headers if k != "Authorization")}
        for key in ("Content-Range", "X-PartNumber", "X-Blog"):
            if key in headers:
                call[key] = headers[key]
        self.calls.append(call)
        if self.fail_next_auth and "Authorization" in headers:
            self.fail_next_auth = False
            return _ok({"error": "unauthorized"}, 401)

        b = re.escape(self.blog)
        if path == "/oauth/token/":
            return _ok({"access_token": "dry-run-access-2", "refresh_token": "dry-run-refresh-2", "expires_in": 86400})
        if method == "GET" and re.fullmatch(rf"/v1/blog/{b}", path):
            return _ok({"blogUrl": self.blog, "title": self.title, "isOwner": True, "currency": "RUB",
                        "count": {"posts": len(self.posts), "subscribers": 0},
                        "flags": {"hasAIContent": True}, "description": self.about,
                        "accessRights": {"canCreate": True, "canEdit": True}})
        if method == "PUT" and re.fullmatch(rf"/v1/blog/{b}", path):
            self.title = form.get("title", "")
            self.about = json.loads(form.get("data") or "[]")
            return _ok({})
        if method == "GET" and path == f"/v1/blog/{self.blog}/post/":
            return _ok({"data": self.posts[: int((params or {}).get("limit", 10))], "extra": {"isLast": True}})
        if path == f"/v1/blog/{self.blog}/subscription_level/":
            return _ok({"data": _LEVELS})
        if path == f"/v1/blog/{self.blog}/post_draft":
            if method == "GET":
                return _ok({"data": {"postDraft": self.draft}})
            if method == "PUT":
                level_id = form.get("subscription_level_id")
                level = next((lv for lv in _LEVELS if str(lv["id"]) == str(level_id)), None)
                self.draft = {
                    "title": form["title"],
                    "data": json.loads(form["data"]),
                    "teaser": json.loads(form.get("teaser_data") or "[]"),
                    "price": int(form.get("price") or 0),
                    "subscriptionLevel": level,
                    "tags": [{"title": t} for t in (form.get("tags") or "").split(",") if t],
                    "hasAIContent": form.get("has_ai_content") == "true",
                    "isCommentsDenied": form.get("deny_comments") == "true",
                    "lastUpdatedAt": int(time.time()),
                }
                return _ok({"data": {"postDraft": self.draft}})
        if method == "POST" and path == f"/v1/blog/{self.blog}/post_draft/publish/":
            if not self.draft:
                return _ok({"error": "draft_not_found"}, 404)
            post = dict(self.draft, id=str(uuid.uuid4()), isPublished=not (form or {}).get("publish_time"),
                        publishTime=int((form or {}).get("publish_time") or time.time()))
            self.posts.insert(0, post)
            self.draft = None
            return _ok({"data": {"post": post}})
        if parts.hostname == "upload.boosty.to":
            if re.fullmatch(r"/(image|cover|avatar)", path):
                file_id = str(uuid.uuid4())
                self.uploads[file_id] = 0
                return _ok({"fileId": file_id})
            m = re.fullmatch(r"/upload/([0-9a-f-]+)(/complete)?", path)
            if m and m.group(1) in self.uploads:
                if not m.group(2):
                    self.uploads[m.group(1)] += len(content or b"")
                return _ok({})
        if method == "GET" and path == "/v1/media_data/video/upload_url":
            return _ok({"id": "dry-video-1", "videoId": "777", "uploadUrl": "https://vu.okcdn.ru/upload.do?sig=dry-run-signature-123"})
        if parts.hostname == "vu.okcdn.ru":
            self.video_parts.append(headers.get("Content-Range", ""))
            total = int(headers["Content-Range"].rsplit("/", 1)[1])
            end = int(headers["Content-Range"].split("-")[1].split("/")[0])
            if end == total - 1 and self.video_gap and "once" in self.video_gap:
                return Response(201, self.video_gap.pop("once").encode())
            return Response(200, b"")
        if method == "POST" and path == "/v1/media_data/video/dry-video-1/finish":
            return _ok({"id": "dry-video-uuid", "vid": "777", "status": "ok", "duration": 10,
                        "preview": "https://images.boosty.to/image/dry", "url": "https://ok.ru/videoembed/777"})
        return _ok({"error": "not_in_dry_run", "error_description": f"{method} {path}"}, 404)
