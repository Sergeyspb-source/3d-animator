"""The MCP server: a narrow set of tools for one's own Boosty blog (see tools.py for what each does)."""

from __future__ import annotations

import functools
import logging
import os
import sys
from typing import Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .client import BoostyClient, BoostyError, HttpxTransport
from .config import Settings
from .dryrun import FakeBoosty
from .token_store import RedactingFilter, TokenFileError, redact
from .tools import BoostyTools

INSTRUCTIONS = """\
Tools for the user's own Boosty blog (one blog, fixed in the server's settings).
- A new post is made as a DRAFT (boosty_save_draft): private, nothing is published. Boosty keeps one draft
  per blog; an existing draft is replaced only with overwrite=true after asking the user.
- New posts are open to everyone by default (level empty, price 0). Paid access only when the user asks.
- Publishing (boosty_publish_draft) and changing the cover, avatar or profile are public: first call
  without confirmation shows a preview; show it to the user and repeat with the confirmation only after
  the user's explicit «да» for that very post or change.
- No tool deletes anything or touches money, payouts, messages or subscriber data.
"""

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)
DRAFT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True)
PUBLIC = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True)


def _safe(fn: Callable[..., str]) -> Callable[..., str]:
    """Any failure becomes a ToolError with a redacted, user-readable message (no tracebacks out)."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs) -> str:
        try:
            return fn(*args, **kwargs)
        except (BoostyError, TokenFileError) as exc:
            raise ToolError(redact(exc)) from None
        except OSError as exc:
            raise ToolError(redact(f"ошибка файла: {exc.strerror or type(exc).__name__}")) from None
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("boosty_mcp").warning("unexpected %s", type(exc).__name__)
            raise ToolError(redact(f"внутренняя ошибка {type(exc).__name__}: {exc}")) from None

    return wrapper


def setup_logging() -> None:
    handler = logging.StreamHandler(sys.stderr)  # stdout belongs to the MCP protocol
    handler.addFilter(RedactingFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s boosty-mcp %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(os.environ.get("BOOSTY_LOG_LEVEL", "WARNING").upper())
    for noisy in ("httpx", "httpcore", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def make_tools(settings: Settings) -> BoostyTools:
    transport = FakeBoosty(settings.blog) if settings.dry_run else HttpxTransport()
    return BoostyTools(BoostyClient(settings, transport))


def build_server(settings: Settings) -> MCPServer:
    t = make_tools(settings)
    mcp = MCPServer("boosty", instructions=INSTRUCTIONS, version="0.1.0", log_level="WARNING")

    @mcp.tool(annotations=READ)
    @_safe
    def boosty_status() -> str:
        """Settings and token state (file path, expiry; never the token): the blog, dry-run mode, allowed media folders."""
        return t.status()

    @mcp.tool(annotations=READ)
    @_safe
    def boosty_blog_info() -> str:
        """The blog: title, «Об авторе», counts of posts and subscribers, AI-content mark, social links."""
        return t.blog_info()

    @mcp.tool(annotations=READ)
    @_safe
    def boosty_list_posts(limit: int = 10) -> str:
        """Latest posts of the blog (1-50): id, title, link, published/scheduled time, access, tags."""
        return t.list_posts(limit)

    @mcp.tool(annotations=READ)
    @_safe
    def boosty_list_levels() -> str:
        """Subscription levels of the blog: id, name, price ₽/month, description."""
        return t.list_levels()

    @mcp.tool(annotations=READ)
    @_safe
    def boosty_get_draft() -> str:
        """The blog's editor draft (Boosty keeps one per blog): title, text, media, access, tags."""
        return t.get_draft()

    @mcp.tool(annotations=DRAFT)
    @_safe
    def boosty_save_draft(
        title: str,
        text: str,
        tags: list[str] | None = None,
        video_path: str | None = None,
        image_paths: list[str] | None = None,
        level: str | None = None,
        price: int = 0,
        ai_content: bool = True,
        deny_comments: bool = False,
        teaser_text: str | None = None,
        overwrite: bool = False,
    ) -> str:
        """Make the blog's draft post (private, NOT published). text: one paragraph per line, URLs become links.
        video_path: local mp4/mov/webm/mkv, uploaded and placed above the text; image_paths: png/jpg/webp/gif
        placed below it (files only from the allowed media folders). Access: by default open to everyone
        (level empty, price 0); level = a subscription level name or id; price > 0 = one-time purchase price in ₽,
        set only when the user asked. ai_content: Boosty's «ИИ-контент» mark. overwrite=true replaces an existing
        draft — only after the user agreed. Uploading a big video takes minutes."""
        return t.save_draft(title, text, tags, video_path, image_paths, level, price, ai_content, deny_comments,
                            teaser_text, overwrite)

    @mcp.tool(annotations=PUBLIC)
    @_safe
    def boosty_publish_draft(confirm_title: str = "", publish_at: str = "") -> str:
        """Publish the draft (PUBLIC). Without confirm_title it only returns a preview. After the user's explicit
        «да» for this post, call again with confirm_title equal to the draft title word for word.
        publish_at: optional ISO local time (2026-12-10T18:00) to schedule instead of publishing now."""
        return t.publish_draft(confirm_title, publish_at)

    @mcp.tool(annotations=PUBLIC)
    @_safe
    def boosty_update_profile(title: str | None = None, about_text: str | None = None, confirm: bool = False) -> str:
        """Change the blog title and/or «Об авторе» (one paragraph per line). Public: without confirm=true
        only a before/after preview."""
        return t.update_profile(title, about_text, confirm)

    @mcp.tool(annotations=PUBLIC)
    @_safe
    def boosty_set_cover(image_path: str, confirm: bool = False) -> str:
        """Upload a new blog cover (wide picture; Boosty crops to about 8:1). Public: needs confirm=true."""
        return t.set_picture("cover", image_path, confirm)

    @mcp.tool(annotations=PUBLIC)
    @_safe
    def boosty_set_avatar(image_path: str, confirm: bool = False) -> str:
        """Upload a new blog avatar (square picture). Public: needs confirm=true."""
        return t.set_picture("avatar", image_path, confirm)

    return mcp
