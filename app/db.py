"""SQLite storage: cards (from the dataset), answer attempts, per-card progress."""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from .models import Card
from .srs import FORGOT, KNEW, PARTIAL, Schedule, review

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL,
    subtopic_id TEXT NOT NULL,
    section TEXT NOT NULL DEFAULT '',
    topic TEXT NOT NULL,
    subtopic TEXT NOT NULL DEFAULT '',
    question TEXT NOT NULL,
    answer_md TEXT NOT NULL,
    short_md TEXT,
    theses_json TEXT,
    source_url TEXT,
    position INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL,
    importance TEXT NOT NULL DEFAULT '',
    topic_importance TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS cards_sub ON cards(subtopic_id, position);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id TEXT NOT NULL,
    ts REAL NOT NULL,
    mode TEXT NOT NULL,
    answer_text TEXT,
    via_voice INTEGER NOT NULL DEFAULT 0,
    score REAL NOT NULL,              -- 0..10 from the judge (or self-assessment)
    completeness REAL,                -- 0..1
    n_errors INTEGER NOT NULL DEFAULT 0,
    verdict_json TEXT,
    override_score REAL,              -- "не согласен": user's own score
    ignored INTEGER NOT NULL DEFAULT 0,
    duration_s REAL
);
CREATE INDEX IF NOT EXISTS attempts_card ON attempts(card_id, ts);

CREATE TABLE IF NOT EXISTS progress (
    card_id TEXT PRIMARY KEY,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_score REAL,
    best_score REAL,
    last_seen REAL,
    reps INTEGER NOT NULL DEFAULT 0,
    ease REAL NOT NULL DEFAULT 2.5,
    interval_days REAL NOT NULL DEFAULT 0,
    due_at REAL NOT NULL DEFAULT 0
);
"""

GOOD_SCORE = 8.0  # >= -> "знал"
OK_SCORE = 5.0  # >= -> "частично"


def score_to_grade(score: float) -> int:
    return KNEW if score >= GOOD_SCORE else PARTIAL if score >= OK_SCORE else FORGOT


@dataclass
class GroupStat:
    key: str
    topic: str
    subtopic: str
    total: int
    answered: int
    avg_score: float | None  # mean of last scores over answered cards
    good: int  # cards whose last score >= GOOD_SCORE


@dataclass
class Attempt:
    id: int
    card_id: str
    ts: float
    score: float
    effective: float | None  # None if ignored
    verdict: dict | None
    answer_text: str | None


@dataclass
class SyncResult:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0


class Database:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(cards)")}
        if "importance" not in cols:  # databases created before importance levels
            with self.conn:
                self.conn.execute("ALTER TABLE cards ADD COLUMN importance TEXT NOT NULL DEFAULT ''")
        if "topic_importance" not in cols:
            with self.conn:
                self.conn.execute("ALTER TABLE cards ADD COLUMN topic_importance TEXT NOT NULL DEFAULT ''")

    # ------------------------------------------------------------ cards

    def upsert_cards(self, cards: list[Card]) -> SyncResult:
        """Load the dataset. Cards absent from it are deactivated (history is kept)."""
        res = SyncResult()
        now = time.time()
        seen: set[str] = set()
        with self.conn:
            for c in cards:
                cid = c.id
                if cid in seen:
                    continue
                seen.add(cid)
                row = self.conn.execute("SELECT content_hash, active FROM cards WHERE id=?", (cid,)).fetchone()
                if row is None:
                    res.added += 1
                elif row["content_hash"] != c.hash or not row["active"]:
                    res.updated += 1
                else:
                    res.unchanged += 1
                self.conn.execute(
                    # Theses generated on the server (fill_missing_theses) live only in the DB:
                    # keep them while the dataset has none and the card text did not change.
                    """INSERT INTO cards (id, topic_id, subtopic_id, section, topic, subtopic, question,
                           answer_md, short_md, theses_json, source_url, position, content_hash,
                           active, updated_at, importance, topic_importance)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET topic_id=excluded.topic_id,
                           subtopic_id=excluded.subtopic_id, section=excluded.section,
                           topic=excluded.topic, subtopic=excluded.subtopic,
                           question=excluded.question, answer_md=excluded.answer_md,
                           short_md=excluded.short_md,
                           theses_json=CASE WHEN excluded.theses_json='[]'
                                             AND cards.content_hash=excluded.content_hash
                                        THEN cards.theses_json ELSE excluded.theses_json END,
                           source_url=excluded.source_url, position=excluded.position,
                           content_hash=excluded.content_hash, active=1,
                           updated_at=excluded.updated_at, importance=excluded.importance,
                           topic_importance=excluded.topic_importance""",
                    (cid, c.topic_id, c.subtopic_id, c.section, c.topic, c.subtopic, c.question,
                     c.answer_md, c.short_md, json.dumps(c.theses, ensure_ascii=False),
                     c.source_url, c.position, c.hash, now, c.importance, c.topic_importance),
                )
            for r in self.conn.execute("SELECT id FROM cards WHERE active=1").fetchall():
                if r["id"] not in seen:
                    self.conn.execute("UPDATE cards SET active=0 WHERE id=?", (r["id"],))
                    res.removed += 1
        return res

    @staticmethod
    def _row_to_card(r: sqlite3.Row) -> Card:
        return Card(
            section=r["section"], topic=r["topic"], question=r["question"], answer_md=r["answer_md"],
            subtopic=r["subtopic"], source_url=r["source_url"], position=r["position"],
            short_md=r["short_md"], theses=json.loads(r["theses_json"] or "[]"),
            importance=r["importance"] or "",
            topic_importance=r["topic_importance"] or "",
        )

    def missing_theses_ids(self) -> list[str]:
        rows = self.conn.execute(
            "SELECT id FROM cards WHERE active=1 AND COALESCE(theses_json,'[]')='[]' ORDER BY rowid")
        return [r["id"] for r in rows.fetchall()]

    def set_theses(self, card_id: str, theses: list[str]) -> None:
        with self.conn:
            self.conn.execute("UPDATE cards SET theses_json=? WHERE id=?",
                              (json.dumps(theses, ensure_ascii=False), card_id))

    # ------------------------------------------------------- importance

    def importance_counts(self) -> dict[str, tuple[int, int]]:
        """``{level: (total, answered)}`` over active cards."""
        rows = self.conn.execute(
            """SELECT c.importance lvl, COUNT(*) n,
                      SUM(CASE WHEN COALESCE(p.attempts,0)>0 THEN 1 ELSE 0 END) answered
               FROM cards c LEFT JOIN progress p ON p.card_id=c.id
               WHERE c.active=1 GROUP BY c.importance""").fetchall()
        return {r["lvl"]: (r["n"], r["answered"] or 0) for r in rows}

    def importance_ids(self, level: str, unseen: bool | None = None) -> list[str]:
        """Cards of one importance level across all topics; ``unseen`` filters by attempts."""
        cond = ""
        if unseen is True:
            cond = " AND COALESCE(p.attempts,0)=0"
        elif unseen is False:
            cond = " AND COALESCE(p.attempts,0)>0"
        rows = self.conn.execute(
            f"""SELECT c.id FROM cards c LEFT JOIN progress p ON p.card_id=c.id
                WHERE c.active=1 AND c.importance=?{cond} ORDER BY c.rowid""", (level,))
        return [r["id"] for r in rows.fetchall()]

    def topic_hot_ids(self, topic_id: str, levels: tuple[str, ...] = ("red", "yellow"),
                      unseen: bool | None = None) -> list[str]:
        """Cards of one topic whose importance *within the topic* is in ``levels``."""
        cond = ""
        if unseen is True:
            cond = " AND COALESCE(p.attempts,0)=0"
        elif unseen is False:
            cond = " AND COALESCE(p.attempts,0)>0"
        marks = ",".join("?" * len(levels))
        rows = self.conn.execute(
            f"""SELECT c.id FROM cards c LEFT JOIN progress p ON p.card_id=c.id
                WHERE c.active=1 AND c.topic_id=? AND c.topic_importance IN ({marks}){cond}
                ORDER BY c.rowid""", (topic_id, *levels))
        return [r["id"] for r in rows.fetchall()]

    def topic_hot_counts(self, topic_id: str) -> tuple[int, int]:
        """``(total, answered)`` of the topic's 🔴+🟡 questions."""
        return len(self.topic_hot_ids(topic_id)), len(self.topic_hot_ids(topic_id, unseen=False))

    def question_list(self, topic_id: str | None = None, subtopic_id: str | None = None
                      ) -> list[tuple[str, str, str, float | None]]:
        """``(card_id, question, importance, last_score)`` in dataset order."""
        f, a = self._filter(topic_id, subtopic_id)
        rows = self.conn.execute(
            f"""SELECT c.id, c.question, c.importance, p.last_score FROM cards c
                LEFT JOIN progress p ON p.card_id=c.id WHERE c.active=1{f} ORDER BY c.rowid""", a)
        return [(r["id"], r["question"], r["importance"] or "", r["last_score"]) for r in rows.fetchall()]

    def get_card(self, card_id: str) -> Card | None:
        r = self.conn.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
        return self._row_to_card(r) if r else None

    def card_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM cards WHERE active=1").fetchone()[0]

    def topics(self) -> list[tuple[str, str, int]]:
        """``(topic_id, topic, n_cards)`` in dataset order."""
        rows = self.conn.execute(
            """SELECT topic_id, topic, COUNT(*) n, MIN(rowid) o FROM cards WHERE active=1
               GROUP BY topic_id ORDER BY o"""
        ).fetchall()
        return [(r["topic_id"], r["topic"], r["n"]) for r in rows]

    def subtopics(self, topic_id: str) -> list[tuple[str, str, int]]:
        rows = self.conn.execute(
            """SELECT subtopic_id, subtopic, COUNT(*) n, MIN(rowid) o FROM cards
               WHERE active=1 AND topic_id=? GROUP BY subtopic_id ORDER BY o""",
            (topic_id,),
        ).fetchall()
        return [(r["subtopic_id"], r["subtopic"] or "Без подтемы", r["n"]) for r in rows]

    def question_topic_id(self, subtopic_id: str) -> str:
        r = self.conn.execute("SELECT topic_id FROM cards WHERE subtopic_id=? LIMIT 1", (subtopic_id,)).fetchone()
        return r["topic_id"] if r else ""

    def topic_name(self, topic_id: str = "", subtopic_id: str = "") -> str:
        if subtopic_id:
            r = self.conn.execute("SELECT topic, subtopic FROM cards WHERE subtopic_id=? LIMIT 1",
                                  (subtopic_id,)).fetchone()
            return f"{r['topic']} → {r['subtopic']}" if r else ""
        if topic_id:
            r = self.conn.execute("SELECT topic FROM cards WHERE topic_id=? LIMIT 1", (topic_id,)).fetchone()
            return r["topic"] if r else ""
        return "Все темы"

    @staticmethod
    def _filter(topic_id: str | None, subtopic_id: str | None, alias: str = "c") -> tuple[str, list]:
        if subtopic_id:
            return f" AND {alias}.subtopic_id=?", [subtopic_id]
        if topic_id:
            return f" AND {alias}.topic_id=?", [topic_id]
        return "", []

    def card_ids(self, topic_id: str | None = None, subtopic_id: str | None = None) -> list[str]:
        f, a = self._filter(topic_id, subtopic_id)
        rows = self.conn.execute(f"SELECT c.id FROM cards c WHERE c.active=1{f} ORDER BY c.rowid", a)
        return [r["id"] for r in rows.fetchall()]

    def unseen_ids(self, topic_id: str | None = None, subtopic_id: str | None = None) -> list[str]:
        f, a = self._filter(topic_id, subtopic_id)
        rows = self.conn.execute(
            f"""SELECT c.id FROM cards c LEFT JOIN progress p ON p.card_id=c.id
                WHERE c.active=1 AND COALESCE(p.attempts,0)=0{f} ORDER BY c.rowid""", a)
        return [r["id"] for r in rows.fetchall()]

    def due_ids(self, topic_id: str | None = None, subtopic_id: str | None = None,
                now: float | None = None, limit: int = 30) -> list[str]:
        """Answered cards whose repeat time has come, worst first."""
        f, a = self._filter(topic_id, subtopic_id)
        rows = self.conn.execute(
            f"""SELECT c.id FROM cards c JOIN progress p ON p.card_id=c.id
                WHERE c.active=1 AND p.attempts>0 AND p.due_at<=?{f}
                ORDER BY p.last_score ASC, p.due_at ASC LIMIT ?""",
            [now or time.time(), *a, limit])
        return [r["id"] for r in rows.fetchall()]

    def weak_ids(self, topic_id: str | None = None, subtopic_id: str | None = None,
                 limit: int = 30) -> list[str]:
        f, a = self._filter(topic_id, subtopic_id)
        rows = self.conn.execute(
            f"""SELECT c.id FROM cards c JOIN progress p ON p.card_id=c.id
                WHERE c.active=1 AND p.attempts>0 AND p.last_score<?{f}
                ORDER BY p.last_score ASC, p.last_seen ASC LIMIT ?""",
            [GOOD_SCORE, *a, limit])
        return [r["id"] for r in rows.fetchall()]

    # ---------------------------------------------------------- attempts

    def add_attempt(self, card_id: str, score: float, mode: str, *, answer_text: str | None = None,
                    via_voice: bool = False, verdict: dict | None = None,
                    duration_s: float | None = None, now: float | None = None) -> int:
        verdict = verdict or {}
        with self.conn:
            cur = self.conn.execute(
                """INSERT INTO attempts (card_id, ts, mode, answer_text, via_voice, score, completeness,
                       n_errors, verdict_json, duration_s) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (card_id, now or time.time(), mode, answer_text, int(via_voice), score,
                 verdict.get("completeness"), len(verdict.get("errors", [])),
                 json.dumps(verdict, ensure_ascii=False) if verdict else None, duration_s),
            )
        self._recompute(card_id)
        return int(cur.lastrowid)

    def override_attempt(self, attempt_id: int, score: float | None) -> str | None:
        """User disagrees with the judge: set own score, or ``None`` to ignore the attempt."""
        row = self.conn.execute("SELECT card_id FROM attempts WHERE id=?", (attempt_id,)).fetchone()
        if row is None:
            return None
        with self.conn:
            if score is None:
                self.conn.execute("UPDATE attempts SET ignored=1 WHERE id=?", (attempt_id,))
            else:
                self.conn.execute("UPDATE attempts SET override_score=?, ignored=0 WHERE id=?",
                                  (score, attempt_id))
        self._recompute(row["card_id"])
        return row["card_id"]

    def attempts(self, card_id: str) -> list[Attempt]:
        rows = self.conn.execute("SELECT * FROM attempts WHERE card_id=? ORDER BY ts, id", (card_id,))
        out = []
        for r in rows.fetchall():
            eff = None if r["ignored"] else (r["override_score"] if r["override_score"] is not None else r["score"])
            out.append(Attempt(r["id"], r["card_id"], r["ts"], r["score"], eff,
                               json.loads(r["verdict_json"]) if r["verdict_json"] else None, r["answer_text"]))
        return out

    def _recompute(self, card_id: str) -> None:
        """Replay all valid attempts through the scheduler (so overrides are exact)."""
        valid = [a for a in self.attempts(card_id) if a.effective is not None]
        with self.conn:
            if not valid:
                self.conn.execute("DELETE FROM progress WHERE card_id=?", (card_id,))
                return
            s = Schedule()
            for a in valid:
                s = review(s, score_to_grade(a.effective), a.ts)
            self.conn.execute(
                """INSERT OR REPLACE INTO progress (card_id, attempts, last_score, best_score, last_seen,
                       reps, ease, interval_days, due_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                (card_id, len(valid), valid[-1].effective, max(a.effective for a in valid),
                 valid[-1].ts, s.reps, s.ease, s.interval_days, s.due_at),
            )

    # ------------------------------------------------------------- stats

    def group_stats(self, by: str = "subtopic", topic_id: str | None = None) -> list[GroupStat]:
        key = "c.subtopic_id" if by == "subtopic" else "c.topic_id"
        f, a = self._filter(topic_id, None)
        rows = self.conn.execute(
            f"""SELECT {key} k, c.topic, c.subtopic, COUNT(*) total,
                       SUM(CASE WHEN p.attempts>0 THEN 1 ELSE 0 END) answered,
                       AVG(p.last_score) avg_score,
                       SUM(CASE WHEN p.last_score>=? THEN 1 ELSE 0 END) good, MIN(c.rowid) o
                FROM cards c LEFT JOIN progress p ON p.card_id=c.id
                WHERE c.active=1{f} GROUP BY {key} ORDER BY o""",
            [GOOD_SCORE, *a]).fetchall()
        return [GroupStat(r["k"], r["topic"], r["subtopic"] or "Без подтемы", r["total"],
                          r["answered"] or 0, r["avg_score"], r["good"] or 0) for r in rows]

    def summary(self, now: float | None = None) -> dict:
        now = now or time.time()

        def one(q: str, *a):
            return self.conn.execute(q, a).fetchone()[0]

        return {
            "total": self.card_count(),
            "answered": one("""SELECT COUNT(*) FROM progress p JOIN cards c ON c.id=p.card_id
                               WHERE c.active=1"""),
            "good": one("""SELECT COUNT(*) FROM progress p JOIN cards c ON c.id=p.card_id
                           WHERE c.active=1 AND p.last_score>=?""", GOOD_SCORE),
            "avg": one("""SELECT AVG(p.last_score) FROM progress p JOIN cards c ON c.id=p.card_id
                          WHERE c.active=1"""),
            "due": one("""SELECT COUNT(*) FROM progress p JOIN cards c ON c.id=p.card_id
                          WHERE c.active=1 AND p.due_at<=?""", now),
            "attempts_today": one("SELECT COUNT(*) FROM attempts WHERE ignored=0 AND ts>=?", now - 86400),
            "attempts_week": one("SELECT COUNT(*) FROM attempts WHERE ignored=0 AND ts>=?", now - 7 * 86400),
        }

    def weakest(self, limit: int = 7) -> list[tuple[Card, float, int]]:
        rows = self.conn.execute(
            """SELECT c.*, p.last_score, p.attempts FROM cards c JOIN progress p ON p.card_id=c.id
               WHERE c.active=1 AND p.last_score<? ORDER BY p.last_score ASC, p.attempts DESC LIMIT ?""",
            (GOOD_SCORE, limit)).fetchall()
        return [(self._row_to_card(r), r["last_score"], r["attempts"]) for r in rows]
