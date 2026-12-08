"""In-memory training session (one per chat)."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field

from .db import Database

MODE_TITLES = {"train": "Тренировка", "repeat": "Повторение"}

# Importance levels from the interview statistics (see data/importance.json)
IMPORTANCE = {
    "red": ("🔴", "Must-know"),
    "yellow": ("🟡", "Важно"),
    "green": ("🟢", "Желательно"),
    "gray": ("⚪", "Нет в статистике"),
}
# "hot" = red + yellow together
IMPORTANCE_GROUPS = {"hot": ("red", "yellow")}


def importance_icon(level: str) -> str:
    return IMPORTANCE.get(level, ("▫️", ""))[0]


def importance_label(level: str) -> str:
    if level in IMPORTANCE_GROUPS:
        return " + ".join(f"{importance_icon(x)} {IMPORTANCE[x][1]}" for x in IMPORTANCE_GROUPS[level])
    icon, name = IMPORTANCE.get(level, ("", ""))
    return f"{icon} {name}".strip()


@dataclass
class Session:
    mode: str  # train | repeat
    queue: list[str]
    title: str
    idx: int = 0
    scores: list[float] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    shown_at: float = 0.0
    state: str = "asking"  # asking -> judging -> reviewed
    attempt_id: int | None = None
    pending_answer: str | None = None  # self-grading mode (no LLM)

    @property
    def current(self) -> str | None:
        return self.queue[self.idx] if self.idx < len(self.queue) else None

    @property
    def done(self) -> bool:
        return self.idx >= len(self.queue)

    def advance(self) -> None:
        self.idx += 1
        self.state = "asking"
        self.attempt_id = None
        self.shown_at = time.time()


def build_queue(db: Database, mode: str, topic_id: str | None = None, subtopic_id: str | None = None,
                rng: random.Random | None = None) -> list[str]:
    """``train``: unanswered questions first, each group in random order.
    ``hot``: the topic's 🔴+🟡 questions (importance within the topic), unanswered first.
    ``repeat``: due for repetition, then weak ones."""
    rng = rng or random.Random()
    if mode == "train":
        unseen = db.unseen_ids(topic_id, subtopic_id)
        seen_set = set(unseen)
        rest = [i for i in db.card_ids(topic_id, subtopic_id) if i not in seen_set]
        rng.shuffle(unseen)
        rng.shuffle(rest)
        return unseen + rest
    if mode == "hot":  # the topic's 🔴+🟡 questions, levels counted within the topic
        unseen = db.topic_hot_ids(topic_id, unseen=True)
        rest = db.topic_hot_ids(topic_id, unseen=False)
        rng.shuffle(unseen)
        rng.shuffle(rest)
        return unseen + rest
    if mode == "repeat":
        due = db.due_ids(topic_id, subtopic_id)
        due_set = set(due)
        return due + [i for i in db.weak_ids(topic_id, subtopic_id) if i not in due_set]
    raise ValueError(mode)


def importance_queue(db: Database, level: str, rng: random.Random | None = None) -> list[str]:
    """Questions of one importance level (or group), all topics mixed, unanswered first."""
    rng = rng or random.Random()
    levels = IMPORTANCE_GROUPS.get(level, (level,))
    unseen = [i for lv in levels for i in db.importance_ids(lv, unseen=True)]
    rest = [i for lv in levels for i in db.importance_ids(lv, unseen=False)]
    rng.shuffle(unseen)
    rng.shuffle(rest)
    return unseen + rest


def picked_queue(db: Database, card_id: str, subtopic_id: str,
                 rng: random.Random | None = None) -> list[str]:
    """The picked question first, then the rest of its subtopic as in ``train``."""
    rest = build_queue(db, "train", subtopic_id=subtopic_id or None, rng=rng)
    return [card_id] + [i for i in rest if i != card_id]


class Sessions:
    def __init__(self) -> None:
        self._by_chat: dict[int, Session] = {}

    def start(self, chat_id: int, session: Session) -> Session:
        session.shown_at = time.time()
        self._by_chat[chat_id] = session
        return session

    def get(self, chat_id: int) -> Session | None:
        return self._by_chat.get(chat_id)

    def stop(self, chat_id: int) -> Session | None:
        return self._by_chat.pop(chat_id, None)
