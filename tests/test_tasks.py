"""Obligations and email on a simulated clock."""

from collections import Counter
from datetime import date, datetime, timedelta
from smtplib import SMTPAuthenticationError, SMTPRecipientsRefused, SMTPServerDisconnected

import pytest
from django.apps import apps
from django.core import mail
from django.core.mail.backends.locmem import EmailBackend
from django.db import connection, connections
from django.urls import reverse
from django.utils import timezone

from core import actions, gate
from core.models import EmailLog, Lab, Paper, Participant, Reply, TickRun
from core.obligations import Kind, duties, obligations
from core.schedule import VIETNAM
from mail import outbox
from mail.outbox import MAX_ATTEMPTS, TickReport, inbox, mark_read, plan, tick
from tests.conftest import REVIEW, join, make_person, make_venue, pdf_file, register

DEADLINE = date(2030, 5, 31)


class Clock:
    """Times are days before the deadline, Vietnam time: `clock.set(-21, 10)` is 10:00, three weeks before."""

    now: datetime

    def __call__(self):
        return self.now

    def set(self, day: int, hour: int = 10, minute: int = 0):
        self.now = datetime(2030, 5, 31, hour, minute, tzinfo=VIETNAM) + timedelta(day)


@pytest.fixture
def clock(monkeypatch):
    clock, real = Clock(), timezone.now
    clock.set(-21)
    monkeypatch.setattr(timezone, "now", clock)
    for model in apps.get_app_config("core").get_models():
        for field in model._meta.fields:
            if field.default is real:
                monkeypatch.setattr(field, "_get_default", clock)
    return clock


@pytest.fixture
def cast(db, clock):
    lead = make_person("Lead Lam")
    lab = Lab.objects.create(name="Systems Lab", lead=lead)
    names = {"ann": "Ann An", "hoa": "Hidden Hoa", "coauthor": "Coauthor Chi", "viewer": "Viewer Viet"}
    people = {key: make_person(name) for key, name in names.items()}
    return people | {"lead": lead, "owner": make_person("Owner Oanh", lab=lab)}


def new_paper(cast, **fields) -> Paper:
    return register(cast["owner"], days_left=(DEADLINE - timezone.localdate()).days, **fields)


def invite(paper, person, role="reviewer") -> int:
    return actions.invite(paper.owner, paper.id, person.email, role)


def deliver() -> list[tuple[str, str]]:
    """Run tick twice, as (kind, recipient's login) for each email that really went out."""
    mail.outbox.clear()
    before = set(EmailLog.objects.filter(sent_at__isnull=False).values_list("id", flat=True))
    tick(timezone.now())
    count = len(mail.outbox)
    assert tick(timezone.now()).sent == 0 and len(mail.outbox) == count
    new = EmailLog.objects.exclude(sent_at=None).exclude(id__in=before).select_related("to")
    assert sorted(m.to[0] for m in mail.outbox) == sorted(row.to.email for row in new)
    return sorted((row.kind, row.to.email.split("@")[0]) for row in new)


def test_from_three_weeks_before_to_the_deadline(cast, clock):
    """The whole story, with a tick just before 08:00, at 08:00, and after the day's events, every day."""
    ann, hoa, owner = cast["ann"], cast["hoa"], cast["owner"]
    paper = new_paper(cast, coauthors=[cast["coauthor"].email, "Outside Author <out@example.org>"])
    ids = {}

    def submit(person, signed):
        actions.save_review(person, ids[person], REVIEW, submit=True, signed=signed)

    def reply(person):
        review = Participant.objects.get(pk=ids[hoa]).review
        actions.add_reply(person, review.id, None, "Secret words")

    events = {
        -21: [lambda: ids.update({ann: invite(paper, ann)}), lambda: actions.respond(ann, ids[ann], True)],
        -19: [lambda: ids.update({hoa: invite(paper, hoa)})],
        -11: [lambda: actions.upload_draft(owner, paper.id, pdf_file(), set())],
        -10: [lambda: actions.respond(hoa, ids[hoa], True)],
        -8: [lambda: submit(hoa, signed=False)],
        -5: [lambda: submit(ann, signed=True)],
        -4: [lambda: reply(owner)],
        -3: [lambda: reply(hoa)],
        0: [lambda: actions.close_paper(owner, paper.id)],
    }
    seen = []
    for day in range(-21, 4):
        for hour, minute in [(7, 59), (8, 0), (10, 0)]:
            clock.set(day, hour, minute)
            if (day, hour) < (-21, 10):
                continue
            if hour == 10:
                for event in events.get(day, []):
                    event()
            seen += [(day, hour, *email) for email in deliver()]

    assert seen == [
        (-21, 10, "answered", "owner.oanh"),
        (-20, 8, "find_reviewers", "owner.oanh"),
        (-19, 10, "invite", "hidden.hoa"),
        (-16, 8, "draft_soon", "owner.oanh"),
        (-16, 8, "invite_reminder", "hidden.hoa"),
        (-12, 8, "draft_late", "owner.oanh"),
        (-11, 10, "draft_ready", "ann.an"),
        (-10, 10, "answered", "owner.oanh"),
        (-10, 10, "draft_ready", "hidden.hoa"),
        (-9, 8, "review_soon", "ann.an"),
        (-9, 8, "review_soon", "hidden.hoa"),
        (-8, 10, "review_in", "owner.oanh"),
        (-6, 8, "review_late", "ann.an"),
        (-6, 8, "review_late", "lead.lam"),
        (-5, 10, "review_in", "owner.oanh"),
        (-4, 10, "reply", "hidden.hoa"),
        (-3, 10, "reply", "coauthor.chi"),
        (-3, 10, "reply", "owner.oanh"),
        (-2, 8, "submit_soon", "owner.oanh"),
        (0, 10, "closed", "ann.an"),
        (0, 10, "closed", "hidden.hoa"),
    ]
    assert not EmailLog.objects.filter(body__contains="Secret words").exists()
    assert not EmailLog.objects.filter(body__contains="We test.").exists()


def test_authors_never_learn_an_anonymous_reviewer_from_any_email_or_page(cast, clock, client):
    hoa, owner, coauthor = cast["hoa"], cast["owner"], cast["coauthor"]
    paper = new_paper(cast, coauthors=[coauthor.email], pdf=pdf_file())
    guest = invite(paper, hoa)
    deliver()
    actions.respond(hoa, guest, True)
    deliver()
    actions.save_review(hoa, guest, REVIEW, submit=True, signed=False)
    review = Participant.objects.get(pk=guest).review
    actions.add_reply(hoa, review.id, None, "Secret words")
    clock.set(-20, 12)
    assert {("review_in", "owner.oanh"), ("reply", "coauthor.chi")} <= set(deliver())
    signature = f"Reviewer {review.participant.alias}"

    def seen_by(person) -> str:
        client.force_login(person)
        pages = [
            client.get(reverse(name)).content.decode() for name in ("tasks", "notifications", "activity")
        ]
        return "\n".join(pages + [row.subject + row.body for row in person.emails.all()])

    for author in (owner, coauthor):
        text = seen_by(author)
        assert signature in text
        for secret in ("Hidden Hoa", hoa.email, "Secret words", REVIEW["strengths"]):
            assert secret not in text
    # News about invitations carries no signature either: next to the People tab it would name the reviewer.
    assert not owner.emails.filter(kind="answered", body__contains=review.participant.alias).exists()

    actions.reveal_identity(hoa, guest)
    client.force_login(owner)
    assert "Hidden Hoa" in client.get(reverse("activity")).content.decode()


# Rechecks and recipients


def test_a_removed_reviewer_gets_only_the_removal(cast, clock):
    ann, hoa = cast["ann"], cast["hoa"]
    paper = new_paper(cast)
    never_told, joined = invite(paper, ann), join(paper, hoa)
    deliver()
    second = invite(paper, cast["viewer"])
    actions.upload_draft(paper.owner, paper.id, pdf_file(), set())
    for participant_id in (never_told, joined.id, second):
        actions.remove(paper.owner, participant_id)
    assert deliver() == [("removed", "ann.an"), ("removed", "hidden.hoa")]


def test_each_email_is_rechecked_just_before_it_goes_out(cast, monkeypatch):
    paper = new_paper(cast)
    guests = [invite(paper, cast["ann"]), invite(paper, cast["hoa"])]
    real = EmailBackend.send_messages

    def send_then_remove_everyone(self, messages):
        for guest in guests:
            actions.remove(paper.owner, guest)
        return real(self, messages)

    monkeypatch.setattr(EmailBackend, "send_messages", send_then_remove_everyone)
    assert tick(timezone.now()).sent == 1 and len(mail.outbox) == 1


def test_moving_the_deadline_resets_reminders_and_tells_people_once(cast, clock):
    ann, hoa = cast["ann"], cast["hoa"]
    paper = new_paper(cast)
    join(paper, ann)
    invite(paper, hoa)
    deliver()
    clock.set(-16, 9)
    assert deliver() == [("draft_soon", "owner.oanh"), ("invite_reminder", "hidden.hoa")]
    actions.change_deadline(paper.owner, paper.id, DEADLINE + timedelta(10))
    invite(paper, cast["viewer"], "viewer")
    told = [("dates_changed", "hidden.hoa"), ("invite", "viewer.viet")]
    # Ann accepted before her invitation was ever emailed, and still hears about the new dates.
    assert deliver() == [("dates_changed", "ann.an"), *told]
    clock.set(-15, 9)
    assert deliver() == []
    actions.change_deadline(paper.owner, paper.id, DEADLINE)
    again = [("dates_changed", "ann.an"), ("dates_changed", "hidden.hoa"), ("dates_changed", "viewer.viet")]
    reminders = [
        ("draft_soon", "owner.oanh"), ("invite_reminder", "hidden.hoa"), ("invite_reminder", "viewer.viet"),
    ]  # fmt: skip
    assert deliver() == [*again, *reminders]


def test_new_dates_tell_only_those_who_still_owe_a_review_when_it_is_due(cast, clock):
    paper, ann, hoa = new_paper(cast, pdf=pdf_file()), cast["ann"], cast["hoa"]
    join(paper, ann)
    actions.save_review(hoa, join(paper, hoa).id, REVIEW, submit=True, signed=False)
    deliver()
    clock.set(-20)
    actions.change_deadline(paper.owner, paper.id, DEADLINE + timedelta(10))
    deliver()
    told = {p: p.emails.get(kind="dates_changed").body for p in (ann, hoa)}
    assert "Your review is due" in told[ann] and "Your review is due" not in told[hoa]


def test_upload_reminders_link_to_the_upload_form(cast, clock):
    paper = new_paper(cast)
    for day in (-16, -12):
        clock.set(day)
        tick(timezone.now())
    link = reverse("paper_people", args=[paper.id]) + "#upload"
    assert link in paper.owner.emails.get(kind="draft_soon").body
    assert link in paper.owner.emails.get(kind="draft_late").body


def test_a_new_invitation_is_announced_but_not_reminded_the_same_day(cast, clock):
    paper = new_paper(cast)
    ann = cast["ann"]
    first = invite(paper, ann)
    deliver()
    actions.respond(ann, first, False)
    assert deliver() == [("answered", "owner.oanh")]
    clock.set(-14, 9)
    deliver()
    assert invite(paper, ann) == first
    assert deliver() == [("invite", "ann.an")]
    clock.set(-13, 9)
    assert ("invite_reminder", "ann.an") in deliver()


def test_a_lead_who_is_an_author_is_not_told_who_is_late(cast, clock):
    paper = new_paper(cast, coauthors=[cast["lead"].email], pdf=pdf_file())
    join(paper, cast["ann"])
    deliver()
    clock.set(-6, 9)
    late = [email for email in deliver() if email[0] == "review_late"]
    assert late == [("review_late", "ann.an")]


def test_the_lead_is_told_who_is_late_by_name(cast, clock):
    paper = new_paper(cast, pdf=pdf_file())
    join(paper, cast["ann"])
    clock.set(-6, 9)
    tick(timezone.now())
    assert "Ann An" in cast["lead"].emails.get(kind="review_late").body


def test_the_owner_hears_when_the_venue_moves_its_deadline(cast, clock):
    admin = make_person("Admin An", is_admin=True)
    venue = make_venue(admin, days_left=21)
    paper = new_paper(cast, venue_id=venue.id)
    deliver()
    make_venue(admin, days_left=14, venue_id=venue.id)
    assert deliver() == [("venue_changed", "owner.oanh")]
    assert mail.outbox[0].subject.startswith("Urgent")
    paper.refresh_from_db()
    assert paper.deadline == DEADLINE
    actions.change_deadline(paper.owner, paper.id, DEADLINE - timedelta(7))
    assert deliver() == []


def test_a_venue_date_that_moves_back_is_no_news(cast, clock):
    admin = make_person("Admin An", is_admin=True)
    venue = make_venue(admin, days_left=21)
    paper = new_paper(cast, venue_id=venue.id)
    for days_left in (14, 21):
        make_venue(admin, days_left=days_left, venue_id=venue.id)
    assert deliver() == []
    assert gate.view_paper(paper.owner, paper.id, None).new_venue_deadline is None


def test_people_invited_after_a_date_change_are_not_told_that_it_changed(cast, clock):
    paper = new_paper(cast)
    actions.change_deadline(paper.owner, paper.id, DEADLINE + timedelta(10))
    clock.set(-21, 11)
    join(paper, cast["ann"])
    assert deliver() == [("answered", "owner.oanh")]


def test_someone_invited_while_the_emails_are_planned_waits_for_the_next_tick(cast):
    paper, invited = new_paper(cast), []

    def invite_after_the_first_look(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if 'FROM "core_participant"' in sql and not invited:
            invited.append(cast["ann"])
            invite(paper, cast["ann"])
        return result

    with connection.execute_wrapper(invite_after_the_first_look):
        assert plan(timezone.now()) == []
    assert invited and [w.kind for w in plan(timezone.now())] == ["invite"]


def test_new_coauthors_do_not_get_old_replies(cast, clock):
    paper, hoa = new_paper(cast, pdf=pdf_file()), cast["hoa"]
    guest = join(paper, hoa)
    actions.save_review(hoa, guest.id, REVIEW, submit=True, signed=True)
    actions.add_reply(hoa, guest.review.id, None, "One more thing")
    deliver()
    clock.set(-20, 7)
    actions.set_coauthors(paper.owner, paper.id, [cast["coauthor"].email])
    assert deliver() == [] and Reply.objects.count() == 1


# Delivery


class Outage:
    """Makes the in-memory mail server fail with `error` until it is set to None."""

    def __init__(self, monkeypatch, error):
        self.error, real = error, EmailBackend.send_messages

        def send(backend, messages):
            if self.error:
                raise self.error
            return real(backend, messages)

        monkeypatch.setattr(EmailBackend, "send_messages", send)


@pytest.mark.parametrize(
    "error",
    [ConnectionRefusedError(), SMTPServerDisconnected("gone"), SMTPAuthenticationError(535, b"bad password")],
)
def test_an_outage_uses_no_attempts_and_everything_arrives_once(cast, monkeypatch, error):
    paper = new_paper(cast)
    invite(paper, cast["ann"])
    invite(paper, cast["hoa"])
    server = Outage(monkeypatch, error)
    for _ in range(MAX_ATTEMPTS + 2):
        assert tick(timezone.now()).sent == 0
    assert not EmailLog.objects.exists() and not TickRun.objects.exists()
    server.error = None
    assert tick(timezone.now()).sent == 2 and tick(timezone.now()).sent == 0
    assert Counter(m.to[0] for m in mail.outbox) == {cast["ann"].email: 1, cast["hoa"].email: 1}
    assert TickRun.objects.exists()


def test_a_refused_email_backs_off_then_fails_for_good_without_blocking_others(cast, clock, monkeypatch):
    paper = new_paper(cast)
    invite(paper, cast["ann"])
    real = EmailBackend.send_messages

    def refuse_ann(self, messages):
        if messages[0].to == [cast["ann"].email]:
            raise SMTPRecipientsRefused({cast["ann"].email: (550, b"no such user")})
        return real(self, messages)

    monkeypatch.setattr(EmailBackend, "send_messages", refuse_ann)
    invite(paper, cast["hoa"])
    assert tick(timezone.now()) == TickReport(sent=1, failed=1)
    row = EmailLog.objects.get(to=cast["ann"])
    waits = []
    while not row.failed_at:
        assert tick(timezone.now()).failed == 0
        waits.append(row.next_try_at - clock.now)
        clock.now = row.next_try_at
        tick(timezone.now())
        row.refresh_from_db()
    assert row.attempts == MAX_ATTEMPTS and waits == sorted(waits) and len(set(waits)) == len(waits)
    clock.now += timedelta(days=2)
    tick(timezone.now())
    row.refresh_from_db()
    assert row.attempts == MAX_ATTEMPTS and "550" in row.last_error
    assert [email.kind for email in inbox(cast["ann"])] == ["invite"]


def test_one_unusable_paper_does_not_stop_the_others_email(cast):
    broken, paper = new_paper(cast, title="Broken"), new_paper(cast)
    end = date.max
    Paper.objects.filter(pk=broken.id).update(draft_due=end, reviews_due=end, deadline=end)
    invite(paper, cast["ann"])
    assert deliver() == [("invite", "ann.an")] and TickRun.objects.exists()


def test_one_email_that_cannot_be_written_does_not_stop_the_others(cast, monkeypatch):
    broken, paper = new_paper(cast, title="Broken"), new_paper(cast)
    invite(broken, cast["ann"])
    invite(paper, cast["hoa"])
    real = outbox._write
    monkeypatch.setattr(outbox, "_write", lambda w: real(w) if w.paper_id == paper.id else {}["no such key"])
    assert tick(timezone.now()) == TickReport(sent=1, failed=1)


@pytest.mark.django_db(databases=["default", "owner"])
def test_only_one_tick_runs_at_a_time(cast):
    invite(new_paper(cast), cast["ann"])
    with connections["owner"].cursor() as other:
        other.execute("SELECT pg_advisory_lock(7406841)")
        try:
            assert tick(timezone.now()).sent == 0 and not TickRun.objects.exists()
        finally:
            other.execute("SELECT pg_advisory_unlock(7406841)")
    assert tick(timezone.now()).sent == 1


def test_plan_writes_nothing_and_keys_name_the_recipient(world):
    before = EmailLog.objects.count()
    wanted = plan(timezone.now())
    assert wanted and EmailLog.objects.count() == before
    assert len({w.key for w in wanted}) == len(wanted)
    assert all(f"to{w.to.id}" in w.key for w in wanted)
    assert plan(timezone.now(), world.paper.id) == wanted and plan(timezone.now(), 0) == []


# Obligations


def test_obligations_keep_finished_work_and_drop_what_closing_cancels(cast, clock):
    paper = new_paper(cast)
    ann, owner = cast["ann"], cast["owner"]

    def owed(person):
        return {o.kind: (o.due, bool(o.done_at)) for o in obligations(timezone.localdate(), person.id)}

    def before(days):
        return DEADLINE - timedelta(days)

    assert owed(owner) == {
        Kind.FIND_REVIEWERS: (before(21), False),
        Kind.UPLOAD: (before(14), False),
        Kind.SUBMIT: (DEADLINE, False),
    }
    guest = invite(paper, ann)
    assert owed(ann) == {Kind.ANSWER: (before(14), False)}
    actions.respond(ann, guest, True)
    assert owed(ann) == {Kind.ANSWER: (before(14), True)}, "no draft yet, so no review is due"
    invite(paper, cast["hoa"])
    clock.set(-8)
    actions.upload_draft(owner, paper.id, pdf_file(), set())
    assert owed(ann)[Kind.REVIEW] == (before(5), False)
    assert owed(owner)[Kind.FIND_REVIEWERS][1] and owed(owner)[Kind.UPLOAD][1]
    actions.save_review(ann, guest, REVIEW, submit=True, signed=True)
    assert owed(ann)[Kind.REVIEW] == (before(5), True)
    assert {o.person_id for o in duties(paper, timezone.localdate())} == {ann.id, owner.id, cast["hoa"].id}
    actions.close_paper(owner, paper.id)
    assert owed(cast["hoa"]) == {}
    assert all(done for _, done in owed(owner).values()) and Kind.SUBMIT in owed(owner)


def test_mark_read_touches_only_your_own_messages(cast):
    paper = new_paper(cast)
    invite(paper, cast["ann"])
    invite(paper, cast["hoa"])
    tick(timezone.now())
    mark_read(cast["ann"], list(EmailLog.objects.values_list("id", flat=True)))
    assert inbox(cast["ann"])[0].read_at and not inbox(cast["hoa"])[0].read_at
