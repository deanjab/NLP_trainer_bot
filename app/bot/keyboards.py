from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from ..session import IMPORTANCE, importance_icon


class Menu(CallbackData, prefix="m"):
    action: str  # menu | topics | random | repeat | stats


class TopicPick(CallbackData, prefix="t"):
    topic_id: str


class Start(CallbackData, prefix="s"):
    mode: str  # train | repeat
    topic_id: str = ""
    subtopic_id: str = ""


class ImpPick(CallbackData, prefix="i"):
    level: str  # red | yellow | green | gray | hot


class QList(CallbackData, prefix="q"):
    topic_id: str = ""  # set: choose a subtopic to list
    subtopic_id: str = ""  # set: list its questions
    page: int = 0


class QPick(CallbackData, prefix="p"):
    card_id: str
    subtopic_id: str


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
    """Progress mark. Not circles, so it is never confused with the importance circles."""
    if avg is None:
        return "🆕"
    return "✅" if avg >= 8 else "⚠️" if avg >= 5 else "❌"


def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [btn("📚 Темы и подтемы", Menu(action="topics"))],
        [btn("⭐ По важности (темы вперемешку)", Menu(action="importance"))],
        [btn("🎲 Случайные по всем", Menu(action="random")), btn("🔁 Повторение", Menu(action="repeat"))],
        [btn("📊 Статистика", Menu(action="stats"))],
    ])


def topics_kb(rows: list[tuple[str, str, int, float | None, int]]) -> InlineKeyboardMarkup:
    """rows: (topic_id, name, total, avg, answered)"""
    kb = [[btn(f"{mark(avg)} {name} · {ans}/{n}", TopicPick(topic_id=tid))]
          for tid, name, n, avg, ans in rows]
    kb.append([btn("⬅️ Меню", Menu(action="menu"))])
    return InlineKeyboardMarkup(inline_keyboard=kb)


def subtopics_kb(topic_id: str, rows: list[tuple[str, str, int, float | None, int]],
                 hot: tuple[int, int] = (0, 0)) -> InlineKeyboardMarkup:
    """``hot``: (total, answered) of the topic's 🔴+🟡 questions; the button is hidden when empty."""
    kb = [[btn("▶️ Все подтемы вперемешку", Start(mode="train", topic_id=topic_id))]]
    if hot[0]:
        kb.append([btn(f"⭐ Важные (🔴+🟡 темы) · {hot[1]}/{hot[0]}", Start(mode="hot", topic_id=topic_id))])
    kb += [[btn(f"{mark(avg)} {name} · {ans}/{n}", Start(mode="train", subtopic_id=sid))]
           for sid, name, n, avg, ans in rows]
    kb.append([btn("📋 Выбрать конкретный вопрос", QList(topic_id=topic_id))])
    kb.append([btn("🔁 Повторить слабые в теме", Start(mode="repeat", topic_id=topic_id))])
    kb.append([btn("⬅️ Темы", Menu(action="topics"))])
    return InlineKeyboardMarkup(inline_keyboard=kb)


def list_subtopics_kb(topic_id: str, rows: list[tuple[str, str, int]]) -> InlineKeyboardMarkup:
    """rows: (subtopic_id, name, total) — pick a subtopic to see its questions."""
    kb = [[btn(f"📋 {name} · {n}", QList(subtopic_id=sid))] for sid, name, n in rows]
    kb.append([btn("⬅️ Подтемы", TopicPick(topic_id=topic_id))])
    return InlineKeyboardMarkup(inline_keyboard=kb)


PAGE_SIZE = 8


def _short(text: str, limit: int = 56) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def question_list_kb(subtopic_id: str, topic_id: str, rows: list[tuple[str, str, str, float | None]],
                     page: int) -> InlineKeyboardMarkup:
    """rows: (card_id, question, importance, last_score). Importance circle, then the last score."""
    pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 0), pages - 1)
    kb = []
    for cid, question, level, score in rows[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        done = "" if score is None else f" · {score:.0f}/10"
        kb.append([btn(f"{importance_icon(level)} {_short(question)}{done}",
                       QPick(card_id=cid, subtopic_id=subtopic_id))])
    nav = []
    if page > 0:
        nav.append(btn("◀️", QList(subtopic_id=subtopic_id, page=page - 1)))
    if pages > 1:
        nav.append(btn(f"{page + 1}/{pages}", QList(subtopic_id=subtopic_id, page=page)))
    if page < pages - 1:
        nav.append(btn("▶️", QList(subtopic_id=subtopic_id, page=page + 1)))
    if nav:
        kb.append(nav)
    kb.append([btn("⬅️ Подтемы", QList(topic_id=topic_id))])
    return InlineKeyboardMarkup(inline_keyboard=kb)


def importance_kb(counts: dict[str, tuple[int, int]]) -> InlineKeyboardMarkup:
    """counts: {level: (total, answered)}"""
    kb = []
    hot = [counts.get(x, (0, 0)) for x in ("red", "yellow")]
    if sum(t for t, _ in hot):
        kb.append([btn(f"🔥 🔴+🟡 вместе · {sum(a for _, a in hot)}/{sum(t for t, _ in hot)}",
                       ImpPick(level="hot"))])
    for level, (icon, name) in IMPORTANCE.items():
        total, answered = counts.get(level, (0, 0))
        if total:
            kb.append([btn(f"{icon} {name} · {answered}/{total}", ImpPick(level=level))])
    kb.append([btn("⬅️ Меню", Menu(action="menu"))])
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
