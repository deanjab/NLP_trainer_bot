"""Buildin.ai API client: crawl a page tree and turn it into cards.

The API is Notion-like (``https://api.buildin.ai/v1``, ``Authorization:
Bearer sk-...``). A token is issued for a Plugin created in Buildin →
Integrations; the root page must be shared with that plugin.

Page tree example::

    База вопросов (root)          -> not used as a section name
      DL / NLP / LLM              -> section
        База Deep Learning        -> topic page with questions
        Механизм Attention        -> topic page with questions
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .parsing import parse_markdown

log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.buildin.ai/v1"
CHILD_PAGE_TYPES = {"child_page", "page", "sub_page"}


class BuildinClient:
    def __init__(self, token: str, base_url: str = DEFAULT_BASE_URL, timeout: float = 30):
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout=timeout,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(5):
            resp = await self._http.get(path, params=params)
            if resp.status_code == 429 or resp.status_code >= 500:
                await asyncio.sleep(0.5 * 2**attempt)
                continue
            resp.raise_for_status()
            return resp.json()
        resp.raise_for_status()
        return resp.json()

    async def get_page(self, page_id: str) -> dict[str, Any]:
        return await self._get(f"/pages/{page_id}")

    async def list_children(self, block_id: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            params = {"page_size": 100}
            if cursor:
                params["start_cursor"] = cursor
            data = await self._get(f"/blocks/{block_id}/children", params)
            results.extend(data.get("results", []))
            cursor = data.get("next_cursor")
            if not data.get("has_more") or not cursor:
                return results

    async def load_tree(self, block_id: str, depth: int = 6) -> list[dict[str, Any]]:
        """Children of a block with nested children, not descending into sub-pages."""
        blocks = await self.list_children(block_id)
        if depth > 0:
            for b in blocks:
                if b.get("has_children") and b.get("type") not in CHILD_PAGE_TYPES and b.get("id"):
                    b["children"] = await self.load_tree(b["id"], depth - 1)
        return blocks


# ---------------------------------------------------------------- rendering


def _data(block: dict[str, Any]) -> dict[str, Any]:
    t = block.get("type", "")
    nested = block.get(t)
    if isinstance(nested, dict) and nested:
        return nested
    return block.get("data") or {}


def rich_to_md(rich: list[dict[str, Any]] | None) -> str:
    out = []
    for run in rich or []:
        if run.get("type") == "equation":
            expr = (run.get("equation") or {}).get("expression") or run.get("plain_text", "")
            out.append(f"${expr}$")
            continue
        chunk = run.get("plain_text")
        if chunk is None:
            chunk = (run.get("text") or {}).get("content", "")
        a = run.get("annotations") or {}
        if chunk.strip():
            if a.get("code"):
                chunk = f"`{chunk}`"
            if a.get("bold"):
                chunk = f"**{chunk}**"
            if a.get("italic"):
                chunk = f"*{chunk}*"
        link = ((run.get("text") or {}).get("link") or {}).get("url") or run.get("href")
        if link:
            chunk = f"[{chunk}]({link})"
        out.append(chunk)
    return "".join(out)


def page_title(page: dict[str, Any]) -> str:
    props = page.get("properties") or {}
    for prop in props.values():
        if isinstance(prop, dict) and prop.get("type") == "title":
            return rich_to_md(prop.get("title")).strip()
    title = props.get("title")
    if isinstance(title, dict):
        return rich_to_md(title.get("title")).strip()
    return (page.get("title") or "").strip() if isinstance(page.get("title"), str) else ""


def blocks_to_md(blocks: list[dict[str, Any]], indent: int = 0) -> str:
    pad = "  " * indent
    parts: list[str] = []
    for b in blocks:
        t = b.get("type", "")
        if t in CHILD_PAGE_TYPES:
            continue
        d = _data(b)
        text = rich_to_md(d.get("rich_text"))
        kids = b.get("children") or []
        child_md = ("\n" + blocks_to_md(kids, indent + 1)) if kids else ""
        if t in ("heading_1", "heading_2", "heading_3"):
            level = int(t[-1]) + (1 if indent == 0 else 2)
            md = f"{pad}{'#' * min(level, 6)} {text}{child_md}"
        elif t == "quote":
            md = pad + ("\n" + pad).join("> " + ln for ln in text.split("\n")) + child_md
        elif t in ("toggle", "bulleted_list_item"):
            md = f"{pad}- {text}{child_md}"
        elif t == "numbered_list_item":
            md = f"{pad}1. {text}{child_md}"
        elif t == "to_do":
            md = f"{pad}- [{'x' if d.get('checked') else ' '}] {text}{child_md}"
        elif t in ("equation", "block_equation", "math"):
            expr = d.get("expression") or d.get("latex") or rich_to_md(d.get("rich_text"))
            md = f"{pad}$${expr}$$"
        elif t == "code":
            md = f"{pad}```{d.get('language') or ''}\n{text}\n{pad}```"
        elif t == "divider":
            md = f"{pad}---"
        elif t in ("paragraph", "text", "callout"):
            md = f"{pad}{text}{child_md}"
        elif t in ("image", "file", "pdf", "video", "bookmark", "embed"):
            url = d.get("url") or (d.get("external") or {}).get("url") or (d.get("file") or {}).get("url")
            md = f"{pad}[{t}]({url})" if url else ""
        else:
            log.debug("unsupported block type %s", t)
            md = f"{pad}{text}{child_md}" if text or child_md else ""
        if md:
            parts.append(md)
    return "\n\n".join(parts)


# ------------------------------------------------------------------ crawler


@dataclass
class RawPage:
    ancestors: list[str]  # section path, root excluded
    title: str
    url: str | None
    markdown: str
    n_questions: int


async def crawl(client: BuildinClient, root_page_id: str, max_depth: int = 5) -> list[RawPage]:
    """Fetch every page under ``root_page_id`` that contains questions."""
    pages: list[RawPage] = []

    async def visit(page_id: str, ancestors: list[str], is_root: bool, depth: int) -> None:
        page = await client.get_page(page_id)
        title = page_title(page) or "Без названия"
        blocks = await client.load_tree(page_id)
        md = blocks_to_md(blocks)
        _, cards = parse_markdown(md, topic=title)
        if cards:
            log.info("%s: %d вопросов", title, len(cards))
            pages.append(RawPage(ancestors, title, page.get("url"), md, len(cards)))
        if depth >= max_depth:
            return
        child_ancestors = ancestors if is_root else [*ancestors, title]
        for b in blocks:
            if b.get("type") in CHILD_PAGE_TYPES and b.get("id"):
                await visit(b["id"], child_ancestors, False, depth + 1)

    await visit(root_page_id, [], True, 0)
    return pages


_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(name: str) -> str:
    return _BAD_CHARS.sub("_", name.replace("/", "-")).strip(" .") or "page"


def save_raw(pages: list[RawPage], out_dir: Path) -> list[Path]:
    """Write pages as ``out_dir/<section>/<topic>.md`` with a source-url comment."""
    paths = []
    for p in pages:
        folder = out_dir.joinpath(*(safe_name(a) for a in p.ancestors))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{safe_name(p.title)}.md"
        header = f"# {p.title}\n"
        if p.url:
            header += f"<!-- source: {p.url} -->\n"
        path.write_text(header + "\n" + p.markdown.strip() + "\n", encoding="utf-8")
        paths.append(path)
    return paths
