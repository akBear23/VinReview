"""Who owes what by when, derived from stored facts. The Tasks page and email reminders share it."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from django.db.models import Q
from django.utils import timezone

from core.models import Paper, Participant, load_people

MIN_REVIEWERS = 2
MIN_DAYS_TO_ANSWER = 3


class Kind(StrEnum):
    ANSWER = "answer"
    FIND_REVIEWERS = "find_reviewers"
    UPLOAD = "upload"
    REVIEW = "review"
    SUBMIT = "submit"


@dataclass(frozen=True)
class Obligation:
    """`since` is the day the person could first act on it."""

    kind: Kind
    person_id: int
    paper_id: int
    due: date
    done_at: datetime | None
    since: date


def is_late(due: date | None, done_at: datetime | None = None) -> bool:
    return due is not None and done_at is None and due < timezone.localdate()


def obligations(today: date, person_id: int) -> list[Obligation]:
    """One person's finished and unfinished duties.

    A person can owe something on a paper they no longer see, so check gate before showing one.
    """
    involved = Participant.objects.filter(person=person_id).values("paper")
    papers = Paper.objects.filter(Q(owner=person_id) | Q(pk__in=involved)).prefetch_related("drafts")
    return [
        duty for paper in load_people(papers) for duty in duties(paper, today) if duty.person_id == person_id
    ]


def duties(paper: Paper, today: date) -> list[Obligation]:
    """What everybody on this paper owes or owed.

    Closing a paper cancels what was unfinished. After the deadline only reviews and the submission still
    matter.
    """
    return [duty for duty in _duties(paper) if duty.done_at or _still_matters(duty, paper, today)]


def _still_matters(duty: Obligation, paper: Paper, today: date) -> bool:
    return paper.closed_at is None and (today <= paper.deadline or duty.kind in (Kind.REVIEW, Kind.SUBMIT))


def _duties(paper: Paper) -> Iterator[Obligation]:
    registered, dates = timezone.localdate(paper.registered_at), paper.dates
    guests = [p for p in paper.participants.all() if p.role != Participant.Role.AUTHOR]

    def owner_owes(kind: Kind, due: date, done_at: datetime | None) -> Obligation:
        return Obligation(kind, paper.owner_id, paper.id, due, done_at, registered)

    invitations = sorted(
        p.invited_at
        for p in guests
        if p.role == Participant.Role.REVIEWER and p.state in ("invited", "accepted")
    )
    yield owner_owes(
        Kind.FIND_REVIEWERS,
        max(registered, dates.deadline - timedelta(paper.base_request)),
        invitations[MIN_REVIEWERS - 1] if len(invitations) >= MIN_REVIEWERS else None,
    )
    yield owner_owes(Kind.UPLOAD, dates.draft_due, next((d.uploaded_at for d in paper.drafts.all()), None))
    yield owner_owes(Kind.SUBMIT, dates.deadline, paper.closed_at)

    for guest in guests:
        if guest.ended_at:
            continue
        invited = timezone.localdate(guest.invited_at)
        answer_due = min(dates.deadline, max(dates.draft_due, invited + timedelta(MIN_DAYS_TO_ANSWER)))
        yield Obligation(Kind.ANSWER, guest.person_id, paper.id, answer_due, guest.responded_at, invited)
        if guest.role != Participant.Role.REVIEWER or not guest.accepted:
            continue
        due, submitted_at = guest.review_due, guest.submitted_at
        if due or submitted_at:
            yield Obligation(
                Kind.REVIEW,
                guest.person_id,
                paper.id,
                due or dates.reviews_due,
                submitted_at,
                guest.access_from or timezone.localdate(guest.responded_at),
            )
