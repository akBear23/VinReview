"""Reviewer suggestions by topic and current load. Read only."""

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass

from django.db.models import Exists, OuterRef, Sum
from django.utils import timezone

from core.models import Paper, Participant, Person, Review

REVIEWER = Participant.Role.REVIEWER


@dataclass(frozen=True)
class Suggestion:
    person: Person
    shared_topics: tuple[str, ...]
    load: int


def suggest(paper_id: int, limit: int = 10) -> list[Suggestion]:
    """People who share a topic with the paper: most shared topics first, then the least loaded.

    Nothing that moves when somebody submits a review may count here, or authors could watch the order.
    Anyone already named on the paper is left out, whatever their role or answer.
    """
    paper = Paper.objects.get(pk=paper_id)
    wanted = set(paper.topics.values_list("name", flat=True))
    people = (
        Person.objects.listed()
        .filter(topics__name__in=wanted)
        .exclude(participations__paper=paper)
        .select_related("lab")
        .prefetch_related("topics")
        .distinct()
    )
    loads = _loads([person.id for person in people])
    ranked = sorted(
        (
            Suggestion(
                person, tuple(t.name for t in person.topics.all() if t.name in wanted), loads[person.id]
            )
            for person in people
        ),
        key=lambda s: (-len(s.shared_topics), s.load, str(s.person)),
    )
    return ranked[:limit]


def _loads(person_ids: Collection[int]) -> Counter:
    """Promised reviews that are not yet due. Submitting one early does not lower it: that would tell."""
    promised = Participant.objects.filter(
        Participant.ACTIVE,
        person__in=person_ids,
        role=REVIEWER,
        paper__closed_at=None,
        paper__reviews_due__gte=timezone.localdate(),
    )
    return Counter(promised.values_list("person_id", flat=True))


def balance(person_id: int) -> int:
    """Reviews given minus reviews owed. Show it only to that person: it moves when they submit one.

    A paper owes its `give_back` once somebody has agreed to review it.
    """
    given = Review.objects.filter(participant__person=person_id, submitted_at__isnull=False).count()
    has_reviewer = Exists(Participant.objects.filter(paper=OuterRef("pk"), role=REVIEWER, accepted=True))
    owing = Paper.objects.filter(has_reviewer, owner=person_id)
    return given - owing.aggregate(owed=Sum("give_back", default=0))["owed"]
