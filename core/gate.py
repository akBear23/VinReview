"""The only place that decides who sees what, and the only writer of access_log.

`_papers` says which role an actor has on a paper. `RULES` says what each role may do. A paper the
actor has no role on raises NotFound, the same as a paper that does not exist.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Flag, StrEnum, auto
from typing import BinaryIO, NoReturn

from django.conf import settings
from django.db.models import Case, CharField, Exists, OuterRef, Q, QuerySet, Value, When
from django.http import Http404

from core import forms_engine, schedule
from core.models import AccessLog, Draft, Grant, Paper, Participant, Person, Review, load_people
from core.obligations import is_late


class NotFound(Http404):
    """No such thing, or none this actor may know about."""


class Role(StrEnum):
    OWNER = "owner"
    COAUTHOR = "coauthor"
    REVIEWER = "reviewer"
    VIEWER = "viewer"
    INVITED = "invited"
    LAB_LEAD = "lab_lead"


class Can(Flag):
    MANAGE = auto()
    READ_BRIEF = auto()
    OPEN_ALL_DRAFTS = auto()
    OPEN_GRANTED_DRAFTS = auto()
    READ_SUBMITTED_REVIEWS = auto()
    READ_OWN_REVIEW = auto()
    WRITE_REVIEW = auto()
    REPLY = auto()
    SEE_PEOPLE = auto()
    SEE_LOG = auto()
    SEE_REVIEW_TOTALS = auto()
    SEE_LATE_REVIEWERS = auto()


_AUTHOR = (
    Can.READ_BRIEF
    | Can.OPEN_ALL_DRAFTS
    | Can.READ_SUBMITTED_REVIEWS
    | Can.REPLY
    | Can.SEE_LOG
    | Can.SEE_REVIEW_TOTALS
)
RULES: dict[Role, Can] = {
    Role.OWNER: _AUTHOR | Can.MANAGE | Can.SEE_PEOPLE,
    Role.COAUTHOR: _AUTHOR,
    Role.REVIEWER: (
        Can.READ_BRIEF | Can.OPEN_GRANTED_DRAFTS | Can.READ_OWN_REVIEW | Can.WRITE_REVIEW | Can.REPLY
    ),
    Role.VIEWER: Can.READ_BRIEF | Can.OPEN_GRANTED_DRAFTS,
    Role.INVITED: Can.READ_BRIEF,
    Role.LAB_LEAD: Can.SEE_REVIEW_TOTALS | Can.SEE_LATE_REVIEWERS,
}


@dataclass(frozen=True)
class PaperHeader:
    """What every role may see, lab leads included. Safe for lists, search and activity."""

    id: int
    role: Role
    title: str
    venue_id: int | None
    venue_name: str
    dates: schedule.Dates
    registered_at: datetime
    closed_at: datetime | None


@dataclass(frozen=True)
class DraftLine:
    id: int
    number: int
    uploaded_at: datetime


@dataclass(frozen=True)
class HighlightView:
    id: int
    draft_id: int
    draft_number: int
    page: int
    rects: list[list[float]]
    quote: str
    body: str


@dataclass(frozen=True)
class ReplyView:
    id: int
    parent_id: int | None
    by: str
    mine: bool
    body: str
    created_at: datetime


@dataclass(frozen=True)
class ReviewView:
    """`signed` and `raw_answers` are filled only when `mine`. Never add a participant or person id here."""

    id: int
    by: str
    mine: bool
    draft_number: int
    submitted_at: datetime | None
    answers: tuple[forms_engine.Answer, ...]
    scores: dict[str, int]
    highlights: tuple[HighlightView, ...]
    replies: tuple[ReplyView, ...]
    signed: bool | None = None
    raw_answers: dict = field(default_factory=dict)


@dataclass(frozen=True)
class PersonRow:
    participant_id: int
    person_id: int
    name: str
    email: str
    role: str
    state: str
    open_draft_ids: frozenset[int]


@dataclass(frozen=True)
class LogRow:
    at: datetime
    name: str
    draft_number: int | None
    allowed: bool


@dataclass(frozen=True)
class LateReviewer:
    name: str
    due: date


@dataclass(frozen=True)
class PaperView(PaperHeader):
    """One paper, already filtered for the actor. Parts the actor may not see are empty or None."""

    compressed: bool
    can_manage: bool
    can_reply: bool
    participant_id: int | None = None
    invited_to_review: bool = False
    my_review_due: date | None = None
    authors: tuple[str, ...] = ()
    author_emails: tuple[str, ...] = ()
    abstract: str = ""
    keywords: tuple[str, ...] = ()
    extra: tuple[forms_engine.Answer, ...] = ()
    drafts: tuple[DraftLine, ...] = ()
    review_fields: tuple[forms_engine.Field, ...] = ()
    reviews: tuple[ReviewView, ...] = ()
    reviews_submitted: int | None = None
    reviews_expected: int | None = None
    people: tuple[PersonRow, ...] = ()
    access_log: tuple[LogRow, ...] = ()
    late_reviewers: tuple[LateReviewer, ...] = ()
    venue_deadline: date | None = None
    new_venue_deadline: date | None = None


def _papers(actor: Person) -> QuerySet[Paper]:
    def takes_part(state: Q, *roles: str) -> Exists:
        return Exists(Participant.objects.filter(state, paper=OuterRef("pk"), person=actor, role__in=roles))

    is_open = Q(closed_at=None)
    author, reviewer, viewer = Participant.Role.AUTHOR, Participant.Role.REVIEWER, Participant.Role.VIEWER
    role = Case(
        When(owner=actor, then=Value(Role.OWNER)),
        When(takes_part(Participant.ACTIVE, author), then=Value(Role.COAUTHOR)),
        When(is_open & Q(takes_part(Participant.ACTIVE, reviewer)), then=Value(Role.REVIEWER)),
        When(is_open & Q(takes_part(Participant.ACTIVE, viewer)), then=Value(Role.VIEWER)),
        When(is_open & Q(takes_part(Participant.PENDING, reviewer, viewer)), then=Value(Role.INVITED)),
        When(lab__lead=actor, then=Value(Role.LAB_LEAD)),
        default=None,
        output_field=CharField(),
    )
    return Paper.objects.annotate(actor_role=role).exclude(actor_role=None).select_related("venue")


def _header(paper) -> dict:
    return {
        "id": paper.id,
        "role": Role(paper.actor_role),
        "title": paper.title,
        "venue_id": paper.venue_id,
        "venue_name": paper.venue.short_name if paper.venue else "Other venue",
        "dates": paper.dates,
        "registered_at": paper.registered_at,
        "closed_at": paper.closed_at,
    }


def visible_papers(actor: Person) -> list[PaperHeader]:
    """Every paper the actor has a role on, newest first."""
    return [PaperHeader(**_header(paper)) for paper in _papers(actor).order_by("-registered_at", "-id")]


def role_on(actor: Person, paper_id: int) -> Role | None:
    return _papers(actor).filter(pk=paper_id).values_list("actor_role", flat=True).first()


def deny(
    actor: Person, paper_id: int, action: str, draft_id: int | None = None, ip: str | None = None
) -> NoReturn:
    _log(actor, paper_id, action, False, draft_id, ip)
    raise NotFound


def _log(actor, paper_id, action, allowed, draft_id=None, ip=None):
    AccessLog.objects.create(
        actor=actor, paper_id=paper_id, action=action, allowed=allowed, draft_id=draft_id, ip=ip
    )


def authorize(actor: Person, paper_id: int, can: Can, action: str, ip: str | None = None) -> Paper:
    """The paper, if the actor may do `can`. Call it outside a transaction: a rollback erases the denial."""
    paper = _papers(actor).filter(pk=paper_id).first()
    if paper and can in RULES[paper.actor_role]:
        return paper
    if not Paper.objects.filter(pk=paper_id).exists():
        raise NotFound
    deny(actor, paper_id, action, ip=ip)


def authorize_draft(actor: Person, draft_id: int, action: str, ip: str | None = None) -> Draft:
    """The draft, if the actor may open it. Same rule about transactions as `authorize`."""
    draft = Draft.objects.filter(pk=draft_id).first()
    if draft is None:
        raise NotFound
    role = role_on(actor, draft.paper_id)
    if role is None or not open_drafts(actor, {draft.paper_id: role}).filter(pk=draft_id).exists():
        deny(actor, draft.paper_id, action, draft_id, ip)
    return draft


def open_drafts(actor: Person, roles: Mapping[int, Role]) -> QuerySet[Draft]:
    """The drafts the actor may open, oldest first. `roles` maps paper ids to the actor's role on each."""
    every, granted = (
        Q(paper__in=[paper_id for paper_id, role in roles.items() if can in RULES[role]])
        for can in (Can.OPEN_ALL_DRAFTS, Can.OPEN_GRANTED_DRAFTS)
    )
    grant = Exists(Grant.objects.filter(draft=OuterRef("pk"), person=actor, revoked_at=None))
    return Draft.objects.filter(every | granted & Q(grant)).order_by("number")


def latest_drafts(actor: Person, papers: Iterable[PaperHeader]) -> dict[int, int]:
    """By paper id, the id of the newest draft the actor may open there."""
    drafts = open_drafts(actor, {paper.id: paper.role for paper in papers})
    return dict(drafts.values_list("paper_id", "id"))


def open_pdf(actor: Person, draft_id: int, ip: str | None) -> BinaryIO:
    draft = authorize_draft(actor, draft_id, "open_pdf", ip)
    _log(actor, draft.paper_id, "open_pdf", True, draft_id, ip)
    return (settings.PDF_ROOT / draft.path).open("rb")


def view_draft(actor: Person, draft_id: int, ip: str | None) -> tuple[PaperView, DraftLine]:
    draft = authorize_draft(actor, draft_id, "view_draft", ip)
    view = view_paper(actor, draft.paper_id, ip)
    return view, _draft_line(draft)


def _draft_line(draft: Draft) -> DraftLine:
    return DraftLine(draft.id, draft.number, draft.uploaded_at)


def view_paper(actor: Person, paper_id: int, ip: str | None, *, discussion: bool = True) -> PaperView:
    """Pass `discussion=False` on pages that show no review text, so the log records real reads only."""
    paper = authorize(actor, paper_id, Can(0), "view_paper", ip)
    load_people([paper])
    return _view(paper, actor, ip, discussion)


def lab_papers(actor: Person) -> list[PaperView]:
    """Every paper the actor sees only as its lab's lead, in the same few queries for any number."""
    papers = load_people(_papers(actor).filter(actor_role=Role.LAB_LEAD))
    return [_view(paper, actor, None, discussion=False) for paper in papers]


def _view(paper, actor: Person, ip: str | None, discussion: bool) -> PaperView:
    """Expects `load_people`. A lab lead's view adds no query, because `lab_papers` builds hundreds."""
    rules, people = RULES[paper.actor_role], paper.participants.all()
    authors = [p for p in people if p.role == Participant.Role.AUTHOR]
    parts = _header(paper) | {
        "compressed": schedule.is_compressed(paper.base, paper.dates),
        "can_manage": Can.MANAGE in rules and paper.closed_at is None,
        "can_reply": Can.REPLY in rules and paper.closed_at is None,
    }
    if rules & (Can.OPEN_ALL_DRAFTS | Can.OPEN_GRANTED_DRAFTS):
        drafts = open_drafts(actor, {paper.id: paper.actor_role})
        parts["drafts"] = tuple(_draft_line(draft) for draft in drafts)
    if Can.READ_BRIEF in rules:
        form = paper.submission_form
        parts |= {
            "authors": tuple(str(author.person) for author in authors),
            "abstract": paper.abstract,
            "keywords": tuple(topic.name for topic in paper.topics.all()),
            "extra": forms_engine.display(form.schema, paper.extra) if form else (),
        }
    if paper.actor_role in (Role.REVIEWER, Role.VIEWER, Role.INVITED):
        me = next(p for p in people if p.person_id == actor.id)
        parts |= {"participant_id": me.id, "invited_to_review": me.role == Participant.Role.REVIEWER}
        if Can.WRITE_REVIEW in rules:
            parts |= {"my_review_due": me.review_due, "review_fields": paper.review_form.schema}
    if Can.SEE_REVIEW_TOTALS in rules:
        submitted, active = paper.review_counts
        parts |= {"reviews_submitted": submitted, "reviews_expected": max(submitted, active)}
    if Can.MANAGE in rules:
        parts["author_emails"] = tuple(author.person.email for author in authors)
        if paper.venue:
            parts |= {"venue_deadline": paper.venue.deadline, "new_venue_deadline": paper.new_venue_deadline}
    if Can.SEE_PEOPLE in rules:
        parts["people"] = _people(paper)
    if Can.SEE_LOG in rules:
        parts["access_log"] = _author_log(paper)
    if Can.SEE_LATE_REVIEWERS in rules:
        parts["late_reviewers"] = _late_reviewers(paper, actor)
    if discussion:
        parts["reviews"] = _reviews(paper, actor, rules)
        if parts["reviews"]:
            _log(actor, paper.id, "read_reviews", True, ip=ip)
    return PaperView(**parts)


def _reviews(paper, actor: Person, rules: Can) -> tuple[ReviewView, ...]:
    reviews = Review.objects.filter(participant__paper=paper)
    if Can.READ_SUBMITTED_REVIEWS in rules:
        reviews = reviews.exclude(submitted_at=None)
    elif Can.READ_OWN_REVIEW in rules:
        reviews = reviews.filter(participant__person=actor)
    else:
        return ()
    schema = paper.review_form.schema
    return tuple(
        _review(review, schema, paper, actor)
        for review in reviews.select_related("participant__person", "draft")
        .prefetch_related("replies", "participant__highlights__draft")
        .order_by("submitted_at")
    )


def _review(review, schema, paper, actor) -> ReviewView:
    participant = review.participant
    by = sign(participant, actor, paper.actor_role)
    mine = participant.person_id == actor.id
    return ReviewView(
        id=review.id,
        by=by,
        mine=mine,
        draft_number=review.draft.number,
        submitted_at=review.submitted_at,
        answers=forms_engine.display(schema, review.answers),
        scores=forms_engine.scores(schema, review.answers),
        highlights=tuple(
            HighlightView(h.id, h.draft_id, h.draft.number, h.page, h.rects, h.quote, h.body)
            for h in participant.highlights.all()
        ),
        replies=tuple(
            ReplyView(
                id=reply.id,
                parent_id=reply.parent_id,
                by=by if reply.author_id == participant.person_id else "Authors",
                mine=reply.author_id == actor.id,
                body=reply.body,
                created_at=reply.created_at,
            )
            for reply in review.replies.all()
        ),
        **({"signed": review.signed, "raw_answers": review.answers} if mine else {}),
    )


def signature(participant_id: int, viewer: Person) -> str:
    """How `viewer` may see this reviewer named, on any page or email. Nothing else builds that text.

    It hides whose review something is. Whom an author invited is not secret, so invitation status uses
    the person's name, and no text may show that name next to this signature.
    """
    participant = Participant.objects.select_related("person", "review").get(pk=participant_id)
    return sign(participant, viewer, role_on(viewer, participant.paper_id))


def sign(participant: Participant, viewer: Person, role: Role | None) -> str:
    """`signature` for lists that already loaded the participant and the viewer's role on that paper.

    Lab leads learn who still owes a review, but not who wrote one: a lead can be an author at another
    time, and would then recognize the alias.
    """
    if participant.submitted_at:
        named = participant.review.signed and role in (Role.OWNER, Role.COAUTHOR)
    else:
        named = role == Role.LAB_LEAD
    if named or participant.person_id == viewer.id:
        return str(participant.person)
    return f"Reviewer {participant.alias}"


def _people(paper) -> tuple[PersonRow, ...]:
    granted: dict[int, set[int]] = {}
    for person_id, draft_id in Grant.objects.filter(draft__paper=paper, revoked_at=None).values_list(
        "person_id", "draft_id"
    ):
        granted.setdefault(person_id, set()).add(draft_id)
    return tuple(
        PersonRow(
            participant_id=p.id,
            person_id=p.person_id,
            name=str(p.person),
            email=p.person.email,
            role=p.role,
            state=p.state,
            open_draft_ids=frozenset(granted.get(p.person_id, ()) if p.state == "accepted" else ()),
        )
        for p in paper.participants.all()
        if p.role != Participant.Role.AUTHOR
    )


def _author_log(paper) -> tuple[LogRow, ...]:
    """PDF opens and denials. Review reads stay admin-only: their times would hint at who replied."""
    rows = AccessLog.objects.filter(Q(action="open_pdf") | Q(allowed=False), paper=paper)
    return tuple(
        LogRow(row.at, str(row.actor), row.draft and row.draft.number, row.allowed)
        for row in rows.select_related("actor", "draft")
    )


def _late_reviewers(paper, actor: Person) -> tuple[LateReviewer, ...]:
    return tuple(
        LateReviewer(sign(participant, actor, paper.actor_role), participant.review_due)
        for participant in paper.participants.all()
        if participant.role == Participant.Role.REVIEWER
        and is_late(participant.review_due, participant.submitted_at)
    )
