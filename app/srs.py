"""Tiny SM-2 style scheduler for the "repeat" mode."""

from __future__ import annotations

from dataclasses import dataclass

DAY = 86400.0

KNEW, PARTIAL, FORGOT = 2, 1, 0


@dataclass
class Schedule:
    reps: int = 0
    ease: float = 2.5
    interval_days: float = 0.0
    due_at: float = 0.0


def review(s: Schedule, grade: int, now: float) -> Schedule:
    q = {FORGOT: 1, PARTIAL: 3, KNEW: 5}[grade]
    ease = max(1.3, s.ease + 0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
    if grade == FORGOT:
        reps, interval = 0, 0.0
        due = now + 10 * 60  # ask again soon
    elif grade == PARTIAL:
        reps = s.reps
        interval = max(1.0, s.interval_days * 1.2)
        due = now + interval * DAY
    else:
        reps = s.reps + 1
        if reps == 1:
            interval = 1.0
        elif reps == 2:
            interval = 3.0
        else:
            interval = max(s.interval_days, 1.0) * ease
        due = now + interval * DAY
    return Schedule(reps=reps, ease=ease, interval_days=interval, due_at=due)
