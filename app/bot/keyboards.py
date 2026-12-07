from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


class Menu(CallbackData, prefix="m"):
    action: str  # menu | topics | random | repeat | stats


class TopicPick(CallbackData, prefix="t"):
    topic_id: str


class Start(CallbackData, prefix="s"):
    mode: str  # train | repeat
    topic_id: str = ""
    subtopic_id: str = ""


class CardAct(CallbackData, prefix="c"):
    action: str  # idk | skip | stop | full | next | dispute | override | back | self
    card_id: str
    attempt_id: int = 0
    value: int = -1  # score for override/self; -1 = ignore attempt


def btn(text: str, cb: CallbackData | None = None, url: str | None = None) -> InlineKeyboardButton:
    if url:
        return InlineKeyboardButton(text=text, url=url)
    return InlineKeyboardButton(text=text, callback_data=cb.pack())


def mark(avg: float | None) -> str:
    if avg is None:
        return "⚪"
    return "🟢" if avg >= 8 else "🟡" if avg >= 5 else "🔴"


def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [btn("📚 Темы и подтемы", Menu(action="topics"))],
        [btn("🎲 Случайные по всем", Menu(action="random")), btn("🔁 Повторение", Menu(action="repeat"))],
        [btn("📊 Статистика", Menu(action="stats"))],
    ])


def topics_kb(rows: list[tuple[str, str, int, float | None, int]]) -> InlineKeyboardMarkup:
    """rows: (topic_id, name, total, avg, answered)"""
    kb = [[btn(f"{mark(avg)} {name} · {ans}/{n}", TopicPick(topic_id=tid))]
          for tid, name, n, avg, ans in rows]
    kb.append([btn("⬅️ Меню", Menu(action="menu"))])
    return InlineKeyboardMarkup(inline_keyboard=kb)


def subtopics_kb(topic_id: str, rows: list[tuple[str, str, int, float | None, int]]) -> InlineKeyboardMarkup:
    kb = [[btn("▶️ Все подтемы вперемешку", Start(mode="train", topic_id=topic_id))]]
    kb += [[btn(f"{mark(avg)} {name} · {ans}/{n}", Start(mode="train", subtopic_id=sid))]
           for sid, name, n, avg, ans in rows]
    kb.append([btn("🔁 Повторить слабые в теме", Start(mode="repeat", topic_id=topic_id))])
    kb.append([btn("⬅️ Темы", Menu(action="topics"))])
    return InlineKeyboardMarkup(inline_keyboard=kb)


def question_kb(card_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [btn("🤷 Не знаю — покажи ответ", CardAct(action="idk", card_id=card_id))],
        [btn("⏭ Пропустить", CardAct(action="skip", card_id=card_id)),
         btn("⏹ Стоп", CardAct(action="stop", card_id=card_id))],
    ])


def result_kb(card_id: str, attempt_id: int, source_url: str | None = None,
              disputable: bool = True) -> InlineKeyboardMarkup:
    row = [btn("📖 Полный ответ", CardAct(action="full", card_id=card_id))]
    if disputable:
        row.append(btn("🙅 Не согласен", CardAct(action="dispute", card_id=card_id, attempt_id=attempt_id)))
    rows = [row]
    if source_url:
        rows.append([btn("🔗 Источник", url=source_url)])
    rows.append([btn("➡️ Дальше", CardAct(action="next", card_id=card_id)),
                 btn("⏹ Стоп", CardAct(action="stop", card_id=card_id))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def dispute_kb(card_id: str, attempt_id: int) -> InlineKeyboardMarkup:
    def o(text: str, value: int) -> InlineKeyboardButton:
        return btn(text, CardAct(action="override", card_id=card_id, attempt_id=attempt_id, value=value))

    return InlineKeyboardMarkup(inline_keyboard=[
        [o("✅ Засчитать 10", 10), o("👍 8", 8), o("🤏 5", 5), o("❌ 0", 0)],
        [o("🗑 Не учитывать попытку", -1)],
        [btn("↩️ Оставить как есть", CardAct(action="back", card_id=card_id, attempt_id=attempt_id))],
    ])


def self_grade_kb(card_id: str) -> InlineKeyboardMarkup:
    """Fallback when no LLM key: grade yourself."""
    def g(text: str, value: int) -> InlineKeyboardButton:
        return btn(text, CardAct(action="self", card_id=card_id, value=value))

    return InlineKeyboardMarkup(inline_keyboard=[
        [g("✅ Знал (10)", 10), g("🤏 Частично (5)", 5), g("❌ Не знал (0)", 0)],
        [btn("📖 Полный ответ", CardAct(action="full", card_id=card_id))],
    ])
