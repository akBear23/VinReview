from datetime import UTC, date, datetime, timedelta

import pytest

from core.schedule import Base, Dates, is_compressed, local_deadline, propose, replan, review_due

BASE = Base(request=21, draft=14, review=7)
TODAY = date(2030, 3, 1)


def after(days: int) -> date:
    return TODAY + timedelta(days)


@pytest.mark.parametrize(
    "left, draft_before, review_before",
    [(60, 14, 7), (21, 14, 7), (20, 13, 6), (9, 6, 3), (2, 1, 1), (1, 1, 1), (0, 0, 0)],
)
def test_proposed_dates(left, draft_before, review_before):
    dates = propose(BASE, after(left), TODAY)
    assert dates == Dates(after(left - draft_before), after(left - review_before), after(left))
    assert is_compressed(BASE, dates) == (left < 21)


def test_past_deadline_is_refused():
    with pytest.raises(ValueError):
        propose(BASE, after(-1), TODAY)


def test_base_must_be_ordered():
    for days in [(21, 7, 14), (10, 14, 7), (21, 14, 0), (40_000, 14, 7)]:
        with pytest.raises(ValueError):
            Base(*days)


CURRENT = Dates(after(6), after(13), after(20))


def test_extension_shifts_both_dates_by_the_same_days():
    moved = replan(BASE, CURRENT, after(25), TODAY, has_draft=False, reviews_pending=True)
    assert moved == Dates(after(11), after(18), after(25))


def test_earlier_deadline_shifts_while_unfinished_work_stays_in_the_future():
    moved = replan(BASE, CURRENT, after(15), TODAY, has_draft=False, reviews_pending=True)
    assert moved == Dates(after(1), after(8), after(15))


def test_earlier_deadline_refits_when_an_unfinished_step_would_be_in_the_past():
    moved = replan(BASE, CURRENT, after(9), TODAY, has_draft=False, reviews_pending=True)
    assert moved == Dates(after(3), after(6), after(9))


def test_earlier_deadline_does_not_refit_for_finished_steps():
    moved = replan(BASE, CURRENT, after(9), TODAY, has_draft=True, reviews_pending=True)
    assert moved == Dates(after(-5), after(2), after(9))


@pytest.mark.parametrize(
    "access_from, pulled_in_on, expected",
    [
        (None, None, None),
        (after(1), None, after(13)),
        (after(12), None, after(15)),
        (after(19), None, after(20)),
        (after(1), after(12), after(14)),
        (after(21), None, None),
    ],
)
def test_each_reviewer_gets_time_to_read(access_from, pulled_in_on, expected):
    assert review_due(CURRENT, access_from, pulled_in_on) == expected


@pytest.mark.parametrize(
    "tz, cutoff, day",
    [
        ("AoE", datetime(2030, 1, 16, 11, 59, tzinfo=UTC), date(2030, 1, 15)),
        ("UTC-12", datetime(2030, 1, 16, 11, 59, tzinfo=UTC), date(2030, 1, 15)),
        ("UTC", datetime(2030, 1, 15, 23, 59, tzinfo=UTC), date(2030, 1, 15)),
        ("UTC+8", datetime(2030, 1, 15, 15, 59, tzinfo=UTC), date(2030, 1, 15)),
        ("PT", datetime(2030, 1, 16, 7, 59, tzinfo=UTC), date(2030, 1, 15)),
    ],
)
def test_printed_deadline_to_cutoff(tz, cutoff, day):
    assert local_deadline(datetime(2030, 1, 15, 23, 59), tz) == (cutoff, day)


def test_pacific_time_follows_daylight_saving():
    cutoff, _ = local_deadline(datetime(2030, 7, 15, 23, 59), "PT")
    assert cutoff == datetime(2030, 7, 16, 6, 59, tzinfo=UTC)


def test_deadline_is_the_vietnamese_day_when_that_comes_first():
    _, day = local_deadline(datetime(2030, 1, 15, 1, 0), "UTC+13")
    assert day == date(2030, 1, 14)


def test_unknown_time_zone_is_refused():
    for tz in ["", "EST", "UTC+25", "UTC+8; DROP"]:
        with pytest.raises(ValueError):
            local_deadline(datetime(2030, 1, 15), tz)
