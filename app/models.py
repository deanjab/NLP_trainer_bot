from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def make_topic_id(section: str, topic: str) -> str:
    return hashlib.sha1(f"{_norm(section)}|{_norm(topic)}".encode()).hexdigest()[:10]


def make_card_id(topic_id: str, question: str) -> str:
    return hashlib.sha1(f"{topic_id}|{_norm(question)}".encode()).hexdigest()[:12]


def content_hash(question: str, answer: str) -> str:
    return hashlib.sha1(f"{question}\n---\n{answer}".encode()).hexdigest()[:16]


@dataclass
class Card:
    """One question/answer pair parsed from a source page."""

    section: str  # e.g. "DL / NLP / LLM"
    topic: str  # e.g. "База Deep Learning"
    question: str
    answer_md: str
    subtopic: str = ""
    source_url: str | None = None
    position: int = 0
    # Filled from the DB / LLM enrichment
    short_md: str | None = None
    theses: list[str] = field(default_factory=list)
    # red | yellow | green | gray: how often the question comes up in interviews
    importance: str = ""
    topic_importance: str = ""  # level within its own topic (the "Важные" subtopic)

    @property
    def topic_id(self) -> str:
        return make_topic_id(self.section, self.topic)

    @property
    def subtopic_id(self) -> str:
        return make_topic_id(self.topic, self.subtopic or "-")

    @property
    def id(self) -> str:
        return make_card_id(self.topic_id, self.question)

    @property
    def hash(self) -> str:
        return content_hash(self.question, f"{self.answer_md}\n===\n{self.short_md or ''}")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "topic_id": self.topic_id,
            "subtopic_id": self.subtopic_id,
            "section": self.section,
            "topic": self.topic,
            "subtopic": self.subtopic,
            "question": self.question,
            "answer_md": self.answer_md,
            "source_url": self.source_url,
            "position": self.position,
            "hash": self.hash,
            "short_md": self.short_md,
            "theses": self.theses,
            "importance": self.importance,
            "topic_importance": self.topic_importance,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Card":
        return cls(
            section=d.get("section", ""),
            topic=d["topic"],
            question=d["question"],
            answer_md=d.get("answer_md", ""),
            subtopic=d.get("subtopic", ""),
            source_url=d.get("source_url"),
            position=d.get("position", 0),
            short_md=d.get("short_md"),
            theses=list(d.get("theses") or []),
            importance=d.get("importance") or "",
            topic_importance=d.get("topic_importance") or "",
        )
