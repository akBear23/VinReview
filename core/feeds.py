"""Read-only lists filtered through gate."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from django.db.models import Q, QuerySet, prefetch_related_objects
from django.utils import timezone

from core import gate
from core.gate import RULES, Can, PaperHeader, Role
from core.models import Draft, Paper, Participant, Person, Venue, load_people

MIN_QUERY = 2
MAX_QUERY = 200
MAX_RESULTS = 20


@dataclass(frozen=True)
class Event:
    """`who` comes from gate.signature or the actor's own name. Never put review text in `text`."""

    at: datetime
    who: str
    text: str
    paper_id: int
    paper_title: str


@dataclass(frozen=True)
class SearchResults:
    venues: list[Venue]
    people: list[Person]
    papers: list[PaperHeader]


def activity(actor: Person, venue_id: int | None = None) -> list[Event]:
    """What happened on the papers the actor has a role on, at one venue if given, newest first."""
    # ponytail: builds every event, then the page shows 50. Fine for a lab, not for thousands of papers.
    headers = [paper for paper in gate.visible_papers(actor) if venue_id in (None, paper.venue_id)]
    roles = {header.id: header.role for header in headers}
    papers = load_people(Paper.objects.filter(pk__in=roles).select_related("owner"))
    prefetch_related_objects(papers, "participants__review__replies")
    drafts = defaultdict(list)
    for draft in gate.open_drafts(actor, roles):
        drafts[draft.paper_id].append(draft)
    events = [
        Event(at, who, text, paper.id, paper.title)
        for paper in papers
        for at, who, text in _events(paper, drafts[paper.id], roles[paper.id], actor)
    ]
    return sorted(events, key=lambda event: event.at, reverse=True)


def _events(
    paper: Paper, drafts: list[Draft], role: Role, actor: Person
) -> Iterator[tuple[datetime, str, str]]:
    can = RULES[role]
    # Lab leads see neither the authors nor the drafts.
    owner = "You" if role == Role.OWNER else str(paper.owner) if Can.READ_BRIEF in can else "An author"
    yield paper.registered_at, owner, "registered a paper"
    if paper.closed_at:
        yield paper.closed_at, owner, "closed a paper"
    for draft in drafts:
        yield draft.uploaded_at, owner, f"uploaded draft v{draft.number}"
    yield from _invitations(paper, can, actor, owner)
    yield from _reviews(paper, role, actor)


def _invitations(paper: Paper, can: Can, actor: Person, owner: str):
    """The actor's own invitation, or for the owner everyone's.

    The owner is not told names here: see the note on invitation news in mail/outbox.py.
    """
    for guest in paper.participants.all():
        mine = guest.person_id == actor.id
        if guest.role == Participant.Role.AUTHOR or not (mine or Can.SEE_PEOPLE in can):
            continue
        label = "reviewer" if guest.role == Participant.Role.REVIEWER else "reader"
        yield guest.invited_at, owner, f"invited {'you as ' if mine else ''}a {label}"
        if guest.responded_at:
            who = "You" if mine else f"A {label} you invited"
            answer = "accepted an invitation" if guest.accepted else "declined an invitation"
            yield guest.responded_at, who, "withdrew" if guest.state == "withdrawn" else answer
        if guest.state == "removed":
            yield guest.ended_at, owner, f"removed a {label}"


def _reviews(paper: Paper, role: Role, actor: Person):
    can = RULES[role]
    for reviewer in paper.participants.all():
        mine = reviewer.person_id == actor.id
        if not reviewer.submitted_at or not (
            mine or can & (Can.READ_SUBMITTED_REVIEWS | Can.SEE_LATE_REVIEWERS)
        ):
            continue
        by = "You" if mine else gate.sign(reviewer, actor, role)
        yield reviewer.submitted_at, by, "submitted a review"
        if Can.REPLY not in can:
            continue
        for reply in reviewer.review.replies.all():
            author = by if reply.author_id == reviewer.person_id else "The authors"
            yield reply.created_at, "You" if reply.author_id == actor.id else author, "replied to a review"


def find_venues(q: str) -> QuerySet[Venue]:
    return _matching(
        Venue.objects.filter(hidden=False),
        q,
        "short_name__icontains",
        "full_name__icontains",
        "series__icontains",
    )


def find_people(q: str) -> QuerySet[Person]:
    people = Person.objects.listed().select_related("lab").order_by("name", "email")
    return _matching(people, q, "name__icontains", "email__istartswith")


def _matching(rows: QuerySet, q: str, *lookups: str) -> QuerySet:
    """The rows where every word of `q` is found by one of the lookups."""
    for word in q[:MAX_QUERY].split():
        rows = rows.filter(Q(*[(lookup, word) for lookup in lookups], _connector=Q.OR))
    return rows


def takes_papers() -> Q:
    """Venues a paper can still be registered for. `deadline` can be a day before the exact cutoff."""
    return Q(cutoff_utc__gt=timezone.now(), deadline__gte=timezone.localdate())


def search(actor: Person, q: str) -> SearchResults:
    """Every word must match. Papers are only those the actor has a role on."""
    words = q[:MAX_QUERY].casefold().split()
    if len("".join(words)) < MIN_QUERY:
        return SearchResults([], [], [])
    venues, is_open = find_venues(q), takes_papers()
    papers = [p for p in gate.visible_papers(actor) if all(word in p.title.casefold() for word in words)]
    return SearchResults(
        venues=[
            *venues.filter(is_open).order_by("cutoff_utc", "short_name")[:MAX_RESULTS],
            *venues.exclude(is_open).order_by("-cutoff_utc", "short_name")[:MAX_RESULTS],
        ][:MAX_RESULTS],
        people=list(find_people(q)[:MAX_RESULTS]),
        papers=papers[:MAX_RESULTS],
    )
