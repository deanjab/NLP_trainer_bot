"""Fill missing theses in the background, right on the server.

New questions arrive in ``cards.json`` without theses (they need an LLM key to extract).
The bot extracts them slowly with ``THESES_MODEL`` and keeps them in the SQLite DB, which lives
on the persistent disk, so a restart does not lose them. The judge can work without theses,
so the bot is usable while this runs.
"""

from __future__ import annotations

import asyncio
import logging

from .db import Database
from .llm import LLMClient

log = logging.getLogger(__name__)


async def fill_missing_theses(db: Database, llm: LLMClient, model: str | None = None,
                              delay_s: float = 8.0, backoff_s: float = 600.0,
                              max_backoff_s: float = 3600.0) -> int:
    """Return the number of cards that got theses. Rate limits only slow it down."""
    todo = db.missing_theses_ids()
    if not todo:
        return 0
    log.info("Тезисов нет у %d вопросов: выделяю их фоном (%s)", len(todo), model or "LLM_MODEL")
    done = 0
    wait = backoff_s
    for cid in todo:
        card = db.get_card(cid)
        if card is None or card.theses or not (card.short_md or card.answer_md).strip():
            continue
        while True:
            try:
                theses = await llm.theses(card.question, card.short_md or "", card.answer_md, model=model)
                break
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - daily limits etc.: wait and retry
                log.warning("Тезисы для %s не получились (%s), пауза %.0f с", cid, e, wait)
                await asyncio.sleep(wait)
                wait = min(wait * 2, max_backoff_s)
        wait = backoff_s
        db.set_theses(cid, theses)
        done += 1
        log.info("Тезисы: %d/%d · %s", done, len(todo), card.question[:60])
        await asyncio.sleep(delay_s)
    log.info("Фоновые тезисы готовы: %d", done)
    return done
