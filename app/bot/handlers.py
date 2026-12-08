from __future__ import annotations

import html
import io
import logging
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from ..config import Settings
from ..db import Database
from ..llm import LLMClient, Verdict
from ..models import Card
from ..render import md_to_html, split_html, strip_tags
from ..session import (Session, Sessions, build_queue, importance_label, importance_queue,
                       picked_queue)
from .keyboards import (CardAct, ImpPick, Menu, QList, QPick, Start, TopicPick, dispute_kb,
                        importance_kb, list_subtopics_kb, main_menu, mark, question_kb,
                        question_list_kb, result_kb, self_grade_kb, subtopics_kb, topics_kb)

log = logging.getLogger(__name__)

HELP = (
    "<b>Тренажёр к собеседованиям</b>\n\n"
    "Выбери тему и подтему — я пришлю вопрос. Ответь <b>голосовым</b> или <b>текстом</b>, "
    "я оценю ответ по ключевым тезисам эталона: полнота и фактические ошибки, балл 0–10. "
    "После оценки покажу эталон, а по кнопке — полный ответ.\n\n"
    "/topics — темы и подтемы\n"
    "/important — вопросы по важности, темы вперемешку\n"
    "/random — случайные вопросы по всем темам\n"
    "/repeat — повторить слабые и те, что пора повторить\n"
    "/stats — статистика\n"
    "/stop — закончить сессию"
)

IMPORTANCE_HELP = (
    "⭐ <b>Вопросы по важности</b>\n\n"
    "Уровень посчитан по статистике реальных собеседований на NLP-позиции "
    "(сколько раз тема встречалась):\n"
    "🔴 <b>Must-know</b> — самые частые темы, спрашивают почти везде\n"
    "🟡 <b>Важно</b> — спрашивают регулярно\n"
    "🟢 <b>Желательно</b> — встречается редко\n"
    "⚪ <b>Нет в статистике</b> — на собесах не попадалось\n\n"
    "Темы идут вперемешку, сначала вопросы, на которые ещё не отвечал."
)

STATUS_LABEL = {"covered": "✅", "partial": "⚠️", "missed": "❌"}


def fmt_score(x: float | None) -> str:
    if x is None:
        return "—"
    return f"{x:.1f}".rstrip("0").rstrip(".")


def verdict_html(v: Verdict) -> str:
    lines = [f"🎯 <b>{fmt_score(v.score)}/10</b> · полнота {v.completeness * 100:.0f}% · "
             f"ошибок: {len(v.errors)}"]
    groups = {"covered": [], "partial": [], "missed": []}
    for t in v.theses:
        groups.setdefault(t.status, []).append(t)
    titles = {"covered": "✅ <b>Раскрыто</b>", "partial": "⚠️ <b>Частично</b>", "missed": "❌ <b>Упущено</b>"}
    for status in ("missed", "partial", "covered"):
        items = groups.get(status) or []
        if not items:
            continue
        lines.append("\n" + titles[status])
        for t in items:
            note = f" — <i>{html.escape(t.note)}</i>" if t.note and status != "covered" else ""
            lines.append(f"• {md_to_html(t.text)}{note}")
    if v.errors:
        lines.append("\n❌ <b>Ошибки</b>")
        for e in v.errors:
            sev = "" if e.get("severity") == "major" else " <i>(неточность)</i>"
            lines.append(f"• {html.escape(e['claim'])}{sev}\n  → {html.escape(e.get('correction', ''))}")
    if v.comment:
        lines.append(f"\n💬 {html.escape(v.comment)}")
    return "\n".join(lines)


def setup_router(settings: Settings, db: Database, sessions: Sessions, llm: LLMClient | None = None) -> Router:
    r = Router()

    # ----------------------------------------------------------- helpers

    def dynamics_html(card_id: str) -> str:
        scores = [a.effective for a in db.attempts(card_id) if a.effective is not None]
        if not scores:
            return ""
        tail = " → ".join(fmt_score(s) for s in scores[-6:])
        more = "… → " if len(scores) > 6 else ""
        return f"📈 <b>Этот вопрос</b>: попыток {len(scores)} · {more}{tail} · лучший {fmt_score(max(scores))}"

    def reference_html(card: Card) -> str:
        ref = card.short_md or card.answer_md
        return "📚 <b>Эталон</b>\n" + md_to_html(ref)

    async def send_parts(bot: Bot, chat_id: int, parts: list[str], kb: InlineKeyboardMarkup | None) -> None:
        chunks: list[str] = []
        for p in parts:
            if p:
                chunks.extend(split_html(p))
        merged: list[str] = []
        for c in chunks:  # glue small pieces together to send fewer messages
            if merged and len(merged[-1]) + len(c) + 2 <= 4000:
                merged[-1] += "\n\n" + c
            else:
                merged.append(c)
        for i, c in enumerate(merged):
            markup = kb if i == len(merged) - 1 else None
            try:
                await bot.send_message(chat_id, c, disable_web_page_preview=True, reply_markup=markup)
            except TelegramBadRequest:  # markup Telegram did not accept -> plain text
                await bot.send_message(chat_id, strip_tags(c), parse_mode=None,
                                       disable_web_page_preview=True, reply_markup=markup)

    async def drop_kb(msg: Message | None) -> None:
        if msg is None:
            return
        try:
            await msg.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass

    async def send_card(bot: Bot, chat_id: int, s: Session) -> None:
        card = db.get_card(s.current) if s.current else None
        if card is None:
            await finish(bot, chat_id, s)
            return
        s.shown_at = time.time()
        s.state = "asking"
        head = f"<b>{html.escape(card.topic)}</b>"
        if card.subtopic:
            head += f" → {html.escape(card.subtopic)}"
        if card.importance:
            head += f"\n{importance_label(card.importance)}"
        tries = len([a for a in db.attempts(s.current) if a.effective is not None])
        seen = f" · уже отвечал {tries} раз" if tries else " · новый"
        hint = "🎙 Ответь голосовым или текстом" if llm else "✍️ Ответь текстом или голосом (оценка вручную)"
        await bot.send_message(
            chat_id,
            f"{head}\n{s.idx + 1}/{len(s.queue)}{seen}\n\n❓ <b>{html.escape(card.question)}</b>\n\n{hint}",
            reply_markup=question_kb(s.current),
        )

    async def finish(bot: Bot, chat_id: int, s: Session) -> None:
        sessions.stop(chat_id)
        if not s.scores:
            await bot.send_message(chat_id, "Сессия закончена.", reply_markup=main_menu())
            return
        avg = sum(s.scores) / len(s.scores)
        good = sum(1 for x in s.scores if x >= 8)
        minutes = (time.time() - s.started_at) / 60
        await bot.send_message(
            chat_id,
            f"🏁 <b>{html.escape(s.title)}</b>\n\nОтвечено: {len(s.scores)} · средний балл "
            f"<b>{fmt_score(avg)}</b> · на 8+: {good} · {minutes:.0f} мин\n\n"
            "Вопросы с низким баллом вернутся в «Повторение».",
            reply_markup=main_menu(),
        )

    async def start_session(bot: Bot, chat_id: int, mode: str, topic_id: str = "", subtopic_id: str = "",
                            queue: list[str] | None = None, title: str | None = None) -> None:
        if queue is None:
            queue = build_queue(db, mode, topic_id or None, subtopic_id or None)
        if not queue:
            msg = ("Повторять пока нечего 🎉" if mode == "repeat"
                   else "Вопросов нет: подготовь датасет (python -m prep build) и перезапусти бота.")
            await bot.send_message(chat_id, msg, reply_markup=main_menu())
            return
        title = title or db.topic_name(topic_id, subtopic_id)
        if mode == "repeat":
            title = f"Повторение · {title}"
        elif mode == "hot":
            title = f"Важные · {title}"
        s = sessions.start(chat_id, Session(mode=mode, queue=queue, title=title))
        await send_card(bot, chat_id, s)

    def topic_rows() -> list:
        stats = {g.key: g for g in db.group_stats(by="topic")}
        return [(tid, name, n, stats[tid].avg_score if tid in stats else None,
                 stats[tid].answered if tid in stats else 0) for tid, name, n in db.topics()]

    def stats_text() -> str:
        s = db.summary()
        lines = [
            "📊 <b>Статистика</b>\n",
            f"Отвечено вопросов: <b>{s['answered']}</b> из {s['total']} · на 8+: {s['good']}",
            f"Средний последний балл: <b>{fmt_score(s['avg'])}</b>",
            f"Пора повторить: {s['due']} · попыток за сутки: {s['attempts_today']}, "
            f"за неделю: {s['attempts_week']}",
        ]
        for tid, topic, _n in db.topics():
            lines.append(f"\n<b>{html.escape(topic)}</b>")
            for g in db.group_stats(by="subtopic", topic_id=tid):
                lines.append(f"{mark(g.avg_score)} {html.escape(g.subtopic)}: {g.answered}/{g.total}"
                             f" · ср. {fmt_score(g.avg_score)}")
        weak = db.weakest()
        if weak:
            lines.append("\n<b>Слабые вопросы</b> (последний балл):")
            for card, score, n in weak:
                q = card.question if len(card.question) <= 90 else card.question[:87] + "…"
                lines.append(f"{fmt_score(score)} · {html.escape(q)}")
        return "\n".join(lines)

    # ---------------------------------------------------------- commands

    @r.message(CommandStart())
    @r.message(Command("menu"))
    async def cmd_start(m: Message) -> None:
        n = db.card_count()
        text = (f"Вопросов в базе: <b>{n}</b>. Выбирай тему — и отвечай голосом или текстом."
                if n else "База пустая: подготовь датасет (python -m prep build) и перезапусти бота.")
        await m.answer(text, reply_markup=main_menu())

    @r.message(Command("help"))
    async def cmd_help(m: Message) -> None:
        await m.answer(HELP)

    @r.message(Command("topics"))
    async def cmd_topics(m: Message) -> None:
        await m.answer("Выбери тему:", reply_markup=topics_kb(topic_rows()))

    @r.message(Command("important"))
    async def cmd_important(m: Message) -> None:
        await m.answer(IMPORTANCE_HELP, reply_markup=importance_kb(db.importance_counts()))

    @r.message(Command("random"))
    async def cmd_random(m: Message, bot: Bot) -> None:
        await start_session(bot, m.chat.id, "train")

    @r.message(Command("repeat"))
    async def cmd_repeat(m: Message, bot: Bot) -> None:
        await start_session(bot, m.chat.id, "repeat")

    @r.message(Command("stats"))
    async def cmd_stats(m: Message) -> None:
        for part in split_html(stats_text()):
            await m.answer(part)

    @r.message(Command("stop"))
    async def cmd_stop(m: Message, bot: Bot) -> None:
        s = sessions.get(m.chat.id)
        if s:
            await finish(bot, m.chat.id, s)
        else:
            await m.answer("Активной сессии нет.", reply_markup=main_menu())

    # ----------------------------------------------------------- answers

    async def handle_answer(m: Message, bot: Bot, text: str, via_voice: bool) -> None:
        chat_id = m.chat.id
        s = sessions.get(chat_id)
        card = db.get_card(s.current) if s and s.current else None
        if card is None:
            await m.answer("Сейчас нет вопроса. Начни тренировку:", reply_markup=main_menu())
            return
        duration = time.time() - s.shown_at
        if llm is None:
            s.state = "reviewed"
            s.pending_answer = text
            await send_parts(bot, chat_id, [reference_html(card), "Оцени себя:"], self_grade_kb(s.current))
            return
        s.state = "judging"
        await bot.send_chat_action(chat_id, ChatAction.TYPING)
        try:
            verdict = await llm.judge(card.question, card.theses, card.short_md or card.answer_md, text)
        except Exception as e:  # noqa: BLE001
            log.exception("judge failed")
            s.state = "asking"
            await m.answer(f"Не получилось оценить ответ ({html.escape(str(e))[:200]}). Попробуй ещё раз "
                           "или нажми «Не знаю».")
            return
        attempt_id = db.add_attempt(s.current, verdict.score, s.mode, answer_text=text, via_voice=via_voice,
                                    verdict=verdict.to_dict(), duration_s=duration)
        s.scores.append(verdict.score)
        s.state, s.attempt_id = "reviewed", attempt_id
        await send_parts(bot, chat_id, [verdict_html(verdict), reference_html(card), dynamics_html(s.current)],
                         result_kb(s.current, attempt_id, card.source_url))

    @r.message(F.voice | F.audio)
    async def on_voice(m: Message, bot: Bot) -> None:
        s = sessions.get(m.chat.id)
        if s is None or s.current is None:
            await m.answer("Сейчас нет вопроса. Начни тренировку:", reply_markup=main_menu())
            return
        if s.state == "judging":
            await m.answer("⏳ Ещё оцениваю предыдущий ответ…")
            return
        if llm is None:
            await m.answer("Распознавание голоса не настроено (нужен LLM_API_KEY в .env). Ответь текстом.")
            return
        media = m.voice or m.audio
        await bot.send_chat_action(m.chat.id, ChatAction.TYPING)
        buf = io.BytesIO()
        await bot.download(media, destination=buf)
        try:
            text = await llm.transcribe(buf.getvalue(), filename="voice.ogg")
        except Exception as e:  # noqa: BLE001
            log.exception("stt failed")
            await m.answer(f"Не смог распознать голос ({html.escape(str(e))[:200]}). Попробуй ещё раз или текстом.")
            return
        if not text:
            await m.answer("Ничего не расслышал, попробуй ещё раз.")
            return
        await m.reply(f"📝 <i>{html.escape(text)}</i>")
        await handle_answer(m, bot, text, via_voice=True)

    @r.message(F.text & ~F.text.startswith("/"))
    async def on_text(m: Message, bot: Bot) -> None:
        s = sessions.get(m.chat.id)
        if s is not None and s.state == "judging":
            await m.answer("⏳ Ещё оцениваю предыдущий ответ…")
            return
        await handle_answer(m, bot, m.text, via_voice=False)

    # --------------------------------------------------------- callbacks

    @r.callback_query(Menu.filter())
    async def on_menu(q: CallbackQuery, callback_data: Menu, bot: Bot) -> None:
        await q.answer()
        a, chat_id = callback_data.action, q.message.chat.id
        if a == "topics":
            await q.message.edit_text("Выбери тему:", reply_markup=topics_kb(topic_rows()))
        elif a == "menu":
            await q.message.edit_text("Что делаем?", reply_markup=main_menu())
        elif a == "random":
            await drop_kb(q.message)
            await start_session(bot, chat_id, "train")
        elif a == "repeat":
            await drop_kb(q.message)
            await start_session(bot, chat_id, "repeat")
        elif a == "importance":
            await q.message.edit_text(IMPORTANCE_HELP, reply_markup=importance_kb(db.importance_counts()))
        elif a == "stats":
            for part in split_html(stats_text()):
                await bot.send_message(chat_id, part)

    @r.callback_query(ImpPick.filter())
    async def on_importance(q: CallbackQuery, callback_data: ImpPick, bot: Bot) -> None:
        await q.answer()
        await drop_kb(q.message)
        level = callback_data.level
        await start_session(bot, q.message.chat.id, "train", queue=importance_queue(db, level),
                            title=f"По важности · {importance_label(level)}")

    @r.callback_query(QList.filter())
    async def on_qlist(q: CallbackQuery, callback_data: QList) -> None:
        await q.answer()
        sid, tid = callback_data.subtopic_id, callback_data.topic_id
        try:
            if sid:
                rows = db.question_list(subtopic_id=sid)
                parent = db.question_topic_id(sid)
                await q.message.edit_text(
                    f"<b>{html.escape(db.topic_name(subtopic_id=sid))}</b>\n"
                    "Выбери вопрос. 🔴 must-know · 🟡 важно · 🟢 желательно · ⚪ нет в статистике; "
                    "справа — последний балл.",
                    reply_markup=question_list_kb(sid, parent, rows, callback_data.page))
            else:
                await q.message.edit_text(
                    f"<b>{html.escape(db.topic_name(tid))}</b> — из какой подтемы вопрос?",
                    reply_markup=list_subtopics_kb(tid, db.subtopics(tid)))
        except TelegramBadRequest:  # "message is not modified" when tapping the page counter
            pass

    @r.callback_query(QPick.filter())
    async def on_qpick(q: CallbackQuery, callback_data: QPick, bot: Bot) -> None:
        await q.answer()
        await drop_kb(q.message)
        sid = callback_data.subtopic_id
        await start_session(bot, q.message.chat.id, "train",
                            queue=picked_queue(db, callback_data.card_id, sid),
                            title=db.topic_name(subtopic_id=sid))

    @r.callback_query(TopicPick.filter())
    async def on_topic(q: CallbackQuery, callback_data: TopicPick) -> None:
        await q.answer()
        tid = callback_data.topic_id
        stats = {g.key: g for g in db.group_stats(by="subtopic", topic_id=tid)}
        rows = [(sid, name, n, stats[sid].avg_score if sid in stats else None,
                 stats[sid].answered if sid in stats else 0) for sid, name, n in db.subtopics(tid)]
        await q.message.edit_text(
            f"<b>{html.escape(db.topic_name(tid))}</b> — выбери подтему.\n"
            "Вопросы идут в случайном порядке, сначала те, на которые ещё не отвечал.\n"
            "🆕 не начато · ✅ средний балл 8+ · ⚠️ 5–8 · ❌ ниже 5\n"
            "⭐ Важные — 🔴 и 🟡 вопросы, важность считается внутри этой темы.",
            reply_markup=subtopics_kb(tid, rows, db.topic_hot_counts(tid)),
        )

    @r.callback_query(Start.filter())
    async def on_start(q: CallbackQuery, callback_data: Start, bot: Bot) -> None:
        await q.answer()
        await drop_kb(q.message)
        await start_session(bot, q.message.chat.id, callback_data.mode,
                            callback_data.topic_id, callback_data.subtopic_id)

    @r.callback_query(CardAct.filter())
    async def on_card(q: CallbackQuery, callback_data: CardAct, bot: Bot) -> None:
        chat_id = q.message.chat.id
        a, card_id = callback_data.action, callback_data.card_id
        s = sessions.get(chat_id)

        if a == "full":
            await q.answer()
            card = db.get_card(card_id)
            if card:
                await send_parts(bot, chat_id, ["📖 <b>Полный ответ</b>\n" + md_to_html(card.answer_md)], None)
            return

        if a in ("dispute", "override", "back"):
            card = db.get_card(card_id)
            src = card.source_url if card else None
            if a == "dispute":
                await q.answer()
                await q.message.edit_reply_markup(reply_markup=dispute_kb(card_id, callback_data.attempt_id))
            elif a == "back":
                await q.answer()
                await q.message.edit_reply_markup(reply_markup=result_kb(card_id, callback_data.attempt_id, src))
            else:
                value = None if callback_data.value < 0 else float(callback_data.value)
                db.override_attempt(callback_data.attempt_id, value)
                if s and s.attempt_id == callback_data.attempt_id and s.scores:
                    if value is None:
                        s.scores.pop()
                    else:
                        s.scores[-1] = value
                await q.answer("Учту" if value is None else f"Засчитано: {fmt_score(value)}")
                await q.message.edit_reply_markup(
                    reply_markup=result_kb(card_id, callback_data.attempt_id, src, disputable=False))
                note = ("🗑 Эта попытка не учитывается в статистике." if value is None
                        else f"✏️ Оценка исправлена на <b>{fmt_score(value)}/10</b>.")
                dyn = dynamics_html(card_id)
                await bot.send_message(chat_id, note + (f"\n{dyn}" if dyn else ""))
            return

        if s is None or s.current != card_id:
            await q.answer("Эта карточка уже не активна")
            await drop_kb(q.message)
            return

        if a == "stop":
            await q.answer()
            await drop_kb(q.message)
            await finish(bot, chat_id, s)
        elif a in ("skip", "next"):
            await q.answer()
            await drop_kb(q.message)
            s.advance()
            if s.done:
                await finish(bot, chat_id, s)
            else:
                await send_card(bot, chat_id, s)
        elif a == "idk":
            await q.answer()
            if s.state != "asking":
                return
            await drop_kb(q.message)
            card = db.get_card(card_id)
            attempt_id = db.add_attempt(card_id, 0.0, s.mode, duration_s=time.time() - s.shown_at)
            s.scores.append(0.0)
            s.state, s.attempt_id = "reviewed", attempt_id
            await send_parts(bot, chat_id, ["🤷 Засчитано как 0 — разберём эталон.", reference_html(card),
                                            dynamics_html(card_id)],
                             result_kb(card_id, attempt_id, card.source_url, disputable=False))
        elif a == "self":
            await q.answer()
            score = float(max(callback_data.value, 0))
            card = db.get_card(card_id)
            attempt_id = db.add_attempt(card_id, score, s.mode,
                                        answer_text=s.pending_answer,
                                        duration_s=time.time() - s.shown_at)
            s.scores.append(score)
            s.attempt_id = attempt_id
            await q.message.edit_reply_markup(
                reply_markup=result_kb(card_id, attempt_id, card.source_url if card else None, disputable=False))
            await bot.send_message(chat_id, dynamics_html(card_id) or "Записал.")

    return r
