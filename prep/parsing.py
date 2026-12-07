"""Split markdown pages into question/answer cards.

Page layout (as in Buildin):

    > Question text (a quote block)
    - Ответ            <- toggle titled "Ответ" (optional)
      answer body, formulas, examples...

    > Next question
    ...

A question is an *unindented* quote. Everything after it up to the next
question (or top-level heading) is its answer. The "Ответ" toggle header is
dropped and the toggle body is dedented.
"""

from __future__ import annotations

import re
import textwrap
from pathlib import Path

from app.models import Card

_ANSWER_HEADER = re.compile(
    r"^\s*(?:[-*+▼▶►▸]\s*)?(?:<details[^>]*>\s*)?(?:<summary>\s*)?"
    r"[*_]*\s*ответ\s*[*_]*\s*:?\s*(?:</summary>)?\s*$",
    re.IGNORECASE,
)
_DETAILS_TAG = re.compile(r"^\s*</?details[^>]*>\s*$", re.IGNORECASE)
_SOURCE = re.compile(r"<!--\s*source:\s*(\S+)\s*-->")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def _clean_answer(lines: list[str]) -> str:
    # Drop the "Ответ" toggle header and <details> wrappers.
    kept = [ln for ln in lines if not _ANSWER_HEADER.match(ln) and not _DETAILS_TAG.match(ln)]
    text = textwrap.dedent("\n".join(kept))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_heading(text: str) -> str:
    """Drop leading emoji/decoration: '🔥️ База Deep Learning' -> 'База Deep Learning'."""
    return re.sub(r"^[^\w(«\"]+", "", text).strip() or text.strip()


def parse_markdown(
    md: str,
    topic: str | None = None,
    section: str = "",
    source_url: str | None = None,
) -> tuple[str, list[Card]]:
    """Return ``(first_topic, cards)``.

    ``#`` = topic (Python, ML, ...), ``##`` = subtopic, ``###`` and deeper are
    treated as part of the current subtopic. ``topic`` overrides ``#`` headings.
    """
    lines = md.replace("\r\n", "\n").split("\n")
    cards: list[Card] = []
    cur_topic = topic or ""
    subtopic = ""
    q_lines: list[str] | None = None
    a_lines: list[str] = []
    in_code = False

    def flush() -> None:
        nonlocal q_lines, a_lines
        if q_lines:
            question = " ".join(s.strip() for s in q_lines if s.strip())
            question = re.sub(r"\s+", " ", re.sub(r"\*\*|__", "", question)).strip()
            question = re.sub(r"\s+([?.,!:;)])", r"\1", question)
            if question:
                cards.append(Card(
                    section=section, topic=cur_topic, question=question,
                    answer_md=_clean_answer(a_lines), subtopic=subtopic,
                    source_url=source_url, position=len(cards),
                ))
        q_lines, a_lines = None, []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
        if in_code or stripped.startswith("```"):
            if q_lines is not None:
                a_lines.append(line)
            continue

        if line.startswith(">"):
            text = line.lstrip(">").strip()
            if q_lines is not None and not any(s.strip() for s in a_lines):
                q_lines.append(text)  # multi-line question
                a_lines = []
            else:
                flush()
                q_lines = [text]
            continue

        heading = _HEADING.match(line)
        if heading:
            level, text = len(heading.group(1)), heading.group(2).strip()
            flush()
            if level == 1:
                if not topic:
                    cur_topic, subtopic = text, ""
            elif level == 2 or not subtopic:
                subtopic = clean_heading(text)
            continue

        if q_lines is not None:
            a_lines.append(line)

    flush()
    for card in cards:
        card.topic = card.topic or "Без темы"
    first = cards[0].topic if cards else (cur_topic or "Без темы")
    return first, cards


SHORT_MARK = "кратко"


def is_short_file(path: Path) -> bool:
    """Files named like ``Вопросы ML (кратко).md`` hold interview-style short answers."""
    return SHORT_MARK in path.stem.lower()


def parse_file(path: Path) -> list[Card]:
    text = path.read_text(encoding="utf-8-sig")
    src = _SOURCE.search(text)
    _, cards = parse_markdown(text, source_url=src.group(1) if src else None)
    if cards and cards[0].topic == "Без темы":
        name = re.sub(r"\s*\((?:кратко|исправлено)\)\s*$", "", path.stem, flags=re.I)
        for c in cards:
            c.topic = name
    return cards


def parse_markdown_dir(root: Path) -> list[Card]:
    """Parse every ``*.md`` under ``root`` (full answers only, short files skipped)."""
    cards: list[Card] = []
    for path in sorted(root.rglob("*.md")):
        if not is_short_file(path):
            cards.extend(parse_file(path))
    return cards
