from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, TelegramObject

from .bot.handlers import setup_router
from .config import load_settings
from .dataset import load_cards
from .db import Database
from .llm import LLMClient
from .session import Sessions
from .theses_job import fill_missing_theses


class OnlyOwner(BaseMiddleware):
    """Ignore everyone except ALLOWED_USER_IDS."""

    def __init__(self, allowed: set[int]):
        self.allowed = allowed

    async def __call__(self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
                       event: TelegramObject, data: dict[str, Any]) -> Any:
        user = data.get("event_from_user")
        if user is None or user.id not in self.allowed:
            logging.getLogger(__name__).warning("blocked user %s", getattr(user, "id", None))
            return None
        return await handler(event, data)


async def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    if not settings.bot_token:
        raise SystemExit("BOT_TOKEN не задан (см. .env.example)")
    if not settings.allowed_user_ids:
        raise SystemExit("ALLOWED_USER_IDS не задан: впиши свой Telegram ID (узнать: @userinfobot)")

    db = Database(settings.db_path)
    if Path(settings.dataset_path).exists():
        cards = load_cards(settings.dataset_path)
        with_theses = sum(1 for c in cards if c.theses)
        logging.info("Тезисы есть у %d из %d вопросов%s", with_theses, len(cards),
                     "" if with_theses == len(cards) else " (остальные бот выделит фоном, если задан LLM_API_KEY)")
        res = db.upsert_cards(cards)
        logging.info("Датасет %s: новых %d, изменённых %d, без изменений %d, убрано %d",
                     settings.dataset_path, res.added, res.updated, res.unchanged, res.removed)
    else:
        logging.warning("Датасет %s не найден: сделай python -m prep build", settings.dataset_path)
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.update.outer_middleware(OnlyOwner(settings.allowed_user_ids))
    llm = (LLMClient(settings.llm_api_key, settings.llm_base_url, settings.llm_model, settings.stt_model)
           if settings.llm_api_key else None)
    if llm is None:
        logging.warning("LLM_API_KEY не задан: оценка и голос выключены, будет самооценка")
    dp.include_router(setup_router(settings, db, Sessions(), llm))
    await bot.set_my_commands([
        BotCommand(command="menu", description="Главное меню"),
        BotCommand(command="topics", description="Темы и подтемы"),
        BotCommand(command="important", description="По важности, темы вперемешку"),
        BotCommand(command="random", description="Случайные по всем темам"),
        BotCommand(command="repeat", description="Повторение"),
        BotCommand(command="stats", description="Статистика"),
        BotCommand(command="stop", description="Закончить сессию"),
        BotCommand(command="help", description="Помощь"),
    ])
    logging.info("Бот запущен, вопросов в базе: %d", db.card_count())
    job = None
    if llm is not None and settings.auto_theses:
        job = asyncio.create_task(fill_missing_theses(db, llm, settings.theses_model, settings.llm_delay_s))
    try:
        await dp.start_polling(bot)
    finally:
        if job is not None:
            job.cancel()


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
