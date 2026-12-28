from datetime import date, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.utils import timezone

from core import actions, gate, schedule
from core.actions import HighlightInput, PaperInput
from core.models import Highlight, Lab, Paper, Participant, Person, Reply, Review, Topic, Venue, VenueForm
from tests.conftest import PDF, REVIEW, join, make_person, make_venue, pdf_file, register

TLDR = {"name": "tldr", "label": "TL;DR", "kind": "text", "required": True}


def in_days(days: int):
    return timezone.localdate() + timedelta(days)


# Registering


def test_register_uses_the_labs_schedule_and_copies_it(world):
    paper = register(world.owner, days_left=40)
    assert paper.dates == schedule.Dates(in_days(26), in_days(33), in_days(40))
    actions.set_lab_base(world.lead, world.lab.id, schedule.Base(30, 20, 10))
    paper.refresh_from_db()
    assert paper.dates.draft_due == in_days(26) and paper.base == schedule.Base(21, 14, 7)
    assert register(Person.objects.get(pk=world.owner.pk), days_left=40).dates.draft_due == in_days(20)


def test_late_registration_gets_a_shorter_schedule(world):
    assert register(world.owner, days_left=9).dates == schedule.Dates(in_days(3), in_days(6), in_days(9))


def test_register_at_a_venue_takes_its_deadline_and_forms(world):
    form = VenueForm.objects.create(kind="submission", series="FORMCONF", fields=[TLDR])
    review_form = VenueForm.objects.create(kind="review", series="FORMCONF", fields=[TLDR])
    venue = make_venue(world.admin, 50, series="FORMCONF", submission_form_id=form.id)
    paper = register(world.owner, venue_id=venue.id, extra={"tldr": "Short.", "unknown": "x"})
    assert paper.deadline == venue.deadline == in_days(50)
    assert paper.extra == {"tldr": "Short."} and paper.review_form == review_form
    assert register(world.owner, venue_id=venue.id).extra == {}, "venue extras never block registration"


@pytest.mark.parametrize(
    "change, field",
    [
        ({"title": "  "}, "title"),
        ({"abstract": ""}, "abstract"),
        ({"keywords": [" "]}, "keywords"),
        ({"deadline": None}, "deadline"),
        ({"deadline": "yesterday"}, "deadline"),
        ({"deadline": date.max}, "deadline"),
        ({"pdf": "text"}, "pdf"),
    ],
)
def test_register_refuses_incomplete_input(world, change, field):
    values = {"title": "T", "abstract": "A", "keywords": ["K"], "deadline": in_days(30)} | change
    if values["deadline"] == "yesterday":
        values["deadline"] = in_days(-1)
    if "pdf" in change:
        values["pdf"] = pdf_file(b"plain text")
    before = Paper.objects.count()
    with pytest.raises(ValidationError) as refused:
        actions.register_paper(world.owner, PaperInput(**values))
    assert field in refused.value.message_dict and Paper.objects.count() == before


def test_register_needs_a_lab(world):
    with pytest.raises(ValidationError, match="lab"):
        register(world.stranger)


def test_failed_upload_leaves_no_file_behind(world, pdf_root):
    before = set(pdf_root.iterdir())
    with pytest.raises(ValidationError):
        actions.upload_draft(world.owner, world.paper.id, pdf_file(b"<html>"), set())
    assert set(pdf_root.iterdir()) == before


def test_oversized_pdf_is_refused(world, settings):
    settings.MAX_PDF_BYTES = len(PDF)
    actions.upload_draft(world.owner, world.paper.id, pdf_file(PDF), set())
    with pytest.raises(ValidationError):
        actions.upload_draft(world.owner, world.paper.id, pdf_file(PDF + b"x"), set())


# Authors and invitations


def test_an_author_cannot_be_invited(world):
    for person in (world.owner, world.coauthor):
        with pytest.raises(ValidationError, match="author"):
            actions.invite(world.owner, world.paper.id, person.email, "reviewer")


def test_a_reviewer_cannot_become_an_author(world):
    with pytest.raises(ValidationError, match="asked to review"):
        actions.set_coauthors(world.owner, world.paper.id, [world.reviewer.email])


@pytest.mark.parametrize("role", ["reviewer", "done_reviewer", "viewer", "invited"])
def test_nobody_who_was_ever_invited_becomes_an_author(world, role):
    """The same answer for everyone: a crash only for those with a review would name the reviewer."""
    actions.remove(world.owner, world.participants[role].id)
    person = getattr(world, role)
    with pytest.raises(ValidationError) as refused:
        actions.set_coauthors(world.owner, world.paper.id, [person.email])
    assert refused.value.messages == [
        f"{person} was asked to review or read this paper and cannot be an author."
    ]
    assert Participant.objects.get(paper=world.paper, person=person).role != "author"


def test_two_requests_can_create_the_same_topic_and_person(world):
    """Another request creates each of them right after this one looked and found nothing."""
    twins = {"Brand new": Topic(name="Brand new"), "new@example.org": Person(email="new@example.org")}

    def create_twin(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        for value in twins.keys() & {p for p in params or () if isinstance(p, str)}:
            if sql.startswith("SELECT"):
                twins.pop(value).save()
        return result

    with connection.execute_wrapper(create_twin):
        paper = register(world.owner, keywords=["Brand new"], coauthors=["new@example.org"])
    assert not twins and [t.name for t in paper.topics.all()] == ["Brand new"]
    assert paper.participants.filter(person__email="new@example.org").exists()


def test_coauthor_without_an_account_is_listed_by_name(world):
    actions.set_coauthors(world.owner, world.paper.id, ["Ext Ernal <ext@example.org>"])
    assert gate.view_paper(world.owner, world.paper.id, None).authors == ("Owner Oanh", "Ext Ernal")
    with pytest.raises(gate.NotFound):
        gate.view_paper(world.coauthor, world.paper.id, None)


def test_invitations_stay_inside_the_allowed_domains(world):
    for email in ("a@example.org", '"x@vinuni.edu.vn" <a@example.org>', "nonsense"):
        with pytest.raises(ValidationError):
            actions.invite(world.owner, world.paper.id, email, "reviewer")


def test_an_invited_person_needs_no_account_yet(world):
    actions.invite(world.owner, world.paper.id, "New.Person@VinUni.edu.vn", "reviewer")
    assert not Person.objects.get(email="new.person@vinuni.edu.vn").has_usable_password()


def test_answering_twice_changes_nothing(world):
    participant = world.participants["invited"]
    actions.respond(world.invited, participant.id, accept=False)
    actions.respond(world.invited, participant.id, accept=False)
    participant.refresh_from_db()
    assert participant.state == "declined"
    with pytest.raises(ValidationError):
        actions.respond(world.invited, participant.id, accept=True)


def test_a_declined_invitation_can_be_renewed(world):
    participant = world.participants["invited"]
    actions.respond(world.invited, participant.id, accept=False)
    assert actions.invite(world.owner, world.paper.id, world.invited.email, "reviewer") == participant.id
    actions.respond(world.invited, participant.id, accept=True)
    gate.open_pdf(world.invited, world.draft.id, None).close()


def test_renewing_an_invitation_does_not_reveal_that_a_review_exists(world):
    participant = world.participants["done_reviewer"]
    actions.remove(world.owner, participant.id)
    actions.invite(world.owner, world.paper.id, world.done_reviewer.email, "reviewer")


def test_a_replacement_reviewer_is_not_late_on_arrival(world):
    Paper.objects.filter(pk=world.paper.id).update(
        draft_due=in_days(-9), reviews_due=in_days(-2), deadline=in_days(5)
    )
    assert join(world.paper, make_person("Late Linh")).review_due == in_days(3)
    assert world.participants["invited"].review_due is None


# Deadlines


def test_changing_the_deadline_moves_the_dates_and_confirms_the_venue(world):
    Venue.objects.filter(pk=world.venue.id).update(deadline=in_days(45), revision=2)
    assert gate.view_paper(world.owner, world.paper.id, None).new_venue_deadline == in_days(45)
    preview = actions.preview_deadline(world.owner, world.paper.id, in_days(45))
    assert actions.change_deadline(world.owner, world.paper.id, in_days(45)) == preview
    paper = Paper.objects.get(pk=world.paper.id)
    assert paper.dates == schedule.Dates(in_days(31), in_days(38), in_days(45)) == preview
    assert paper.schedule_rev == 2 and paper.pulled_in_on is None
    assert gate.view_paper(world.owner, world.paper.id, None).new_venue_deadline is None


def test_an_earlier_deadline_is_remembered_so_reviewers_get_two_days(world):
    actions.change_deadline(world.owner, world.paper.id, in_days(8))
    assert Paper.objects.get(pk=world.paper.id).pulled_in_on == timezone.localdate()
    for days in (-1, 4 * 365):
        for change in (actions.change_deadline, actions.preview_deadline):
            with pytest.raises(ValidationError):
                change(world.owner, world.paper.id, in_days(days))


def test_a_new_venue_date_can_be_confirmed_after_the_papers_own_deadline(world):
    past = in_days(-1)
    Paper.objects.filter(pk=world.paper.id).update(draft_due=past, reviews_due=past, deadline=past)
    Venue.objects.filter(pk=world.venue.id).update(deadline=in_days(45), revision=2)
    assert gate.view_paper(world.owner, world.paper.id, None).new_venue_deadline
    assert actions.preview_deadline(world.owner, world.paper.id, past).deadline == past
    actions.change_deadline(world.owner, world.paper.id, past)
    assert gate.view_paper(world.owner, world.paper.id, None).new_venue_deadline is None


def test_a_closed_paper_takes_no_more_changes(world):
    actions.close_paper(world.owner, world.paper.id)
    actions.close_paper(world.owner, world.paper.id)
    with pytest.raises(ValidationError, match="closed"):
        actions.upload_draft(world.owner, world.paper.id, pdf_file(), set())
    with pytest.raises(ValidationError, match="closed"):
        actions.add_reply(world.owner, world.submitted.id, None, "Hello")


# Reviews


def test_submitting_needs_every_required_answer_and_a_signature_choice(world):
    mine = world.participants["reviewer"].id
    actions.save_review(world.reviewer, mine, {"summary": "half"}, submit=False, signed=None)
    for answers, signed, field in [(REVIEW, None, "signed"), ({"summary": "half"}, True, "rating")]:
        with pytest.raises(ValidationError) as refused:
            actions.save_review(world.reviewer, mine, answers, submit=True, signed=signed)
        assert field in refused.value.message_dict
    actions.save_review(world.reviewer, mine, REVIEW, submit=True, signed=True)
    assert "Writing Vy" in {r.by for r in gate.view_paper(world.owner, world.paper.id, None).reviews}


def test_a_submitted_review_is_final(world):
    participant = world.participants["done_reviewer"]
    note = HighlightInput(1, [[0, 0, 1, 1]], "q", "b")
    with pytest.raises(ValidationError, match="already submitted"):
        actions.save_review(world.done_reviewer, participant.id, REVIEW, submit=False, signed=None)
    with pytest.raises(ValidationError, match="already submitted"):
        actions.add_highlight(world.done_reviewer, world.draft.id, note)


@pytest.mark.parametrize("role", ["reviewer", "done_reviewer"])
def test_a_reviewer_removed_during_a_request_writes_nothing(world, monkeypatch, role):
    """The owner removes them after the access check, just before the paper is locked."""
    person, participant = getattr(world, role), world.participants[role]
    calls = {
        "reviewer": [
            lambda: actions.save_review(person, participant.id, REVIEW, submit=True, signed=False),
            lambda: actions.add_highlight(person, world.draft.id, HighlightInput(1, [], "", "Late")),
            lambda: actions.delete_highlight(person, world.highlight.id),
        ],
        "done_reviewer": [lambda: actions.add_reply(person, world.submitted.id, None, "Late")],
    }
    real = actions._lock_open

    def remove_then_lock(paper_id):
        Participant.objects.filter(pk=participant.id).update(ended_at=timezone.now())
        return real(paper_id)

    monkeypatch.setattr(actions, "_lock_open", remove_then_lock)
    for call in calls[role]:
        Participant.objects.filter(pk=participant.id).update(ended_at=None)
        with pytest.raises(ValidationError, match="no longer"):
            call()
    assert Review.objects.exclude(submitted_at=None).count() == 1
    assert Highlight.objects.count() == 1 and not Reply.objects.exists()


def test_review_waits_for_a_draft(world):
    paper = register(world.owner)
    participant = join(paper, world.reviewer)
    with pytest.raises(ValidationError, match="no draft"):
        actions.save_review(world.reviewer, participant.id, REVIEW, submit=False, signed=None)


def test_an_unsubmitted_review_does_not_exist_for_the_authors(world):
    unsubmitted = Review.objects.get(participant=world.participants["reviewer"])
    with pytest.raises(gate.NotFound):
        actions.add_reply(world.owner, unsubmitted.id, None, "I see you")


def test_replies_stay_inside_one_review(world):
    actions.save_review(world.reviewer, world.participants["reviewer"].id, REVIEW, submit=True, signed=True)
    other = Review.objects.get(participant=world.participants["reviewer"])
    parent = actions.add_reply(world.owner, world.submitted.id, None, "Thanks")
    actions.add_reply(world.done_reviewer, world.submitted.id, parent, "Welcome")
    with pytest.raises(ValidationError):
        actions.add_reply(world.owner, other.id, parent, "Wrong thread")


@pytest.mark.parametrize(
    "highlight",
    [
        HighlightInput(0, [[0, 0, 1, 1]], "q", "b"),
        HighlightInput(1, [[0, 0, 1]], "q", "b"),
        HighlightInput(1, [[0, 0, 1, float("nan")]], "q", "b"),
        HighlightInput(1, [[0, 0, 1, "1"]], "q", "b"),
        HighlightInput(1, [[0, 0, 1, 1]] * 301, "q", "b"),
        HighlightInput(1, [[0, 0, 1, 1]], "q" * 5001, "b"),
        HighlightInput(1, [], "", " "),
        HighlightInput(1, {"a": 1}, "q", "b"),
        HighlightInput(1, [[0, 0, 1, 10**400]], "q", "b"),
        HighlightInput(1, [[0, 0, 1, 1]], "half a pair \ud800", "b"),
        HighlightInput(1, [[0, 0, 1, 1]], "q", "nul \0"),
        HighlightInput(1, [[0, 0, 1, 1]], "q", None),
    ],
)
def test_malformed_highlights_are_refused(world, highlight):
    with pytest.raises(ValidationError):
        actions.add_highlight(world.reviewer, world.draft.id, highlight)


# Labs and venues


def test_leads_manage_only_their_own_lab(world):
    outsider = make_person("Other Lead")
    Lab.objects.create(name="Other Lab", lead=outsider)
    for call in (
        lambda: actions.set_give_quota(outsider, world.owner.id, 0),
        lambda: actions.set_lab_base(outsider, world.lab.id, schedule.Base(9, 6, 3)),
    ):
        with pytest.raises(gate.NotFound):
            call()
    actions.set_give_quota(world.lead, world.owner.id, 1)
    assert register(Person.objects.get(pk=world.owner.id)).give_back == 1


def test_editing_a_venue_raises_its_revision_only_when_the_deadline_moves(world):
    def save(days, location):
        deadline = world.venue.printed_deadline + timedelta(days)
        details = {"series": "TESTCONF", "short_name": "TESTCONF 2030", "full_name": "Conference on Tests"}
        venue = actions.VenueInput(
            venue_id=world.venue.id,
            year=2030,
            printed_deadline=deadline,
            tz="UTC+7",
            location=location,
            **details,
        )
        return Venue.objects.get(pk=actions.save_venue(world.admin, venue)).revision

    assert [save(0, "Ha Noi"), save(3, "Ha Noi")] == [1, 2]
    with pytest.raises(gate.NotFound):
        actions.save_venue(world.owner, None)


def test_aliases_are_unique_within_a_paper(world):
    aliases = list(Participant.objects.filter(paper=world.paper).values_list("alias", flat=True))
    assert len(set(aliases)) == len(aliases) == 6
