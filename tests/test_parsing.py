from app.models import Card
from prep.parsing import parse_markdown
from prep.pipeline import merge_full_and_short

PAGE = """# Python

## 🔥️ Классы и ООП

> Что такое **инкапсуляция**? Зачем
> она нужна?

Сокрытие состояния.

```python
# это комментарий в коде, а не заголовок
> и это не вопрос
```

### Классы и ООП: дополнительные вопросы

> Что такое MRO?

Порядок разрешения методов. $$\\mu = \\frac{1}{m}$$

## Асинхронность

> Что такое GIL?

- Ответ
  Глобальная блокировка интерпретатора.

# ML

## Регрессия

> Что такое $R^2$?

Доля объяснённой дисперсии.
"""


def test_topics_subtopics_and_questions():
    first, cards = parse_markdown(PAGE)
    assert first == "Python"
    assert [(c.topic, c.subtopic) for c in cards] == [
        ("Python", "Классы и ООП"), ("Python", "Классы и ООП"),
        ("Python", "Асинхронность"), ("ML", "Регрессия"),
    ]
    assert cards[0].question == "Что такое инкапсуляция? Зачем она нужна?"
    assert "# это комментарий" in cards[0].answer_md and "> и это не вопрос" in cards[0].answer_md
    assert cards[1].question == "Что такое MRO?"
    assert cards[2].answer_md == "Глобальная блокировка интерпретатора."
    assert cards[3].question == "Что такое $R^2$?"


def test_ids_stable_and_bold_insensitive():
    _, a = parse_markdown(PAGE)
    _, b = parse_markdown(PAGE.replace("Что такое $R^2$?", "Что такое** $R^2$ **?"))
    assert [c.id for c in a] == [c.id for c in b]
    assert a[0].subtopic_id == a[1].subtopic_id != a[2].subtopic_id


def test_merge_full_and_short():
    def card(q, a):
        return Card(section="", topic="ML", subtopic="S", question=q, answer_md=a)

    full = [card("Q1", "full 1"), card("«цитата из ответа»", "продолжение"), card("Q2", "full 2")]
    short = [card("Q1", "short 1"), card("Q2", "short 2"), card("Q3", "short 3")]
    merged, st = merge_full_and_short(full, short)
    assert [c.question for c in merged] == ["Q1", "Q2", "Q3"]
    assert merged[0].short_md == "short 1"
    assert merged[0].answer_md == "full 1\n\n> «цитата из ответа»\n\nпродолжение"
    assert merged[2].answer_md == merged[2].short_md == "short 3"
    assert st == {"paired": 2, "full_only_merged": 1, "short_only": 1}
