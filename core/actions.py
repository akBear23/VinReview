"""The only writer of business tables. Every function checks its actor before it writes.

Authorization runs before the transaction opens, because a rollback would erase the logged denial.
User mistakes raise ValidationError. Things the actor may not know about raise gate.NotFound.
"""

import hashlib
import os
import re
import secrets
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parseaddr

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.files.base import File
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from core import forms_engine, gate, schedule
from core.gate import Can, NotFound
from core.models import (
    Draft,
    Grant,
    Highlight,
    Lab,
    Paper,
    Participant,
    Person,
    Reply,
    Review,
    Topic,
    Venue,
    VenueForm,
)

ALIAS_LETTERS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz"
MAX_DAYS_AHEAD = 3 * 365
MAX_QUOTE = 5_000
MAX_RECTS = 300
MAX_TOPICS = 20
MAX_GIVE_QUOTA = 20


@dataclass(frozen=True)
class PaperInput:
    """With a venue, its deadline is used and `deadline` is ignored. Coauthors are "a@x" or "Name <a@x>"."""

    title: str
    abstract: str
    keywords: list[str]
    coauthors: list[str] = field(default_factory=list)
    venue_id: int | None = None
    deadline: date | None = None
    extra: Mapping = field(default_factory=dict)
    pdf: File | None = None


@dataclass(frozen=True)
class VenueInput:
    """Deadlines are the naive wall-clock times the call for papers prints, in `tz`."""

    series: str
    year: int
    full_name: str
    short_name: str
    printed_deadline: datetime
    tz: str
    venue_id: int | None = None
    printed_abstract_deadline: datetime | None = None
    area: str = ""
    website: str = ""
    contact: str = ""
    location: str = ""
    dates: str = ""
    submission_form_id: int | None = None
    hidden: bool = False
    locked: bool = True


@dataclass(frozen=True)
class HighlightInput:
    """`rects` are [x0, y0, x1, y1] boxes in PDF page units. Empty for a page note on a scanned PDF."""

    page: int
    rects: list[list[float]]
    quote: str
    body: str


@dataclass(frozen=True)
class ProfileInput:
    name: str
    lab_id: int | None
    topics: list[str]
    homepage: str = ""
    scholar: str = ""
    orcid: str = ""
    linkedin: str = ""


# People


def email_domain_allowed(email: str) -> bool:
    return email.rpartition("@")[2].lower() in settings.ALLOWED_EMAIL_DOMAINS


def sign_up(email: str) -> Person:
    """The person for this address, new or not. They choose a password from an emailed link."""
    return _person(email, needs_account=True)


def update_profile(actor: Person, profile: ProfileInput) -> None:
    with transaction.atomic():
        for name in ("name", "lab_id", "homepage", "scholar", "orcid", "linkedin"):
            setattr(actor, name, getattr(profile, name))
        if not actor.name.strip():
            raise ValidationError({"name": "Enter your name."})
        actor.full_clean(exclude=["password"])
        actor.save()
        actor.topics.set(_topics(profile.topics))


def _person(address: str, needs_account: bool = False) -> Person:
    name, email = parseaddr(address)
    email = email.lower()
    validate_email(email)
    if needs_account and not email_domain_allowed(email):
        domains = ", ".join(settings.ALLOWED_EMAIL_DOMAINS)
        raise ValidationError({"email": f"Use an email address at {domains}."})
    new = {"name": name[:200], "password": make_password(None)}
    return Person.objects.get_or_create(email=email, defaults=new)[0]


def _topics(names: Iterable[str]) -> list[Topic]:
    wanted = {" ".join(name.split()).casefold(): " ".join(name.split()) for name in names if name.strip()}
    if len(wanted) > MAX_TOPICS or any(len(name) > 80 for name in wanted.values()):
        raise ValidationError({"keywords": f"Use at most {MAX_TOPICS} keywords of at most 80 characters."})
    return [
        Topic.objects.get_or_create(name__iexact=name, defaults={"name": name})[0] for name in wanted.values()
    ]


# Papers


def register_paper(actor: Person, paper: PaperInput) -> int:
    lab = actor.lab
    if lab is None:
        raise ValidationError("Choose your lab in your profile first. Its schedule sets the dates.")
    venue = Venue.objects.get(pk=paper.venue_id) if paper.venue_id else None
    deadline = venue.deadline if venue else paper.deadline
    if deadline is None:
        raise ValidationError({"deadline": "Enter the deadline."})
    check_deadline(deadline)
    if not any(keyword.strip() for keyword in paper.keywords):
        raise ValidationError({"keywords": "Add at least one keyword."})
    submission_form = venue.submission_form if venue else None
    schema = submission_form.schema if submission_form else ()
    dates = schedule.propose(lab.base, deadline, timezone.localdate())
    with transaction.atomic():
        row = Paper(
            owner=actor,
            lab=lab,
            title=paper.title.strip(),
            abstract=paper.abstract.strip(),
            review_form=_review_form(venue.series if venue else ""),
            submission_form=submission_form,
            extra=forms_engine.clean(schema, paper.extra, require=False),
            venue=venue,
            venue_revision_seen=venue and venue.revision,
            deadline=dates.deadline,
            draft_due=dates.draft_due,
            reviews_due=dates.reviews_due,
            base_request=lab.base_request,
            base_draft=lab.base_draft,
            base_review=lab.base_review,
            give_back=actor.give_per_paper,
        )
        row.clean_fields(exclude={f.name for f in Paper._meta.fields} - {"title", "abstract"})
        row.save()
        row.topics.set(_topics(paper.keywords))
        _add_author(row, actor)
        _set_coauthors(row, paper.coauthors)
        if paper.pdf:
            _add_draft(row, paper.pdf, exclude=set())
    return row.id


def _review_form(series: str) -> VenueForm:
    forms = VenueForm.objects.filter(kind=VenueForm.Kind.REVIEW).order_by("-created_at", "-id")
    return (series and forms.filter(series=series).first()) or forms.filter(series="").latest("created_at")


def check_deadline(deadline: date) -> None:
    days_left = (deadline - timezone.localdate()).days
    if days_left < 0:
        raise ValidationError({"deadline": "This deadline has already passed."})
    if days_left > MAX_DAYS_AHEAD:
        raise ValidationError({"deadline": "This deadline is more than three years away. Check the year."})


def _lock_open(paper_id: int) -> Paper:
    """Serialize writers of one paper."""
    paper = Paper.objects.select_for_update().get(pk=paper_id)
    if paper.closed_at:
        raise ValidationError("This paper is closed.")
    return paper


def set_coauthors(actor: Person, paper_id: int, emails: list[str]) -> None:
    """Replace the coauthor list. The owner is always an author and need not be listed."""
    gate.authorize(actor, paper_id, Can.MANAGE, "set_coauthors")
    with transaction.atomic():
        _set_coauthors(_lock_open(paper_id), emails)


def _set_coauthors(paper: Paper, emails: list[str]) -> None:
    people = [_person(email) for email in emails]
    keep = {paper.owner_id, *(person.id for person in people)}
    paper.participants.filter(role=Participant.Role.AUTHOR).exclude(person__in=keep).delete()
    for person in people:
        if not paper.participants.filter(person=person, role=Participant.Role.AUTHOR).exists():
            _add_author(paper, person)


def _add_author(paper: Paper, person: Person) -> None:
    if paper.participants.filter(person=person).exists():
        raise ValidationError(
            {"coauthors": f"{person} was asked to review or read this paper and cannot be an author."}
        )
    now = timezone.now()
    paper.participants.create(
        person=person,
        role=Participant.Role.AUTHOR,
        invited_at=now,
        responded_at=now,
        accepted=True,
        alias=_new_alias(paper),
    )


def _new_alias(paper: Paper) -> str:
    taken = set(paper.participants.values_list("alias", flat=True))
    while (alias := "".join(secrets.choice(ALIAS_LETTERS) for _ in range(4))) in taken:
        pass
    return alias


def change_deadline(actor: Person, paper_id: int, deadline: date) -> schedule.Dates:
    """Also confirms the venue's current deadline as seen, whichever date the owner picks."""
    gate.authorize(actor, paper_id, Can.MANAGE, "change_deadline")
    with transaction.atomic():
        paper = _lock_open(paper_id)
        dates = _replanned(paper, deadline)
        if paper.venue:
            paper.venue_revision_seen = paper.venue.revision
        if dates != paper.dates:
            if deadline < paper.deadline:
                paper.pulled_in_on = timezone.localdate()
            paper.draft_due, paper.reviews_due, paper.deadline = dates.draft_due, dates.reviews_due, deadline
            paper.schedule_rev += 1
            paper.dates_changed_at = timezone.now()
        paper.save()
    return dates


def preview_deadline(actor: Person, paper_id: int, deadline: date) -> schedule.Dates:
    """What `change_deadline` would set, for the owner to confirm."""
    return _replanned(gate.authorize(actor, paper_id, Can.MANAGE, "change_deadline"), deadline)


def _replanned(paper: Paper, deadline: date) -> schedule.Dates:
    if deadline != paper.deadline:  # Keeping a date that has passed is how an owner confirms the venue's.
        check_deadline(deadline)
    submitted, active = paper.review_counts
    return schedule.replan(
        paper.base,
        paper.dates,
        deadline,
        timezone.localdate(),
        has_draft=paper.drafts.exists(),
        reviews_pending=submitted < active,
    )


def close_paper(actor: Person, paper_id: int) -> None:
    gate.authorize(actor, paper_id, Can.MANAGE, "close_paper")
    Paper.objects.filter(pk=paper_id, closed_at=None).update(closed_at=timezone.now())


# Invitations


def invite(actor: Person, paper_id: int, email: str, role: str) -> int:
    """The person can open drafts once they accept. An ended or declined invitation can be renewed."""
    gate.authorize(actor, paper_id, Can.MANAGE, "invite")
    if role not in (Participant.Role.REVIEWER, Participant.Role.VIEWER):
        raise ValidationError("Invite someone as a reviewer or a viewer.")
    with transaction.atomic():
        paper = _lock_open(paper_id)
        person = _person(email, needs_account=True)
        participant = paper.participants.filter(person=person).first()
        if participant is None:
            participant = Participant(paper=paper, person=person, alias=_new_alias(paper))
        elif participant.role == Participant.Role.AUTHOR:
            raise ValidationError({"email": f"{person} is an author of this paper."})
        elif participant.state in ("invited", "accepted"):
            raise ValidationError({"email": f"{person} is already invited."})
        participant.role = role
        participant.invited_at = timezone.now()
        participant.responded_at = participant.accepted = participant.ended_at = None
        participant.save()
    return participant.id


def respond(actor: Person, participant_id: int, accept: bool) -> str:
    """Answer an invitation, or withdraw after accepting it. Repeating the same answer changes nothing.

    Returns the state this leaves the actor in.
    """
    participant = _own_participation(actor, participant_id, "respond")
    with transaction.atomic():
        paper = _lock_open(participant.paper_id)
        participant.refresh_from_db()
        now = timezone.now()
        match participant.state, accept:
            case ("accepted", True) | ("declined" | "withdrawn", False):
                return participant.state
            case ("invited", _):
                participant.accepted, participant.responded_at = accept, now
            case ("accepted", False):
                participant.accepted, participant.responded_at, participant.ended_at = False, now, now
            case _:
                raise ValidationError("This invitation is no longer open.")
        participant.save()
        latest = paper.drafts.last()
        if accept and latest:
            _grant(latest, participant.person_id)
    return participant.state


def remove(actor: Person, participant_id: int) -> None:
    participant = Participant.objects.filter(pk=participant_id).first()
    if participant is None:
        raise NotFound
    gate.authorize(actor, participant.paper_id, Can.MANAGE, "remove")
    if participant.role == Participant.Role.AUTHOR:
        raise ValidationError("Change the author list instead.")
    with transaction.atomic():
        _lock_open(participant.paper_id)
        still_in = Participant.ACTIVE | Participant.PENDING
        Participant.objects.filter(still_in, pk=participant_id).update(ended_at=timezone.now())


def _own_participation(actor: Person, participant_id: int, action: str) -> Participant:
    participant = Participant.objects.filter(pk=participant_id).first()
    if participant is None:
        raise NotFound
    if participant.person_id != actor.id or participant.role == Participant.Role.AUTHOR:
        gate.deny(actor, participant.paper_id, action)
    return participant


# Drafts


def upload_draft(actor: Person, paper_id: int, file: File, exclude: set[int]) -> int:
    """Everyone taking part gets the new version except the person ids in `exclude`."""
    gate.authorize(actor, paper_id, Can.MANAGE, "upload_draft")
    with transaction.atomic():
        return _add_draft(_lock_open(paper_id), file, exclude).id


def _add_draft(paper: Paper, file: File, exclude: set[int]) -> Draft:
    path, sha256, size = _store_pdf(file)
    try:
        latest = paper.drafts.last()
        draft = paper.drafts.create(
            number=latest.number + 1 if latest else 1, path=path, sha256=sha256, size=size
        )
        readers = paper.participants.filter(Participant.ACTIVE).exclude(role=Participant.Role.AUTHOR)
        for person_id in readers.exclude(person__in=exclude).values_list("person_id", flat=True):
            _grant(draft, person_id)
    except BaseException:
        (settings.PDF_ROOT / path).unlink()
        raise
    return draft


def _store_pdf(file: File) -> tuple[str, str, int]:
    if file.size > settings.MAX_PDF_BYTES:
        raise ValidationError({"pdf": f"The PDF is larger than {settings.MAX_PDF_BYTES // 2**20} MB."})
    file.seek(0)
    if file.read(5) != b"%PDF-":
        raise ValidationError({"pdf": "This file is not a PDF."})
    file.seek(0)
    settings.PDF_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = f"{uuid.uuid4().hex}.pdf"
    digest = hashlib.sha256()
    descriptor = os.open(settings.PDF_ROOT / path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stored:
        for chunk in file.chunks():
            digest.update(chunk)
            stored.write(chunk)
    return path, digest.hexdigest(), file.size


def _grant(draft: Draft, person_id: int) -> None:
    Grant.objects.update_or_create(
        draft=draft, person_id=person_id, defaults={"granted_at": timezone.now(), "revoked_at": None}
    )


def set_access(actor: Person, draft_id: int, person_id: int, allowed: bool) -> None:
    draft = Draft.objects.filter(pk=draft_id).first()
    if draft is None:
        raise NotFound
    gate.authorize(actor, draft.paper_id, Can.MANAGE, "set_access")
    with transaction.atomic():
        paper = _lock_open(draft.paper_id)
        readers = paper.participants.filter(Participant.ACTIVE).exclude(role=Participant.Role.AUTHOR)
        if not readers.filter(person=person_id).exists():
            raise ValidationError("Only people who accepted an invitation can be given access.")
        live = Grant.objects.filter(draft=draft, person=person_id, revoked_at=None)
        if allowed and not live.exists():
            _grant(draft, person_id)
        elif not allowed:
            live.update(revoked_at=timezone.now())


# Reviews


def save_review(
    actor: Person, participant_id: int, answers: Mapping, submit: bool, signed: bool | None
) -> None:
    """Save unfinished answers, or submit once. `signed` counts only on submit and must then be chosen."""
    participant = _own_participation(actor, participant_id, "save_review")
    gate.authorize(actor, participant.paper_id, Can.WRITE_REVIEW, "save_review")
    if submit and signed is None:
        raise ValidationError({"signed": "Choose whether to show your name."})
    with transaction.atomic():
        paper = _lock_open(participant.paper_id)
        draft = paper.drafts.filter(grants__person=actor, grants__revoked_at=None).last()
        if draft is None:
            raise ValidationError("There is no draft for you to review yet.")
        review = _open_review(participant, draft)
        review.answers = forms_engine.clean(paper.review_form.schema, answers, require=submit)
        review.draft = draft
        review.updated_at = timezone.now()
        if submit:
            review.submitted_at, review.signed = review.updated_at, signed
        review.save()


def _require_still_in(participant: Participant) -> None:
    """Call it under the paper's lock: the owner may have removed this person since the access check."""
    participant.refresh_from_db()
    if participant.state != "accepted":
        raise ValidationError("You no longer take part in this paper.")


def _open_review(participant: Participant, draft: Draft) -> Review:
    """Call it under the paper's lock."""
    _require_still_in(participant)
    review, _ = Review.objects.get_or_create(participant=participant, defaults={"draft": draft})
    if review.submitted_at:
        raise ValidationError("You already submitted this review. Use a reply to add to it.")
    return review


def reveal_identity(actor: Person, participant_id: int) -> None:
    """Anonymous to named. There is no way back."""
    participant = _own_participation(actor, participant_id, "reveal_identity")
    gate.authorize(actor, participant.paper_id, Can.WRITE_REVIEW, "reveal_identity")
    Review.objects.filter(participant=participant, submitted_at__isnull=False).update(signed=True)


def add_reply(actor: Person, review_id: int, parent_id: int | None, body: str) -> int:
    review = Review.objects.select_related("participant").filter(pk=review_id).first()
    if review is None:
        raise NotFound
    paper = gate.authorize(actor, review.participant.paper_id, Can.REPLY, "add_reply")
    if paper.actor_role == gate.Role.REVIEWER:
        may_reply = review.participant.person_id == actor.id
    else:
        may_reply = review.submitted_at is not None
    if not may_reply:
        gate.deny(actor, paper.id, "add_reply")
    if review.submitted_at is None:
        raise ValidationError("Submit your review before replying.")
    _require_text(body, "body")
    with transaction.atomic():
        _lock_open(paper.id)
        if paper.actor_role == gate.Role.REVIEWER:
            _require_still_in(review.participant)
        if parent_id is not None and not review.replies.filter(pk=parent_id).exists():
            raise ValidationError("That reply is not part of this discussion.")
        return Reply.objects.create(review=review, parent_id=parent_id, author=actor, body=body.strip()).id


def add_highlight(actor: Person, draft_id: int, highlight: HighlightInput) -> int:
    draft = gate.authorize_draft(actor, draft_id, "add_highlight")
    gate.authorize(actor, draft.paper_id, Can.WRITE_REVIEW, "add_highlight")
    _check_highlight(highlight)
    with transaction.atomic():
        _lock_open(draft.paper_id)
        participant = Participant.objects.get(paper=draft.paper_id, person=actor)
        _open_review(participant, draft)
        return Highlight.objects.create(
            participant=participant,
            draft=draft,
            page=highlight.page,
            rects=highlight.rects,
            quote=highlight.quote,
            body=highlight.body.strip(),
        ).id


def _check_highlight(highlight: HighlightInput) -> None:
    def is_box(rect) -> bool:
        return (
            isinstance(rect, list)
            and len(rect) == 4
            and all(type(x) in (int, float) and abs(x) < 1e5 for x in rect)
        )

    if type(highlight.page) is not int or not 1 <= highlight.page <= 10_000:
        raise ValidationError("Bad page number.")
    if not isinstance(highlight.rects, list) or len(highlight.rects) > MAX_RECTS:
        raise ValidationError("The selection is too large.")
    if not all(is_box(rect) for rect in highlight.rects):
        raise ValidationError("Bad selection coordinates.")
    if not _is_storable(highlight.quote) or len(highlight.quote) > MAX_QUOTE:
        raise ValidationError("The selected text is too long or not readable.")
    if not highlight.rects or highlight.body != "":
        _require_text(highlight.body, "body")


def _is_storable(text) -> bool:
    """PostgreSQL refuses NUL, and half of a surrogate pair cannot be encoded."""
    return isinstance(text, str) and not re.search("[\0\ud800-\udfff]", text)


def _require_text(text, name: str) -> None:
    if not _is_storable(text) or not text.strip():
        raise ValidationError({name: "Write something first."})
    if len(text) > forms_engine.MAX_LENGTH:
        raise ValidationError({name: f"Use at most {forms_engine.MAX_LENGTH} characters."})


def delete_highlight(actor: Person, highlight_id: int) -> None:
    highlight = Highlight.objects.select_related("participant").filter(pk=highlight_id).first()
    if highlight is None:
        raise NotFound
    participant = _own_participation(actor, highlight.participant_id, "delete_highlight")
    gate.authorize(actor, participant.paper_id, Can.WRITE_REVIEW, "delete_highlight")
    with transaction.atomic():
        _lock_open(participant.paper_id)
        _open_review(participant, highlight.draft)
        highlight.delete()


# Labs and venues


def set_give_quota(lead: Person, person_id: int, n: int) -> None:
    if not 0 <= n <= MAX_GIVE_QUOTA:
        raise ValidationError(f"Choose a number from 0 to {MAX_GIVE_QUOTA}.")
    if not Person.objects.filter(pk=person_id, lab__lead=lead).update(give_per_paper=n):
        raise NotFound


def set_lab_base(lead: Person, lab_id: int, base: schedule.Base) -> None:
    """Papers already registered keep the schedule they were given."""
    changed = Lab.objects.filter(pk=lab_id, lead=lead).update(
        base_request=base.request, base_draft=base.draft, base_review=base.review
    )
    if not changed:
        raise NotFound


def save_venue(admin: Person, venue: VenueInput) -> int:
    """Add or edit a venue by hand. A locked venue is left alone by the daily sync."""
    if not admin.is_admin:
        raise NotFound
    try:
        cutoff, deadline = schedule.local_deadline(venue.printed_deadline, venue.tz)
    except ValueError as error:
        raise ValidationError({"tz": str(error)}) from error
    abstract = venue.printed_abstract_deadline
    with transaction.atomic():
        if venue.venue_id:
            row = Venue.objects.select_for_update().get(pk=venue.venue_id)
            row.revision += row.deadline != deadline
        else:
            row = Venue(source=Venue.Source.MANUAL, external_id=uuid.uuid4().hex)
        for name in (
            "series", "year", "full_name", "short_name", "tz", "area", "website", "contact",
            "location", "dates", "submission_form_id", "hidden", "locked",
        ):  # fmt: skip
            setattr(row, name, getattr(venue, name))
        row.cutoff_utc, row.deadline = cutoff, deadline
        row.abstract_cutoff_utc = abstract and schedule.local_deadline(abstract, venue.tz)[0]
        row.full_clean()
        row.save()
    return row.id
