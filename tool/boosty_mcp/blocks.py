"""Boosty content blocks <-> plain text.

A post body (and the blog's «Об авторе») is a JSON array of blocks. A text block carries a Draft.js
fragment serialised as a JSON string, `["text", "unstyled", []]`; a separate block with
`modificator: "BLOCK_END"` closes a paragraph. A link is its own block inside the paragraph.
Format checked against the posts of boosty.to/neuropoligon (Dec 2026) and the Boosty web bundle.
"""

from __future__ import annotations

import json
import re

IMAGES_CDN = "https://images.boosty.to"
_URL = re.compile(r"https?://[^\s<>\"]+[^\s<>\".,;:!?)»]")


def text_block(text: str) -> dict:
    return {"type": "text", "content": json.dumps([text, "unstyled", []], ensure_ascii=False), "modificator": ""}


def link_block(url: str) -> dict:
    return {
        "type": "link",
        "url": url,
        "explicit": True,
        "content": json.dumps([url, "unstyled", []], ensure_ascii=False),
    }


def block_end() -> dict:
    return {"type": "text", "content": "", "modificator": "BLOCK_END"}


def text_to_blocks(text: str) -> list[dict]:
    """Each non-empty line becomes a paragraph; URLs inside a line become link blocks."""
    blocks: list[dict] = []
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        line = line.rstrip()
        if not line.strip():
            continue
        pos = 0
        for match in _URL.finditer(line):
            if match.start() > pos:
                blocks.append(text_block(line[pos : match.start()]))
            blocks.append(link_block(match.group(0)))
            pos = match.end()
        if pos < len(line):
            blocks.append(text_block(line[pos:]))
        blocks.append(block_end())
    return blocks


def _fragment_text(block: dict) -> str:
    try:
        return str(json.loads(block.get("content") or "")[0])
    except (ValueError, IndexError, TypeError):
        return ""


def blocks_to_text(blocks: list | None) -> str:
    """Readable text of text and link blocks; media blocks show as a one-line marker."""
    out: list[str] = []
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            out.append("\n" if block.get("modificator") == "BLOCK_END" else _fragment_text(block))
        elif kind == "link":
            out.append(_fragment_text(block) or str(block.get("url", "")))
        else:
            label = block.get("title") or block.get("id") or ""
            out.append(f"[{kind}{': ' + str(label) if label else ''}]\n")
    return "".join(out).strip()


def image_block(file_id: str, url: str | None = None) -> dict:
    """Image block as the web editor saves it after an upload to upload.boosty.to/image."""
    return {
        "type": "image",
        "id": file_id,
        "uploadId": file_id,
        "url": url or f"{IMAGES_CDN}/image/{file_id}",
        "rendition": "",
    }


def video_block(finish: dict, title: str, size: int) -> dict:
    """`ok_video` block from the answer of POST /v1/media_data/video/<id>/finish."""
    block = {key: value for key, value in finish.items() if key not in ("type",)}
    block.update({"type": "ok_video", "title": title, "size": size, "complete": True})
    return block
