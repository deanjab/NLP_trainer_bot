from app.db import Database
from prep.parsing import parse_markdown

PAGE = """# T
## A
> Q1
A1
> Q2
A2
## B
> Q3
A3
"""

NOW = 1_000_000.0


def make_db(tmp_path):
    db = Database(tmp_path / "t.db")
    _, cards = parse_markdown(PAGE)
    db.upsert_cards(cards)
    return db, cards


def test_load_and_reload(tmp_path):
    db, cards = make_db(tmp_path)
    assert db.card_count() == 3
    assert [n for _, n, _ in db.subtopics(cards[0].topic_id)] == ["A", "B"]
    _, changed = parse_markdown(PAGE.replace("A2", "A2 new").replace("> Q3\nA3\n", ""))
    res = db.upsert_cards(changed)
    assert (res.added, res.updated, res.unchanged, res.removed) == (0, 1, 1, 1)


def test_attempts_progress_and_override(tmp_path):
    db, cards = make_db(tmp_path)
    q1, q2, q3 = (c.id for c in cards)
    db.add_attempt(q1, 9.0, "train", now=NOW)
    a2 = db.add_attempt(q2, 3.0, "train", verdict={"completeness": 0.3, "errors": [{"claim": "x"}]}, now=NOW)

    assert db.unseen_ids() == [q3]
    assert db.unseen_ids(subtopic_id=cards[0].subtopic_id) == []
    assert db.weak_ids() == [q2]
    assert db.due_ids(now=NOW + 11 * 60) == [q2]  # low score -> again in 10 minutes

    st = {g.subtopic: g for g in db.group_stats()}
    assert (st["A"].answered, st["A"].avg_score, st["A"].good) == (2, 6.0, 1)
    assert st["B"].answered == 0 and st["B"].avg_score is None

    db.override_attempt(a2, 10.0)  # "не согласен"
    assert db.weak_ids() == []
    assert [a.effective for a in db.attempts(q2)] == [10.0]
    db.override_attempt(a2, None)  # ignore attempt
    assert db.attempts(q2)[0].effective is None
    assert q2 in db.unseen_ids()

    s = db.summary(now=NOW)
    assert (s["total"], s["answered"], s["good"]) == (3, 1, 1)
    assert db.weakest() == []


def test_theses_stored(tmp_path):
    db = Database(tmp_path / "t.db")
    _, cards = parse_markdown(PAGE)
    cards[0].short_md, cards[0].theses = "short", ["t1", "t2"]
    db.upsert_cards(cards)
    c = db.get_card(cards[0].id)
    assert (c.short_md, c.theses) == ("short", ["t1", "t2"])
