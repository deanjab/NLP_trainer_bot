"""End-to-end flows through aiogram with a fake Telegram API and a fake LLM."""

import datetime as dt
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.methods import (AnswerCallbackQuery, EditMessageReplyMarkup, GetFile, SendMessage,
                             TelegramMethod)
from aiogram.types import CallbackQuery, Chat, File, Message, Update, User, Voice

from app.bot.handlers import setup_router
from app.config import Settings
from app.db import Database
from app.llm import ThesisVerdict, Verdict, compute_score
from app.main import OnlyOwner
from app.session import Sessions
from prep.parsing import parse_markdown

OWNER = 42
CHAT = Chat(id=OWNER, type="private")
USER = User(id=OWNER, is_bot=False, first_name="R")

PAGE = """# DL
## Нормализация
> Что такое BatchNorm?
Полный ответ про **BatchNorm**. $$y_i = \\gamma \\hat{x}_i + \\beta$$
> Что такое LayerNorm?
Полный ответ про LayerNorm.
## Регуляризация
> Что такое Dropout?
Полный ответ про Dropout.
"""


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self._mid = 100

    async def make_request(self, bot, method, timeout=None) -> Any:
        self.calls.append(method)
        if isinstance(method, SendMessage):
            self._mid += 1
            return Message(message_id=self._mid, date=dt.datetime.now(), chat=CHAT, text=method.text)
        if isinstance(method, GetFile):
            return File(file_id=method.file_id, file_unique_id="u", file_path="voice/1.oga")
        return True

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        yield b"OggS-fake-audio"

    async def close(self):
        pass

    def sent(self) -> list[str]:
        return [c.text for c in self.calls if isinstance(c, SendMessage)]

    def last_kb(self) -> list[str]:
        for c in reversed(self.calls):
            markup = getattr(c, "reply_markup", None)
            if isinstance(c, (SendMessage, EditMessageReplyMarkup)) and markup:
                return [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]
        return []


class FakeLLM:
    def __init__(self):
        self.judged: list[str] = []

    async def judge(self, question, theses, reference, answer):
        self.judged.append(answer)
        items = [ThesisVerdict("нормализация по батчу", "covered"),
                 ThesisVerdict("γ и β обучаются", "partial", "не сказал, зачем"),
                 ThesisVerdict("на инференсе скользящие средние", "missed")]
        errors = [{"claim": "BN всегда лучше LN", "correction": "в NLP используют LN", "severity": "minor"}]
        score, comp = compute_score([t.status for t in items], errors)
        return Verdict(score, comp, items, errors, "Расскажи про инференс.")

    async def transcribe(self, audio, filename="voice.ogg", language="ru"):
        assert audio == b"OggS-fake-audio"
        return "батч норм нормализует активации"


def build(tmp_path, llm):
    db = Database(tmp_path / "b.db")
    _, cards = parse_markdown(PAGE)
    cards[0].short_md = "Кратко: **BatchNorm** нормализует по батчу."
    cards[0].theses = ["нормализация по батчу", "γ и β обучаются", "на инференсе скользящие средние"]
    db.upsert_cards(cards)
    session = FakeSession()
    bot = Bot("123:abc", session=session, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher()
    dp.update.outer_middleware(OnlyOwner({OWNER}))
    dp.include_router(setup_router(Settings(), db, Sessions(), llm))
    return bot, dp, session, db, cards


@pytest.fixture
def env(tmp_path):
    llm = FakeLLM()
    return (*build(tmp_path, llm), llm)


_uid = iter(range(1, 10_000))


def msg(text=None, user=USER, voice=False):
    kw = {"voice": Voice(file_id="v1", file_unique_id="u", duration=5)} if voice else {"text": text}
    return Update(update_id=next(_uid), message=Message(
        message_id=next(_uid), date=dt.datetime.now(), chat=CHAT, from_user=user, **kw))


def cb(data):
    m = Message(message_id=5, date=dt.datetime.now(), chat=CHAT, text="x")
    return Update(update_id=next(_uid), callback_query=CallbackQuery(
        id="q", from_user=USER, chat_instance="ci", message=m, data=data))


def card_by_question(db, session, cards):
    """Which card is being asked right now (order is random)."""
    text = session.sent()[-1]
    return next(c for c in cards if c.question in text)


class NoShuffle:
    def shuffle(self, x):
        pass


async def test_subtopic_text_answer_dispute_and_stats(env, monkeypatch):
    monkeypatch.setattr("app.session.random.Random", NoShuffle)
    bot, dp, session, db, cards, llm = env
    await dp.feed_update(bot, msg("/start"))
    assert "Вопросов в базе: <b>3</b>" in session.sent()[-1]

    await dp.feed_update(bot, cb(f"t:{cards[0].topic_id}"))
    kb = [c.reply_markup for c in session.calls if hasattr(c, "reply_markup") and c.reply_markup][-1]
    labels = [b.text for row in kb.inline_keyboard for b in row]
    assert any("Нормализация · 0/2" in t for t in labels)

    # train BatchNorm/LayerNorm subtopic: random order, both questions, nothing else
    await dp.feed_update(bot, cb(f"s:train::{cards[0].subtopic_id}"))
    first = card_by_question(db, session, cards)
    assert first.subtopic == "Нормализация" and "1/2 · новый" in session.sent()[-1]

    assert first.id == cards[0].id

    await dp.feed_update(bot, msg("BatchNorm нормализует активации по батчу"))
    result = "\n".join(session.sent()[-2:])
    assert "🎯 <b>4.5/10</b> · полнота 50% · ошибок: 1" in result
    assert "❌ <b>Упущено</b>\n• на инференсе скользящие средние" in result
    assert "не сказал, зачем" in result and "в NLP используют LN" in result
    assert "📚 <b>Эталон</b>\nКратко: <b>BatchNorm</b>" in result
    assert "📈 <b>Этот вопрос</b>: попыток 1 · 4.5" in result
    kb = session.last_kb()
    dispute = next(d for d in kb if d.startswith("c:dispute:"))
    assert f"c:full:{cards[0].id}:0:-1" in kb

    await dp.feed_update(bot, cb(f"c:full:{cards[0].id}:0:-1"))
    assert "📖 <b>Полный ответ</b>" in session.sent()[-1] and "γ" in session.sent()[-1]

    attempt_id = int(dispute.split(":")[3])
    await dp.feed_update(bot, cb(dispute))
    assert f"c:override:{cards[0].id}:{attempt_id}:8" in session.last_kb()
    await dp.feed_update(bot, cb(f"c:override:{cards[0].id}:{attempt_id}:8"))
    assert "исправлена на <b>8/10</b>" in session.sent()[-1]
    assert db.attempts(cards[0].id)[0].effective == 8.0

    await dp.feed_update(bot, cb(f"c:next:{cards[0].id}:0:-1"))
    second = card_by_question(db, session, cards)
    await dp.feed_update(bot, cb(f"c:idk:{second.id}:0:-1"))
    assert "Засчитано как 0" in session.sent()[-1]
    await dp.feed_update(bot, cb(f"c:next:{second.id}:0:-1"))
    final = session.sent()[-1]
    assert "🏁" in final and "Отвечено: 2" in final and "средний балл <b>4</b>" in final

    await dp.feed_update(bot, msg("/stats"))
    stats = session.sent()[-1]
    assert "Отвечено вопросов: <b>2</b> из 3" in stats
    assert "❌ Нормализация: 2/2 · ср. 4" in stats and "🆕 Регуляризация: 0/1" in stats
    assert "Слабые вопросы" in stats and "LayerNorm" in stats


async def test_voice_answer(env):
    bot, dp, session, db, cards, llm = env
    await dp.feed_update(bot, cb(f"s:train::{cards[2].subtopic_id}"))  # Dropout only
    await dp.feed_update(bot, msg(voice=True))
    assert any("📝 <i>батч норм нормализует активации</i>" in t for t in session.sent())
    assert llm.judged == ["батч норм нормализует активации"]
    assert db.attempts(cards[2].id)[0].score == 4.5


async def test_answer_without_session(env):
    bot, dp, session, *_ = env
    await dp.feed_update(bot, msg("просто текст"))
    assert "Сейчас нет вопроса" in session.sent()[-1]


async def test_self_grading_without_llm(tmp_path):
    bot, dp, session, db, cards = build(tmp_path, None)
    await dp.feed_update(bot, cb(f"s:train::{cards[2].subtopic_id}"))
    await dp.feed_update(bot, msg("мой ответ"))
    assert "📚 <b>Эталон</b>" in session.sent()[-1]
    await dp.feed_update(bot, cb(f"c:self:{cards[2].id}:0:5"))
    assert db.attempts(cards[2].id)[0].score == 5.0
    assert db.attempts(cards[2].id)[0].answer_text == "мой ответ"


async def test_stranger_is_ignored(env):
    bot, dp, session, *_ = env
    await dp.feed_update(bot, msg("/start", user=User(id=7, is_bot=False, first_name="X")))
    assert session.sent() == []


async def test_repeat_queue(env):
    bot, dp, session, db, cards, llm = env
    await dp.feed_update(bot, msg("/repeat"))
    assert "Повторять пока нечего" in session.sent()[-1]
    db.add_attempt(cards[1].id, 2.0, "train", now=1.0)
    await dp.feed_update(bot, msg("/repeat"))
    assert "LayerNorm" in session.sent()[-1]


def kb_of(session):
    for c in reversed(session.calls):
        markup = getattr(c, "reply_markup", None)
        if markup:
            return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]
    return []


async def test_importance_menu_mixes_topics(env):
    bot, dp, session, db, cards, llm = env
    for c, lvl in zip(cards, ("red", "green", "red")):
        c.importance = lvl
    db.upsert_cards(cards)
    await dp.feed_update(bot, cb("m:importance"))
    labels = [t for t, _ in kb_of(session)]
    assert "🔴 Must-know · 0/2" in labels and "🟢 Желательно · 0/1" in labels
    assert not any("⚪" in t for t in labels)  # empty levels are hidden
    await dp.feed_update(bot, cb("i:red"))
    asked = card_by_question(db, session, cards)
    assert asked.importance == "red" and "🔴 Must-know" in session.sent()[-1]
    assert "1/2" in session.sent()[-1]  # BatchNorm + Dropout from two subtopics


async def test_pick_a_question_from_the_list(env):
    bot, dp, session, db, cards, llm = env
    cards[1].importance = "yellow"
    db.upsert_cards(cards)
    topic, sub = cards[0].topic_id, cards[0].subtopic_id
    await dp.feed_update(bot, cb(f"q:{topic}::0"))
    assert any(d == f"q::{sub}:0" for _, d in kb_of(session))
    await dp.feed_update(bot, cb(f"q::{sub}:0"))
    items = kb_of(session)
    assert ("🟡 Что такое LayerNorm?", f"p:{cards[1].id}:{sub}") in items
    assert any(t.startswith("▫️ Что такое BatchNorm?") for t, _ in items)  # no level yet
    await dp.feed_update(bot, cb(f"p:{cards[1].id}:{sub}"))
    assert "Что такое LayerNorm?" in session.sent()[-1] and "1/2" in session.sent()[-1]


async def test_hot_subtopic_uses_importance_within_topic(env):
    bot, dp, session, db, cards, llm = env
    for c, lvl in zip(cards, ("red", "green", "yellow")):
        c.topic_importance = lvl
    db.upsert_cards(cards)
    topic = cards[0].topic_id
    await dp.feed_update(bot, cb(f"t:{topic}"))
    items = kb_of(session)
    hot = [(t, d) for t, d in items if t.startswith("⭐ Важные")]
    assert hot == [("⭐ Важные (🔴+🟡 темы) · 0/2", f"s:hot:{topic}:")]
    assert any(t.startswith("🆕 ") for t, _ in items)  # progress marks are not circles
    await dp.feed_update(bot, cb(f"s:hot:{topic}:"))
    asked = card_by_question(db, session, cards)
    assert asked.topic_importance in ("red", "yellow")
    assert "1/2" in session.sent()[-1]
