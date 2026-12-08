from app.db import Database
from app.theses_job import fill_missing_theses
from prep.parsing import parse_markdown

PAGE = "# T\n## A\n> Q1\nA1\n> Q2\nA2\n"


class FlakyLLM:
    def __init__(self):
        self.calls = 0

    async def theses(self, question, short_md, full_md, model=None):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("429 rate limit")
        return [f"тезис про {question}"]


async def test_fill_missing_theses_retries(tmp_path):
    db = Database(tmp_path / "j.db")
    _, cards = parse_markdown(PAGE)
    cards[0].theses = ["готово"]
    db.upsert_cards(cards)
    llm = FlakyLLM()
    done = await fill_missing_theses(db, llm, delay_s=0, backoff_s=0)
    assert done == 1 and llm.calls == 2
    assert db.get_card(cards[1].id).theses == ["тезис про Q2"]
    assert db.missing_theses_ids() == []
