"""In-memory training session (one per chat)."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field

from .db import Database

MODE_TITLES = {"train": "Тренировка", "repeat": "Повторение"}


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
    ``repeat``: due for repetition, then weak ones."""
    rng = rng or random.Random()
    if mode == "train":
        unseen = db.unseen_ids(topic_id, subtopic_id)
        seen_set = set(unseen)
        rest = [i for i in db.card_ids(topic_id, subtopic_id) if i not in seen_set]
        rng.shuffle(unseen)
        rng.shuffle(rest)
        return unseen + rest
    if mode == "repeat":
        due = db.due_ids(topic_id, subtopic_id)
        due_set = set(due)
        return due + [i for i in db.weak_ids(topic_id, subtopic_id) if i not in due_set]
    raise ValueError(mode)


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
