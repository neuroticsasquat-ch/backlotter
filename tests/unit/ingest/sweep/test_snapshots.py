"""The staggered weekly walk's schedule: who is due on which day (NEU-2704)."""

from datetime import UTC, date, datetime, timedelta

from upmovies.ingest.sweep.snapshots import RewalkSchedule

NOW = datetime(2026, 12, 1, 7, 30, tzinfo=UTC)
TODAY = NOW.date()


def _schedule(rewalk_days: int = 7, reuse_hours: int = 12, today: date = TODAY):
    return RewalkSchedule(now=NOW, today=today, rewalk_days=rewalk_days, reuse_hours=reuse_hours)


def test_each_person_has_exactly_one_walk_day_a_cycle():
    schedule_days = [_schedule(today=TODAY + timedelta(days=d)) for d in range(7)]

    for person_id in range(1, 50):
        assert sum(s.is_walk_day(person_id) for s in schedule_days) == 1


def test_a_seventh_of_the_people_come_due_each_day():
    due = sum(_schedule().is_walk_day(person_id) for person_id in range(7000))

    assert due == 1000


def test_on_their_walk_day_a_person_is_reused_only_inside_the_resume_window():
    schedule = _schedule()
    person_id = next(p for p in range(100) if schedule.is_walk_day(p))

    assert schedule.fresh_after(person_id) == NOW - timedelta(hours=12)


def test_off_their_walk_day_a_person_is_reused_for_a_whole_cycle():
    schedule = _schedule()
    person_id = next(p for p in range(100) if not schedule.is_walk_day(p))

    assert schedule.fresh_after(person_id) == schedule.oldest == NOW - timedelta(days=7)


def test_a_one_day_cycle_is_the_daily_walk():
    schedule = _schedule(rewalk_days=1)

    assert all(schedule.is_walk_day(p) for p in range(20))
    assert schedule.fresh_after(5) == NOW - timedelta(hours=12)
