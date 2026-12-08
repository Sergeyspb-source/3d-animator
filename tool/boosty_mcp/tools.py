"""What the MCP tools do, kept apart from the MCP wiring so the tests can call it directly.

Every public or overwriting action has a two-step form: without its confirmation argument it only
shows what would be done and sends nothing. Results contain chosen fields only (whitelists), never
subscriber lists, money figures beyond the blog's own level prices, or tokens.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from . import blocks
from .client import BoostyClient, BoostyError, check_media

DRY_NOTE = "[ПРОБНЫЙ РЕЖИМ: в Boosty ничего не отправлено]\n"
MAX_TAGS = 10


def _dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1)


def _when(ts: object) -> str | None:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts)))  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def access_text(price: int, level: dict | None) -> str:
    if level and level.get("price"):
        text = f"подписчики уровня «{level.get('name')}» ({level.get('price')} ₽/мес) и выше"
        return text + (f" или разовая покупка за {price} ₽" if price else "")
    if level:  # the free «Follower» level
        text = f"уровень «{level.get('name')}» (бесплатный)"
        return text + (f" или разовая покупка за {price} ₽" if price else "")
    if price:
        return f"ТОЛЬКО разовая оплата {price} ₽ (без подписки не открыть)"
    return "для всех, бесплатно"


class BoostyTools:
    def __init__(self, client: BoostyClient):
        self.client = client

    @property
    def blog(self) -> str:
        return self.client.blog

    def _note(self, text: str) -> str:
        return (DRY_NOTE + text) if self.client.settings.dry_run else text

    def post_url(self, post_id: object) -> str:
        return f"https://boosty.to/{self.blog}/posts/{post_id}"

    # ---------------- reading ----------------

    def status(self) -> str:
        s = self.client.settings
        info = {
            "blog": f"https://boosty.to/{s.blog}",
            "media_roots": [str(r) for r in s.media_roots] or "любые папки",
            "video_upload_hosts": list(s.video_upload_hosts),
            **self.client.token_info(),
        }
        return self._note(_dump(info))

    def blog_info(self) -> str:
        b = self.client.get_blog()
        count = b.get("count") if isinstance(b.get("count"), dict) else {}
        flags = b.get("flags") if isinstance(b.get("flags"), dict) else {}
        rights = b.get("accessRights") if isinstance(b.get("accessRights"), dict) else {}
        info = {
            "url": f"https://boosty.to/{b.get('blogUrl') or self.blog}",
            "title": b.get("title"),
            "is_owner": b.get("isOwner"),
            "can_create_posts": rights.get("canCreate"),
            "posts": count.get("posts"),
            "subscribers": count.get("subscribers"),
            "currency": b.get("currency"),
            "ai_content_mark": flags.get("hasAIContent"),
            "about": blocks.blocks_to_text(b.get("description")),
            "social_links": [x.get("url") for x in b.get("socialLinks") or [] if isinstance(x, dict)],
        }
        return self._note(_dump(info))

    def list_posts(self, limit: int = 10) -> str:
        limit = max(1, min(int(limit), 50))
        out = []
        for p in self.client.list_posts(limit):
            out.append({
                "id": p.get("id"),
                "title": p.get("title"),
                "url": self.post_url(p.get("id")),
                "published": p.get("isPublished"),
                "publish_time": _when(p.get("publishTime")),
                "access": access_text(int(p.get("price") or 0), p.get("subscriptionLevel")),
                "tags": [t.get("title") for t in p.get("tags") or [] if isinstance(t, dict)],
                "ai_content": p.get("hasAIContent"),
            })
        return self._note(_dump(out))

    def _levels(self) -> list[dict]:
        return [lv for lv in self.client.list_levels() if isinstance(lv, dict) and not lv.get("deleted")]

    def list_levels(self) -> str:
        out = [{
            "id": lv.get("id"),
            "name": lv.get("name"),
            "price_rub_per_month": lv.get("price"),
            "archived": lv.get("isArchived"),
            "hidden": lv.get("isHidden"),
            "description": blocks.blocks_to_text(lv.get("data"))[:400],
        } for lv in self._levels()]
        return self._note(_dump(out))

    def _draft_summary(self, draft: dict | None) -> dict | None:
        if not draft or not (draft.get("title") or draft.get("data")):
            return None
        data = draft.get("data") or []
        media = [
            {k: b.get(k) for k in ("type", "title", "status", "id") if b.get(k) is not None}
            for b in data if isinstance(b, dict) and b.get("type") not in ("text", "link")
        ]
        level = draft.get("subscriptionLevel") if isinstance(draft.get("subscriptionLevel"), dict) else None
        return {
            "title": draft.get("title"),
            "text": blocks.blocks_to_text([b for b in data if isinstance(b, dict) and b.get("type") in ("text", "link")]),
            "media": media,
            "access": access_text(int(draft.get("price") or 0), level),
            "tags": [t.get("title") if isinstance(t, dict) else t for t in draft.get("tags") or []],
            "ai_content": draft.get("hasAIContent"),
            "comments_closed": draft.get("isCommentsDenied"),
            "updated": _when(draft.get("lastUpdatedAt")),
        }

    def get_draft(self) -> str:
        summary = self._draft_summary(self.client.get_draft())
        return self._note(_dump(summary) if summary else "Черновик пуст.")

    # ---------------- the draft ----------------

    def _resolve_level(self, level: str | None) -> dict | None:
        if level is None or not str(level).strip():
            return None
        key = str(level).strip().lower()
        for lv in self._levels():
            if str(lv.get("id")) == key or str(lv.get("name", "")).strip().lower() == key:
                if lv.get("isArchived"):
                    raise BoostyError(f"уровень «{lv.get('name')}» в архиве")
                return lv
        names = ", ".join(f"{lv.get('name')} (id {lv.get('id')})" for lv in self._levels())
        raise BoostyError(f"нет уровня «{level}». Есть: {names}")

    def save_draft(
        self,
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
        title = (title or "").strip()
        if not title or len(title) > 200:
            raise BoostyError("заголовок нужен, до 200 символов")
        body = blocks.text_to_blocks(text)
        if not body:
            raise BoostyError("пустой текст поста")
        tags = [t.strip().lstrip("#") for t in tags or [] if t and t.strip().lstrip("#")]
        if len(tags) > MAX_TAGS or any(len(t) > 50 or "," in t for t in tags):
            raise BoostyError(f"тегов не больше {MAX_TAGS}, каждый до 50 символов и без запятых")
        price = int(price or 0)
        if not 0 <= price <= 100_000:
            raise BoostyError("цена разовой покупки: от 0 до 100 000 ₽")
        # Every local check happens before anything is sent.
        settings = self.client.settings
        video = check_media(video_path, "video", settings) if video_path else None
        images = [check_media(p, "image", settings) for p in image_paths or []]
        if len(images) > 20:
            raise BoostyError("не больше 20 картинок в одном посте")
        lv = self._resolve_level(level)

        existing = self._draft_summary(self.client.get_draft())
        if existing and not overwrite:
            raise BoostyError(
                "в редакторе Boosty уже есть черновик (он у блога один, новый его заменит): "
                f"«{existing['title']}», обновлён {existing['updated']}. Спросите пользователя; "
                "если его можно заменить, повторите вызов с overwrite=true."
            )

        data: list[dict] = []
        if video:
            data.append(self.client.upload_video(video, title))
        data.extend(body)
        for img in images:
            file_id, url = self.client.upload_file("image", img)
            data.append(blocks.image_block(file_id, url))
        teaser = blocks.text_to_blocks(teaser_text) if teaser_text else []

        form = {
            "title": title,
            "data": json.dumps(data, ensure_ascii=False),
            "teaser_data": json.dumps(teaser, ensure_ascii=False),
            "price": str(price),
            "tags": ",".join(tags),
            "deny_comments": "true" if deny_comments else "false",
            "deny_reactions": "false",
            "wait_video": "false",
            "has_ai_content": "true" if ai_content else "false",
            "is_showcase_visible": "true",
            "advertiser_info": "",
            "bundle_ids": "",
            "last_updated_at": str(int(time.time())),
        }
        if lv:
            form["subscription_level_id"] = str(lv.get("id"))
        self.client.save_draft(form)
        saved = self._draft_summary(self.client.get_draft())
        return self._note(
            "Черновик сохранён в редакторе Boosty, НЕ опубликован.\n"
            f"Доступ: {access_text(price, lv)}\n"
            "Проверьте его на boosty.to (кнопка «Создать пост» откроет этот черновик). Опубликовать — "
            "boosty_publish_draft, только после явного «да» пользователя.\n" + _dump(saved)
        )

    def publish_draft(self, confirm_title: str = "", publish_at: str = "") -> str:
        summary = self._draft_summary(self.client.get_draft())
        if not summary:
            raise BoostyError("черновик пуст — публиковать нечего")
        when = None
        if publish_at and publish_at.strip():
            try:
                dt = datetime.fromisoformat(publish_at.strip())
            except ValueError:
                raise BoostyError("publish_at: нужна дата ISO, например 2026-12-10T18:00") from None
            when = int(dt.timestamp())  # naive means local time
            if not time.time() + 60 < when < time.time() + 366 * 86400:
                raise BoostyError("publish_at должно быть в будущем, но не дальше года")
        if (confirm_title or "").strip() != (summary["title"] or "").strip():
            return self._note(
                "НИЧЕГО НЕ ОПУБЛИКОВАНО. Вот что увидят читатели:\n" + _dump(summary) +
                (f"\nПубликация отложена на {_when(when)}." if when else "\nПубликация сразу.") +
                "\nПокажите это пользователю. Только после его явного «да» повторите вызов с "
                "confirm_title, равным заголовку черновика слово в слово."
            )
        post = self.client.publish_draft(when)
        post_id = post.get("id")
        state = "опубликован" if post.get("isPublished") else f"запланирован на {_when(post.get('publishTime'))}"
        return self._note(f"Пост {state}: {self.post_url(post_id)}\nДоступ: {summary['access']}")

    # ---------------- blog profile ----------------

    def update_profile(self, title: str | None = None, about_text: str | None = None, confirm: bool = False) -> str:
        if title is None and about_text is None:
            raise BoostyError("нечего менять: задайте title и/или about_text")
        current = self.client.get_blog()
        new_title = (current.get("title") or "") if title is None else title.strip()
        if len(new_title) > 100:
            raise BoostyError("название блога до 100 символов")
        about = (current.get("description") or []) if about_text is None else blocks.text_to_blocks(about_text)
        preview = {
            "title": {"было": current.get("title"), "станет": new_title},
            "about": {"было": blocks.blocks_to_text(current.get("description")), "станет": blocks.blocks_to_text(about)},
        }
        if not confirm:
            return self._note("НИЧЕГО НЕ ИЗМЕНЕНО. Профиль блога виден всем:\n" + _dump(preview) +
                              "\nПосле «да» пользователя повторите вызов с confirm=true.")
        self.client.update_blog(new_title, about)
        return self._note("Профиль блога обновлён.\n" + _dump(preview))

    def set_picture(self, kind: str, image_path: str, confirm: bool = False) -> str:
        names = {"cover": "обложка", "avatar": "аватар"}
        path: Path = check_media(image_path, "image", self.client.settings)
        if not confirm:
            return self._note(f"НИЧЕГО НЕ ИЗМЕНЕНО. Новая {names[kind]} блога (видна всем): {path} "
                              f"({path.stat().st_size // 1024} КБ). После «да» пользователя повторите с confirm=true.")
        self.client.upload_file(kind, path)
        return self._note(f"{names[kind].capitalize()} загружена: {path.name}. Boosty применяет её через несколько минут.")
