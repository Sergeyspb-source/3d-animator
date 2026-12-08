"""Settings of the Boosty MCP server, read once from environment variables.

Nothing here is secret: the tokens live in the file AUTH_FILE points to (see token_store.py).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _default_auth_file() -> Path:
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return Path(home) / ".boosty-mcp" / "auth.json"


def _split_list(value: str, sep: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in value.split(sep) if part.strip())


@dataclass(frozen=True)
class Settings:
    # The one blog every tool works on; tools take no blog argument, so no other blog can be touched.
    blog: str = "neuropoligon"
    auth_file: Path = field(default_factory=_default_auth_file)
    # Local files may be uploaded only from below these folders (empty tuple: from anywhere).
    media_roots: tuple[Path, ...] = (Path(r"D:\My projects\SF3D\work"),)
    # Boosty hands out the video upload address of its video host (OK); only these domains are accepted.
    video_upload_hosts: tuple[str, ...] = ("okcdn.ru", "mycdn.me", "ok.ru")
    # Dry run: a fake Boosty in memory, nothing goes to the network and no token is needed.
    dry_run: bool = False


def load_settings(dry_run: bool | None = None) -> Settings:
    env = os.environ
    roots = env.get("BOOSTY_MEDIA_ROOTS")
    hosts = env.get("BOOSTY_VIDEO_UPLOAD_HOSTS")
    if dry_run is None:
        dry_run = env.get("BOOSTY_DRY_RUN", "").strip().lower() in ("1", "true", "yes", "да")
    base = Settings()
    return Settings(
        blog=env.get("BOOSTY_BLOG", "").strip() or base.blog,
        auth_file=Path(env["BOOSTY_AUTH_FILE"]) if env.get("BOOSTY_AUTH_FILE") else base.auth_file,
        media_roots=tuple(Path(p) for p in _split_list(roots, ";")) if roots is not None else base.media_roots,
        video_upload_hosts=_split_list(hosts, ",") if hosts else base.video_upload_hosts,
        dry_run=dry_run,
    )
