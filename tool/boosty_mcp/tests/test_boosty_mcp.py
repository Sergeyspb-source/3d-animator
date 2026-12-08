r"""Offline tests: everything runs against the fake Boosty of dryrun.py, nothing touches the network.

Run: D:\conda\envs\boosty-mcp\Scripts\python.exe -I tool/boosty_mcp/tests/test_boosty_mcp.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from boosty_mcp import blocks, client as client_mod  # noqa: E402
from boosty_mcp.client import BoostyClient, BoostyError  # noqa: E402
from boosty_mcp.config import Settings  # noqa: E402
from boosty_mcp.dryrun import FakeBoosty  # noqa: E402
from boosty_mcp.token_store import Tokens, TokenFileError, load_tokens, parse_pasted, redact, save_tokens  # noqa: E402
from boosty_mcp.tools import BoostyTools  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
MP4 = b"\x00\x00\x00\x18ftypmp42" + bytes(range(18))  # 30 bytes


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "pic.png").write_bytes(PNG)
        (self.media / "clip.mp4").write_bytes(MP4)
        self.settings = Settings(blog="neuropoligon", auth_file=self.root / "auth.json",
                                 media_roots=(self.media,), dry_run=True)
        self.fake = FakeBoosty()
        self.client = BoostyClient(self.settings, self.fake)
        self.tools = BoostyTools(self.client)
        self._part = client_mod.VIDEO_PART
        client_mod.VIDEO_PART = 10

    def tearDown(self) -> None:
        client_mod.VIDEO_PART = self._part
        self.tmp.cleanup()

    def calls(self, path_part: str, method: str | None = None) -> list[dict]:
        return [c for c in self.fake.calls if path_part in c["path"] and (method is None or c["method"] == method)]


class BlocksTest(unittest.TestCase):
    def test_paragraphs_and_links(self) -> None:
        data = blocks.text_to_blocks("Первый абзац\n\nСмотреть: https://youtu.be/abc, и всё\nтретий")
        kinds = [(b["type"], b.get("modificator")) for b in data]
        self.assertEqual(kinds, [("text", ""), ("text", "BLOCK_END"), ("text", ""), ("link", None), ("text", ""),
                                 ("text", "BLOCK_END"), ("text", ""), ("text", "BLOCK_END")])
        self.assertEqual(data[3]["url"], "https://youtu.be/abc")
        self.assertEqual(json.loads(data[0]["content"]), ["Первый абзац", "unstyled", []])
        self.assertEqual(blocks.blocks_to_text(data), "Первый абзац\nСмотреть: https://youtu.be/abc, и всё\nтретий")


class TokenTest(unittest.TestCase):
    def test_parse_cookie_string(self) -> None:
        auth = quote(json.dumps({"accessToken": "ACCESS_abcdefgh12345", "refreshToken": "REFRESH_abcdefgh12345",
                                 "expiresAt": 1800000000000}))
        t = parse_pasted(f"_ym_uid=1; auth={auth}; _clientId=dev-123; other=x")
        self.assertEqual((t.access_token, t.refresh_token, t.expires_at, t.device_id),
                         ("ACCESS_abcdefgh12345", "REFRESH_abcdefgh12345", 1800000000, "dev-123"))
        self.assertNotIn("ACCESS", repr(t))
        self.assertEqual(redact("x ACCESS_abcdefgh12345 y"), "x [скрыто] y")
        self.assertIn("[скрыто]", redact("Authorization: Bearer abcdefghijklmnopqrstuvwxyz"))

    def test_bad_paste_does_not_echo(self) -> None:
        with self.assertRaises(TokenFileError) as ctx:
            parse_pasted("auth=%7B%22accessToken%22%3A%22SECRET_zzzzzzzz%22%7D")
        self.assertNotIn("SECRET_zzzzzzzz", str(ctx.exception))
        with self.assertRaises(TokenFileError):
            parse_pasted("auth=" + quote(json.dumps({"accessToken": "a" * 20, "refreshToken": "b" * 20})))

    def test_file_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sub" / "auth.json"
            save_tokens(path, Tokens("A" * 20, "R" * 20, 123, "dev"))
            self.assertEqual(load_tokens(path).refresh_token, "R" * 20)
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(TokenFileError):
                load_tokens(path)


class HostsTest(Base):
    def test_hosts(self) -> None:
        c = self.client
        self.assertTrue(c._token_allowed("https://api.boosty.to/v1/blog/x"))
        self.assertTrue(c._token_allowed("https://upload.boosty.to/cover"))
        self.assertFalse(c._token_allowed("https://vu.okcdn.ru/upload.do?x=1"))
        for bad in ("http://api.boosty.to/v1", "https://api.boosty.to.evil.com/", "https://evil.com/",
                    "https://api.boosty.to:8443/", "https://user:pw@api.boosty.to/", "https://notokcdn.ru/"):
            with self.assertRaises(BoostyError, msg=bad):
                c._token_allowed(bad)


class DraftTest(Base):
    def test_default_is_free_draft_with_ai_mark(self) -> None:
        out = self.tools.save_draft("Заголовок", "Текст поста\nВторой абзац", tags=["#нейросети", "3d"])
        self.assertIn("НЕ опубликован", out)
        self.assertIn("для всех, бесплатно", out)
        form = self.calls("/post_draft", "PUT")[0]["form"]
        self.assertEqual(form["price"], "0")
        self.assertNotIn("subscription_level_id", form)
        self.assertEqual(form["has_ai_content"], "true")
        self.assertEqual(form["tags"], "нейросети,3d")
        self.assertFalse(self.calls("/publish/"), "a draft must not publish")

    def test_existing_draft_needs_overwrite(self) -> None:
        self.tools.save_draft("Первый", "текст")
        puts = len(self.calls("/post_draft", "PUT"))
        with self.assertRaises(BoostyError) as ctx:
            self.tools.save_draft("Второй", "текст", video_path=str(self.media / "clip.mp4"))
        self.assertIn("overwrite=true", str(ctx.exception))
        self.assertEqual(len(self.calls("/post_draft", "PUT")), puts)
        self.assertFalse(self.fake.video_parts, "nothing uploaded before the draft check")
        self.tools.save_draft("Второй", "текст", overwrite=True)
        self.assertEqual(self.fake.draft["title"], "Второй")

    def test_level_and_price(self) -> None:
        out = self.tools.save_draft("Платный", "текст", level="low-poly")
        self.assertEqual(self.calls("/post_draft", "PUT")[-1]["form"]["subscription_level_id"], "4207133")
        self.assertIn("Low-poly", out)
        with self.assertRaises(BoostyError):
            self.tools.save_draft("x", "y", level="Ultra-poly", overwrite=True)
        out = self.tools.save_draft("Разовый", "текст", price=100, overwrite=True)
        self.assertIn("ТОЛЬКО разовая оплата 100", out)

    def test_video_and_images(self) -> None:
        self.fake.video_gap = {"once": "0-9/30,20-29/30"}  # the host lost bytes 10-19 once
        out = self.tools.save_draft("С видео", "текст", video_path=str(self.media / "clip.mp4"),
                                    image_paths=[str(self.media / "pic.png")])
        self.assertEqual(self.fake.video_parts, ["bytes 0-9/30", "bytes 10-19/30", "bytes 20-29/30", "bytes 10-19/30"])
        video_calls = [c for c in self.fake.calls if c["host"] == "vu.okcdn.ru"]
        self.assertTrue(video_calls and not any(c["authorized"] for c in video_calls), "no token to the video host")
        data = self.fake.draft["data"]
        self.assertEqual(data[0]["type"], "ok_video")
        self.assertEqual(data[0]["id"], "dry-video-uuid")
        self.assertEqual(data[-1]["type"], "image")
        image_start = self.calls("/image", "POST")[0]
        self.assertEqual((image_start["host"], image_start.get("X-Blog")), ("upload.boosty.to", "neuropoligon"))
        self.assertEqual(sum(self.fake.uploads.values()), len(PNG))
        self.assertNotIn("dry-run-signature-123", out)

    def test_media_checks(self) -> None:
        fake_png = self.media / "fake.png"
        fake_png.write_text("not a picture", encoding="utf-8")
        outside = self.root / "secret.png"
        outside.write_bytes(PNG)
        renamed = self.media / "id_rsa.mp4"
        renamed.write_text("-----BEGIN OPENSSH PRIVATE KEY-----", encoding="utf-8")
        for kwargs in ({"image_paths": [str(fake_png)]}, {"image_paths": [str(outside)]},
                       {"video_path": str(renamed)}, {"image_paths": [str(self.media / "missing.png")]},
                       {"image_paths": [str(self.media / "clip.mp4")]}):
            with self.assertRaises(BoostyError, msg=str(kwargs)):
                self.tools.save_draft("x", "y", **kwargs)
        self.assertFalse([c for c in self.fake.calls if c["method"] != "GET"], "nothing sent for a bad file")


class PublishTest(Base):
    def test_needs_exact_title(self) -> None:
        self.tools.save_draft("Ролик 4", "текст")
        for attempt in ("", "ролик 4", "Ролик"):
            out = self.tools.publish_draft(attempt)
            self.assertIn("НИЧЕГО НЕ ОПУБЛИКОВАНО", out)
        self.assertFalse(self.calls("/publish/"))
        out = self.tools.publish_draft("Ролик 4")
        self.assertIn("опубликован: https://boosty.to/neuropoligon/posts/", out)
        self.assertEqual(len(self.calls("/publish/")), 1)

    def test_schedule_and_empty(self) -> None:
        with self.assertRaises(BoostyError):
            self.tools.publish_draft("x")
        self.tools.save_draft("Позже", "текст")
        with self.assertRaises(BoostyError):
            self.tools.publish_draft("Позже", "2001-01-01T10:00")
        later = time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + 3 * 86400))
        out = self.tools.publish_draft("Позже", later)
        self.assertIn("запланирован", out)
        self.assertTrue(self.calls("/publish/")[0]["form"]["publish_time"])


class ProfileTest(Base):
    def test_profile_needs_confirm(self) -> None:
        out = self.tools.update_profile(about_text="Новый текст\nВторой")
        self.assertIn("НИЧЕГО НЕ ИЗМЕНЕНО", out)
        self.assertFalse(self.calls("/v1/blog/neuropoligon", "PUT"))
        self.tools.update_profile(about_text="Новый текст\nВторой", confirm=True)
        self.assertEqual(blocks.blocks_to_text(self.fake.about), "Новый текст\nВторой")

    def test_cover_needs_confirm(self) -> None:
        out = self.tools.set_picture("cover", str(self.media / "pic.png"))
        self.assertIn("НИЧЕГО НЕ ИЗМЕНЕНО", out)
        self.assertFalse(self.calls("/cover"))
        self.tools.set_picture("cover", str(self.media / "pic.png"), confirm=True)
        self.assertEqual([c["path"] for c in self.fake.calls if c["host"] == "upload.boosty.to"][0], "/cover")


class RefreshTest(Base):
    def test_401_refreshes_and_saves(self) -> None:
        settings = Settings(blog="neuropoligon", auth_file=self.root / "auth.json", media_roots=(self.media,))
        save_tokens(settings.auth_file, Tokens("old-access-123456", "old-refresh-123456", int(time.time()) + 9999, "dev"))
        c = BoostyClient(settings, self.fake)
        self.fake.fail_next_auth = True
        BoostyTools(c).blog_info()
        self.assertEqual(load_tokens(settings.auth_file).refresh_token, "dry-run-refresh-2")
        self.assertEqual([x["path"] for x in self.fake.calls][:3],
                         ["/v1/blog/neuropoligon", "/oauth/token/", "/v1/blog/neuropoligon"])
        self.assertFalse(self.fake.calls[1]["authorized"], "the refresh call carries no bearer token")

    def test_missing_token_file(self) -> None:
        settings = Settings(blog="neuropoligon", auth_file=self.root / "none.json")
        with self.assertRaises(TokenFileError):
            BoostyTools(BoostyClient(settings, self.fake)).blog_info()


class ServerTest(Base):
    def test_tool_set_is_narrow_and_no_forbidden_calls(self) -> None:
        from boosty_mcp.server import build_server

        mcp = build_server(self.settings)
        names = {t.name for t in asyncio.run(mcp.list_tools())}
        self.assertEqual(names, {
            "boosty_status", "boosty_blog_info", "boosty_list_posts", "boosty_list_levels", "boosty_get_draft",
            "boosty_save_draft", "boosty_publish_draft", "boosty_update_profile", "boosty_set_cover",
            "boosty_set_avatar"})
        # A full session against the fake: no DELETE, only the allowed hosts.
        self.tools.save_draft("Т", "текст", video_path=str(self.media / "clip.mp4"))
        self.tools.publish_draft("Т")
        self.assertFalse([c for c in self.fake.calls if c["method"] == "DELETE"])
        self.assertTrue({c["host"] for c in self.fake.calls} <= {"api.boosty.to", "upload.boosty.to", "vu.okcdn.ru"})

    def test_tool_error_is_redacted(self) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from boosty_mcp.server import _safe

        Tokens("LEAKY-TOKEN-1234567", "LEAKY-REFRESH-1234567", 0, "d")

        @_safe
        def boom() -> str:
            raise RuntimeError("failed with LEAKY-TOKEN-1234567 inside")

        with self.assertRaises(ToolError) as ctx:
            boom()
        self.assertNotIn("LEAKY-TOKEN-1234567", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
