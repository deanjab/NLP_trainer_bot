"""Read/write the prepared dataset ``cards.json`` (made by ``python -m prep``)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .models import Card

VERSION = 1


def load_cards(path: str | Path) -> list[Card]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Card.from_dict(d) for d in data.get("cards", [])]


def save_cards(cards: list[Card], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "count": len(cards),
        "cards": [c.to_dict() for c in cards],
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)  # atomic, safe to interrupt
