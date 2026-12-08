from pathlib import Path

from app.dataset import load_cards
from prep.pipeline import build, extract_theses

FULL = """# Тема
## Под
> Q1
Полный A1
> Q2
Полный A2
"""
SHORT = FULL.replace("Полный", "Кратко")


class FakeLLM:
    def __init__(self):
        self.calls = 0

    async def theses(self, q, short, full, model=None):
        self.calls += 1
        if q == "Q2" and self.calls == 2:
            raise RuntimeError("429")
        return [f"тезис из {short}"]


async def test_build_theses_rebuild(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "Вопросы (исправлено).md").write_text(FULL, encoding="utf-8")
    (raw / "Вопросы (кратко).md").write_text(SHORT, encoding="utf-8")
    out = tmp_path / "cards.json"

    st = build(raw, out)
    assert (st["total"], st["new"], st["paired"]) == (2, 2, 2)
    c = load_cards(out)[0]
    assert (c.topic, c.subtopic, c.answer_md, c.short_md) == ("Тема", "Под", "Полный A1", "Кратко A1")

    llm = FakeLLM()
    assert await extract_theses(out, llm, delay_s=0) == (1, 1)
    assert await extract_theses(out, llm, delay_s=0) == (1, 0)  # resumes only the failed one
    assert [c.theses for c in load_cards(out)] == [["тезис из Кратко A1"], ["тезис из Кратко A2"]]

    (raw / "Вопросы (кратко).md").write_text(SHORT.replace("Кратко A2", "Кратко A2 new"), encoding="utf-8")
    st = build(raw, out)
    assert (st["changed"], st["kept_theses"]) == (1, 1)
    cards = load_cards(out)
    assert cards[0].theses and not cards[1].theses


def test_build_applies_importance(tmp_path):
    import json
    from app.dataset import load_cards
    from prep.pipeline import build
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "X (кратко).md").write_text("# T\n## A\n> Q1\nA1\n> Q2\nA2\n", encoding="utf-8")
    out = tmp_path / "cards.json"
    build(raw, out)
    first = load_cards(out)[0]
    (tmp_path / "importance.json").write_text(json.dumps({first.id: "red", "zzz": "bogus"}), encoding="utf-8")
    st = build(raw, out)
    assert st["with_importance"] == 1
    assert [c.importance for c in load_cards(out)] == ["red", ""]
