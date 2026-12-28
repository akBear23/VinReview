"""Date rules. Pure: no database, no clock. "Days" are Vietnamese calendar days."""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")

MAX_BASE_DAYS = 365
MIN_DAYS_TO_REVIEW = 3
MIN_DAYS_AFTER_PULL_IN = 2


@dataclass(frozen=True)
class Base:
    """How many days before the deadline a lab wants each step."""

    request: int
    draft: int
    review: int

    def __post_init__(self):
        if not 1 <= self.review <= self.draft <= self.request <= MAX_BASE_DAYS:
            raise ValueError(
                f"Use 1 to {MAX_BASE_DAYS} days before the deadline. The request for reviewers comes first, "
                "then the draft, then the reviews."
            )


@dataclass(frozen=True)
class Dates:
    draft_due: date
    reviews_due: date
    deadline: date


def propose(base: Base, deadline: date, today: date) -> Dates:
    """The base schedule, scaled down when fewer than `base.request` days are left."""
    left = min((deadline - today).days, base.request)
    if left < 0:
        raise ValueError("The deadline has already passed.")
    review = max(min(1, left), base.review * left // base.request)
    draft = max(review, base.draft * left // base.request)
    return Dates(deadline - timedelta(draft), deadline - timedelta(review), deadline)


def is_compressed(base: Base, dates: Dates) -> bool:
    return (dates.deadline - dates.draft_due).days < base.draft


def replan(
    base: Base, current: Dates, new_deadline: date, today: date, has_draft: bool, reviews_pending: bool
) -> Dates:
    """Shift both dates with the deadline. Refit only if an earlier one puts unfinished work in the past."""
    shift = new_deadline - current.deadline
    moved = Dates(current.draft_due + shift, current.reviews_due + shift, new_deadline)
    missed = (not has_draft and moved.draft_due < today) or (reviews_pending and moved.reviews_due < today)
    if shift < timedelta(0) and missed:
        return propose(base, new_deadline, today)
    return moved


def review_due(dates: Dates, access_from: date | None, pulled_in_on: date | None) -> date | None:
    """One reviewer's due date. None until they can open a draft, so nobody is late without one."""
    if access_from is None or access_from > dates.deadline:
        return None
    candidates = [dates.reviews_due, access_from + timedelta(MIN_DAYS_TO_REVIEW)]
    if pulled_in_on:
        candidates.append(pulled_in_on + timedelta(MIN_DAYS_AFTER_PULL_IN))
    return min(dates.deadline, max(candidates))


def zone(tz: str) -> tzinfo:
    """Parse a call-for-papers time zone: "AoE", "PT", "UTC", "UTC+8", "UTC-3:30"."""
    if tz == "AoE":
        return timezone(timedelta(hours=-12))
    if tz == "PT":
        return ZoneInfo("America/Los_Angeles")
    match = re.fullmatch(r"UTC(?:([+-])(\d{1,2})(?::([0-5]\d))?)?", tz)
    if not match:
        raise ValueError(f"Unknown time zone {tz!r}.")
    sign, hours, minutes = match.groups()
    offset = timedelta(hours=int(hours or 0), minutes=int(minutes or 0))
    if offset > timedelta(hours=14):
        raise ValueError(f"Unknown time zone {tz!r}.")
    return timezone(-offset if sign == "-" else offset)


def local_deadline(printed: datetime, tz: str) -> tuple[datetime, date]:
    """Cutoff in UTC, and the earlier of the printed day and the cutoff's Vietnamese day."""
    cutoff = printed.replace(tzinfo=zone(tz)).astimezone(UTC)
    return cutoff, min(printed.date(), cutoff.astimezone(VIETNAM).date())
