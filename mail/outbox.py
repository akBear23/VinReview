"""Every business email goes through plan() and tick(). Only this package writes email_log.

plan() derives from stored facts every email anyone should have received by now. tick() sends those that
email_log does not list yet. Nothing has to be cancelled: an email whose reason is gone is not planned.
"""

import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from smtplib import SMTPDataError, SMTPRecipientsRefused

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db import connection
from django.db.models import Q, prefetch_related_objects
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone
from django.utils.dateformat import format as format_date

from core import gate
from core.actions import email_domain_allowed
from core.models import EmailLog, Grant, Paper, Participant, Person, TickRun, load_people
from core.obligations import Kind, duties

log = logging.getLogger(__name__)

SEND_REMINDERS_FROM_HOUR = 8
REMIND_BEFORE = {
    Kind.FIND_REVIEWERS: ("find_reviewers", 3),
    Kind.ANSWER: ("invite_reminder", 2),
    Kind.UPLOAD: ("draft_soon", 2),
    Kind.REVIEW: ("review_soon", 2),
    Kind.SUBMIT: ("submit_soon", 2),
}
REMIND_AFTER = {Kind.UPLOAD: ("draft_late", 2), Kind.REVIEW: ("review_late", 1)}

MAX_ATTEMPTS = 8
FIRST_RETRY_AFTER = timedelta(minutes=15)
FORGET_CLOSED_PAPERS_AFTER = timedelta(days=30)
KEEP_TICK_RUNS_FOR = timedelta(days=1)
TICK_LOCK = 7_406_841
# This one message was refused. Any other OSError (smtplib's errors are OSErrors) means the server is down
# or misconfigured, which says nothing about the message.
MESSAGE_REFUSED = (SMTPRecipientsRefused, SMTPDataError, ValueError)


@dataclass(frozen=True)
class Wanted:
    """`key` holds the kind, the object, the recipient, and for anything about dates the schedule_rev.

    Emails about an event use the event's own time instead of schedule_rev, or a new deadline would repeat
    them. `about` is the row or obligation the email is about.
    """

    key: str
    kind: str
    to: Person
    paper_id: int
    about: object = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class TickReport:
    sent: int
    failed: int


def plan(now: datetime, paper_id: int | None = None) -> list[Wanted]:
    """Every email that should have gone out by `now`, sent or not. Read only."""
    papers = Paper.objects.filter(Q(closed_at=None) | Q(closed_at__gte=now - FORGET_CLOSED_PAPERS_AFTER))
    if paper_id is not None:
        papers = papers.filter(pk=paper_id)
    papers = papers.select_related("owner", "venue", "lab__lead").prefetch_related("drafts").order_by("id")
    papers = load_people(papers)
    prefetch_related_objects(papers, "participants__review__replies")
    invited_at, wanted = _invitations_sent(papers), []
    for paper in papers:
        try:
            about_paper = [*_about_events(paper, invited_at)]
            if timezone.localtime(now).hour >= SEND_REMINDERS_FROM_HOUR:
                about_paper += _about_dates(timezone.localdate(now), paper)
        except Exception:
            # One paper that breaks a rule must not stop the email about every other paper.
            log.exception("No email about paper %s, because planning it failed", paper.id)
        else:
            wanted += about_paper
    return [w for w in wanted if w.to.is_active and email_domain_allowed(w.to.email)]


def _want(kind: str, to: Person, paper_id: int, about, *parts) -> Wanted:
    stamps = [f"{part.timestamp():.6f}" if isinstance(part, datetime) else str(part) for part in parts]
    return Wanted(":".join([kind, *stamps, f"to{to.id}"]), kind, to, paper_id, about)


def _invitations_sent(papers: list[Paper]) -> dict[str, datetime]:
    """When each delivered invitation went out, by its key."""
    sent = EmailLog.objects.filter(kind="invite", paper__in=papers, sent_at__isnull=False)
    return dict(sent.values_list("dedup_key", "sent_at"))


def _about_events(paper: Paper, invited_at: dict[str, datetime]) -> Iterator[Wanted]:
    people = paper.participants.all()
    guests = [p for p in people if p.role != Participant.Role.AUTHOR]
    is_open = paper.closed_at is None

    for guest in guests:
        invitation = _want("invite", guest.person, paper.id, guest, guest.id, guest.invited_at)
        # Without a delivered invitation, someone who answered on the site has still seen the paper there.
        knows_since = invited_at.get(invitation.key) or guest.responded_at
        if guest.state == "removed":
            if knows_since:
                yield _want("removed", guest.person, paper.id, guest, guest.id, guest.ended_at)
        elif guest.state in ("invited", "accepted") and not is_open:
            if knows_since:
                yield _want("closed", guest.person, paper.id, guest, guest.id)
        elif is_open:
            if guest.state == "invited":
                yield invitation
            if guest.responded_at:
                yield _want("answered", paper.owner, paper.id, guest, guest.id, guest.responded_at)
            if guest.state == "accepted" and (grant := _newest_grant(guest)):
                yield _want("draft_ready", guest.person, paper.id, guest, grant.draft_id)
            changed_at = paper.dates_changed_at
            knows_old_dates = knows_since and changed_at and knows_since < changed_at
            if guest.state in ("invited", "accepted") and knows_old_dates:
                yield _want("dates_changed", guest.person, paper.id, guest, guest.id, paper.schedule_rev)

        if guest.submitted_at:
            review = guest.review
            yield _want("review_in", paper.owner, paper.id, guest, review.id, review.submitted_at)
            for reply in review.replies.all():
                by_reviewer = reply.author_id == guest.person_id
                for other in people if by_reviewer else [guest]:
                    is_author = other.role == Participant.Role.AUTHOR
                    if (
                        is_author == by_reviewer
                        and (is_author or (is_open and other.state == "accepted"))
                        and other.responded_at <= reply.created_at
                    ):
                        yield _want("reply", other.person, paper.id, reply, reply.id)

    if is_open and paper.new_venue_deadline:
        yield _want("venue_changed", paper.owner, paper.id, paper, paper.id, paper.venue.revision)


def _newest_grant(guest: Participant) -> Grant | None:
    grants = Grant.objects.filter(draft__paper=guest.paper_id, person=guest.person_id, revoked_at=None)
    return grants.select_related("draft").order_by("draft__number").last()


def _about_dates(today: date, paper: Paper) -> Iterator[Wanted]:
    guests = {p.person_id: p for p in paper.participants.all()}
    for duty in duties(paper, today):
        if duty.done_at:
            continue
        guest = guests[duty.person_id]
        parts = (paper.id, duty.person_id, duty.due, f"r{paper.schedule_rev}")
        kind, days = REMIND_BEFORE[duty.kind]
        # Never on the day the person was told about it anyway.
        first = max(duty.due - timedelta(days), duty.since + timedelta(1))
        if first <= today and (today <= duty.due or duty.kind is Kind.FIND_REVIEWERS):
            yield _want(kind, guest.person, paper.id, guest, *parts)
        if duty.kind in REMIND_AFTER:
            kind, days = REMIND_AFTER[duty.kind]
            if today >= duty.due + timedelta(days):
                yield _want(kind, guest.person, paper.id, guest, *parts)
                # Not to a lead who takes part here: they may not know which reviewer is late.
                lead = paper.lab.lead
                if duty.kind is Kind.REVIEW and lead and gate.role_on(lead, paper.id) == gate.Role.LAB_LEAD:
                    yield _want(kind, lead, paper.id, guest, *parts)


def tick(now: datetime) -> TickReport:
    """Send what is due and not sent yet. At least once: a crash right after a send can repeat that email."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [TICK_LOCK])
        if not cursor.fetchone()[0]:
            return TickReport(0, 0)
    try:
        return _tick(now)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [TICK_LOCK])


def _tick(now: datetime) -> TickReport:
    sent = failed = 0
    smtp = get_connection()
    try:
        for planned in _unsent(now):
            try:
                # The world may have changed while earlier emails went out.
                wanted = next((w for w in plan(now, planned.paper_id) if w.key == planned.key), None)
                if wanted is None:
                    continue
                accepted = _send(wanted, now, smtp)
            except OSError:
                raise
            except Exception:
                log.exception("Could not write email %s", planned.key)
                accepted = False
            sent += accepted
            failed += not accepted
    except OSError as error:
        # No heartbeat, so /health reports a mail server that stays down.
        log.error("Mail server unavailable, will try again next time: %s", error)
        return TickReport(sent, failed)
    TickRun.objects.create()
    TickRun.objects.filter(finished_at__lt=timezone.now() - KEEP_TICK_RUNS_FOR).delete()
    return TickReport(sent, failed)


def _unsent(now: datetime) -> list[Wanted]:
    wanted = {w.key: w for w in plan(now)}
    settled = Q(sent_at__isnull=False) | Q(failed_at__isnull=False) | Q(next_try_at__gt=now)
    done = set(EmailLog.objects.filter(settled, dedup_key__in=wanted).values_list("dedup_key", flat=True))
    return [w for key, w in wanted.items() if key not in done]


def _send(wanted: Wanted, now: datetime, smtp) -> bool:
    """True if the server took it. A refusal is recorded and retried later. An outage raises OSError."""
    subject, body = _write(wanted)
    row = EmailLog.objects.filter(dedup_key=wanted.key).first() or EmailLog(dedup_key=wanted.key)
    row.to, row.kind, row.paper_id, row.subject, row.body = (
        wanted.to, wanted.kind, wanted.paper_id, subject, body,
    )  # fmt: skip
    try:
        EmailMessage(subject, body, to=[wanted.to.email], connection=smtp).send()
    except MESSAGE_REFUSED as error:
        row.attempts += 1
        row.last_error = str(error)
        row.next_try_at = now + FIRST_RETRY_AFTER * 2 ** (row.attempts - 1)
        if row.attempts >= MAX_ATTEMPTS:
            row.failed_at, row.next_try_at = now, None
        row.save()
        return False
    row.attempts += 1
    row.sent_at, row.next_try_at, row.last_error = now, None, ""
    row.save()
    return True


# Text. Titles, dates and links only: no abstract, no review text, no login token.
# Invitation news says "a reviewer you invited". A name there would show who is behind an anonymous
# review, and a signature there would tie that signature to the name on the People tab.


def _day(value: date) -> str:
    return format_date(value, "d M Y")


def _review_owed(guest: Participant) -> str:
    if guest.role != Participant.Role.REVIEWER or guest.submitted_at or not guest.review_due:
        return ""
    return f"Your review is due {_day(guest.review_due)}."


def _write(wanted: Wanted) -> tuple[str, str]:
    to, about = wanted.to, wanted.about
    paper = Paper.objects.select_related("owner", "venue").get(pk=wanted.paper_id)
    title = f"“{paper.title}”"
    venue = paper.venue.short_name if paper.venue else "its venue"
    link = reverse("forum", args=[paper.id])
    dates = [
        f"Draft ready by: {_day(paper.draft_due)}",
        f"Reviews due: {_day(paper.reviews_due)}",
        f"Submission deadline: {_day(paper.deadline)}",
    ]
    match wanted.kind:
        case "invite":
            verb = "review" if about.role == Participant.Role.REVIEWER else "read"
            subject = f"Invitation to {verb} {title}"
            lines = [
                f"{paper.owner} invites you to {verb} a paper before it is submitted to {venue}.",
                *dates,
                "Read the abstract, then accept or decline.",
            ]
        case "invite_reminder":
            subject = f"Please answer the invitation for {title}"
            lines = [f"{paper.owner} is waiting for your answer. Accept or decline on the paper's page."]
        case "answered":
            who = "reviewer" if about.role == Participant.Role.REVIEWER else "reader"
            answer = {"accepted": "accepted", "declined": "declined", "withdrawn": "withdrew"}[about.state]
            subject = f"A {who} {answer}: {title}"
            lines = [f"A {who} you invited {answer}. The People tab shows who has answered."]
            link = reverse("paper_people", args=[paper.id])
        case "find_reviewers":
            subject = f"Find reviewers for {title}"
            lines = ["Fewer than two reviewers have accepted or are still deciding. Invite more people."]
            link = reverse("paper_invite", args=[paper.id])
        case "draft_soon":
            subject = f"Draft due {_day(paper.draft_due)}: {title}"
            lines = [f"Your reviewers expect the draft by {_day(paper.draft_due)}. Upload it when ready."]
            link = reverse("paper_people", args=[paper.id]) + "#upload"
        case "draft_late":
            subject = f"Draft overdue: {title}"
            lines = [
                f"The draft was due {_day(paper.draft_due)}. Reviewers cannot start without it.",
                "Upload it, or change the deadline.",
            ]
            link = reverse("paper_people", args=[paper.id]) + "#upload"
        case "draft_ready":
            grant = _newest_grant(about)
            subject = f"Draft v{grant.draft.number} is ready: {title}"
            lines = ["You can open the new draft now.", _review_owed(about)]
            link = reverse("draft", args=[grant.draft_id])
        case "review_soon":
            subject = f"Review due {_day(about.review_due)}: {title}"
            lines = [f"Your review is due {_day(about.review_due)}."]
        case "review_late":
            due = _day(about.review_due)
            subject = f"Review overdue: {title}"
            lines = [f"Your review was due {due}. Please submit it, or withdraw so someone else can help."]
            if to.id != about.person_id:
                lines = [f"The review by {gate.signature(about.id, to)} was due {due}."]
        case "review_in":
            who = gate.signature(about.id, to)
            subject = f"New review of {title}"
            lines = [f"{who} submitted a review."]
        case "reply":
            participant = about.review.participant
            by_reviewer = about.author_id == participant.person_id
            who = gate.signature(participant.id, to) if by_reviewer else "The authors"
            subject = f"New reply on {title}"
            lines = [f"{who} replied in the discussion of a review."]
        case "dates_changed":
            subject = f"New dates for {title}"
            lines = ["The authors changed the schedule. It is now:", *dates, _review_owed(about)]
        case "venue_changed":
            earlier = paper.venue.deadline < paper.deadline
            subject = f"{'Urgent: earlier' if earlier else 'New'} {venue} deadline for {title}"
            lines = [
                f"{venue} now closes on {_day(paper.venue.deadline)}. "
                f"Your paper's schedule still ends on {_day(paper.deadline)}.",
                "Nothing moves until you confirm the new deadline.",
            ]
            link = reverse("paper_deadline", args=[paper.id])
        case "submit_soon":
            subject = f"Submit by {_day(paper.deadline)}: {title}"
            lines = [
                f"The deadline is {_day(paper.deadline)}. Submit to {venue} yourself: VinReview does not.",
                "Then close the paper here so nobody is reminded again.",
            ]
        case "removed":
            subject = f"You are no longer on {title}"
            lines = ["The authors ended your part in this paper. You have nothing left to do."]
            link = None
        case "closed":
            subject = f"Closed: {title}"
            lines = ["The authors closed this paper, so its drafts are no longer open to you."]
            lines.append("Thank you for your help. You have nothing left to do.")
            link = None
    lines = [f"Hello {to},", f"Paper: {paper.title}", *filter(None, lines)]
    if link:
        lines.append(f"Log in to continue: {settings.SITE_URL}{link}")
        if not to.has_usable_password():
            lines.append(f"First time here? Choose a password: {settings.SITE_URL}{reverse('password_link')}")
    lines.append("VinReview is internal review at VinUni. It never submits a paper to a venue.")
    return " ".join(subject.split())[:700], "\n\n".join(lines)


# Notifications page


def inbox(actor: Person) -> list[EmailLog]:
    """Emails sent to the actor, and those that could not be delivered, newest first."""
    emails = actor.emails.annotate(settled_at=Coalesce("sent_at", "failed_at"))
    return list(emails.exclude(settled_at=None).order_by("-settled_at", "-id"))


def mark_read(actor: Person, ids: list[int]) -> None:
    actor.emails.filter(pk__in=ids, read_at=None).update(read_at=timezone.now())
