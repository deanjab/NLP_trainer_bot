import random

from app.db import Database
from app.session import build_queue
from prep.parsing import parse_markdown

PAGE = "# T\n## A\n" + "".join(f"> Q{i}\nA{i}\n" for i in range(10)) + "## B\n> QB\nAB\n"


def test_train_queue_unseen_first_random(tmp_path):
    db = Database(tmp_path / "s.db")
    _, cards = parse_markdown(PAGE)
    db.upsert_cards(cards)
    sub = cards[0].subtopic_id
    answered = {cards[0].id, cards[1].id}
    for cid in answered:
        db.add_attempt(cid, 9, "train")
    q = build_queue(db, "train", subtopic_id=sub, rng=random.Random(1))
    assert len(q) == 10 and set(q[-2:]) == answered  # unseen first, only subtopic A
    q2 = build_queue(db, "train", subtopic_id=sub, rng=random.Random(2))
    assert q[:8] != q2[:8] and set(q[:8]) == set(q2[:8])  # random order
    assert len(build_queue(db, "train", topic_id=cards[0].topic_id)) == 11
