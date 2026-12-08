from app.db import SCHEMA, Database
from app.models import Card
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


def test_server_theses_survive_reload(tmp_path):
    db, cards = make_db(tmp_path)
    db.set_theses(cards[0].id, ["t1", "t2"])
    assert db.missing_theses_ids() == [cards[1].id, cards[2].id]
    db.upsert_cards(cards)  # restart with the same dataset (no theses inside)
    assert db.get_card(cards[0].id).theses == ["t1", "t2"]
    _, changed = parse_markdown(PAGE.replace("A1", "A1 new"))
    db.upsert_cards(changed)  # text changed: old theses are stale
    assert db.get_card(cards[0].id).theses == []


def test_importance_queries(tmp_path):
    db, cards = make_db(tmp_path)
    cards[0].importance, cards[2].importance = "red", "red"
    db.upsert_cards(cards)
    db.add_attempt(cards[2].id, 9.0, "train", now=NOW)
    assert db.importance_counts() == {"red": (2, 1), "": (1, 0)}
    assert db.importance_ids("red", unseen=True) == [cards[0].id]
    assert db.importance_ids("red", unseen=False) == [cards[2].id]
    assert [r[2] for r in db.question_list(subtopic_id=cards[0].subtopic_id)] == ["red", ""]


def test_old_database_gets_importance_column(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE cards (id TEXT PRIMARY KEY, topic_id TEXT NOT NULL, subtopic_id TEXT NOT NULL,
        section TEXT NOT NULL DEFAULT '', topic TEXT NOT NULL, subtopic TEXT NOT NULL DEFAULT '',
        question TEXT NOT NULL, answer_md TEXT NOT NULL, short_md TEXT, theses_json TEXT, source_url TEXT,
        position INTEGER NOT NULL DEFAULT 0, content_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
        updated_at REAL NOT NULL)""")
    con.commit()
    con.close()
    db = Database(path)
    _, cards = parse_markdown(PAGE)
    cards[0].importance = "yellow"
    db.upsert_cards(cards)
    assert db.get_card(cards[0].id).importance == "yellow"


def test_topic_importance_is_stored_and_migrated(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(SCHEMA.replace(",\n    topic_importance TEXT NOT NULL DEFAULT ''", ""))
    con.close()
    db = Database(path)
    c = Card(section="", topic="T", question="Q?", answer_md="A", subtopic="S", topic_importance="red")
    db.upsert_cards([c])
    assert db.get_card(c.id).topic_importance == "red"
    assert db.topic_hot_ids(c.topic_id) == [c.id] and db.topic_hot_counts(c.topic_id) == (1, 0)
