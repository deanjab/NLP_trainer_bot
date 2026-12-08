"""Offline data preparation, run once (and again whenever the base changes).

    fetch    Buildin API -> data/raw/<раздел>/<тема>.md (если есть доступ)
    build    data/raw/*.md -> data/cards.json
             «X (исправлено).md» = полные ответы, «X (кратко).md» = эталон для показа и оценки
    theses   ключевые тезисы эталона через LLM, один раз (resumable)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import defaultdict
from pathlib import Path

from app.dataset import load_cards, save_cards
from app.models import Card

from .buildin import BuildinClient, crawl, save_raw
from app.llm import LLMClient
from .parsing import is_short_file, parse_file

log = logging.getLogger(__name__)


async def fetch(token: str, root_page_id: str, raw_dir: Path, base_url: str) -> int:
    client = BuildinClient(token, base_url)
    try:
        pages = await crawl(client, root_page_id)
    finally:
        await client.aclose()
    if not pages:
        raise RuntimeError("В Buildin не найдено ни одной страницы с вопросами (цитата + «Ответ»).")
    save_raw(pages, raw_dir)
    log.info("Сохранено страниц: %d, вопросов: %d", len(pages), sum(p.n_questions for p in pages))
    return len(pages)


def _base_name(path: Path) -> str:
    return re.sub(r"\s*\((?:кратко|исправлено)\)\s*$", "", path.stem, flags=re.I).strip().lower()


def merge_full_and_short(full: list[Card], short: list[Card]) -> tuple[list[Card], dict[str, int]]:
    """Pair full answers with short ones by question.

    The short file is the canonical list of questions. A quote in the full file
    that is not a question there (a citation inside an answer) is glued back to
    the previous answer.
    """
    stats = {"paired": 0, "full_only_merged": 0, "short_only": 0}
    if not short:
        return full, stats
    short_by_id = {c.id: c for c in short}
    fixed: list[Card] = []
    for c in full:
        if c.id in short_by_id or not fixed:
            fixed.append(c)
        else:  # stray quote inside the previous answer
            prev = fixed[-1]
            prev.answer_md = f"{prev.answer_md}\n\n> {c.question}\n\n{c.answer_md}".strip()
            stats["full_only_merged"] += 1
    full_by_id = {c.id: c for c in fixed}
    result: list[Card] = []
    for s in short:  # keep the order and headings of the short file
        f = full_by_id.get(s.id)
        if f is not None:
            s.short_md, s.answer_md = s.answer_md, f.answer_md
            stats["paired"] += 1
        else:
            s.short_md = s.answer_md
            stats["short_only"] += 1
        result.append(s)
    return result, stats


def collect(raw_dir: Path) -> tuple[list[Card], dict[str, int]]:
    groups: dict[str, dict[str, list[Card]]] = defaultdict(lambda: {"full": [], "short": []})
    for path in sorted(raw_dir.rglob("*.md")):
        kind = "short" if is_short_file(path) else "full"
        groups[_base_name(path)][kind].extend(parse_file(path))
    cards: list[Card] = []
    total = defaultdict(int)
    for name, g in groups.items():
        merged, st = merge_full_and_short(g["full"], g["short"])
        for k, v in st.items():
            total[k] += v
        if st["full_only_merged"] or st["short_only"]:
            log.info("%s: склеено цитат %d, вопросов без полного ответа %d",
                     name, st["full_only_merged"], st["short_only"])
        cards.extend(merged)
    return cards, dict(total)


IMPORTANCE_LEVELS = ("red", "yellow", "green", "gray")


def load_importance(path: Path) -> dict[str, str]:
    """``{card_id: level}`` from ``importance.json`` (made from the interview statistics)."""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if v in IMPORTANCE_LEVELS}


def build(raw_dir: Path, out: Path, importance_path: Path | None = None,
          topic_importance_path: Path | None = None) -> dict[str, int]:
    cards, merge_stats = collect(raw_dir)
    if not cards:
        raise RuntimeError(f"В {raw_dir} нет вопросов.")
    old: dict[str, Card] = {c.id: c for c in load_cards(out)} if out.exists() else {}
    stats = {"total": 0, "new": 0, "changed": 0, "kept_theses": 0, "duplicates": 0, **merge_stats}
    unique: list[Card] = []
    seen: set[str] = set()
    for c in cards:
        if c.id in seen:
            stats["duplicates"] += 1
            continue
        seen.add(c.id)
        prev = old.get(c.id)
        if prev is None:
            stats["new"] += 1
        elif prev.hash != c.hash:
            stats["changed"] += 1
        elif prev.theses:
            c.theses = prev.theses
            stats["kept_theses"] += 1
        unique.append(c)
    importance = load_importance(importance_path or out.with_name("importance.json"))
    topic_importance = load_importance(topic_importance_path or out.with_name("topic_importance.json"))
    for c in unique:
        c.importance = importance.get(c.id, "")
        c.topic_importance = topic_importance.get(c.id, "")
    stats["with_importance"] = sum(1 for c in unique if c.importance)
    stats["total"] = len(unique)
    stats["removed"] = len(set(old) - seen)
    save_cards(unique, out)
    return stats


async def extract_theses(dataset: Path, client: LLMClient, delay_s: float = 8.0,
                         limit: int | None = None, force: bool = False,
                         model: str | None = None) -> tuple[int, int]:
    cards = load_cards(dataset)
    todo = [c for c in cards if (force or not c.theses) and (c.short_md or c.answer_md).strip()]
    if limit:
        todo = todo[:limit]
    ok = failed = 0
    for i, card in enumerate(todo, 1):
        try:
            card.theses = await client.theses(card.question, card.short_md or "", card.answer_md, model=model)
            ok += 1
            save_cards(cards, dataset)  # save after each card: Ctrl+C loses nothing
        except Exception as e:  # noqa: BLE001 - keep going on single failures
            log.warning("[%d/%d] ошибка: %s", i, len(todo), e)
            failed += 1
        log.info("[%d/%d] %s", i, len(todo), card.question[:70])
        if i < len(todo):
            await asyncio.sleep(delay_s)
    return ok, failed
