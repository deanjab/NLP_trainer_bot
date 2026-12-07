from prep.buildin import blocks_to_md, crawl, rich_to_md, save_raw
from prep.parsing import parse_markdown_dir


def rt(text, **ann):
    return {"type": "text", "text": {"content": text}, "plain_text": text, "annotations": ann}


QUESTION_PAGE = [
    {"id": "q1", "type": "quote", "data": {"rich_text": [rt("Что такое BatchNorm?")]}},
    {
        "id": "t1",
        "type": "toggle",
        "has_children": True,
        "data": {"rich_text": [rt("Ответ", italic=True)]},
        "children": [
            {"type": "paragraph", "data": {"rich_text": [rt("BatchNorm", bold=True), rt(" — нормализация.")]}},
            {"type": "equation", "data": {"expression": "y_i = \\gamma \\hat{x}_i + \\beta"}},
        ],
    },
    {"id": "q2", "type": "quote", "data": {"rich_text": [rt("Что такое LayerNorm?")]}},
    {
        "id": "t2",
        "type": "toggle",
        "has_children": True,
        "data": {"rich_text": [rt("Ответ")]},
        "children": [{"type": "paragraph", "data": {"rich_text": [rt("По признакам.")]}}],
    },
]


def test_rich_text_equation_inline():
    assert rich_to_md([rt("a "), {"type": "equation", "equation": {"expression": "x^2"}}]) == "a $x^2$"


def test_blocks_to_cards_format():
    md = blocks_to_md(QUESTION_PAGE)
    assert md.startswith("> Что такое BatchNorm?")
    assert "  $$y_i" in md


class FakeClient:
    pages = {
        "root": {"properties": {"title": {"type": "title", "title": [rt("База вопросов")]}}},
        "sec": {"properties": {"title": {"type": "title", "title": [rt("DL / NLP / LLM")]}}},
        "dl": {
            "url": "https://buildin.ai/dl",
            "properties": {"title": {"type": "title", "title": [rt("База Deep Learning")]}},
        },
    }
    trees = {
        "root": [{"id": "sec", "type": "child_page", "has_children": True}],
        "sec": [{"id": "dl", "type": "child_page", "has_children": True}],
        "dl": QUESTION_PAGE,
    }

    async def get_page(self, pid):
        return self.pages[pid]

    async def load_tree(self, pid, depth=6):
        return self.trees[pid]


async def test_crawl_save_and_parse(tmp_path):
    pages = await crawl(FakeClient(), "root")
    assert len(pages) == 1
    p = pages[0]
    assert (p.ancestors, p.title, p.n_questions) == (["DL / NLP / LLM"], "База Deep Learning", 2)

    save_raw(pages, tmp_path)
    cards = parse_markdown_dir(tmp_path)
    assert len(cards) == 2
    c = cards[0]
    assert (tmp_path / "DL - NLP - LLM" / "База Deep Learning.md").exists()
    assert c.topic == "База Deep Learning"
    assert c.question == "Что такое BatchNorm?"
    assert c.answer_md.startswith("**BatchNorm** — нормализация.")
    assert "$$y_i = \\gamma" in c.answer_md
    assert c.source_url == "https://buildin.ai/dl"
